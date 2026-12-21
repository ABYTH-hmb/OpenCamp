import argparse
from pathlib import Path
import signal
import struct
import subprocess
import time

import rclpy
from geometry_msgs.msg import TwistStamped

from rock4d_follow.esp32 import CONFIG, INIT, Link
from rock4d_follow.nodes import COMMAND, QOS, DetectionPublisher
from rock4d_follow.policy import Target
from wheel_bench import SETTINGS, SPEED, emit, sample, set_speed, wait_still


APP = Path("/opt/rock4d-follow-cdc-test")
TARGET = Target(center_x=0.5, width=0.13, confidence=0.95)


def test(node, child, link, speeds, power_isolated, status_only):
    baseline = sample(link)
    trips = link.check_watchdog()
    ready_by = time.monotonic() + 15
    while time.monotonic() < ready_by:
        if child.poll() is not None:
            raise RuntimeError("ROS 2 controller exited before the test")
        if node.detections.get_subscription_count() and node.count_publishers(COMMAND):
            break
        rclpy.spin_once(node, timeout_sec=0.05)
    else:
        raise RuntimeError("ROS 2 controller did not discover the bench node")

    current_command_ns = None
    last_command = None
    last_captured_ns = None
    first_command = None

    def forward(msg):
        nonlocal current_command_ns, last_command, first_command
        linear, turn = msg.twist.linear.x, msg.twist.angular.z
        if not (0.0 < linear <= 0.101 and abs(turn) < 1e-6):
            return
        if status_only and last_command is not None:
            return
        current_command_ns = msg.header.stamp.sec * 10**9 + msg.header.stamp.nanosec
        last_command = set_speed(link, speeds)
        if first_command is None:
            first_command = last_command
        emit("process_exit_speed", detected_ns=last_captured_ns, command_ns=current_command_ns,
             motor_percent=speeds, last_speed_ns=round(last_command * 1e9))

    subscription = node.create_subscription(TwistStamped, COMMAND, forward, QOS)
    until = time.monotonic() + 1.45
    next_input = 0.0
    while time.monotonic() < until:
        if time.monotonic() >= next_input:
            last_captured_ns = time.time_ns()
            node.emit(last_captured_ns, TARGET)
            next_input = time.monotonic() + 0.10
        rclpy.spin_once(node, timeout_sec=0.04)
        current = sample(link)
        if power_isolated and current.encoder != baseline.encoder:
            raise RuntimeError("encoder changed while the motor supply was expected to be disconnected")
        moved = all(abs(end - start) >= 8 for start, end in zip(baseline.encoder, current.encoder))
        feedback_ok = current.state == 3 if power_isolated or status_only else moved
        delay = 0.15 if status_only else 0.55
        if feedback_ok and first_command is not None and time.monotonic() - first_command >= delay:
            break
    else:
        raise RuntimeError("motor feedback did not meet the requirements of the test mode")

    node.destroy_subscription(subscription)
    kill_at = time.monotonic()
    child.kill()
    if child.wait(timeout=2) != -signal.SIGKILL:
        raise RuntimeError("the controller did not exit via SIGKILL")
    emit("ros2_controller_killed", killed_ns=round(kill_at * 1e9))
    ready, steady, final = wait_still(link)
    after = link.check_watchdog()
    if (after - trips) & 0xffff != 1:
        raise RuntimeError("the watchdog did not record one independent stop")
    measured = {} if power_isolated or status_only else {"encoder_stable_ms": round((steady - last_command) * 1000, 1)}
    emit("wheel_process_exit_stop", last_speed_ns=round(last_command * 1e9),
         watchdog_observed_ms=round((ready - last_command) * 1000, 1),
         watchdog_after_exit_ms=round((ready - kill_at) * 1000, 1),
         power_isolated=power_isolated, status_only=status_only, rpm=final.rpm, encoder=final.encoder,
         watchdog_trips=after, **measured)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("m0_forward", type=int, choices=(-1, 0, 1))
    parser.add_argument("m1_forward", type=int, choices=(-1, 0, 1))
    parser.add_argument("out", type=Path)
    observation = parser.add_mutually_exclusive_group()
    observation.add_argument("--power-isolated", action="store_true")
    observation.add_argument("--status-only", action="store_true")
    args = parser.parse_args()
    channels = int(args.m0_forward != 0) + int(args.m1_forward != 0)
    if channels != (1 if args.status_only else 2):
        parser.error("status-only checks exercise exactly one channel; other checks use both channels")
    args.out.mkdir(exist_ok=False)
    rclpy.init()
    node = DetectionPublisher("rock4d_bench_fixture")
    link = Link("auto", usb_cdc=True)
    initialized = False
    child = None
    try:
        link.check_watchdog()
        if sample(link).rpm != (0, 0):
            raise RuntimeError("wheel feedback was already nonzero")
        link.request(INIT)
        link.request(CONFIG, struct.pack(">HH", *SETTINGS))
        initialized = True
        set_speed(link, (0, 0))
        with (args.out / "controller.jsonl").open("x") as log:
            child = subprocess.Popen([str(APP / "run"), "control"], cwd=APP,
                                     stdout=log, stderr=subprocess.STDOUT)
            test(node, child, link, (args.m0_forward * SPEED, args.m1_forward * SPEED),
                 args.power_isolated, args.status_only)
    finally:
        try:
            if child is not None and child.poll() is None:
                child.kill()
                child.wait(timeout=2)
            if initialized:
                set_speed(link, (0, 0))
        finally:
            link.close()
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == "__main__":
    main()
