"""Run the visual publisher, follower or dry-run base using Humble's Python."""
import argparse
from contextlib import closing
import json
import os
import time
from pathlib import Path

import rclpy
from rclpy.executors import ExternalShutdownException

from .nodes import Base, Controller, DetectionPublisher
from .policy import Detection, log

STILL_CURRENT_NS = 400_000_000


def first_match(node, timeout=5.0):
    deadline = time.monotonic() + timeout
    while node.detections.get_subscription_count() == 0 and rclpy.ok():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise RuntimeError("controller not discovered")
        rclpy.spin_once(node, timeout_sec=min(0.05, remaining))


def replay(node, path):
    with Path(path).open(encoding="utf-8") as recording:
        previous = 0
        first_capture = None
        published = False
        start = time.monotonic_ns()
        for line in recording:
            if not line.startswith("{"):
                continue
            sample = json.loads(line)
            if "event" in sample:
                if sample["event"] != "detection":
                    continue
                capture = Detection.parse(line).captured_ns
                if first_capture is None:
                    first_capture = capture
                offset = (capture - first_capture) // 1_000_000
            else:
                offset = sample["at_ms"]
            if type(offset) is not int or offset < previous:
                raise ValueError("recording offsets must be nondecreasing integer milliseconds")
            previous = offset
            due = start + offset * 1_000_000
            time.sleep(max(0, due - time.monotonic_ns()) / 1e9)
            if not rclpy.ok():
                return
            now = time.time_ns()
            detection = Detection.parse(json.dumps(dict(captured_ns=now, target=sample["target"])))
            node.emit(now, detection.target)
            published = True
        if not published:
            raise ValueError("recording contained no detection events")


def live(node, args):
    from .vision import Detector, cv2, frames

    cv2.setNumThreads(args.inference_threads)
    detector = Detector(args.model, args.class_id, args.input_size)
    with closing(frames(args)) as stream:
        for captured_ns, frame in stream:
            if not rclpy.ok():
                return
            target = detector.detect(frame)
            if time.time_ns() - captured_ns < STILL_CURRENT_NS:
                node.emit(captured_ns, target)
            else:
                log("detection_dropped", captured_ns=captured_ns, reason="inference_too_old")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    control = modes.add_parser("control")
    control.add_argument("--timeout-ms", type=int, default=400)
    base = control.add_mutually_exclusive_group()
    base.add_argument("--uart-config")
    base.add_argument("--cdc-config")
    modes.add_parser("mock-base").add_argument("--timeout-ms", type=int, default=550)
    info = modes.add_parser("uart-info")
    info.add_argument("device")
    cdc_info = modes.add_parser("cdc-info")
    cdc_info.add_argument("device", nargs="?", default="auto")
    cdc_info.add_argument("--check-watchdog", action="store_true")
    playback = modes.add_parser("replay")
    playback.add_argument("recording")
    vision = modes.add_parser("vision")
    source = vision.add_mutually_exclusive_group(required=True)
    source.add_argument("--video", help="V4L2 device path or recorded video")
    source.add_argument("--uvc-helper", help="path to the usbfs MJPEG helper")
    vision.add_argument("--model", required=True, help="raw-output YOLOv8 ONNX")
    vision.add_argument("--input-size", type=int, default=320)
    vision.add_argument("--inference-threads", type=int, choices=range(1, 9),
                        default=min(8, os.cpu_count() or 1))
    vision.add_argument("--class-id", type=int, default=32, help="COCO sports ball")
    vision.add_argument("--vid", default="1e45")
    vision.add_argument("--pid", default="8022")
    vision.add_argument("--width", type=int, default=640)
    vision.add_argument("--height", type=int, default=480)
    vision.add_argument("--fps", type=int, default=30)
    args = parser.parse_args()

    if args.mode in ("uart-info", "cdc-info"):
        from .esp32 import Link, MOTOR_WATCHDOG_MS

        usb_cdc = args.mode == "cdc-info"
        link = Link(args.device, usb_cdc=usb_cdc)
        try:
            if usb_cdc:
                state, rpm0, rpm1, distance_active, result = link.status()
                log("esp32_status", controller_state=state, rpm0=rpm0, rpm1=rpm1,
                    distance_active=distance_active, result=result)
            if not usb_cdc or args.check_watchdog:
                log("esp32_info", watchdog_ms=MOTOR_WATCHDOG_MS, watchdog_trips=link.check_watchdog())
        finally:
            link.close()
        return

    rclpy.init()
    node = None
    sink = None
    try:
        if args.mode == "control":
            config_path = args.uart_config or args.cdc_config
            if config_path:
                from .esp32 import Calibration, MotorSink

                usb_cdc = args.cdc_config is not None
                sink = MotorSink(Calibration.load(config_path, usb_cdc=usb_cdc), usb_cdc=usb_cdc)
            node = Controller(args.timeout_ms, sink)
            rclpy.spin(node)
        elif args.mode == "mock-base":
            node = Base(args.timeout_ms)
            rclpy.spin(node)
        else:
            node = DetectionPublisher("rock4d_follow_" + args.mode)
            first_match(node)
            if args.mode == "replay":
                replay(node, args.recording)
            else:
                live(node, args)
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        try:
            if node is not None:
                if rclpy.ok() and args.mode == "control" and sink is None:
                    node.stop("controller_exit")
                node.destroy_node()
        finally:
            try:
                if sink is not None:
                    sink.close()
            finally:
                rclpy.try_shutdown()


if __name__ == "__main__":
    main()
