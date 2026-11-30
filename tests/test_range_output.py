import csv
from io import BytesIO
from pathlib import Path
import struct
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import range_data as live


def derived(mask, channel=0, raw_name=b""):
  data = b""
  if mask & live.DISTANCE:
    data += live.ESTIMATE.pack(1, 4, 12500, 3.05, -18)
  bins = 0
  if mask & live.FFT:
    bins = 65
    data += struct.pack("<65f", *range(-80, -15))
  return live.HEADER.pack(b"RNG1", live.HEADER.size + len(data), mask, channel, 12,
                          47, 400000, 767708, 800000, 128, bins, raw_name) + data


class LiveOutputTests(unittest.TestCase):
  def test_decode_sd_stream_keeps_spectrum_and_raw_link(self):
    stream = BytesIO(derived(live.FFT, raw_name=b"C0000004.BIN") +
                     derived(live.DISTANCE))
    spectrum = live.decode_record(stream)
    self.assertEqual((spectrum["raw_filename"], spectrum["bin_64_dbfs"]), ("C0000004.BIN", -16))
    self.assertNotIn("valid", spectrum)
    self.assertAlmostEqual(live.decode_record(stream)["distance_m"], 3.05, places=4)
    self.assertIsNone(live.decode_record(stream))
    with self.assertRaisesRegex(ValueError, "incomplete RNG1 payload"):
      live.decode_record(BytesIO(derived(live.DISTANCE)[:-1]))

  def test_capture_waits_for_idle_after_stop_and_skips_extra_frames(self):
    commands = []
    port = SimpleNamespace(write=commands.append, reset_input_buffer=lambda: None)
    frame = "# live1,12,47,," + derived(live.DISTANCE).hex()

    def replies(*_):
      yield "Live started"
      yield frame
      self.assertEqual(commands[-1], b"live stop\r")
      yield frame
      yield "Live stop requested"
      self.assertEqual(commands[-1], b"live status\r")
      yield "Live active frames=2 sequence=13 channel=A valid=1 lcd=0 error=-"
      yield "Live idle frames=2 sequence=13 channel=A valid=0 lcd=0 error=-"

    with tempfile.TemporaryDirectory() as temp:
      args = SimpleNamespace(output=Path(temp) / "sample", channel="a", usb=["distance"],
                             sd=[], headless=True, calibrate=False,
                             near=None, far=None, frames=1)
      with patch.object(live, "receive_lines", replies), patch.object(live.time, "sleep"):
        self.assertEqual(live.collect(port, args), 1)
      self.assertEqual(commands, [b"live start a usb=distance sd=none headless\r",
                                  b"live stop\r", b"live status\r", b"live status\r"])
      with (args.output / "frames.csv").open() as source:
        rows = list(csv.DictReader(source))
      self.assertEqual(len(rows), 1)
      self.assertEqual((rows[0]["sequence"], rows[0]["valid"], rows[0]["bin_0_dbfs"]),
                       ("12", "1", ""))

  def test_usb_rejects_metadata_and_product_mismatches(self):
    line = "# live1,13,47,," + derived(live.DISTANCE).hex()
    with self.assertRaisesRegex(ValueError, "metadata"):
      live.usb_frame(line, ["distance"], "a")
    with self.assertRaisesRegex(ValueError, "selected products"):
      live.usb_frame(line, ["raw"], "a")


if __name__ == "__main__":
  unittest.main()
