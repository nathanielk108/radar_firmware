import contextlib
import csv
import io
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from capture_scope_imu import collect, main


SCOPE = ("# scope_sweep=1,chirps=2,interval_us=10000,start_hz=5705000000,"
         "step_hz=767708,steps=254,step_rate_hz=800000,marker=last_step_fall,clock=tim5_us")
PROFILES = ["# imu_profile=1,odr_hz=833,accel_ng_per_lsb=61000,gyro_udps_per_lsb=8750",
            "# imu_profile=2,odr_hz=800,accel_ng_per_lsb=61035,gyro_udps_per_lsb=7629"]
ROWS = ["# imu=1,4294967295,4294967200,-32768,0,32767,-9,18,100",
        "# imu=2,10,4294967150,4,-5,6,-7,8,-9", "# imu=1,1,20,1,2,3,4,5,6"]
STATS = ["# imu_stats=1,sent=2,missed=1,overruns=0,errors=1",
         "# imu_stats=2,sent=1,missed=0,overruns=0,errors=0"]
END = "# imu_end=complete,end_us=150"


def imu_header(ms):
  return f"# imu_usb=1,start_us=4294967100,duration_ms={ms}"


class ReplayPort:
  def __init__(self, wire):
    self.wire = bytearray(wire)
    self.commands = []

  @property
  def in_waiting(self):
    return len(self.wire)

  def read(self, size):
    if not self.wire:
      raise OSError("device disconnected")
    n = min(11, size)
    chunk = self.wire[:n]
    del self.wire[:n]
    return chunk

  def reset_input_buffer(self):
    pass

  def write(self, command):
    self.commands.append(command)
    return len(command)


class ScopeImuTests(unittest.TestCase):
  def setUp(self):
    directory = tempfile.TemporaryDirectory()
    self.addCleanup(directory.cleanup)
    self.output = Path(directory.name) / "recording"
    self.args = SimpleNamespace(imu_only=200, chirps=None, interval_us=None, output=self.output)

  def report(self):
    return json.loads((self.output / "session.json").read_text(encoding="utf-8"))

  def csv_rows(self, name):
    with (self.output / name).open(newline="", encoding="ascii") as stream:
      return list(csv.reader(stream))

  def cli(self, port, *options):
    serial = SimpleNamespace(Serial=lambda *args, **kwargs: contextlib.nullcontext(port))
    argv = ["capture_scope_imu.py", "TEST", "-o", str(self.output), *options]
    with patch.dict(sys.modules, {"serial": serial}), patch.object(sys, "argv", argv), \
         contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
      return main()

  def test_imu_only_cli_both_sensors_wrap_and_loss(self):
    lines = [imu_header(200), *PROFILES, *ROWS, *STATS, END]
    port = ReplayPort(("\r\n".join(lines) + "\r\n").encode())
    self.assertEqual(self.cli(port, "--imu-only", "200"), 0)
    self.assertEqual(port.commands, [b"imu-usb 200\r"])
    self.assertEqual({p.name for p in self.output.iterdir()}, {"imu.csv", "session.json"})
    self.assertEqual(self.csv_rows("imu.csv")[1:], [row[6:].split(",") for row in ROWS])
    report = self.report()
    self.assertEqual((report["status"], report["imu"]["start_us"], report["imu"]["end_us"]),
                     ("complete", 4294967100, 150))
    sensors = report["imu"]["sensors"]
    self.assertEqual(sensors["1"]["sequence_gaps"], 1)
    self.assertEqual(sensors["1"]["stats"], {"sent": 2, "missed": 1, "overruns": 0, "errors": 1})
    self.assertEqual(sensors["2"]["profile"], {"odr_hz": 800, "accel_ng_per_lsb": 61035, "gyro_udps_per_lsb": 7629})

  def test_paired_cli_markers_interleaved_and_after_imu_footer(self):
    lines = [SCOPE, imu_header(0), *PROFILES, ROWS[0], "# scope_marker=1,t_us=4294967250",
             *ROWS[1:], *STATS, END, "# scope_marker=2,t_us=9954", "# scope_status=complete,markers=2"]
    port = ReplayPort(("\n".join(lines) + "\n").encode())
    self.assertEqual(self.cli(port, "--chirps", "2", "--interval-us", "10000"), 0)
    self.assertEqual(port.commands, [b"scope-sweep 2 10000\r"])
    self.assertEqual({p.name for p in self.output.iterdir()}, {"imu.csv", "session.json", "scope_markers.csv"})
    self.assertEqual(self.csv_rows("scope_markers.csv"), [["index", "timestamp_us"], ["1", "4294967250"], ["2", "9954"]])
    self.assertEqual(self.report()["scope"]["start_hz"], 5705000000)

  def test_disconnect_mid_row_keeps_complete_rows_and_partial_status(self):
    wire = "\n".join([imu_header(200), *PROFILES, ROWS[0], "# imu=2,10,42,-1"]).encode()
    port = ReplayPort(wire)
    with self.assertRaises(SystemExit) as stopped:
      self.cli(port, "--imu-only", "200")
    self.assertEqual(stopped.exception.code, 2)
    self.assertEqual(len(self.csv_rows("imu.csv")), 2)
    self.assertEqual(self.report()["status"], "incomplete")
    self.assertIn("disconnected", self.report()["reason"])
    self.assertEqual(port.commands, [b"imu-usb 200\r", b"scope-sweep stop\r"])

  def test_rejected_session_does_not_stop_someone_elses_run(self):
    port = ReplayPort(b"Scope capture rejected: busy\n")
    with self.assertRaises(SystemExit):
      self.cli(port, "--imu-only", "200")
    self.assertEqual(port.commands, [b"imu-usb 200\r"])

  def test_malformed_and_out_of_order_records_fail_with_partial_report(self):
    cases = [[imu_header(100)], [imu_header(200), ROWS[0]],
             [imu_header(200), PROFILES[0], PROFILES[0]],
             [imu_header(200), *PROFILES, ROWS[0].replace("32767", "32768")],
             [imu_header(200), *PROFILES, ROWS[0], ROWS[0]],
             [imu_header(200), *PROFILES, *ROWS, STATS[0].replace("sent=2", "sent=3")],
             [imu_header(200), *PROFILES, *ROWS, STATS[0], END],
             [imu_header(200), *PROFILES, "# scope_marker=1,t_us=10"]]
    for index, records in enumerate(cases):
      with self.subTest(index=index):
        self.args.output = self.output.parent / str(index)
        with self.assertRaises(ValueError):
          collect(records, self.args)
        report = json.loads((self.args.output / "session.json").read_text())
        self.assertEqual(report["status"], "incomplete")

  def test_paired_requires_scope_footer_and_consecutive_markers(self):
    self.args.imu_only, self.args.chirps, self.args.interval_us = None, 2, 10000
    stream = [SCOPE, imu_header(0), *PROFILES, *ROWS, *STATS, END]
    for index, suffix in enumerate([[], ["# scope_status=complete,markers=0"], ["# scope_marker=2,t_us=12"]]):
      with self.subTest(suffix=suffix):
        self.args.output = self.output.parent / str(index)
        with self.assertRaises(ValueError):
          collect(stream + suffix, self.args)
        report = json.loads((self.args.output / "session.json").read_text())
        self.assertEqual((report["status"], report["imu"]["status"]), ("incomplete", "complete"))

  def test_requested_stop_retains_partial_marker_train(self):
    self.args.imu_only, self.args.chirps, self.args.interval_us = None, 2, 10000
    records = [SCOPE, imu_header(0), *PROFILES, *ROWS, *STATS, END.replace("complete", "stopped"),
               "# scope_marker=1,t_us=100", "# scope_status=stopped,markers=1"]
    report = collect(records, self.args)
    self.assertEqual((report["status"], report["scope"]["markers_received"]), ("stopped", 1))


if __name__ == "__main__":
  unittest.main()
