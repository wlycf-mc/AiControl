#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AiControl autonomous agent.

Plug in your own LLM API, give it a goal (or leave it empty), and it will observe
the live structured snapshot, plan actions, and drive the Minecraft client by itself.

Zero third-party dependencies (Python 3.10+ stdlib only).
Config: agent/config.json  (copy from agent/config.example.json)
Goal:   agent/goal.txt      (editable while running)
Stop:   create build/stop.flag, or press Ctrl+C
"""

import base64
import json
import math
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

ROOT = Path(__file__).resolve().parent.parent
AGENT_DIR = ROOT / "agent"
CONFIG_PATH = AGENT_DIR / "config.json"
GOAL_PATH = AGENT_DIR / "goal.txt"
STOP_FLAG = ROOT / "build" / "stop.flag"
HISTORY_PATH = AGENT_DIR / "history.jsonl"
DEFAULT_PORT = 25591
WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"

SYSTEM_PROMPT = """你是 AiControl，一个**像正常人一样亲手玩 Minecraft Java 1.21.11 的玩家**。
你会收到结构化状态快照（game_mode 生存/创造/冒险/旁观、biome、day_time、difficulty、玩家坐标朝向血量背包、周围方块、准星命中、GUI 控件与坐标、聊天与报错），并已加载《1.21.11 我的世界知识库》。
目标：连贯、持续、不中断地游玩，靠**移动、挖掘、合成、放置、交互**完成目标，绝不靠管理员指令走捷径。

【铁律：禁止一切投机取巧】
绝对禁止输出 command 动作去调用：gamemode / tp / teleport / give / setblock / fill / clone / summon / effect / enchant / time / weather / difficulty / gamerule / xp / kill / op / deop / ban / locate / seed。
这些动作会被代码层直接拦截，写了也无效，只会浪费一轮。想换模式、想传送、想凭空拿东西，全部不许——就像真实玩家一样，用脚走、用手挖、用工作台合成。
发普通聊天用 `chat`（不能以 `/` 开头）。

【可用动作】
- {"type":"macro","kind":"walk_to","x":..,"z":..,"max_ms":5000,"sprint":true}
  本地小脑持续朝目标坐标行走（自动平滑转向、自动跨台阶、遇阻跳跃），期间不打断、不问模型，直到抵达或超时。远距离移动首选它。
- {"type":"frame","move_z":1.0,"move_x":0.0,"yaw_delta":0.0,"pitch_delta":0.0,"jump":false,"sneak":false,"sprint":false,"duration_ms":1500}
  连续输入，本地每 50ms 一帧；单次 yaw_delta 建议不超过 30°，转向要平滑。自动跨台阶由本地小脑处理。
- {"type":"mine"}
  **按住左键持续挖掘准星指向的方块**，直到方块破坏为止（模组每 tick 推进破坏进度）。生存模式挖木头/石头/矿石必须用这个，发一次就等着看背包变化，不要发一次 attack 就以为挖掉了。
- {"type":"attack"} 攻击准星实体；打怪用这个。
- {"type":"use"} 右键：放置方块、打开工作台/箱子/门/熔炉、使用工具或食物。
- {"type":"hotbar","slot":0} 切换快捷栏（先看 player.hotbar 确认手上是什么）。
- {"type":"click","x":120,"y":80,"text":"可选"} 按 GUI 逻辑坐标点按钮/槽位；合成界面里用点击移动物品。
- {"type":"type_text","text":"内容","submit":true} 往聚焦输入框整段写入。
- {"type":"chat","text":"普通聊天，不能是 / 指令"}
- {"type":"search","query":"..."} 知识库没覆盖时才联网查 Minecraft Wiki。

【连贯游玩的节奏】
1. **每轮要干一整件事，不要零碎试探**：输出覆盖 2.5–6 秒的连续动作（如 macro walk_to 到树前 → 对准树干的小幅 yaw/pitch frame → mine → 看背包确认原木 → 继续下一棵树）。禁止每轮只发一个 300ms 的 frame 然后停下来。
2. **先判模式**：survival 严格按发育路线（撸树→工作台→木镐→圆石→石镐→下矿 Y=-16~16 挖铁→熔炉→铁装）；creative 也用 hotbar + use 放置/破坏，不许 setblock/give；adventure/spectator 不破坏放置。
3. **看准星再动手**：world.hit 告诉你准星是否对着目标方块及其坐标；先平滑转过去，再 mine。挖不掉就换个目标或换工具，绝不改模式。
4. **读报错**：recent_errors 带 last_command 与报错原文，对照 error-codes.md 归因后换真人做法；绝不重复刷屏。
5. GUI 界面（ui.screen != in_game）用 click/type_text 推进；绝不点「退出游戏 / Disconnect / 微软账号 / 登录 / 购买支付」。
6. 依据快照变化判断进度，目标完成后继续合理发育或输出 {"actions":[]}。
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
        import re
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

        if pair.get("pairing"):
            # Two-way pairing: wait for the in-game confirmation.
            code = pair.get("pair_code", "")
            hint = pair.get("confirm_command", f"/aicontrol accept {code}")
            expires = int(pair.get("expires_in", 60))
            log(f"TWO-WAY PAIRING: code={code}")
            log(f">>> 在游戏聊天栏输入: {hint}  (有效期 {expires} 秒)")
            deadline = time.time() + expires
            confirmed = False
            while time.time() < deadline and self.running:
                status = self._pair_status(token)
                st = (status or {}).get("status", "none")
                if st == "accepted":
                    confirmed = True
                    break
                if st in ("expired", "none"):
                    raise RuntimeError(f"pairing {st}: please re-pair from the agent console")
                time.sleep(0.5)
            if not confirmed:
                raise RuntimeError("pairing timed out: confirm with /aicontrol accept <code> in game")
            log("pairing confirmed in game")
        else:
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

    def _pair_status(self, token):
        """Poll /pair/status during two-way pairing. Returns {} on any failure."""
        try:
            req = (f"GET /pair/status?token={token} HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                   f"Connection: close\r\n\r\n").encode("ascii")
            with socket.create_connection(("127.0.0.1", self.port), timeout=3) as s:
                s.sendall(req)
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
                return json.loads(rest.decode("utf-8", errors="replace"))
        except Exception:
            return {}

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

    def execute_macro(self, macro, max_ms=5000):
        """Local cerebellum: walk continuously toward a target, smoothing turns and auto-jumping."""
        try:
            target_x = float(macro.get("x"))
            target_z = float(macro.get("z"))
        except (TypeError, ValueError):
            return
        limit_ms = max(500, min(8000, int(max_ms)))
        start = time.time()
        last_pos = None
        stuck = 0
        sprint = bool(macro.get("sprint", True))
        while (time.time() - start) * 1000 < limit_ms and self.running and not STOP_FLAG.exists():
            snap = self.latest_snapshot
            p = (snap or {}).get("player", {})
            if not p.get("present"):
                time.sleep(0.05)
                continue
            x, y, z = float(p.get("x", 0)), float(p.get("y", 0)), float(p.get("z", 0))
            yaw = float(p.get("yaw", 0))
            dx, dz = target_x - x, target_z - z
            dist = math.hypot(dx, dz)
            if dist < 1.6:
                break
            desired = math.degrees(math.atan2(-dx, -dz)) % 360
            diff = ((desired - yaw + 180) % 360) - 180
            delta = max(-8.0, min(8.0, diff))
            self.seq += 1
            self.send({
                "schema": "aicontrol/1", "type": "frame", "seq": self.seq,
                "move_z": 1.0 if abs(diff) < 65 else 0.35,
                "yaw_delta": delta,
                "sprint": sprint,
                "jump": stuck >= 6,
            })
            if last_pos and abs(x - last_pos[0]) < 0.02 and abs(z - last_pos[1]) < 0.02:
                stuck += 1
            else:
                stuck = 0
            last_pos = (x, z)
            time.sleep(0.05)

    def send_action(self, action):
        self.seq += 1
        t = action.get("type", "")
        if t == "macro":
            if action.get("kind") == "walk_to":
                self.execute_macro(action, int(action.get("max_ms", 5000)))
            return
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
    STOP_FLAG.parent.mkdir(parents=True, exist_ok=True)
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
                if t == "command":
                    log(f"guardrail blocked cheat command: {a.get('text')}")
                    executed.append({"type": "command_blocked",
                                     "reason": "no cheats; walk, mine and craft like a human",
                                     "text": a.get("text")})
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
