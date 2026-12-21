"""Transport-independent ESP32-C3 follow protocol."""
from dataclasses import dataclass
from functools import reduce
import json
import math
from operator import xor
import os
from pathlib import Path
import select
import struct
import termios
import time

from .policy import log

FRAME_START = b"\xAA\x55"
ACK, NACK, STATUS, FOLLOW_INFO = 0x80, 0x81, 0x91, 0x93
INIT, CONFIG, SPEEDS, GET_STATUS, GET_FOLLOW_INFO = 0x01, 0x02, 0x13, 0x21, 0x33
WIRE_TIMEOUT = 0.07
MOTOR_WATCHDOG_MS = 400


def packet(command, payload=b""):
    contents = bytes((command, len(payload))) + payload
    return FRAME_START + contents + bytes((reduce(xor, contents),))


@dataclass(frozen=True)
class Calibration:
    chassis: str
    device: str
    ppr: int
    pwm_hz: int
    wheel_diameter_m: float
    wheel_track_m: float
    left_motor: int
    left_sign: int
    right_sign: int
    max_percent: int

    @classmethod
    def load(cls, path, *, usb_cdc=False):
        config = cls(**json.loads(Path(path).read_text(encoding="utf-8")))
        if usb_cdc:
            from .usb_cdc import USBFS_DEVICE

            valid_device = config.device == "auto" or USBFS_DEVICE.fullmatch(config.device)
        else:
            valid_device = config.device.startswith("/dev/")
        if not config.chassis or not valid_device:
            raise ValueError("set chassis identification and a valid base device")
        fields = (config.ppr, config.pwm_hz, config.left_motor, config.left_sign,
                  config.right_sign, config.max_percent)
        if not all(type(value) is int for value in fields):
            raise ValueError("motor calibration fields must be integers")
        if not (1 <= config.ppr <= 65535 and 1000 <= config.pwm_hz <= 40000
                and config.left_motor in (0, 1) and config.left_sign in (-1, 1)
                and config.right_sign in (-1, 1) and 1 <= config.max_percent <= 40):
            raise ValueError("invalid motor calibration")
        if not (0.02 <= config.wheel_diameter_m <= 0.20 and 0.08 <= config.wheel_track_m <= 0.70):
            raise ValueError("invalid measured wheel diameter/track in metres")
        return config

    def wheel_commands(self, linear, angular):
        differential = angular * self.wheel_track_m / 2
        # The pinned firmware maps percent to a 150 RPM full-scale setpoint.
        scale = 60 * 100 / (150 * math.pi * self.wheel_diameter_m)
        left = (linear - differential) * scale
        right = (linear + differential) * scale
        ratio = min(1.0, self.max_percent / max(abs(left), abs(right), 1.0))
        motors = [0, 0]
        motors[self.left_motor] = round(left * ratio) * self.left_sign
        motors[1 - self.left_motor] = round(right * ratio) * self.right_sign
        return tuple(motors)


class UartTransport:
    def __init__(self, device):
        fd = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        try:
            attrs = termios.tcgetattr(fd)
            attrs[0:6] = [0, 0, termios.CS8 | termios.CLOCAL | termios.CREAD, 0,
                          termios.B115200, termios.B115200]
            attrs[6][termios.VMIN] = 0
            attrs[6][termios.VTIME] = 0
            termios.tcsetattr(fd, termios.TCSANOW, attrs)
            termios.tcflush(fd, termios.TCIOFLUSH)
        except BaseException:
            os.close(fd)
            raise
        self.fd = fd

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            os.close(fd)

    def read(self, deadline):
        while True:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.fd], [], [], left)[0]:
                raise TimeoutError("ESP32 reply timed out")
            try:
                data = os.read(self.fd, 128)
            except BlockingIOError:
                continue
            if not data:
                raise OSError("ESP32 UART disconnected")
            return data

    def write(self, frame, deadline):
        frame = memoryview(frame)
        while frame:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([], [self.fd], [], left)[1]:
                raise TimeoutError("ESP32 write timed out")
            try:
                frame = frame[os.write(self.fd, frame):]
            except BlockingIOError:
                continue


class Link:
    def __init__(self, device, *, usb_cdc=False):
        if usb_cdc:
            from .usb_cdc import UsbCdcTransport

            self.transport = UsbCdcTransport(device)
        else:
            self.transport = UartTransport(device)
        self.input = bytearray()

    def close(self):
        self.transport.close()

    def receive(self, deadline):
        while True:
            start = self.input.find(FRAME_START)
            if start == -1:
                self.input[:] = self.input[-1:]
            else:
                del self.input[:start]
                if len(self.input) >= 4:
                    total = 5 + self.input[3]
                    if total > 37:
                        del self.input[0]
                        continue
                    if len(self.input) >= total:
                        response = bytes(self.input[:total])
                        if reduce(xor, response[2:]) == 0:
                            del self.input[:total]
                            return response[2], response[4:-1]
                        del self.input[0]
                        continue
            self.input.extend(self.transport.read(deadline))

    def request(self, command, payload=b"", expected=ACK):
        deadline = time.monotonic() + WIRE_TIMEOUT
        self.transport.write(packet(command, payload), deadline)
        while time.monotonic() < deadline:
            response, body = self.receive(deadline)
            if response == NACK and len(body) >= 2 and body[0] == command:
                raise OSError(f"ESP32 rejected 0x{command:02x}, error 0x{body[1]:02x}")
            if response == expected and (expected != ACK or body == bytes((command,))):
                return body
        raise TimeoutError("expected ESP32 response timed out")

    def status(self):
        reply = self.request(GET_STATUS, expected=STATUS)
        if len(reply) != 7:
            raise OSError("malformed ESP32 status")
        return struct.unpack(">BhhBB", reply)

    def check_watchdog(self):
        reply = self.request(GET_FOLLOW_INFO, expected=FOLLOW_INFO)
        expected = b"RF\x01" + struct.pack(">H", MOTOR_WATCHDOG_MS)
        if len(reply) != 7 or not reply.startswith(expected):
            raise OSError("ESP32 firmware did not advertise the required speed watchdog")
        return int.from_bytes(reply[5:], "big")


class MotorSink:
    def __init__(self, calibration, *, usb_cdc=False):
        self.cfg = calibration
        self.link = Link(calibration.device, usb_cdc=usb_cdc)
        self.last_feedback = 0.0
        try:
            count = self.link.check_watchdog()
            self.link.request(INIT)
            self.link.request(CONFIG, struct.pack(">HH", calibration.ppr, calibration.pwm_hz))
            self.command(0.0, 0.0)
            log("esp32_ready", chassis=calibration.chassis, watchdog_ms=MOTOR_WATCHDOG_MS,
                watchdog_trips=count)
        except BaseException:
            self.link.close()
            raise

    def command(self, linear, angular):
        motors = self.cfg.wheel_commands(linear, angular)
        self.link.request(SPEEDS, struct.pack(">hh", *motors))
        return motors

    def feedback(self, command_ns):
        now = time.monotonic()
        if now - self.last_feedback < 0.15:
            return
        self.last_feedback = now
        state, rpm0, rpm1, _, _ = self.link.status()
        rpm = (rpm0, rpm1)
        log("wheel_rpm", command_ns=command_ns, controller_state=state,
            left_rpm=rpm[self.cfg.left_motor] * self.cfg.left_sign,
            right_rpm=rpm[1 - self.cfg.left_motor] * self.cfg.right_sign)

    def close(self):
        try:
            self.command(0.0, 0.0)
        finally:
            self.link.close()
