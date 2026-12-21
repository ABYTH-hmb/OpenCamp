"""Start both live nodes and supervise them with a bounded countdown and run time."""
import argparse
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time


RUNTIME = os.environ.get("FOLLOW_RUNTIME")
PYTHON = str(Path(RUNTIME) / "bin" / "python3") if RUNTIME else sys.executable
MODE = [PYTHON, "-m", "rock4d_follow"]


def start(command, log_path):
    with log_path.open("w") as log:
        return subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log)


def stop(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=2)


def query(path):
    process = start(MODE + ["cdc-info", "--check-watchdog"], path)
    try:
        if process.wait(timeout=6) != 0:
            raise RuntimeError(f"ESP32 status query failed, see {path}")
        records = [json.loads(line) for line in path.read_text().splitlines() if line.startswith("{")]
        status = next(row for row in records if row["event"] == "esp32_status")
        watchdog = next(row for row in records if row["event"] == "esp32_info")
        if (status["controller_state"], status["rpm0"], status["rpm1"], status["distance_active"],
                status["result"], watchdog["watchdog_ms"]) != (2, 0, 0, 0, 0, 400):
            raise RuntimeError(f"ESP32 failed stationary watchdog checks, see {path}")
    finally:
        stop(process)


def wait_ready(controller, control_log, follow):
    deadline = time.monotonic() + 7
    while time.monotonic() < deadline:
        if controller.poll() is not None:
            raise RuntimeError(f"control process exited, see {control_log}")
        if not follow or '"event": "esp32_ready"' in control_log.read_text():
            return
        time.sleep(0.05)
    raise TimeoutError(f"control process did not initialize, see {control_log}")


def run(args):
    out = args.output
    seconds = 305 if args.follow else 12
    if args.follow:
        print("COUNTDOWN_SECONDS=60", flush=True)
        time.sleep(60)
    if (out / "cancel").exists():
        return
    query(out / "before.jsonl")
    command = MODE + ["control"]
    if args.follow:
        command += ["--cdc-config", str(args.chassis_config)]
    control_log = out / "control.jsonl"
    controller = start(command, control_log)
    try:
        wait_ready(controller, control_log, args.follow)
        print("CAPTURE_STARTED", flush=True)
        vision = start([PYTHON, "-m", "rock4d_follow.tennis_rknn",
                        "--seconds", str(seconds), "--require-clear-view"], out / "vision.jsonl")
        try:
            deadline = time.monotonic() + seconds + 12
            while (result := vision.poll()) is None:
                if (out / "cancel").exists():
                    raise InterruptedError("local stop requested")
                if controller.poll() is not None:
                    raise RuntimeError(f"control process exited, see {control_log}")
                if time.monotonic() >= deadline:
                    raise TimeoutError("camera process exceeded the bounded run time")
                time.sleep(0.07)
            print(f"CAPTURE_ENDED={result}", flush=True)
            time.sleep(1)
            if result != 0:
                raise RuntimeError(f"camera process exited with code {result}")
            if controller.poll() is not None:
                raise RuntimeError(f"control process exited, see {control_log}")
        finally:
            stop(vision)
    finally:
        stop(controller)
        query(out / "after.jsonl")
    print("FLOOR_DEMO_ENDED", flush=True)


def terminate(_signal, _frame):
    raise KeyboardInterrupt


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--follow", action="store_true")
    mode.add_argument("--preview", action="store_true")
    parser.add_argument("--chassis-config", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.follow and (args.chassis_config is None or not args.chassis_config.is_file()):
        parser.error("--follow requires an existing --chassis-config")
    if not args.output.is_dir() or any(path.name != "runner.log" for path in args.output.iterdir()):
        parser.error("output must be a new directory for this run")
    os.environ["ROS_DOMAIN_ID"] = "106" if args.follow else "107"
    signal.signal(signal.SIGTERM, terminate)
    run(args)
