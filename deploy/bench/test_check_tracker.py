import unittest
from unittest.mock import patch

from check_tracker import check_reply


class NoisySerial:
    def __init__(self, corrupt=False):
        self.pending = bytearray(b"boot message one\nboot message two\n")
        self.corrupt = corrupt
        self.queries = 0

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def write(self, data):
        if data == b"?":
            self.queries += 1
            self.pending.extend(b"tracker-bench ESP_OK status=0x2a\n")
        elif data.startswith(b"E"):
            reply = bytearray(data[1:])
            if self.corrupt:
                reply[0] ^= 1
            self.pending.extend(reply)
        return len(data)

    def readline(self, size):
        end = self.pending.find(b"\n")
        return self.take(min(end + 1, size)) if end >= 0 else b""

    def read(self, size):
        # Fragment binary responses to exercise serial reads across USB packets.
        return self.take(min(size, 3))

    def take(self, size):
        data = bytes(self.pending[:size])
        del self.pending[:size]
        return data


class UsbEchoTest(unittest.TestCase):
    def test_boot_logs_do_not_queue_extra_status_replies(self):
        device = NoisySerial()
        with patch("check_tracker.serial.Serial", return_value=device):
            result = check_reply("test-port", usb_echo=True)
        self.assertIn("5 payloads, all 256 byte values", result)
        self.assertEqual(device.queries, 1)
        self.assertEqual(device.pending, b"")

    def test_corrupted_response_fails(self):
        with patch("check_tracker.serial.Serial", return_value=NoisySerial(corrupt=True)):
            with self.assertRaisesRegex(RuntimeError, "USB echo mismatch"):
                check_reply("test-port", usb_echo=True)


if __name__ == "__main__":
    unittest.main()
