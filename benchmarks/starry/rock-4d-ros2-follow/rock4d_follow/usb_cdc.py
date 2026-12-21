"""Transport for the ESP32-C3 native CDC data interface on Linux USBFS."""
import ctypes
import errno
import os
from pathlib import Path
import re
import time

USBFS_DEVICE = re.compile(r"/dev/bus/usb/[0-9]{3}/[0-9]{3}")
ESP32_USB_ID = b"\x3a\x30\x01\x10"
BULK_TRANSFER = 3


class UsbUrb(ctypes.Structure):
    _fields_ = [
        ("type", ctypes.c_ubyte),
        ("endpoint", ctypes.c_ubyte),
        ("status", ctypes.c_int),
        ("flags", ctypes.c_uint),
        ("buffer", ctypes.c_void_p),
        ("buffer_length", ctypes.c_int),
        ("actual_length", ctypes.c_int),
        ("start_frame", ctypes.c_int),
        ("number_of_packets", ctypes.c_int),
        ("error_count", ctypes.c_int),
        ("signr", ctypes.c_uint),
        ("usercontext", ctypes.c_void_p),
    ]


def _request(direction, number, argument=None):
    size = ctypes.sizeof(argument) if argument is not None else 0
    return (direction << 30) | (size << 16) | (ord("U") << 8) | number


SUBMIT_URB = _request(2, 10, UsbUrb)
DISCARD_URB = _request(0, 11)
REAP_URB_NONBLOCK = _request(1, 13, ctypes.c_void_p)
CLAIM_INTERFACE = _request(2, 15, ctypes.c_uint)
CLEAR_HALT = _request(2, 21, ctypes.c_uint)

_ioctl_c = ctypes.CDLL(None, use_errno=True).ioctl
_ioctl_c.argtypes = (ctypes.c_int, ctypes.c_ulong, ctypes.c_void_p)
_ioctl_c.restype = ctypes.c_int


def _ioctl(fd, request, argument):
    if _ioctl_c(fd, request, ctypes.byref(argument)) < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))


def _is_esp32(descriptors):
    return (len(descriptors) >= 18 and descriptors[:2] == b"\x12\x01"
            and descriptors[8:12] == ESP32_USB_ID)


def _cdc_endpoints(descriptors):
    if (not _is_esp32(descriptors) or len(descriptors) < 27 or descriptors[17] != 1
            or descriptors[18:20] != b"\x09\x02"):
        raise ValueError("expected the ESP32-C3 USB Serial/JTAG configuration")
    end = 18 + int.from_bytes(descriptors[20:22], "little")
    if not 27 <= end <= len(descriptors):
        raise ValueError("truncated ESP32-C3 USB configuration")

    interface = None
    acm_interfaces = 0
    endpoints = {}
    in_data_interface = False
    offset = 27
    while offset < end:
        size = descriptors[offset]
        if size < 2 or offset + size > end:
            raise ValueError("invalid USB descriptor length")
        descriptor = descriptors[offset:offset + size]
        if descriptor[1] == 4:  # interface
            if size < 9:
                raise ValueError("truncated USB interface")
            in_data_interface = descriptor[3] == 0 and descriptor[5] == 10
            if descriptor[3] == 0 and descriptor[5:7] == b"\x02\x02":
                acm_interfaces += 1
            if in_data_interface:
                if interface is not None:
                    raise ValueError("ambiguous ESP32-C3 CDC data interface")
                interface = descriptor[2]
        elif in_data_interface and descriptor[1] == 5:  # endpoint
            if size < 7 or descriptor[3] & 3 != 2:
                raise ValueError("expected bulk CDC endpoints")
            address = descriptor[2]
            direction = address & 0x80
            if not address & 0x0F or address & 0x70 or direction in endpoints:
                raise ValueError("invalid CDC endpoint address")
            endpoints[direction] = address
        offset += size

    if interface is None or acm_interfaces != 1 or set(endpoints) != {0, 0x80}:
        raise ValueError("expected one ESP32-C3 CDC interface with bulk IN and OUT")
    return interface, endpoints[0], endpoints[0x80]


def _find_device():
    matches = []
    for path in Path("/dev/bus/usb").glob("[0-9][0-9][0-9]/[0-9][0-9][0-9]"):
        try:
            with path.open("rb", buffering=0) as device:
                if _is_esp32(device.read(18)):
                    matches.append(path)
        except OSError as error:
            if error.errno not in (errno.ENOENT, errno.ENODEV, errno.EACCES, errno.EPERM):
                raise
    if len(matches) != 1:
        raise OSError(f"expected one accessible ESP32-C3 (303a:1001), found {len(matches)}; "
                      "select a /dev/bus/usb device explicitly if needed")
    return str(matches[0])


class UsbCdcTransport:
    def __init__(self, device):
        path = _find_device() if device == "auto" else device
        if not USBFS_DEVICE.fullmatch(path):
            raise ValueError("set device to auto or a /dev/bus/usb/NNN/NNN path")
        self.fd = os.open(path, os.O_RDWR | os.O_CLOEXEC)
        try:
            interface, self.out_endpoint, self.in_endpoint = _cdc_endpoints(os.read(self.fd, 65536))
            _ioctl(self.fd, CLAIM_INTERFACE, ctypes.c_uint(interface))
            # Initialize the two data endpoints after claiming a fresh interface.
            for endpoint in (self.out_endpoint, self.in_endpoint):
                _ioctl(self.fd, CLEAR_HALT, ctypes.c_uint(endpoint))
        except BaseException:
            self.close()
            raise

    def close(self):
        if self.fd is not None:
            fd, self.fd = self.fd, None
            os.close(fd)

    def _transfer(self, endpoint, buffer, deadline):
        if self.fd is None:
            raise OSError(errno.ENODEV, "ESP32 USB CDC connection is closed")
        if time.monotonic() >= deadline:
            raise TimeoutError("ESP32 USB CDC deadline expired")
        length = len(buffer)
        urb = UsbUrb(type=BULK_TRANSFER, endpoint=endpoint,
                     buffer=ctypes.addressof(buffer), buffer_length=length)
        _ioctl(self.fd, SUBMIT_URB, urb)
        done = ctypes.c_void_p()
        pending = True
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise TimeoutError("ESP32 USB CDC transfer timed out")
                try:
                    _ioctl(self.fd, REAP_URB_NONBLOCK, done)
                except OSError as error:
                    if error.errno not in (errno.EAGAIN, errno.EINTR):
                        raise
                    time.sleep(min(0.002, left))
                    continue
                if done.value != ctypes.addressof(urb):
                    raise OSError(errno.EIO, "unexpected USB CDC transfer completion")
                pending = False
                if urb.status or not 0 <= urb.actual_length <= length:
                    raise OSError(-urb.status if urb.status < 0 else errno.EIO,
                                  "ESP32 USB CDC transfer failed")
                return urb.actual_length
        except BaseException:
            if pending:
                try:
                    _ioctl(self.fd, DISCARD_URB, urb)
                except OSError:
                    pass
            # Keep the URB and its buffer alive until USBFS closes the session.
            self.close()
            raise

    def read(self, deadline):
        buffer = ctypes.create_string_buffer(128)
        count = self._transfer(self.in_endpoint, buffer, deadline)
        return buffer.raw[:count]

    def write(self, frame, deadline):
        buffer = ctypes.create_string_buffer(frame, len(frame))
        if self._transfer(self.out_endpoint, buffer, deadline) != len(frame):
            self.close()
            raise OSError(errno.EIO, "short ESP32 USB CDC write")
