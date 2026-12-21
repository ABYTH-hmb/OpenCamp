"""Run the on-card tennis model with the project's working USB capture helper."""
import argparse
import ctypes as c
import math
import time
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np
import rclpy
from rclpy.executors import ExternalShutdownException

from .__main__ import STILL_CURRENT_NS, first_match
from .nodes import DetectionPublisher
from .policy import Target, log
from .vision import usb_frames

NPU = Path("/opt/rk3576-npu-demo")
IMAGE_SIZE = 640
GRIDS = (20, 40, 160)


class Input(c.Structure):
    _fields_ = [("index", c.c_uint32), ("buf", c.c_void_p), ("size", c.c_uint32),
                ("pass_through", c.c_uint8), ("type", c.c_int), ("fmt", c.c_int)]


class Output(c.Structure):
    _fields_ = [("want_float", c.c_uint8), ("is_prealloc", c.c_uint8),
                ("index", c.c_uint32), ("buf", c.c_void_p), ("size", c.c_uint32)]


class RunOptions(c.Structure):
    _fields_ = [("frame_id", c.c_uint64), ("non_block", c.c_int32),
                ("timeout_ms", c.c_int32), ("fence_fd", c.c_int32)]


def check(operation, result):
    if result != 0:
        raise RuntimeError(f"RKNN {operation} failed with code {result}")


class Detector:
    def __init__(self):
        self.lib = c.CDLL(str(NPU / "librknnrt.so"))
        self.model = (NPU / "tennis-rk3576-heads-fp16.rknn").read_bytes()
        ctx = c.c_uint64()
        check("init", self.lib.rknn_init(c.byref(ctx), c.c_char_p(self.model),
                                         c.c_uint32(len(self.model)), c.c_uint32(0), None))
        self.ctx = ctx
        try:
            check("set core", self.lib.rknn_set_core_mask(self.ctx, 1))
            counts = (c.c_uint32 * 2)()
            check("query tensors", self.lib.rknn_query(self.ctx, 0, c.byref(counts), c.sizeof(counts)))
            if list(counts) != [1, len(GRIDS)]:
                raise RuntimeError("unexpected RKNN input or output count")
        except BaseException:
            self.close()
            raise

    def close(self):
        check("destroy", self.lib.rknn_destroy(self.ctx))

    def infer(self, image):
        tensor = Input(buf=image.ctypes.data, size=image.nbytes, type=3, fmt=1)
        outputs = (Output * len(GRIDS))(*(Output(index=i) for i in range(len(GRIDS))))
        check("set input", self.lib.rknn_inputs_set(self.ctx, 1, c.byref(tensor)))
        check("run", self.lib.rknn_run(self.ctx, c.byref(RunOptions(timeout_ms=1500))))
        check("get outputs", self.lib.rknn_outputs_get(self.ctx, len(outputs), outputs, None))
        try:
            return decode(outputs)
        finally:
            check("release outputs", self.lib.rknn_outputs_release(self.ctx, len(outputs), outputs))


def decode(outputs):
    # The original-card single-class tennis model exposes three FP16 DFL heads.
    best = None
    for grid, output in zip(GRIDS, outputs):
        count = grid * grid
        if not output.buf or output.size != 65 * count * 2:
            raise RuntimeError("unexpected RKNN tennis head size")
        data = (c.c_uint8 * output.size).from_address(output.buf)
        head = np.frombuffer(data, dtype=np.float16).reshape(65, count)
        cell = int(np.argmax(head[64]))
        logit = float(head[64, cell])
        if not math.isfinite(logit):
            raise RuntimeError("non-finite RKNN scores")
        if best is None or logit > best[0]:
            best = logit, grid, cell, head[:64, cell].astype(np.float32).reshape(4, 16)
    logit, grid, cell, bins = best
    weights = np.exp(bins - bins.max(axis=1, keepdims=True))
    distances = weights @ np.arange(16) / weights.sum(axis=1)
    center = np.array([cell % grid + 0.5, cell // grid + 0.5])
    corners = np.concatenate((center - distances[:2], center + distances[2:])) * IMAGE_SIZE / grid
    return corners, 1 / (1 + math.exp(-max(logit, -80)))


def run(args):
    with closing(Detector()) as detector:
        if args.probe:
            image = cv2.imread(str(NPU / "input.ppm"))
            corners, score = detector.infer(cv2.cvtColor(image, cv2.COLOR_BGR2RGB))
            log("tennis_probe", score=score, box=corners.tolist())
            return

        rclpy.init()
        node = DetectionPublisher("rock4d_follow_tennis_rknn")
        deadline = None
        clear_since_ns = None
        follow_ready = not args.require_clear_view
        try:
            first_match(node)
            with closing(usb_frames(args)) as camera:
                for captured_ns, frame in camera:
                    if not rclpy.ok() or (deadline is not None and time.monotonic() >= deadline):
                        return
                    height, width = frame.shape[:2]
                    ratio = IMAGE_SIZE / max(width, height)
                    w, h = round(width * ratio), round(height * ratio)
                    left, top = (IMAGE_SIZE - w) // 2, (IMAGE_SIZE - h) // 2
                    image = np.full((IMAGE_SIZE, IMAGE_SIZE, 3), 114, dtype=np.uint8)
                    image[top:top + h, left:left + w] = cv2.cvtColor(
                        cv2.resize(frame, (w, h)), cv2.COLOR_BGR2RGB)
                    corners, score = detector.infer(image)
                    x0, y0, x1, y1 = np.clip((corners - [left, top, left, top]) / [w, h, w, h], 0, 1)
                    target = Target(float((x0 + x1) / 2), float(x1 - x0), score)
                    if score < 0.45 or x1 <= x0 or y1 <= y0:
                        target = None
                    age_ns = time.time_ns() - captured_ns
                    log("tennis_result", captured_ns=captured_ns, score=score, age_ns=age_ns)
                    if 0 <= age_ns < STILL_CURRENT_NS:
                        if deadline is None:
                            deadline = time.monotonic() + args.seconds
                            log("live_window_started", captured_ns=captured_ns, seconds=args.seconds)
                        if not follow_ready:
                            if target is not None:
                                clear_since_ns = None
                            elif clear_since_ns is None:
                                clear_since_ns = captured_ns
                            elif captured_ns - clear_since_ns >= 1_500_000_000:
                                follow_ready = True
                                log("follow_clear_view", captured_ns=captured_ns)
                            target = None
                        node.emit(captured_ns, target)
                    else:
                        log("detection_dropped", captured_ns=captured_ns, reason="inference_too_old")
        except (KeyboardInterrupt, ExternalShutdownException):
            pass
        finally:
            node.destroy_node()
            rclpy.try_shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--require-clear-view", action="store_true")
    parser.add_argument("--uvc-helper", default="./uvc_mjpeg")
    parser.add_argument("--seconds", type=int, default=15, choices=range(1, 306), metavar="1..305")
    parser.add_argument("--width", type=int, default=1280)
    parser.add_argument("--height", type=int, default=720)
    parser.set_defaults(vid="1e45", pid="8022", fps=30)
    run(parser.parse_args())
