"""UVC/USBFS or V4L2 capture and raw-output YOLOv8 ONNX inference."""
import os
import select
import struct
import subprocess
import time
from contextlib import closing

import cv2
import numpy as np

from .policy import Target

FRAME_HEADER = struct.Struct("!QI")
MAX_FRAME_BYTES = 8 * 1024 * 1024
cv2.setNumThreads(2)


class Detector:
    def __init__(self, path, class_id, size):
        if class_id not in range(80) or size < 32 or size % 32:
            raise ValueError("use a COCO class index and a model size divisible by 32")
        self.model = cv2.dnn.readNetFromONNX(path)
        self.class_id = class_id
        self.size = size

    def detect(self, frame):
        height, width = frame.shape[:2]
        scale = self.size / max(height, width)
        resized_width, resized_height = max(1, round(width * scale)), max(1, round(height * scale))
        left = (self.size - resized_width) // 2
        top = (self.size - resized_height) // 2
        image = np.full((self.size, self.size, 3), 114, dtype=np.uint8)
        image[top:top + resized_height, left:left + resized_width] = cv2.resize(
            frame, (resized_width, resized_height)
        )
        blob = cv2.dnn.blobFromImage(image, 1 / 255, swapRB=True)
        self.model.setInput(blob)
        output = self.model.forward()
        if output.ndim != 3 or output.shape[:2] != (1, 84):
            raise RuntimeError("expected YOLOv8 COCO raw output of shape (1, 84, N)")

        candidates = output[0].T
        scores = candidates[:, 4 + self.class_id]
        # Suppress boxes whose best-scoring class is a different object.
        chosen = np.where(candidates[:, 4:].argmax(axis=1) == self.class_id, scores, -1)
        index = int(chosen.argmax())
        score = float(chosen[index])
        if not np.isfinite(score) or score < 0.45:
            return None
        x, y, box_width, box_height = (float(value) for value in candidates[index, :4])
        if not np.isfinite([x, y, box_width, box_height]).all():
            return None
        x0 = max(0, x - box_width / 2 - left)
        x1 = min(resized_width, x + box_width / 2 - left)
        y0 = max(0, y - box_height / 2 - top)
        y1 = min(resized_height, y + box_height / 2 - top)
        if x1 <= x0 or y1 <= y0:
            return None
        return Target((x0 + x1) / (2 * resized_width), (x1 - x0) / resized_width, min(score, 1.0))


def read_bytes(fd, length, timeout_s):
    deadline = time.monotonic() + timeout_s
    data = bytearray()
    while len(data) < length:
        remaining = deadline - time.monotonic()
        if remaining <= 0 or not select.select([fd], [], [], remaining)[0]:
            raise TimeoutError("UVC frame timed out")
        part = os.read(fd, length - len(data))
        if not part:
            raise EOFError("UVC stream ended")
        data.extend(part)
    return data


def usb_frames(args):
    command = [args.uvc_helper, args.vid, args.pid, str(args.width), str(args.height),
               str(args.fps), "--on-demand"]
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0) as child:
        try:
            fd = child.stdout.fileno()
            while True:
                # Read only when inference is ready. libuvc retains the latest frame.
                child.stdin.write(b"\x01")
                stamp, length = FRAME_HEADER.unpack(read_bytes(fd, FRAME_HEADER.size, 3.0))
                if not 0 < length <= MAX_FRAME_BYTES:
                    raise ValueError("invalid UVC frame length")
                image = read_bytes(fd, length, 2.0)
                if time.time_ns() - stamp > 400_000_000:
                    continue
                frame = cv2.imdecode(np.frombuffer(image, dtype=np.uint8), cv2.IMREAD_COLOR)
                if frame is None:
                    raise ValueError("invalid MJPEG frame")
                yield stamp, frame
        finally:
            child.stdin.close()
            child.stdout.close()
            try:
                child.wait(timeout=3)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def video_frames(path, width, height, fps):
    is_device = path.startswith("/dev/video")
    capture = cv2.VideoCapture(path, cv2.CAP_V4L2) if is_device else cv2.VideoCapture(path)
    try:
        if not capture.isOpened():
            raise OSError(f"unable to open {path}")
        if is_device:
            capture.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
            capture.set(cv2.CAP_PROP_FRAME_WIDTH, width)
            capture.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
            capture.set(cv2.CAP_PROP_FPS, fps)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        while True:
            success, frame = capture.read()
            stamp = time.time_ns()
            if not success:
                if is_device:
                    raise OSError("camera stopped delivering frames")
                return
            yield stamp, frame
    finally:
        capture.release()


def frames(args):
    camera = (usb_frames(args) if args.uvc_helper
              else video_frames(args.video, args.width, args.height, args.fps))
    with closing(camera) as source:
        yield from source
