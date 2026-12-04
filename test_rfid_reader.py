import unittest
from pathlib import Path
import tempfile
from unittest.mock import patch

from rfid_reader import Decoder, EVENT, find_reader

A = "E28000000000000000000001"
B = "E20000000000000000000002"


class DecoderTest(unittest.TestCase):
    def test_complete_frames_repeats_and_partial_data(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(A[:8]), [])
        self.assertEqual(decoder.feed(A[8:] + "\n" + B.lower() + "\n" + A + "\n"),
                         [A, B, A])
        self.assertEqual(decoder.buffer, "")

    def test_damaged_frames_are_not_split_into_fabricated_ids(self):
        decoder = Decoder()
        self.assertEqual(decoder.feed(A + B + "\n" + A[:-1] + "\n"), [])
        self.assertEqual(decoder.invalid_frames, 2)
        self.assertEqual(decoder.feed(A + "\n"), [A])

    def test_native_event_shape(self):
        packet = EVENT.pack(0, 0, 1, 18, 1)
        self.assertEqual(EVENT.unpack(packet)[2:], (1, 18, 1))

    def test_reader_selection_uses_explicit_serial_and_refuses_ambiguity(self):
        with tempfile.TemporaryDirectory() as folder:
            device = Path(folder) / "event1/device"
            (device / "id").mkdir(parents=True)
            for name, value in {"id/vendor": "1a86", "id/product": "e229", "uniq": "demo"}.items():
                (device / name).write_text(value)
            def paths(value):
                return Path(folder) if value == "/sys/class/input" else Path(value)
            with patch("rfid_reader.Path", side_effect=paths):
                self.assertEqual(find_reader("DEMO"), Path("/dev/input/event1"))
                with self.assertRaises(RuntimeError):
                    find_reader("different")
                second = Path(folder) / "event2/device"
                (second / "id").mkdir(parents=True)
                for name in ("id/vendor", "id/product", "uniq"):
                    (second / name).write_text((device / name).read_text())
                with self.assertRaises(RuntimeError):
                    find_reader("demo")


if __name__ == "__main__":
    unittest.main()
