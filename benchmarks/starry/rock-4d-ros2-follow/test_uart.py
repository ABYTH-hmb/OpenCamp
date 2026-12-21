"""Verify the actual UART framing and handshake through a pseudo-terminal."""
import os
import pty
import select
import struct
import threading
import unittest

from rock4d_follow.esp32 import Calibration, MotorSink

CALIBRATION = ("PTY", "/dev/placeholder", 4680, 20000, 0.062, 0.16, 0, 1, 1, 40)


class UartTest(unittest.TestCase):
    def exercise(self, firmware_info, expected_bytes, should_connect):
        master, slave = pty.openpty()
        received = bytearray()
        failure = []

        def controller():
            frames = [b"\xAA\x55\x33\0\x33"]
            responses = [firmware_info]
            if should_connect:
                frames += [b"\xAA\x55\x01\0\x01",
                           b"\xAA\x55\x02\x04\x12\x48\x4e\x20\x32",
                           b"\xAA\x55\x13\x04\0\0\0\0\x17",
                           b"\xAA\x55\x13\x04\0\x0f\0\x16\x0e",
                           b"\xAA\x55\x13\x04\0\0\0\0\x17"]
                responses += [b"\xAA\x55\x80\x01\x01\x80",
                              b"\xAA\x55\x80\x01\x02\x83"] + [b"\xAA\x55\x80\x01\x13\x92"] * 3
            try:
                for frame, response in zip(frames, responses, strict=True):
                    data = bytearray()
                    while len(data) < len(frame):
                        if not select.select([master], [], [], 1)[0]:
                            raise TimeoutError("host did not send expected UART request")
                        data.extend(os.read(master, len(frame) - len(data)))
                    received.extend(data)
                    if bytes(data) != frame:
                        raise ValueError(f"wrong wire frame: {bytes(data).hex()}")
                    os.write(master, response)
            except Exception as err:
                failure.append(err)

        thread = threading.Thread(target=controller)
        thread.start()
        try:
            cfg = Calibration(CALIBRATION[0], os.ttyname(slave), *CALIBRATION[2:])
            if should_connect:
                sink = MotorSink(cfg)
                try:
                    sink.command(0.09, 0.24)
                finally:
                    sink.close()
            else:
                with self.assertRaises(OSError):
                    MotorSink(cfg)
        finally:
            thread.join(2)
            os.close(master)
            os.close(slave)
        self.assertFalse(thread.is_alive())
        self.assertEqual(failure, [])
        self.assertEqual(len(received), expected_bytes)

    def test_refuses_to_initialize_legacy_firmware_without_watchdog(self):
        self.exercise(b"\xAA\x55\x81\x02\x33\x04\xB4", 5, False)

    def test_verified_firmware_receives_bounded_motion_and_zero_on_close(self):
        body = b"RF\x01" + struct.pack(">HH", 400, 0)
        check = 0x93 ^ 7
        for byte in body:
            check ^= byte
        firmware_info = b"\xAA\x55\x93\x07" + body + bytes((check,))
        self.exercise(firmware_info, 46, True)


if __name__ == "__main__":
    unittest.main()
