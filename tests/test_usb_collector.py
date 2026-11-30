import contextlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from capture_radar_usb import collect, main, receive_lines
from read_radar_capture import HEADER, indexed_captures, read_manifest


class ReplayPort:
  def __init__(self, data, status_reply=b""):
    self.data = bytearray(data)
    self.status_reply = status_reply
    self.commands = []

  @property
  def in_waiting(self):
    return min(13, len(self.data))

  def read(self, size):
    if not self.data:
      raise OSError("end of replay")
    chunk = self.data[:size]
    del self.data[:size]
    return bytes(chunk)

  def write(self, command):
    self.commands.append(command)
    if command == b"run status\r":
      self.data.extend(self.status_reply)

  def reset_input_buffer(self):
    pass


class UsbCollectorTests(unittest.TestCase):
  header = b"# radar_usb=1,tag=probe,gain_mv=2500,captures=2,chirps=1,interval_us=0,gap_ms=0\r\n"
  fixtures = ROOT / "data/original_courtyard/courtyard_filtered"
  if not fixtures.is_dir():
    fixtures = ROOT / "data/courtyard_filtered"
  capture = (fixtures / "C0000000.BIN").read_bytes()

  def setUp(self):
    tmp = tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    self.output = Path(tmp.name) / "run"
    self.args = SimpleNamespace(output=self.output, tag="probe", captures=2,
                                chirps=1, interval_us=0, gap_ms=0)

  def replay(self, body, reply=b""):
    port = ReplayPort(self.header + body, reply)
    self.stderr = io.StringIO()
    with contextlib.redirect_stderr(self.stderr), contextlib.redirect_stdout(io.StringIO()):
      result = collect(receive_lines(port, 1), self.args, port)
    return result, port.commands

  def test_current_error_after_one_verified_frame(self):
    header = f"# capture=1,first_sample_us=123,bytes={len(self.capture)}\r\n".encode()
    data = b"".join(b"# data=" + self.capture[i:i + 64].hex().encode() + b"\r\n"
                    for i in range(0, len(self.capture), 64))
    footer = b"USB capture error: DMA error\r\n# status=capture_error,saved=1\r\n"
    self.assertEqual(self.replay(header + data + footer), (("capture_error", 1), []))
    self.assertEqual((self.output / "C0000000.BIN").read_bytes(), self.capture)
    self.assertEqual(read_manifest((self.output / "R0000000.CSV").read_bytes()).status, "capture_error")
    self.assertEqual((self.output / "capture_error.txt").read_text(), "USB capture error: DMA error\n")
    self.assertIn("DMA error", self.stderr.getvalue())

  def test_default_cli_captures_full_frame(self):
    metadata = HEADER.pack(b"RDR1", HEADER.size, 128, 17, 240000000, -150, 400000,
                           767708, 800000, 194997787, 5705000000, 2500, 187440, 64)
    samples = struct.pack("<16384h", *range(-8192, 8192))
    payload = metadata + samples
    chunks = [metadata] + [samples[i:i + 64] for i in range(0, len(samples), 64)]
    port = ReplayPort(
        b"# radar_usb=1,tag=probe,gain_mv=2500,captures=1,chirps=64,interval_us=781,gap_ms=0\r\n"
        + f"# capture=1,first_sample_us=10,bytes={len(payload)}\r\n".encode()
        + b"".join(b"# data=" + chunk.hex().encode() + b"\r\n" for chunk in chunks)
        + b"# status=complete,saved=1\r\n")
    serial = SimpleNamespace(Serial=lambda *args, **kwargs: contextlib.nullcontext(port))
    argv = ["capture_radar_usb.py", "COM1", "probe", "-o", str(self.output)]
    stdout = io.StringIO()
    with patch.dict(sys.modules, {"serial": serial}), patch.object(sys, "argv", argv), \
        contextlib.redirect_stdout(stdout):
      self.assertEqual(main(), 0)
    self.assertEqual(port.commands, [b"run-usb probe 1 64 781 0\r"])
    self.assertIn("128 samples/channel/chirp, 317.5 us sampled, 194.998 MHz programmed",
                  stdout.getvalue())
    manifest = self.output / "R0000000.CSV"
    run = read_manifest(manifest.read_bytes())
    self.assertEqual(run.status, "complete")
    (path, header), = indexed_captures(manifest, run)
    self.assertEqual((header.samples, header.chirp_count), (128, 64))
    self.assertEqual(path.read_bytes(), payload)

  def test_legacy_error_uses_only_matching_status(self):
    footer = b"# status=capture_error,saved=0\r\n"
    reply = (b"USB run capture_error 1/2 queued capture=DMA error\r\n"
             b"USB run capture_error 0/2 queued capture=SPI error\r\n")
    self.assertEqual(self.replay(footer, reply), (("capture_error", 0), [b"run status\r"]))
    self.assertEqual((self.output / "capture_error.txt").read_text(), "USB capture error: SPI error\n")

  def test_failed_legacy_query_keeps_original_error(self):
    self.assertEqual(self.replay(b"# status=capture_error,saved=0\r\n"),
                     (("capture_error", 0), [b"run status\r"]))
    self.assertFalse((self.output / "capture_error.txt").exists())

  def test_payload_overrun_keeps_partial_frame_out_of_manifest(self):
    body = b"# capture=1,first_sample_us=0,bytes=60\r\n# data=" + b"00" * 61 + b"\r\n"
    with self.assertRaisesRegex(ValueError, "capture 1 declared 60 bytes; received 0 bytes followed by 61"):
      self.replay(body)
    self.assertFalse(list(self.output.glob("*.BIN")))
    self.assertEqual(read_manifest((self.output / "R0000000.CSV").read_bytes()).entries, {})


if __name__ == "__main__":
  unittest.main()
