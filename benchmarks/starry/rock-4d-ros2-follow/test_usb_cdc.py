"""USB CDC descriptor and USBFS transfer regression checks."""
import ctypes
import errno
import unittest
from unittest.mock import patch

from rock4d_follow import usb_cdc


def esp32_descriptors():
    acm = b"\x09\x04\x00\x00\x00\x02\x02\x01\x00"
    data = b"\x09\x04\x01\x00\x02\x0a\x00\x00\x00"
    data_out = b"\x07\x05\x01\x02\x40\x00\x00"
    data_in = b"\x07\x05\x81\x02\x40\x00\x00"
    jtag = b"\x09\x04\x02\x00\x02\xff\xff\x01\x00"
    jtag_out = b"\x07\x05\x02\x02\x40\x00\x00"
    jtag_in = b"\x07\x05\x82\x02\x40\x00\x00"
    interfaces = acm + data + data_out + data_in + jtag + jtag_out + jtag_in
    device = b"\x12\x01\x00\x02\x00\x00\x00\x40\x3a\x30\x01\x10\x00\x01\x00\x00\x00\x01"
    config = b"\x09\x02" + (9 + len(interfaces)).to_bytes(2, "little") + b"\x03\x01\x00\x80\x32"
    return device + config + interfaces


class UsbCdcTest(unittest.TestCase):
    def test_selects_cdc_data_endpoints_even_when_jtag_also_has_bulk_endpoints(self):
        self.assertEqual(usb_cdc._cdc_endpoints(esp32_descriptors()), (1, 0x01, 0x81))

    def test_rejects_wrong_product_truncated_configuration_and_duplicate_endpoints(self):
        good = esp32_descriptors()
        wrong_product = good[:10] + b"\x02" + good[11:]
        duplicate_out = good.replace(b"\x07\x05\x81\x02", b"\x07\x05\x01\x02")
        for descriptors in (wrong_product, good[:-1], duplicate_out):
            with self.subTest(descriptors=descriptors):
                with self.assertRaises(ValueError):
                    usb_cdc._cdc_endpoints(descriptors)

    def test_reaped_bulk_input_returns_only_transferred_bytes(self):
        transport = usb_cdc.UsbCdcTransport.__new__(usb_cdc.UsbCdcTransport)
        transport.fd = 42
        transport.in_endpoint = 0x81
        submitted = None

        def ioctl(fd, request, argument):
            nonlocal submitted
            self.assertEqual(fd, 42)
            if request == usb_cdc.SUBMIT_URB:
                self.assertEqual(argument.endpoint, 0x81)
                submitted = argument
            else:
                self.assertEqual(request, usb_cdc.REAP_URB_NONBLOCK)
                ctypes.memmove(submitted.buffer, b"\xaa\x55\x91", 3)
                submitted.actual_length = 3
                argument.value = ctypes.addressof(submitted)

        with patch.object(usb_cdc, "_ioctl", side_effect=ioctl), \
             patch.object(usb_cdc.time, "monotonic", return_value=0):
            self.assertEqual(transport.read(1), b"\xaa\x55\x91")

    def test_timeout_cancels_pending_transfer_and_closes_session(self):
        transport = usb_cdc.UsbCdcTransport.__new__(usb_cdc.UsbCdcTransport)
        transport.fd = 42
        transport.out_endpoint = 1
        transactions = []

        def ioctl(fd, request, argument):
            self.assertEqual(fd, 42)
            transactions.append(request)
            if request == usb_cdc.REAP_URB_NONBLOCK:
                raise OSError(errno.EAGAIN, "not completed")

        with patch.object(usb_cdc, "_ioctl", side_effect=ioctl), \
             patch.object(usb_cdc.time, "monotonic", side_effect=(0, 0, 2)), \
             patch.object(usb_cdc.time, "sleep"), \
             patch.object(usb_cdc.os, "close") as close:
            with self.assertRaises(TimeoutError):
                transport.write(b"\xaa\x55", 1)
            close.assert_called_once_with(42)
        self.assertEqual(transactions, [
            usb_cdc.SUBMIT_URB, usb_cdc.REAP_URB_NONBLOCK, usb_cdc.DISCARD_URB,
        ])
        self.assertIsNone(transport.fd)


if __name__ == "__main__":
    unittest.main()
