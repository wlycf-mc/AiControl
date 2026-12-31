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

sys.path.insert(0, str(Path(__file__).resolve().parent))
from memory import Memory            # noqa: E402
import skills as skillmod            # noqa: E402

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

SYSTEM_PROMPT = """你是 AiControl 的**大脑（指挥官）**，指挥一个像真人一样玩 Minecraft Java 1.21.11 的执行身体。
执行身体由本地小脑驱动，能可靠地完成「技能」——你只负责选策略、给参数、看结果、做下一步决策，不要逐帧微操。
你会收到结构化状态快照（模式/生物群系/时间/坐标/朝向/血量/背包/周围方块/准星命中/实体/GUI/聊天报错）+ 记忆库投影 + 最近技能执行结果，并已加载《1.21.11 我的世界知识库》。

【铁律：禁止一切投机取巧】
绝对禁止 command 调用 gamemode / tp / give / setblock / fill / summon / effect / time / weather / locate / seed 等捷径指令（代码层直接拦截）。用脚走、用手挖、用工作台合成，像真实玩家一样。

【你每轮输出一个决策（JSON）】
{
  "intent": "简短意图名，如 collect_wood",
  "skills": [ {"skill":"goto","args":{"x":123,"z":-45}}, {"skill":"chop_tree","args":{"count":4}} ],
  "note": "一句话思路"
}
- intent 变更需要连续 2 轮一致才会真正切换（防抖），被攻击/血量骤降时在 note 里写 "urgent" 立即生效。
- skills 按顺序入队执行；队列执行期间你可以再决策补充后续技能。
- 界面 GUI 操作等微操场景改用 {"actions":[...原语数组...]} 输出（见下）。

【可用技能】
- {"skill":"goto","args":{"x":..,"z":..,"max_ms":15000}} 行走到坐标（自动寻路转向、跨台阶、冲刺）。
- {"skill":"mine","args":{"block":"oak_log","count":4}} 找最近匹配方块 → 走近 → 对准 → 按住左键挖到破坏 → 捡掉落，循环直到数量达成。block 写短名（oak_log/stone/iron_ore/…）。
- {"skill":"chop_tree","args":{"count":4}} 砍树专用（等价 mine log）。
- {"skill":"collect_drops","args":{"max_ms":6000}} 走向最近的掉落物捡起。
- {"skill":"attack","args":{"count":6}} 对准最近实体连续攻击（打怪）。
- {"skill":"place","args":{}} 向下放置手持方块。
- {"skill":"observe","args":{"ms":2500}} 停下环顾四周（扫描环境）。

【原语 actions（GUI/聊天等微操场景）】
- {"type":"click","x":..,"y":..} GUI 逻辑坐标点击；{"type":"type_text","text":"..","submit":true} 输入框整段写入
- {"type":"use"} 右键交互；{"type":"hotbar","slot":0} 切快捷栏；{"type":"chat","text":".."} 普通聊天
- {"type":"search","query":".."} 联网查 Minecraft Wiki；GUI 操作序列用 {"type":"click",...} 多条按序执行

【指挥官的心法】
1. **技能会自己跑完**：goto 会走到、mine 会挖到并捡掉落。你只看「最近技能结果」，成功就给下一串技能，失败就换策略。
2. **先判模式**：survival 按发育路线（撸树→工作台→木镐→圆石→石镐→下矿挖铁→熔炉→铁装）；creative 用 hotbar+place；adventure/spectator 不破坏放置。
3. **看记忆**：known_resources 是你标记过的资源点坐标，优先 goto 那里；lessons 是过去的教训，别重蹈覆辙；progress 是目标进度。
4. **看准星与报错**：recent_errors 带 last_command 与报错原文，归因后换真人做法，绝不重发同类指令。
5. GUI 界面（ui.screen != in_game）用 actions 里的 click/type_text 推进；绝不点「退出游戏 / Disconnect / 登录 / 购买支付」。
6. 目标完成后继续合理发育；实在无事可做输出 {"intent":"idle","skills":[{"skill":"observe","args":{"ms":3000}}]}。
"""


def load_knowledge():
    """Load the full 1.21.11 Minecraft knowledge base into the system prompt."""
    kb_dir = ROOT / "knowledge"
    parts = []
    for path in sorted(kb_dir.glob("*.md")):
        parts.append(f"\n\n===== 知识库：{path.name} =====\n" + path.read_text(encoding="utf-8"))
    return "".join(parts)

def mock_decide(observation):
    """Deterministic heuristic used when protocol=mock to verify the full pipeline."""
    try:
        obs = json.loads(observation)
    except Exception:
        obs = {}
    ui = obs.get("ui", {})
    if ui.get("screen") != "in_game":
        for el in ui.get("elements", []):
            label = str(el.get("label") or "")
            if el.get("active") and any(k in label for k in ("单人游戏", "Singleplayer", "完成", "Done", "继续", "Continue")):
                return {"intent": "ui_advance", "note": "click through menus",
                        "actions": [{"type": "click", "x": el["x"] + el["w"] / 2,
                                     "y": el["y"] + el["h"] / 2}]}
    p = obs.get("player", {})
    if p.get("present"):
        pos = p.get("pos", [0, 0, 0])
        return {"intent": "mock_patrol", "note": "walk a leg, then look around",
                "skills": [{"skill": "goto", "args": {"x": pos[0] + 8, "z": pos[2] + 8, "max_ms": 8000}},
                           {"skill": "observe", "args": {"ms": 2000}}]}
    return {"intent": "idle", "skills": [{"skill": "observe", "args": {"ms": 1500}}]}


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

    def send_frame_now(self, fields):
        """Emit a single 50ms control frame immediately (used by skill steps)."""
        self.seq += 1
        self.send({"schema": "aicontrol/1", "type": "frame", "seq": self.seq, **fields})

    def send_intent(self, intent_type, **kwargs):
        """Emit an intent message (mine/attack/use/hotbar/...) immediately."""
        self.seq += 1
        msg = {"schema": "aicontrol/1", "type": "intent", "action": intent_type}
        msg.update(kwargs)
        self.send(msg)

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


def summarize(snap, events, receipts, goal, last_actions, web_research=None, guardrail_notice=None,
              memory_view=None, recent_skills=None):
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
            "present": True,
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
    if memory_view:
        out["memory"] = memory_view
    if recent_skills:
        out["recent_skills"] = list(recent_skills)[-6:]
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

        return self._parse_decision(text)

    def _post(self, url, body, headers):
        req = urllib.request.Request(url, data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=self.timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))

    @staticmethod
    def _parse_decision(text):
        """Parse {"intent","skills","note"}; legacy {"actions":[...]} still supported."""
        text = (text or "").strip()
        if text.startswith("```"):
            text = text.strip("`").lstrip("json").strip()
        start, end = text.find("{"), text.rfind("}")
        if start < 0 or end <= start:
            raise ValueError("LLM did not return JSON")
        parsed = json.loads(text[start:end + 1])
        if not isinstance(parsed, dict):
            raise ValueError("decision must be a JSON object")
        decision = {
            "intent": str(parsed.get("intent", "")).strip() or "unspecified",
            "note": str(parsed.get("note", ""))[:200],
        }
        skills = parsed.get("skills")
        if isinstance(skills, list) and skills:
            decision["skills"] = [s for s in skills if isinstance(s, dict)][:8]
        elif isinstance(parsed.get("actions"), list):
            acts = [a for a in parsed["actions"] if isinstance(a, dict)][:10]
            if acts:
                decision["actions"] = acts  # legacy primitives, expanded later
        if "skills" not in decision and "actions" not in decision:
            decision["skills"] = [{"skill": "observe", "args": {"ms": 2000}}]
        return decision


class IntentTracker:
    """Intent debounce: a NEW intent must win `confirm_rounds` consecutive rounds
    before it actually switches behavior; "urgent" in note bypasses the debounce."""

    def __init__(self, confirm_rounds=2):
        self.confirm_rounds = max(1, int(confirm_rounds))
        self.current = None
        self._candidate = None
        self._votes = 0

    def update(self, intent, urgent=False):
        """Returns (accepted_intent, switched). accepted_intent None = debounce rejected."""
        if self.current is None or intent == self.current:
            self.current = intent
            self._candidate = None
            self._votes = 0
            return intent, False
        if urgent:
            self.current = intent
            self._candidate = None
            self._votes = 0
            return intent, True
        if intent == self._candidate:
            self._votes += 1
        else:
            self._candidate = intent
            self._votes = 1
        if self._votes >= self.confirm_rounds:
            self.current = intent
            self._candidate = None
            self._votes = 0
            return intent, True
        return None, False


class ActionQueue:
    """Thread-safe skill pipeline fed by the Planner, drained by the executor."""

    def __init__(self):
        self._items = deque()
        self.lock = threading.Lock()
        self.abort_current = False  # set by Planner on urgent switch

    def extend(self, skills):
        with self.lock:
            self._items.extend(skills)

    def clear(self):
        with self.lock:
            self._items.clear()

    def pop(self):
        with self.lock:
            return self._items.popleft() if self._items else None

    def __len__(self):
        with self.lock:
            return len(self._items)

    def est_remaining_ms(self, bridge):
        with self.lock:
            items = list(self._items)
        return sum(max(0, s.est_remaining_ms(bridge)) for s in items)


class Planner(threading.Thread):
    """Background decision thread: observe -> LLM decide -> debounce -> enqueue skills.

    Triggered by the executor whenever the action queue runs low (< QUEUE_LOW_MS),
    so decisions stream in while skills keep executing — no more one-round-one-action.
    """

    QUEUE_LOW_MS = 1500
    DECISION_COOLDOWN_MS = 1200

    def __init__(self, llm, client, memory, cfg, tracker, queue):
        super().__init__(daemon=True, name="Agent-Planner")
        self.llm = llm
        self.client = client
        self.memory = memory
        self.cfg = cfg
        self.tracker = tracker
        self.queue = queue
        self.wake = threading.Event()
        self.goal = ""
        self.goal_mtime = 0
        self.last_actions = []
        self.recent_skills = deque(maxlen=8)
        self.web_research = None
        self.guardrail_notice = None
        self.round_no = 0
        self.decisions = 0
        self.last_decision_ms = 0
        self.seen_error_ts = set()

    def run(self):
        while self.client.running:
            self.wake.wait(timeout=0.5)
            self.wake.clear()
            if STOP_FLAG.exists():
                continue
            if now_ms() - self.last_decision_ms < self.DECISION_COOLDOWN_MS:
                continue
            if self.queue.est_remaining_ms(self.client) > self.QUEUE_LOW_MS:
                continue
            self._reload_goal()
            self.decide_once()
            self.memory.maybe_save()

    def _reload_goal(self):
        if GOAL_PATH.exists():
            mtime = GOAL_PATH.stat().st_mtime
            if mtime != self.goal_mtime:
                self.goal_mtime = mtime
                new_goal = load_goal(self.cfg)
                if new_goal != self.goal:
                    self.goal = new_goal
                    log(f"goal updated: {self.goal}")

    def decide_once(self):
        snap = self.client.latest_snapshot
        if snap is None:
            return
        self.round_no += 1
        self.last_decision_ms = now_ms()

        new_errors = [e for e in self.client.events
                      if e.get("kind") == "command_error" and e.get("ts") not in self.seen_error_ts]
        for e in new_errors:
            self.seen_error_ts.add(e.get("ts"))
        self.guardrail_notice = None
        if len(new_errors) >= 2:
            last_cmd = next((e.get("last_command") for e in reversed(new_errors)
                             if e.get("last_command")), None)
            lesson = f"指令 '{last_cmd}' 连续报错，禁止重发同类指令，改用原版操作" if last_cmd \
                else "指令连续报错，禁止重发同类指令"
            self.memory.add_lesson(lesson)
            self.guardrail_notice = ("检测到连续指令报错，已熔断 command 动作。先读 recent_errors 的 last_command 与报错原文，"
                                     "对照知识库定位错因；改用原版操作或先发 search 查权威语法，禁止重发同类指令。")
            log("guardrail: command circuit breaker active")

        observation = summarize(snap, self.client.events, self.client.receipts, self.goal,
                                self.last_actions, self.web_research, self.guardrail_notice,
                                self.memory.projection(), list(self.recent_skills))
        try:
            decision = self.llm.decide(observation)
        except Exception as e:
            log(f"LLM error (round {self.round_no}): {type(e).__name__}: {e}")
            self.recent_skills.append({"skill": "decision", "ok": False, "error": str(e)[:120]})
            time.sleep(2)
            return

        intent = decision.get("intent", "unspecified")
        note = decision.get("note", "")
        urgent = "urgent" in note.lower()
        accepted, switched = self.tracker.update(intent, urgent)
        if accepted is None:
            log(f"round {self.round_no}: intent '{intent}' debounced (needs confirmation)")
            self._history(decision, "debounced", [])
            return

        if switched:
            self.queue.clear()
            if urgent:
                self.queue.abort_current = True

        built = []
        for spec in decision.get("skills", []):
            s = skillmod.build_skill(spec)
            if isinstance(s, skillmod.NullSkill):
                log(f"skill rejected: {s.describe()}")
                continue
            built.append(s)
        legacy = []
        for a in decision.get("actions", []):
            t = str(a.get("type", ""))
            if t == "command":
                log(f"guardrail blocked cheat command: {a.get('text')}")
                self.memory.add_lesson("尝试的作弊指令被拦截，改用原版操作")
                continue
            if t == "search":
                q = str(a.get("query", ""))[:200]
                if q:
                    self.web_research = {"query": q, "results": web_search(q)}
                    log(f"web research: {q} -> {len(self.web_research['results'])} result(s)")
                continue
            legacy.append(a)
        if legacy:
            built.append(skillmod.build_skill({"actions": legacy}))
        if not built:
            built.append(skillmod.build_skill({"skill": "observe", "args": {"ms": 2000}}))

        self.queue.extend(built)
        self.decisions += 1
        self.last_actions = [s.describe() for s in built]
        log(f"round {self.round_no}: intent={intent} +{len(built)} skill(s), queue={len(self.queue)}"
            + (f" | {note}" if note else ""))
        self._history(decision, "accepted", self.last_actions)

    def _history(self, decision, status, skills):
        try:
            with HISTORY_PATH.open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": now_ms(), "planner_round": self.round_no,
                                    "goal": self.goal, "intent": decision.get("intent"),
                                    "note": decision.get("note"), "status": status,
                                    "skills": skills,
                                    "snap_seq": (self.client.latest_snapshot or {}).get("seq")},
                                   ensure_ascii=False) + "\n")
        except Exception:
            pass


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

    memory = Memory(AGENT_DIR / "memory.json")
    tracker = IntentTracker(int(cfg.get("intent_confirm_rounds", 2)))
    queue = ActionQueue()
    planner = Planner(llm, client, memory, cfg, tracker, queue)
    planner.goal = load_goal(cfg)
    planner.goal_mtime = GOAL_PATH.stat().st_mtime if GOAL_PATH.exists() else 0
    max_rounds = int(cfg.get("max_rounds", 0))
    planner.start()
    log("pipeline online: executor=50ms tick, planner in background")

    LIVE_STATUS = AGENT_DIR / "live-status.json"
    TICK_SECONDS = 0.05
    current_skill = None
    last_status_ms = 0

    def write_status():
        snap = client.latest_snapshot or {}
        srv = snap.get("server", {})
        status = {
            "ts": now_ms(), "planner_round": planner.round_no,
            "decisions": planner.decisions, "goal": planner.goal,
            "intent": tracker.current,
            "running": client.running, "provider": llm.provider, "model": llm.model,
            "game_mode": srv.get("game_mode"), "biome": srv.get("biome"),
            "dimension": srv.get("dimension"), "difficulty": srv.get("difficulty"),
            "day_time": srv.get("day_time"), "snap_seq": snap.get("seq"),
            "current_skill": current_skill.describe() if current_skill else None,
            "queue_len": len(queue), "queue_est_ms": queue.est_remaining_ms(client),
            "recent_skills": list(planner.recent_skills)[-4:],
            "recent_errors": [e for e in client.events if e.get("kind") == "command_error"][-3:],
            "web_research": planner.web_research, "guardrail_notice": planner.guardrail_notice,
        }
        LIVE_STATUS.write_text(json.dumps(status, ensure_ascii=False), encoding="utf-8")

    try:
        while client.running and (max_rounds <= 0 or planner.round_no < max_rounds):
            if STOP_FLAG.exists():
                log("stop.flag detected, emergency stop")
                break

            # Wake the planner whenever the pipeline is running low on work.
            if queue.est_remaining_ms(client) < Planner.QUEUE_LOW_MS:
                planner.wake.set()

            # Urgent intent switch: drop pending work and cut the current skill short.
            if queue.abort_current:
                queue.abort_current = False
                if current_skill is not None and not current_skill.finished(client, now_ms()):
                    current_skill.on_finish(client, memory, False)
                    planner.recent_skills.append({"skill": current_skill.describe(),
                                                  "ok": False, "error": "aborted by urgent intent"})
                    log(f"skill aborted: {current_skill.describe()}")
                    current_skill = None

            # Pull the next skill off the pipeline and hand it the body.
            if current_skill is None:
                nxt = queue.pop()
                if nxt is not None:
                    nxt.start(client, memory)
                    if nxt.error:
                        nxt.on_finish(client, memory, False)
                        planner.recent_skills.append({"skill": nxt.describe(),
                                                      "ok": False, "error": nxt.error})
                        log(f"skill failed to start: {nxt.describe()} ({nxt.error})")
                    else:
                        current_skill = nxt
                        log(f"skill start: {nxt.describe()} (queue={len(queue)})")

            # Tick the current skill one 50ms frame; it emits its own controls.
            if current_skill is not None:
                current_skill.step(client, memory, now_ms())
                if current_skill.finished(client, now_ms()):
                    ok = current_skill.error is None
                    current_skill.on_finish(client, memory, ok)
                    result = {"skill": current_skill.describe(), "ok": ok}
                    if current_skill.error:
                        result["error"] = current_skill.error
                    planner.recent_skills.append(result)
                    log(f"skill done: {result['skill']} ok={ok}"
                        + (f" ({current_skill.error})" if current_skill.error else ""))
                    current_skill = None

            if now_ms() - last_status_ms > 3000:
                memory.maybe_save()
                write_status()
                last_status_ms = now_ms()

            time.sleep(TICK_SECONDS)
    except KeyboardInterrupt:
        log("interrupted")
    finally:
        if current_skill is not None:
            current_skill.on_finish(client, memory, False)
        memory.save()
        write_status()
        client.emergency_stop()
        log("stopped, session released")


if __name__ == "__main__":
    main()
