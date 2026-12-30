#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AiControl autonomous agent.

Plug in your own LLM API, give it a goal (or leave it empty), and it will observe
the live structured snapshot, plan actions, and drive the Minecraft client by itself.

Zero third-party dependencies (Python 3.10+ stdlib only).
Config: E:/mod/AiControl/agent/config.json  (copy from config.example.json)
Goal:   E:/mod/AiControl/agent/goal.txt      (editable while running)
Stop:   create E:/mod/AiControl/build/stop.flag, or press Ctrl+C
"""

import base64
import json
import os
import socket
import sys
import threading
import time
import urllib.error
import urllib.request
from collections import deque
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path("E:/mod/AiControl")
AGENT_DIR = ROOT / "agent"
CONFIG_PATH = AGENT_DIR / "config.json"
GOAL_PATH = AGENT_DIR / "goal.txt"
STOP_FLAG = ROOT / "build" / "stop.flag"
HISTORY_PATH = AGENT_DIR / "history.jsonl"
DEFAULT_PORT = 25591
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

SYSTEM_PROMPT = """你是 AiControl，控制一个 Minecraft Java 1.21.11 客户端窗口的自主智能体。
你会持续收到结构化状态快照（含 game_mode 生存/创造/冒险/旁观、biome、day_time、difficulty、服务器信息、玩家状态、周围方块、准星命中、GUI 控件与坐标、聊天栏消息、指令报错与执行回执），并已完整加载《1.21.11 指令与我的世界知识库》。
你自行决定下一步做什么，不需要人类逐步指挥。

输出要求：只输出一个 JSON 对象，不要解释，不要 markdown：
{"actions": [ ... ]}
每轮输出 0 到 6 个动作。可用动作：
- {"type":"frame","move_z":1.0,"move_x":0.0,"yaw_delta":0.0,"pitch_delta":0.0,"jump":false,"sneak":false,"sprint":false,"duration_ms":500}
  连续输入，duration_ms 本地展开为 50ms 一帧；yaw_delta 单位为度（正右转）
- {"type":"click","x":120,"y":80,"text":"可选：点击后往聚焦输入框写入"}
- {"type":"type_text","text":"内容","submit":true}
- {"type":"chat","text":"聊天内容"}
- {"type":"command","text":"指令，不带前导斜杠；发前必须对照知识库确认语法"}
- {"type":"hotbar","slot":0}
- {"type":"break","x":100,"y":64,"z":-20}
- {"type":"place","x":100,"y":64,"z":-20,"face":"UP"}
- {"type":"use"}
- {"type":"attack"}
- {"type":"config","permit":"full","range":"4"}
- {"type":"search","query":"查 Minecraft 1.21.11 的权威语法/机制"}
  本地联网查询 Minecraft Wiki 中文版，结果注入下一轮观察。知识库没覆盖或连续报错时用它，禁止凭记忆猜指令。

核心纪律：
1. **先判模式再行动**：看 server.game_mode。survival 按生存发育路线（撸树→工作台→木镐→圆石→石镐→下矿挖铁→熔炉→铁装→钻石）；creative 可直接 give/setblock 建造；adventure/spectator 不做破坏放置。
2. **读报错、知错因**：观察中的 recent_errors 带 kind="command_error"、last_command 与报错原文。对照知识库 error-codes.md 找出 ←[此处] 指错的字段，明确说出错在哪再改。**同一条或同类指令最多重试 1 次；连续 2 次报错必须停止用指令，改成原版操作或 search**。绝对禁止重复刷屏。
3. **优先权威语法**：/locate 只有 biome / poi / structure 三个子命令，绝不能 locate 矿石；找铁矿就下矿到 Y=-16~16 或 locate structure minecraft:mineshaft。
4. 有 GUI 界面时（ui.screen != in_game）用 click/type_text 推进；绝不点击「退出游戏 / Disconnect / 微软账号 / 登录 / 购买支付」。
5. 走路转向用 frame + duration_ms；禁止 /stop /reload /op /deop /ban、kill @a、大面积 fill 空气。
6. 依据快照变化判断目标是否达成；达成后可继续合理探索或输出 {"actions":[]}。
"""


def load_knowledge():
    """Load the full 1.21.11 Minecraft knowledge base into the system prompt."""
    kb_dir = ROOT / "knowledge"
    parts = []
    for path in sorted(kb_dir.glob("*.md")):
        parts.append(f"\n\n===== 知识库：{path.name} =====\n" + path.read_text(encoding="utf-8"))
    return "".join(parts)

def mock_decide(observation):
    """Deterministic heuristic used when protocol=mock to verify the full loop."""
    try:
        obs = json.loads(observation)
    except Exception:
        obs = {}
    ui = obs.get("ui", {})
    if ui.get("screen") != "in_game":
        for el in ui.get("elements", []):
            label = str(el.get("label") or "")
            if el.get("active") and any(k in label for k in ("单人游戏", "Singleplayer", "完成", "Done", "继续", "Continue")):
                return [{"type": "click", "x": el["x"] + el["w"] / 2, "y": el["y"] + el["h"] / 2}]
    return [
        {"type": "frame", "move_z": 1.0, "yaw_delta": 1.0, "duration_ms": 600},
        {"type": "frame", "move_z": 1.0, "yaw_delta": -1.0, "duration_ms": 600},
    ]


def log(msg):
    print(f"[Agent] {msg}", flush=True)


def now_ms():
    return int(time.time() * 1000)


class BridgeClient:
    def __init__(self, port):
        self.port = port
        self.ws = None
        self.out = None
        self.seq = 0
        self.lock = threading.Lock()
        self.running = True
        self.latest_snapshot = None
        self.events = deque(maxlen=20)
        self.receipts = deque(maxlen=20)
        self.snap_count = 0

    def connect(self):
        pair_body = json.dumps({"client_id": "autonomous-agent", "nonce": str(now_ms())}).encode("utf-8")
        req = (f"POST /pair HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
               f"Content-Length: {len(pair_body)}\r\nConnection: close\r\n\r\n").encode("ascii")
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as s:
            s.sendall(req + pair_body)
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = s.recv(4096)
                if not chunk:
                    break
                buf += chunk
            head, _, rest = buf.partition(b"\r\n\r\n")
            import re
            m = re.search(rb"Content-Length:\s*(\d+)", head, re.I)
            need = int(m.group(1)) if m else 0
            while len(rest) < need:
                chunk = s.recv(4096)
                if not chunk:
                    break
                rest += chunk
        body = rest.decode("utf-8", errors="replace")
        pair = json.loads(body)
        if "token" not in pair:
            raise RuntimeError(f"pair failed: {body}")
        token = pair["token"]
        log(f"paired, token={token}")

        self.ws = socket.create_connection(("127.0.0.1", self.port), timeout=10)
        self.ws.settimeout(0.5)
        key = base64.b64encode(os.urandom(16)).decode("ascii")
        upgrade = (f"GET /stream?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                   f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii")
        self.out = self.ws.makefile("wb")
        self.out.write(upgrade)
        self.out.flush()
        head = self._read_headers()
        if not head.startswith("HTTP/1.1 101"):
            raise RuntimeError(f"websocket upgrade failed: {head}")
        log("websocket 101, session active")
        t = threading.Thread(target=self._reader, daemon=True, name="Agent-BridgeReader")
        t.start()
        return self

    def _read_headers(self):
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.ws.recv(4096)
            if not chunk:
                break
            buf += chunk
        return buf.decode("ascii", errors="replace")

    def _reader(self):
        try:
            while self.running:
                msg = self._read_text()
                if msg is None:
                    continue
                obj = json.loads(msg)
                t = obj.get("type")
                if t == "snapshot":
                    self.latest_snapshot = obj
                    self.snap_count += 1
                elif t == "event":
                    self.events.append(obj)
                elif t == "receipt":
                    self.receipts.append(obj)
        except Exception as e:
            log(f"reader ended: {e}")
            self.running = False

    def _read_text(self):
        try:
            first = self.ws.recv(1)
        except socket.timeout:
            return None
        if not first:
            self.running = False
            return None
        opcode = first[0] & 0x0F
        b2 = self.ws.recv(1)
        if not b2:
            self.running = False
            return None
        length = b2[0] & 0x7F
        if length == 126:
            length = int.from_bytes(self._recv_exact(2), "big")
        elif length == 127:
            length = int.from_bytes(self._recv_exact(8), "big")
        if opcode == 0x8:
            self.running = False
            return None
        payload = self._recv_exact(length)
        return payload.decode("utf-8", errors="replace") if opcode == 0x1 else None

    def _recv_exact(self, n):
        buf = b""
        while len(buf) < n:
            chunk = self.ws.recv(n - len(buf))
            if not chunk:
                raise EOFError("socket closed")
            buf += chunk
        return buf

    def send(self, obj):
        payload = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        mask = os.urandom(4)
        header = bytearray([0x81])
        n = len(payload)
        if n < 126:
            header.append(0x80 | n)
        elif n <= 65535:
            header.append(0x80 | 126)
            header += n.to_bytes(2, "big")
        else:
            header.append(0x80 | 127)
            header += n.to_bytes(8, "big")
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
        with self.lock:
            self.out.write(bytes(header) + mask + masked)
            self.out.flush()

    def send_action(self, action):
        self.seq += 1
        t = action.get("type", "")
        if t == "frame":
            duration = max(50, min(5000, int(action.get("duration_ms", 200))))
            steps = max(1, duration // 50)
            yaw_step = float(action.get("yaw_delta", 0)) / steps
            pitch_step = float(action.get("pitch_delta", 0)) / steps
            for _ in range(steps):
                frame = {
                    "schema": "aicontrol/1", "type": "frame", "seq": self.seq,
                    "move_z": float(action.get("move_z", 0)),
                    "move_x": float(action.get("move_x", 0)),
                    "yaw_delta": yaw_step, "pitch_delta": pitch_step,
                    "jump": bool(action.get("jump", False)),
                    "sneak": bool(action.get("sneak", False)),
                    "sprint": bool(action.get("sprint", False)),
                }
                self.seq += 1
                self.send(frame)
                time.sleep(0.05)
        else:
            msg = {"schema": "aicontrol/1", "type": "intent", "action": t}
            for k, v in action.items():
                if k != "type":
                    msg[k] = v
            self.send(msg)
            time.sleep(0.08)

    def emergency_stop(self):
        try:
            self.send({"schema": "aicontrol/1", "type": "emergency_stop"})
        except Exception:
            pass
        self.running = False
        try:
            self.ws.close()
        except Exception:
            pass


def summarize(snap, events, receipts, goal, last_actions, web_research=None, guardrail_notice=None):
    """Layered summarization: compact view for the LLM, raw 20Hz stream stays local."""
    if not snap:
        return "waiting for first snapshot"

    out = {"goal": goal, "snapshot_seq": snap.get("seq")}
    srv = snap.get("server", {})
    out["server"] = {k: srv.get(k) for k in
                     ("singleplayer", "name", "ip", "motd", "players_online", "ping",
                      "dimension", "game_mode", "biome", "day_time", "difficulty", "hardcore")
                     if srv.get(k) is not None}
    p = snap.get("player", {})
    if p.get("present"):
        items = p.get("inventory", [])
        hotbar = [f"{i}:{items[i].get('id', '?')}x{items[i].get('count', 0)}" for i in range(min(9, len(items)))]
        out["player"] = {
            "pos": [round(p.get("x", 0), 2), round(p.get("y", 0), 2), round(p.get("z", 0), 2)],
            "yaw": round(p.get("yaw", 0), 1), "pitch": round(p.get("pitch", 0), 1),
            "on_ground": p.get("on_ground"), "health": p.get("health"),
            "food": p.get("food"), "selected_slot": p.get("selected_slot"),
            "hotbar": hotbar, "hit": snap.get("world", {}).get("hit"),
        }
    else:
        out["player"] = {"present": False}

    ui = snap.get("ui", {})
    elems = ui.get("elements", [])
    out["ui"] = {
        "screen": ui.get("screen"), "title": ui.get("title"),
        "width": ui.get("width"), "height": ui.get("height"),
        "elements": [{"kind": e.get("kind"), "label": e.get("label"),
                      "x": e.get("x"), "y": e.get("y"), "w": e.get("w"), "h": e.get("h"),
                      "active": e.get("active")} for e in elems[:48]],
    }

    blocks = snap.get("world", {}).get("blocks", [])
    if blocks:
        px, py, pz = out["player"].get("pos", [0, 0, 0]) if out["player"].get("present") else (0, 0, 0)
        near = [b for b in blocks
                if abs(b["x"] - px) <= 2 and abs(b["y"] - py) <= 2 and abs(b["z"] - pz) <= 2
                and b.get("block") != "minecraft:air"]
        counts = {}
        for b in blocks:
            name = b.get("block", "?")
            counts[name] = counts.get(name, 0) + 1
        out["world"] = {
            "radius": snap.get("world", {}).get("radius"),
            "near_solid_blocks": near[:24],
            "block_counts": dict(sorted(counts.items(), key=lambda kv: -kv[1])[:12]),
            "entities": snap.get("world", {}).get("entities", [])[:16],
        }

    out["recent_events"] = list(events)[-6:]
    out["recent_errors"] = [e for e in events
                            if e.get("kind") == "command_error"][-6:]
    out["recent_receipts"] = [r.get("result") for r in list(receipts)[-6:]]
    out["last_actions"] = last_actions[-6:]
    if web_research:
        out["web_research"] = web_research
    if guardrail_notice:
        out["guardrail_notice"] = guardrail_notice
    return json.dumps(out, ensure_ascii=False, separators=(",", ":"))


def web_search(query, limit=3):
    """Query the authoritative Chinese Minecraft Wiki API when knowledge is insufficient."""
    import html
    import re
    import urllib.parse
    q = urllib.parse.quote(query.strip())
    urls = [f"https://zh.minecraft.wiki/api.php?action=query&list=search"
            f"&srsearch={q}&format=json&srlimit={limit}",
            f"https://minecraft.wiki/api.php?action=query&list=search"
            f"&srsearch={q}&format=json&srlimit={limit}"]
    last_err = None
    for url in urls:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "AiControl/0.1"})
            with urllib.request.urlopen(req, timeout=12) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace"))
            results = []
            for item in data.get("query", {}).get("search", []):
                snippet = html.unescape(re.sub(r"<[^>]+>", "", item.get("snippet", "")))
                results.append({"title": item.get("title"), "snippet": snippet})
            return results
        except Exception as e:
            last_err = e
    return [{"error": f"{type(last_err).__name__}: {last_err}"}]


class LLMClient:
    def __init__(self, cfg):
        self.cfg = cfg
        self.system_prompt = SYSTEM_PROMPT + load_knowledge()
        self.provider = cfg.get("protocol", "openai_compat").lower()
        self.base_url = cfg.get("base_url", "").rstrip("/")
        self.api_key = (cfg.get("api_key") or os.environ.get("AICONTROL_API_KEY")
                        or os.environ.get("AGNES_API_KEY") or "")
        self.model = cfg.get("model", "")
        self.timeout = int(cfg.get("timeout_sec", 60))
        self.mock = self.provider == "mock"

    def decide(self, observation):
        if self.mock:
            return mock_decide(observation)
        if not self.base_url or not self.model:
            raise RuntimeError("config.json needs base_url and model (or protocol=mock)")

        if self.provider == "anthropic":
            url = self.base_url if self.base_url.endswith("/v1/messages") else self.base_url + "/v1/messages"
            body = {
                "model": self.model,
                "max_tokens": int(self.cfg.get("max_tokens", 1024)),
                "temperature": float(self.cfg.get("temperature", 0.3)),
                "system": self.system_prompt,
                "messages": [{"role": "user", "content": observation}],
            }
            headers = {
                "Content-Type": "application/json",
                "x-api-key": self.api_key,
                "anthropic-version": "2023-06-01",
            }
            raw = self._post(url, body, headers)
            text = "".join(c.get("text", "") for c in raw.get("content", []) if c.get("type") == "text")
        else:
            url = self.base_url if self.base_url.endswith("/chat/completions") else self.base_url + "/chat/completions"
            body = {
                "model": self.model,
                "temperature": float(self.cfg.get("temperature", 0.3)),
                "max_tokens": int(self.cfg.get("max_tokens", 1024)),
                "messages": [
                    {"role": "system", "content": self.system_prompt},
                    {"role": "user", "content": observation},
                ],
            }
            headers = {"Content-Type": "application/json"}
            if self.api_key:
                headers["Authorization"] = "Bearer " + self.api_key
            try:
                raw = self._post(url, body, headers)
            except urllib.error.HTTPError as e:
                if e.code == 400 and "response_format" in body:
                    del body["response_format"]
                    raw = self._post(url, body, headers)
                else:
                    raise
            choices = raw.get("choices", [])
            text = choices[0].get("message", {}).get("content", "") if choices else ""

        return self._parse_actions(text)

    def _post(self, url, body, headers):
        req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    @staticmethod
    def _parse_actions(text):
        text = (text or "").strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip("json").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("LLM did not return JSON")
        parsed = json.loads(text[start:end + 1])
        actions = parsed.get("actions", [])
        if not isinstance(actions, list):
            raise ValueError("actions must be a list")
        return actions[:6]


def load_goal(cfg):
    if GOAL_PATH.exists():
        text = GOAL_PATH.read_text(encoding="utf-8").strip()
        if text:
            return text
    return cfg.get("goal", "自由探索游戏世界，查看界面与世界状态，自主决定下一步")


def main():
    AGENT_DIR.mkdir(exist_ok=True)
    if not CONFIG_PATH.exists():
        log(f"missing config: {CONFIG_PATH} (copy from config.example.json)")
        return
    cfg = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    if STOP_FLAG.exists():
        STOP_FLAG.unlink()
    llm = LLMClient(cfg)
    client = BridgeClient(int(cfg.get("port", DEFAULT_PORT))).connect()
    log(f"provider={llm.provider} model={llm.model or '(mock)'}")

    goal = load_goal(cfg)
    last_goal_mtime = GOAL_PATH.stat().st_mtime if GOAL_PATH.exists() else 0
    interval = float(cfg.get("observe_ms", 800)) / 1000.0
    max_rounds = int(cfg.get("max_rounds", 0))
    last_actions = []
    recent_commands = deque(maxlen=12)
    recent_errors = deque(maxlen=6)
    seen_error_ts = set()
    error_streak = 0
    web_research = None
    guardrail_notice = None
    round_no = 0
    LIVE_STATUS = AGENT_DIR / "live-status.json"

    def write_status(actions=None):
        snap = client.latest_snapshot or {}
        srv = snap.get("server", {})
        status = {
            "ts": now_ms(), "round": round_no, "goal": goal,
            "running": client.running, "provider": llm.provider, "model": llm.model,
            "game_mode": srv.get("game_mode"), "biome": srv.get("biome"),
            "dimension": srv.get("dimension"), "difficulty": srv.get("difficulty"),
            "day_time": srv.get("day_time"), "snap_seq": snap.get("seq"),
            "actions": actions or [],
            "recent_errors": [e for e in client.events if e.get("kind") == "command_error"][-3:],
            "web_research": web_research, "guardrail_notice": guardrail_notice,
        }
        LIVE_STATUS.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")

    try:
        while client.running and (max_rounds <= 0 or round_no < max_rounds):
            if STOP_FLAG.exists():
                log("stop.flag detected, emergency stop")
                break
            if GOAL_PATH.exists():
                mtime = GOAL_PATH.stat().st_mtime
                if mtime != last_goal_mtime:
                    last_goal_mtime = mtime
                    new_goal = load_goal(cfg)
                    if new_goal != goal:
                        goal = new_goal
                        log(f"goal updated: {goal}")

            # Collect newly arrived command errors by timestamp, never re-count old ones.
            new_errors = [e for e in client.events
                          if e.get("kind") == "command_error" and e.get("ts") not in seen_error_ts]
            for e in new_errors:
                seen_error_ts.add(e.get("ts"))
                recent_errors.append(e)
            error_streak = error_streak + 1 if new_errors else 0

            if client.latest_snapshot is None:
                time.sleep(0.2)
                continue

            guardrail_notice = None
            if error_streak >= 2 or len(new_errors) >= 2:
                guardrail_notice = ("检测到连续指令报错，已熔断 command 动作。先读 recent_errors 的 last_command 与报错原文，"
                                    "对照知识库定位 ←[此处] 错因；改用原版操作或先发 search 查权威语法，禁止重发同类指令。")
                log("guardrail: command circuit breaker active")

            observation = summarize(client.latest_snapshot, client.events, client.receipts,
                                     goal, last_actions, web_research, guardrail_notice)
            round_no += 1
            try:
                actions = llm.decide(observation)
            except Exception as e:
                log(f"LLM error (round {round_no}): {type(e).__name__}: {e}")
                write_status([])
                time.sleep(2)
                continue

            log(f"round {round_no}: {len(actions)} action(s)")
            executed = []
            for a in actions:
                if STOP_FLAG.exists():
                    break
                t = a.get("type")
                if t == "search":
                    q = str(a.get("query", ""))[:200]
                    if q:
                        web_research = {"query": q, "results": web_search(q)}
                        log(f"web research: {q} -> {len(web_research['results'])} result(s)")
                    executed.append({"type": "search", "query": q})
                    continue
                if guardrail_notice and t == "command":
                    log(f"guardrail blocked command: {a.get('text')}")
                    executed.append({"type": "command_blocked", "text": a.get("text")})
                    continue
                if t == "command":
                    cmd = str(a.get("text", "")).strip().lower()
                    if cmd and sum(1 for c in recent_commands if c == cmd) >= 1:
                        guardrail_notice = (f"指令 {cmd} 刚刚已发过且未成功，禁止原样重发；"
                                            "换语法、改用原版操作或发 search 查询。")
                        log(f"guardrail blocked repeated command: {cmd}")
                        executed.append({"type": "command_blocked", "text": a.get("text")})
                        continue
                    recent_commands.append(cmd)
                try:
                    client.send_action(a)
                    last_actions.append(t)
                    executed.append(a)
                except Exception as e:
                    log(f"action error: {e}")
            with HISTORY_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": now_ms(), "round": round_no, "goal": goal,
                                    "actions": executed, "snap_seq": (client.latest_snapshot or {}).get("seq"),
                                    "guardrail": guardrail_notice},
                                   ensure_ascii=False) + "\n")
            write_status(executed)
            time.sleep(interval)
    except KeyboardInterrupt:
        log("interrupted")
    finally:
        write_status([])
        client.emergency_stop()
        log("stopped, session released")


if __name__ == "__main__":
    main()
