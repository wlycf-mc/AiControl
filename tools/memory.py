"""Persistent memory for the AiControl agent (agent/memory.json).

Tracks discovered resource points, lessons learned, goal progress and per-skill
success stats. A compact projection is injected into every LLM observation so
the model remembers where it has been and what it has learned.
"""
import json
import time
from pathlib import Path


class Memory:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.data = {
            "resource_points": [],   # [{"kind","x","z","ts"}]
            "lessons": [],           # [{"text","ts"}]
            "progress": {},          # {"minecraft:oak_log": 3, ...}
            "skill_stats": {},       # {"goto": {"ok": 10, "fail": 1}}
            "session_start": time.time(),
        }
        self._dirty = False
        self._load()

    def _load(self):
        try:
            if self.path.exists():
                loaded = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data.update(loaded)
        except Exception as e:
            print(f"[Memory] load failed: {e}", flush=True)

    def save(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1),
                                 encoding="utf-8")
            self._dirty = False
        except Exception as e:
            print(f"[Memory] save failed: {e}", flush=True)

    # ---- resources -------------------------------------------------------
    def add_resource(self, kind: str, x: float, z: float):
        pts = self.data["resource_points"]
        for p in pts:
            if p.get("kind") == kind and abs(p.get("x", 0) - x) < 8 and abs(p.get("z", 0) - z) < 8:
                p["ts"] = time.time()
                self._dirty = True
                return False
        pts.append({"kind": kind, "x": round(x, 1), "z": round(z, 1), "ts": time.time()})
        if len(pts) > 120:
            del pts[:len(pts) - 120]
        self._dirty = True
        return True

    # ---- lessons ---------------------------------------------------------
    def add_lesson(self, text: str):
        text = (text or "").strip()
        if not text:
            return
        lessons = self.data["lessons"]
        if any(l.get("text") == text for l in lessons[-20:]):
            return
        lessons.append({"text": text[:200], "ts": time.time()})
        if len(lessons) > 40:
            del lessons[:len(lessons) - 40]
        self._dirty = True

    # ---- progress --------------------------------------------------------
    def bump_progress(self, item_id: str, delta: int):
        if not item_id or not delta:
            return
        prog = self.data["progress"]
        prog[item_id] = max(0, prog.get(item_id, 0) + delta)
        self._dirty = True

    # ---- skill stats -----------------------------------------------------
    def record_skill(self, name: str, ok: bool):
        stats = self.data["skill_stats"].setdefault(name, {"ok": 0, "fail": 0})
        stats["ok" if ok else "fail"] += 1
        self._dirty = True

    # ---- projection ------------------------------------------------------
    def projection(self, max_points=12, max_lessons=5) -> dict:
        """Compact view injected into the LLM observation."""
        pts = self.data["resource_points"]
        out = {}
        if pts:
            by_kind = {}
            for p in pts:
                by_kind.setdefault(p["kind"], []).append(p)
            out["known_resources"] = {
                k: [{"x": p["x"], "z": p["z"]} for p in sorted(v, key=lambda p: -p["ts"])[:max_points]]
                for k, v in by_kind.items()
            }
        lessons = self.data["lessons"]
        if lessons:
            out["lessons"] = [l["text"] for l in lessons[-max_lessons:]]
        if self.data["progress"]:
            out["progress"] = dict(sorted(self.data["progress"].items(), key=lambda kv: -kv[1])[:10])
        stats = self.data["skill_stats"]
        if stats:
            out["skill_reliability"] = {
                k: f"{v.get('ok', 0)}/{v.get('ok', 0) + v.get('fail', 0)}"
                for k, v in stats.items()
            }
        return out

    def maybe_save(self):
        if self._dirty:
            self.save()
            self._dirty = False
