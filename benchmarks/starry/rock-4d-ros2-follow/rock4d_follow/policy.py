"""Timestamp validation and bounded target following, independent of ROS."""
import json
import math
import time
from dataclasses import dataclass

NS = 1_000_000_000


@dataclass(frozen=True)
class Target:
    center_x: float
    width: float
    confidence: float


@dataclass(frozen=True)
class Detection:
    captured_ns: int
    target: Target | None

    @classmethod
    def parse(cls, payload):
        result = json.loads(payload)
        timestamp = result["captured_ns"]
        if type(timestamp) is not int or timestamp <= 0:
            raise ValueError("invalid detection timestamp")
        row = result["target"]
        if row is None:
            return cls(timestamp, None)
        values = [float(row[key]) for key in ("center_x", "width", "confidence")]
        if not all(math.isfinite(value) and 0 <= value <= 1 for value in values):
            raise ValueError("invalid normalized detection")
        if values[1] == 0:
            raise ValueError("empty bounding box")
        return cls(timestamp, Target(*values))


def velocity(target):
    if target is None:
        return 0.0, 0.0, "target_lost"
    if target.confidence < 0.45:
        return 0.0, 0.0, "low_confidence"
    if target.width >= 0.28:
        return 0.0, 0.0, "too_close"

    # REP-103: positive yaw steers left, whereas image x grows to the right.
    offset = 0.5 - target.center_x
    angular = 0.0 if abs(offset) < 0.06 else max(-0.65, min(0.65, 2 * offset))
    linear = 0.0 if abs(offset) > 0.25 else 0.10 * (1 - abs(offset))
    return linear, angular, "tracking"


def remaining_ns(stamp_ns, lease_ns, now_ns):
    age_ns = now_ns - stamp_ns
    if age_ns < 0 or age_ns >= lease_ns:
        return 0
    return lease_ns - age_ns


def log(event, **data):
    print(json.dumps({"event": event, "time_ns": time.time_ns(), **data}), flush=True)
