"""Exercise actual Humble nodes without enabling any physical outputs."""
import argparse
from contextlib import ExitStack
import json
import math
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
MODULE = [sys.executable, "-m", "rock4d_follow"]


def read_rows(path, event):
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("{"):
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue  # Writer may be appending a line while we read.
        if row["event"] == event:
            rows.append(row)
    return rows


def wait_for(path, event, predicate, timeout=8.0):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        for row in read_rows(path, event):
            if predicate(row):
                return row
        time.sleep(0.01)
    raise RuntimeError(f"expected event absent in {path}")


def stop_child(child):
    if child.poll() is not None:
        return
    child.send_signal(signal.SIGINT)
    try:
        child.wait(timeout=2)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


def start(stack, output, env, *args):
    stream = stack.enter_context(output.open("x", encoding="utf-8"))
    child = subprocess.Popen([*MODULE, *args], cwd=ROOT, env=env, stdout=stream,
                             stderr=subprocess.STDOUT)
    stack.callback(stop_child, child)
    return child


def motion(row):
    return row["linear_x"] > 0 or row["angular_z"] != 0


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def wait_for_delivered(base, commands, predicate):
    selected = {row["command_ns"]: row for row in commands if predicate(row)}

    def matches(item):
        sent = selected.get(item["command_ns"])
        return sent is not None and math.isclose(item["linear_x"], sent["linear_x"]) \
            and math.isclose(item["angular_z"], sent["angular_z"])

    delivered = wait_for(base, "base_mock", matches)
    return selected[delivered["command_ns"]]


def run(out, domain):
    env = dict(os.environ, ROS_DOMAIN_ID=str(domain), ROS_LOCALHOST_ONLY="1")
    out.mkdir(parents=True, exist_ok=False)
    with ExitStack() as stack:
        base = out / "base.jsonl"
        commands = out / "controller.jsonl"
        detections = out / "detections.jsonl"
        start(stack, base, env, "mock-base")
        start(stack, commands, env, "control")
        replay = start(stack, detections, env, "replay", "recordings/left-right-lost.jsonl")
        check(replay.wait(timeout=9) == 0, f"replay failed, see {detections}")
        wait_for(base, "base_mock", lambda row: row["reason"] == "command_stop")
        timeout = wait_for(commands, "command", lambda row: row["reason"] == "camera_timeout")
        rows = read_rows(commands, "command")
        wait_for_delivered(base, [timeout], lambda _: True)
        recorded_times = {row["captured_ns"] for row in read_rows(detections, "detection")}
        left = wait_for_delivered(base, rows, lambda row: row["angular_z"] > 0)
        right = wait_for_delivered(base, rows, lambda row: row["angular_z"] < 0)
        lost = wait_for_delivered(base, rows, lambda row: row["reason"] == "target_lost")
        check(left["command_ns"] < right["command_ns"] < lost["command_ns"],
              "expected left, right, then target loss")
        for row in (left, right, lost, timeout):
            check(row["captured_ns"] in recorded_times, "command cannot be traced to a detection")
            check(row["captured_ns"] <= row["command_ns"], "contradictory timestamps")
        check(not motion(lost) and 0 <= lost["stop_ms"] < 250, "target loss stop delayed")
        check(not motion(timeout) and 350 <= timeout["stop_ms"] < 550, "camera timeout outside bound")

    with ExitStack() as stack:
        base = out / "killed-base.jsonl"
        commands = out / "killed-controller.jsonl"
        detections = out / "killed-detections.jsonl"
        start(stack, base, env, "mock-base")
        ctl = start(stack, commands, env, "control")
        start(stack, detections, env, "replay", "recordings/center.jsonl")
        wait_for(base, "base_mock", motion)
        ctl.kill()
        check(ctl.wait(timeout=3) == -signal.SIGKILL, "controller was not killed")
        watchdog = wait_for(base, "base_mock", lambda row: row["reason"] == "command_timeout")
        check(not motion(watchdog) and 500 <= watchdog["stop_ms"] < 700,
              "independent command lease outside bound")
        check(all(motion(row) for row in read_rows(commands, "command")),
              "controller sent an explicit stop in the kill test")

    print(json.dumps({
        "result": "PASS", "ros_domain_id": domain,
        "left_angular_z": left["angular_z"], "right_angular_z": right["angular_z"],
        "target_lost_stop_ms": lost["stop_ms"], "stream_timeout_stop_ms": timeout["stop_ms"],
        "base_watchdog_stop_ms": watchdog["stop_ms"],
    }, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="new directory for the validation logs")
    parser.add_argument("--domain", type=int, default=random.randint(120, 200))
    args = parser.parse_args()
    run(args.output.resolve(), args.domain)


if __name__ == "__main__":
    main()
