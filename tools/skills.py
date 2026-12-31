"""Skill layer: deterministic local cerebellum primitives.

The LLM stops micro-managing frames and instead calls skills; each skill is a
stepped state machine ticked every ~50ms by the executor loop, reading live
snapshots and emitting single frames. This keeps gameplay continuous while the
LLM only chooses strategy.
"""
import math
import time


def _player(snap):
    p = (snap or {}).get("player", {})
    if not p.get("present"):
        return None
    return p


def _yaw_to(dx, dz):
    return math.degrees(math.atan2(-dx, -dz)) % 360


def _yaw_diff(desired, current):
    return ((desired - current + 180.0) % 360.0) - 180.0


class Skill:
    """Stepped state machine base class. step() is called every ~50ms."""
    name = "base"

    def __init__(self, args):
        self.args = args or {}
        self.error = None

    def start(self, bridge, memory):
        pass

    def step(self, bridge, memory, now_ms):
        """Emit one action (or wait). Called repeatedly until finished()."""

    def finished(self, bridge, now_ms):
        return True

    def est_remaining_ms(self, bridge):
        return 500

    def describe(self):
        return self.name

    def on_finish(self, bridge, memory, ok):
        memory.record_skill(self.name, ok)


class Goto(Skill):
    """Walk continuously toward (x, z); smooth turns, auto-jump when stuck."""
    name = "goto"

    def __init__(self, args):
        super().__init__(args)
        self.tx = self.tz = None      # pre-start defaults for est_remaining_ms
        self.max_ms = int(self.args.get("max_ms", 15000))

    def start(self, bridge, memory):
        try:
            self.tx = float(self.args["x"])
            self.tz = float(self.args["z"])
        except (KeyError, TypeError, ValueError):
            self.error = "goto needs x and z"
            self.tx = self.tz = None
        self.max_ms = int(self.args.get("max_ms", 15000))
        self.t0 = time.time()
        self.last_pos = None
        self.stuck = 0

    def finished(self, bridge, now_ms):
        if self.tx is None:
            return True
        if (time.time() - self.t0) * 1000 > self.max_ms:
            self.error = f"goto timeout after {self.max_ms}ms"
            return True
        p = _player(bridge.latest_snapshot)
        if not p:
            return False
        dist = math.hypot(self.tx - float(p.get("x", 0)), self.tz - float(p.get("z", 0)))
        return dist < 1.6

    def step(self, bridge, memory, now_ms):
        p = _player(bridge.latest_snapshot)
        if not p or self.tx is None:
            return
        x, z = float(p.get("x", 0)), float(p.get("z", 0))
        yaw = float(p.get("yaw", 0))
        dx, dz = self.tx - x, self.tz - z
        desired = _yaw_to(dx, dz)
        diff = _yaw_diff(desired, yaw)
        bridge.send_frame_now({
            "move_z": 1.0 if abs(diff) < 65 else 0.35,
            "yaw_delta": max(-8.0, min(8.0, diff)),
            "sprint": bool(self.args.get("sprint", True)),
            "jump": self.stuck >= 6,
        })
        if self.last_pos and abs(x - self.last_pos[0]) < 0.02 and abs(z - self.last_pos[1]) < 0.02:
            self.stuck += 1
        else:
            self.stuck = 0
        self.last_pos = (x, z)

    def est_remaining_ms(self, bridge):
        p = _player(bridge.latest_snapshot)
        if not p or self.tx is None:
            return 200
        dist = math.hypot(self.tx - float(p.get("x", 0)), self.tz - float(p.get("z", 0)))
        return int(min(self.max_ms, dist / 4.3 * 1000))

    def describe(self):
        return f"goto({self.args.get('x')},{self.args.get('z')})"


class MineBlocks(Skill):
    """Find nearest matching blocks, walk to them, aim and hold-mine until count met."""
    name = "mine"

    SCAN, APPROACH, AIM, MINING, GATHER = range(5)

    def __init__(self, args):
        super().__init__(args)
        self.count = max(1, int(self.args.get("count", 1)))   # pre-start defaults
        self.mined = 0
        self.state = self.SCAN

    def start(self, bridge, memory):
        self.block = str(self.args.get("block", "log"))
        self.count = max(1, int(self.args.get("count", 1)))
        self.max_ms = int(self.args.get("max_ms", 45000))
        self.t0 = time.time()
        self.mined = 0
        self.state = self.SCAN
        self.target = None          # (x, y, z) of block being mined
        self.target_seen_since = 0
        self.aim_frames = 0

    def _blocks(self, bridge):
        return ((bridge.latest_snapshot or {}).get("world", {}) or {}).get("blocks", []) or []

    def _find_target(self, bridge):
        p = _player(bridge.latest_snapshot)
        if not p:
            return None
        px, py, pz = float(p.get("x", 0)), float(p.get("y", 0)), float(p.get("z", 0))
        want = self.block.lower().removeprefix("minecraft:")
        best, best_d = None, 1e9
        for b in self._blocks(bridge):
            name = str(b.get("block", "")).lower()
            if "minecraft:" + want not in name and not name.endswith(want):
                continue
            if "log" not in want and ("log" in name or "planks" in name):
                continue
            d = math.hypot(b["x"] - px, b["y"] - py, b["z"] - pz)
            if d < best_d:
                best, best_d = b, d
        return best

    def finished(self, bridge, now_ms):
        if (time.time() - self.t0) * 1000 > self.max_ms:
            self.error = f"mine timeout ({self.mined}/{self.count})"
            return True
        return self.mined >= self.count

    def step(self, bridge, memory, now_ms):
        p = _player(bridge.latest_snapshot)
        if not p:
            return
        px, py, pz = float(p.get("x", 0)), float(p.get("y", 0)), float(p.get("z", 0))
        yaw, pitch = float(p.get("yaw", 0)), float(p.get("pitch", 0))

        if self.state == self.SCAN:
            t = self._find_target(bridge)
            if not t:
                bridge.send_frame_now({"move_z": 0.3, "yaw_delta": 3.0})  # wander-scan
                return
            self.target = (t["x"], t["y"], t["z"])
            memory.add_resource(self.block, t["x"], t["z"])
            self.state = self.APPROACH

        elif self.state == self.APPROACH:
            tx, ty, tz = self.target
            dist = math.hypot(tx - px, ty - py, tz - pz)
            if dist <= 3.2:
                self.state = self.AIM
                self.aim_frames = 0
                return
            dx, dz = tx - px, tz - pz
            desired = _yaw_to(dx, dz)
            diff = _yaw_diff(desired, yaw)
            bridge.send_frame_now({
                "move_z": 1.0 if abs(diff) < 65 else 0.35,
                "yaw_delta": max(-8.0, min(8.0, diff)),
                "sprint": True, "jump": dist > 3.2 and abs(ty - py) > 1.2,
            })

        elif self.state == self.AIM:
            tx, ty, tz = self.target
            eye_y = py + 1.62
            dx, dy, dz = tx - px, (ty + 0.5) - eye_y, tz - pz
            desired_yaw = _yaw_to(dx, dz)
            desired_pitch = math.degrees(math.atan2(-dy, math.hypot(dx, dz)))
            dyaw = max(-8.0, min(8.0, _yaw_diff(desired_yaw, yaw)))
            dpitch = max(-8.0, min(8.0, desired_pitch - pitch))
            self.aim_frames += 1
            bridge.send_frame_now({"yaw_delta": dyaw, "pitch_delta": dpitch})
            if abs(dyaw) < 3 and abs(dpitch) < 3 and self.aim_frames >= 4:
                self.state = self.MINING
                self.target_seen_since = now_ms
                bridge.send_intent("mine")

        elif self.state == self.MINING:
            tx, ty, tz = self.target
            still_there = any(b.get("x") == tx and b.get("y") == ty and b.get("z") == tz
                              for b in self._blocks(bridge))
            if still_there:
                if now_ms - self.target_seen_since > 15000:
                    # Stuck on this block: re-aim then try again once.
                    self.state = self.AIM
                    self.aim_frames = 0
                else:
                    bridge.send_intent("mine")   # hold mining
            else:
                self.mined += 1
                memory.bump_progress(self.block, 1)
                self.target = None
                self.state = self.SCAN
                # Walk onto the block spot briefly to collect drops.
                if self.mined < self.count:
                    bridge.send_frame_now({"move_z": 0.6, "duration": 0})

    def est_remaining_ms(self, bridge):
        left = max(0, self.count - self.mined)
        return int(left * 2500 + (2000 if self.state in (self.SCAN, self.APPROACH) else 600))

    def describe(self):
        return f"mine({self.block} x{self.count - self.mined}/{self.count})"


class CollectDrops(Skill):
    """Walk to the nearest dropped item entity and idle briefly to vacuum it."""
    name = "collect_drops"

    def start(self, bridge, memory):
        self.max_ms = int(self.args.get("max_ms", 6000))
        self.t0 = time.time()

    def _nearest_item(self, bridge):
        p = _player(bridge.latest_snapshot)
        ents = ((bridge.latest_snapshot or {}).get("world", {}) or {}).get("entities", []) or []
        if not p:
            return None
        best, best_d = None, 1e9
        for e in ents:
            if "item" not in str(e.get("type", "")).lower():
                continue
            d = math.hypot(e.get("x", 0) - p.get("x", 0), e.get("z", 0) - p.get("z", 0))
            if d < best_d:
                best, best_d = e, d
        return best

    def finished(self, bridge, now_ms):
        return (time.time() - self.t0) * 1000 > self.max_ms or self._nearest_item(bridge) is None

    def step(self, bridge, memory, now_ms):
        e = self._nearest_item(bridge)
        if not e:
            return
        p = _player(bridge.latest_snapshot)
        dx, dz = float(e.get("x", 0)) - float(p.get("x", 0)), float(e.get("z", 0)) - float(p.get("z", 0))
        dist = math.hypot(dx, dz)
        if dist > 1.2:
            diff = _yaw_diff(_yaw_to(dx, dz), float(p.get("yaw", 0)))
            bridge.send_frame_now({"move_z": 1.0, "yaw_delta": max(-8.0, min(8.0, diff))})
        else:
            bridge.send_frame_now({"move_z": 0.0})

    def est_remaining_ms(self, bridge):
        return 1200 if self._nearest_item(bridge) else 0

    def describe(self):
        return "collect_drops"


class AttackTarget(Skill):
    """Turn toward the nearest hostile-ish entity and attack a few times."""
    name = "attack"

    def start(self, bridge, memory):
        self.max_ms = int(self.args.get("max_ms", 8000))
        self.t0 = time.time()
        self.hits = 0

    def _target(self, bridge):
        p = _player(bridge.latest_snapshot)
        ents = ((bridge.latest_snapshot or {}).get("world", {}) or {}).get("entities", []) or []
        if not p:
            return None
        for e in ents:
            t = str(e.get("type", "")).lower()
            if "item" in t or "xp" in t or "arrow" in t:
                continue
            return e
        return None

    def finished(self, bridge, now_ms):
        return (time.time() - self.t0) * 1000 > self.max_ms or self.hits >= int(self.args.get("count", 6))

    def step(self, bridge, memory, now_ms):
        e = self._target(bridge)
        if not e:
            return
        p = _player(bridge.latest_snapshot)
        dx, dz = float(e.get("x", 0)) - float(p.get("x", 0)), float(e.get("z", 0)) - float(p.get("z", 0))
        diff = _yaw_diff(_yaw_to(dx, dz), float(p.get("yaw", 0)))
        if abs(diff) > 6:
            bridge.send_frame_now({"yaw_delta": max(-8.0, min(8.0, diff))})
        else:
            bridge.send_intent("attack")
            self.hits += 1
            time.sleep(0.35)

    def est_remaining_ms(self, bridge):
        return 1500

    def describe(self):
        return "attack"


class PlaceBlock(Skill):
    """Aim slightly downward and use the held item to place it."""
    name = "place"

    def start(self, bridge, memory):
        self.done = False

    def finished(self, bridge, now_ms):
        return self.done

    def step(self, bridge, memory, now_ms):
        p = _player(bridge.latest_snapshot)
        if not p:
            return
        bridge.send_frame_now({"pitch_delta": max(-8.0, min(8.0, 35 - float(p.get("pitch", 0))))})
        bridge.send_intent("use")
        self.done = True

    def est_remaining_ms(self, bridge):
        return 300

    def describe(self):
        return "place"


class Observe(Skill):
    """Stand still and sweep the view for a while."""
    name = "observe"

    def __init__(self, args):
        super().__init__(args)
        self.ms = int(self.args.get("ms", 2500))   # pre-start default for est_remaining_ms
        self.t0 = time.time()

    def start(self, bridge, memory):
        self.ms = int(self.args.get("ms", 2500))
        self.t0 = time.time()
        self.sign = 1

    def finished(self, bridge, now_ms):
        return (time.time() - self.t0) * 1000 > self.ms

    def step(self, bridge, memory, now_ms):
        bridge.send_frame_now({"yaw_delta": 2.0 * self.sign})
        if now_ms % 1600 < 50:
            self.sign = -self.sign

    def est_remaining_ms(self, bridge):
        return int(self.ms - (time.time() - self.t0) * 1000)

    def describe(self):
        return f"observe({self.ms}ms)"


class RawActions(Skill):
    """Legacy primitive sequence (frames / macros / intents) executed as-is."""
    name = "raw_actions"

    def __init__(self, args):
        super().__init__(args)
        self.actions = list(self.args.get("actions", []))   # pre-start default
        self.idx = 0

    def start(self, bridge, memory):
        self.actions = list(self.args.get("actions", []))
        self.idx = 0

    def finished(self, bridge, now_ms):
        return self.idx >= len(self.actions)

    def step(self, bridge, memory, now_ms):
        if self.idx >= len(self.actions):
            return
        a = self.actions[self.idx]
        self.idx += 1
        try:
            bridge.send_action(a)
        except Exception as e:
            self.error = f"raw action error: {e}"

    def est_remaining_ms(self, bridge):
        left = len(self.actions) - self.idx
        return int(left * 900)

    def describe(self):
        return f"raw_actions({len(self.actions) - self.idx} left)"


class NullSkill(Skill):
    name = "unknown"

    def __init__(self, args, error):
        super().__init__(args)
        self.error = error

    def finished(self, bridge, now_ms):
        return True

    def describe(self):
        return f"unknown({self.error})"


REGISTRY = {
    "goto": Goto,
    "mine": MineBlocks,
    "chop_tree": lambda args: MineBlocks({"block": "log", "count": args.get("count", 4),
                                          "max_ms": args.get("max_ms", 60000)}),
    "collect_drops": CollectDrops,
    "attack": AttackTarget,
    "place": PlaceBlock,
    "observe": Observe,
    "raw_actions": RawActions,
}


def build_skill(spec):
    """Build a Skill from {"skill": name, "args": {...}} (or {"actions": [...]})."""
    if not isinstance(spec, dict):
        return NullSkill({}, "skill spec must be an object")
    if "actions" in spec:
        return RawActions({"actions": spec.get("actions", [])})
    name = str(spec.get("skill", "")).strip().lower()
    args = spec.get("args", {}) or {}
    cls = REGISTRY.get(name)
    if not cls:
        return NullSkill(args, f"unknown skill: {name}")
    try:
        return cls(args)
    except Exception as e:
        return NullSkill(args, f"skill init failed: {e}")
