#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""AiControl modern external control panel (local HTTP + SSE, no terminal needed).

Run: python E:/mod/AiControl/tools/agent_webui.py
Open: http://127.0.0.1:8765
"""

import json
import os
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

ROOT = Path("E:/mod/AiControl")
AGENT_DIR = ROOT / "agent"
WEB_DIR = ROOT / "web"
CONFIG_PATH = AGENT_DIR / "config.json"
GOAL_PATH = AGENT_DIR / "goal.txt"
STATUS_PATH = AGENT_DIR / "live-status.json"
HISTORY_PATH = AGENT_DIR / "history.jsonl"
LOG_PATH = AGENT_DIR / "agent.log"
STOP_FLAG = ROOT / "build" / "stop.flag"
AGENT_SCRIPT = ROOT / "tools" / "autonomous_agent.py"
PORT = 8765
BRIDGE_PORT = 25591

sys.path.insert(0, str(ROOT / "tools"))
import autonomous_agent as agent_core  # noqa: E402

_lock = threading.Lock()
_agent_proc = None


def read_json(path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default if default is not None else {}


def tail_lines(path, count=40):
    try:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()[-count:]
    except Exception:
        return []


def agent_running():
    global _agent_proc
    if _agent_proc is not None and _agent_proc.poll() is None:
        return True
    # Also detect an agent launched outside the Web UI
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-Command",
             "(Get-CimInstance Win32_Process -Filter \"Name='python.exe'\") | "
             "Where-Object { $_.CommandLine -like '*autonomous_agent.py*' } | "
             "Select-Object -ExpandProperty ProcessId"],
            text=True, timeout=4)
        return bool(out.strip())
    except Exception:
        return False


def collect_state():
    cfg = read_json(CONFIG_PATH, {})
    safe_cfg = {k: v for k, v in cfg.items() if k != "api_key"}
    safe_cfg["has_api_key"] = bool(cfg.get("api_key") or os.environ.get("AGNES_API_KEY")
                                  or os.environ.get("AICONTROL_API_KEY"))
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{BRIDGE_PORT}/health", timeout=1.5) as r:
            bridge = json.loads(r.read().decode("utf-8"))
    except Exception:
        bridge = {"ok": False, "message": "游戏未启动或桥未就绪"}
    history = []
    try:
        for line in HISTORY_PATH.read_text(encoding="utf-8").splitlines()[-40:]:
            history.append(json.loads(line))
    except Exception:
        pass
    return {
        "config": safe_cfg,
        "goal": GOAL_PATH.read_text(encoding="utf-8").strip() if GOAL_PATH.exists() else "",
        "agent_running": agent_running(),
        "bridge": bridge,
        "live": read_json(STATUS_PATH, {}),
        "history": list(reversed(history)),
        "logs": tail_lines(LOG_PATH, 30),
        "knowledge_files": sorted(p.name for p in (ROOT / "knowledge").glob("*.md")),
        "server_time": int(time.time() * 1000),
    }


def start_agent():
    global _agent_proc
    with _lock:
        if agent_running():
            return False, "Agent 已在运行"
        if STOP_FLAG.exists():
            STOP_FLAG.unlink()
        log = LOG_PATH.open("a", encoding="utf-8")
        log.write(f"\n--- WebUI start {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n")
        log.flush()
        _agent_proc = subprocess.Popen(
            [sys.executable, str(AGENT_SCRIPT)],
            cwd=str(ROOT), stdout=log, stderr=subprocess.STDOUT,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return True, f"Agent 已启动 (PID {_agent_proc.pid})"


def stop_agent():
    global _agent_proc
    with _lock:
        STOP_FLAG.write_text("stop", encoding="utf-8")
        if _agent_proc is not None and _agent_proc.poll() is None:
            try:
                _agent_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                _agent_proc.terminate()
        return True, "已发送急停，会话释放"


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, code, body, ctype="application/json; charset=utf-8"):
        data = body.encode("utf-8") if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _json_body(self):
        n = int(self.headers.get("Content-Length", "0"))
        if n <= 0:
            return {}
        try:
            return json.loads(self.rfile.read(n).decode("utf-8"))
        except Exception:
            return {}

    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html"):
            html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
            return self._send(200, html, "text/html; charset=utf-8")
        if path == "/icon.png":
            return self._send(200, (ROOT / "assets" / "icon.png").read_bytes(), "image/png")
        if path == "/api/state":
            return self._send(200, json.dumps(collect_state(), ensure_ascii=False))
        if path == "/api/stream":
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "keep-alive")
            self.end_headers()
            try:
                while True:
                    payload = json.dumps(collect_state(), ensure_ascii=False)
                    self.wfile.write(f"data: {payload}\n\n".encode("utf-8"))
                    self.wfile.flush()
                    time.sleep(1.0)
            except Exception:
                return
        self._send(404, json.dumps({"ok": False, "error": "not found"}))

    def do_POST(self):
        path = self.path.split("?")[0]
        body = self._json_body()
        if path == "/api/config":
            cfg = read_json(CONFIG_PATH, {})
            for k in ("protocol", "base_url", "model", "api_key", "temperature",
                      "max_tokens", "timeout_sec", "observe_ms", "max_rounds", "port"):
                if k in body and body[k] not in (None, ""):
                    cfg[k] = body[k]
            if body.get("api_key") == "__CLEAR__":
                cfg["api_key"] = ""
            CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            return self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
        if path == "/api/goal":
            GOAL_PATH.write_text(str(body.get("goal", "")).strip() + "\n", encoding="utf-8")
            return self._send(200, json.dumps({"ok": True}, ensure_ascii=False))
        if path == "/api/start":
            ok, msg = start_agent()
            return self._send(200, json.dumps({"ok": ok, "message": msg}, ensure_ascii=False))
        if path == "/api/stop":
            ok, msg = stop_agent()
            return self._send(200, json.dumps({"ok": ok, "message": msg}, ensure_ascii=False))
        if path == "/api/search":
            q = str(body.get("query", ""))[:200]
            res = agent_core.web_search(q) if q else []
            return self._send(200, json.dumps({"ok": True, "results": res}, ensure_ascii=False))
        self._send(404, json.dumps({"ok": False, "error": "not found"}))


def main():
    AGENT_DIR.mkdir(exist_ok=True)
    WEB_DIR.mkdir(exist_ok=True)
    server = ThreadingHTTPServer(("127.0.0.1", PORT), Handler)
    print(f"[AiControl WebUI] http://127.0.0.1:{PORT}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
