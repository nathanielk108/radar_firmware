#!/usr/bin/env python3
"""Record both board IMUs over USB, optionally with scope-sweep timing markers."""

import argparse
import csv
from contextlib import ExitStack
import json
import math
from pathlib import Path
import re
import sys

from capture_radar_usb import receive_lines
from read_radar_capture import comment_fields, integer


U32_MAX = (1 << 32) - 1
SENSORS = {1: "ISM330IS", 2: "BMI323"}
PROGRESS = (b"# imu", b"# scope_")
STATES = {"complete", "stopped", "error"}


def fields(line, *names):
  return comment_fields(line, set(names))


def uint(value, name, minimum=0, maximum=U32_MAX):
  return integer(value, name, minimum, maximum)


def forward_delta(current, previous, name):
  delta = (current - previous) & U32_MAX
  if not 0 < delta < 1 << 31:
    raise ValueError(f"duplicate or out-of-order {name}: {current} after {previous}")
  return delta


def open_csv(files, path, columns):
  stream = files.enter_context(path.open("x", encoding="ascii", newline=""))
  writer = csv.writer(stream, lineterminator="\n")
  writer.writerow(columns)
  return writer


class Session:
  def __init__(self, args, files):
    self.args = args
    self.sensors = {i: {"name": name, "rows": 0, "sequence_gaps": 0}
                    for i, name in SENSORS.items()}
    self.imu = {"sensors": self.sensors}
    self.scope = {}
    self.marker_count = 0
    self.last_marker = None
    self.scope_mode = args.imu_only is None
    self.report = {"mode": "scope-sweep" if self.scope_mode else "imu-usb",
                   "status": "incomplete", "imu": self.imu}
    self.samples = open_csv(files, args.output / "imu.csv", (
        "sensor_id", "sequence", "timestamp_us", "ax", "ay", "az", "gx", "gy", "gz"))
    if self.scope_mode:
      self.report["scope"] = self.scope
      self.markers = open_csv(files, args.output / "scope_markers.csv", ("index", "timestamp_us"))

  def write_report(self):
    path = self.args.output / "session.json"
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(self.report, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)

  def read_motion(self, event, line):
    if event == "imu_usb":
      data = fields(line, "imu_usb", "start_us", "duration_ms")
      if ("start_us" in self.imu or data[event] != "1" or
          (self.scope_mode and not self.scope)):
        raise ValueError("unexpected IMU session header or version")
      duration = uint(data["duration_ms"], "duration_ms")
      if duration != (self.args.imu_only or 0):
        raise ValueError("IMU duration disagrees with the request")
      self.imu.update(start_us=uint(data["start_us"], "start_us"), duration_ms=duration)
      return
    if "start_us" not in self.imu or "status" in self.imu:
      raise ValueError("IMU record outside the IMU session")
    if event == "imu_end":
      data = fields(line, event, "end_us")
      if data[event] not in STATES or not all("stats" in s for s in self.sensors.values()):
        raise ValueError("invalid IMU footer or missing sensor statistics")
      if data[event] == "complete" and not all(s["rows"] for s in self.sensors.values()):
        raise ValueError("complete IMU session is missing samples from a sensor")
      self.imu.update(status=data[event], end_us=uint(data["end_us"], "end_us"))
      return
    if event == "imu":
      values = line[len("# imu="):].split(",")
      if len(values) != 9:
        raise ValueError("IMU sample must include the sensor, sequence, timestamp and six axes")
      sensor_id = uint(values[0], "sensor ID", 1, 2)
      sensor = self.sensors[sensor_id]
      if "profile" not in sensor or "stats" in sensor:
        raise ValueError(f"IMU {sensor_id} sample outside its profile/statistics records")
      seq = uint(values[1], "sequence")
      timestamp = uint(values[2], "timestamp_us")
      axes = []
      for value in values[3:]:
        if not re.fullmatch(r"-?[0-9]{1,5}", value) or not -32768 <= int(value) <= 32767:
          raise ValueError(f"invalid signed 16-bit IMU axis: {value!r}")
        axes.append(int(value))
      if sensor["rows"]:
        gap = forward_delta(seq, sensor["last_sequence"], "IMU sequence") - 1
        forward_delta(timestamp, sensor["last_timestamp_us"], "IMU timestamp")
        sensor["sequence_gaps"] += gap
      self.samples.writerow((sensor_id, seq, timestamp, *axes))
      sensor.update(rows=sensor["rows"] + 1, last_sequence=seq, last_timestamp_us=timestamp)
      return
    if event == "imu_profile":
      names = ("odr_hz", "accel_ng_per_lsb", "gyro_udps_per_lsb")
      data = fields(line, event, *names)
      sensor = self.sensors[uint(data[event], "sensor ID", 1, 2)]
      if "profile" in sensor:
        raise ValueError("duplicate IMU profile")
      sensor["profile"] = {name: uint(data[name], name, 1) for name in names}
      return
    if event == "imu_stats":
      names = ("sent", "missed", "overruns", "errors")
      data = fields(line, event, *names)
      sensor = self.sensors[uint(data[event], "sensor ID", 1, 2)]
      if "profile" not in sensor or "stats" in sensor:
        raise ValueError("unexpected IMU statistics")
      sensor["stats"] = {name: uint(data[name], name) for name in names}
      if sensor["stats"]["sent"] != sensor["rows"]:
        raise ValueError(f"{sensor['name']} reported {sensor['stats']['sent']} sent, received {sensor['rows']}")
      return
    raise ValueError(f"unknown IMU record {event!r}")

  def read_scope(self, event, line):
    if not self.scope_mode:
      raise ValueError("unexpected scope record during an IMU-only run")
    if event == "scope_sweep":
      names = ("chirps", "interval_us", "start_hz", "step_hz", "steps", "step_rate_hz")
      data = fields(line, event, *names, "marker", "clock")
      if (self.scope or data[event] != "1" or data["marker"] != "last_step_fall" or
          data["clock"] != "tim5_us"):
        raise ValueError("unexpected scope header, clock or marker definition")
      config = {key: uint(data[key], key, 1, (1 << 64) - 1 if key == "start_hz" else U32_MAX)
                for key in names}
      if (config["chirps"], config["interval_us"]) != (self.args.chirps, self.args.interval_us):
        raise ValueError("scope header disagrees with requested chirps or interval")
      self.scope.update(config, marker=data["marker"], clock=data["clock"], markers_received=0)
      return
    if not self.scope:
      raise ValueError("scope record before scope header")
    if event == "scope_marker":
      data = fields(line, event, "t_us")
      index = uint(data[event], "marker index", 1, self.args.chirps)
      timestamp = uint(data["t_us"], "t_us")
      if index != self.marker_count + 1:
        raise ValueError("scope marker index is not consecutive")
      if self.last_marker is not None:
        forward_delta(timestamp, self.last_marker, "scope marker timestamp")
      self.markers.writerow((index, timestamp))
      self.last_marker = timestamp
      self.marker_count = index
      self.scope["markers_received"] = index
      return
    if event == "scope_status":
      data = fields(line, event, "markers")
      status = data[event]
      if (status not in STATES or "status" not in self.imu or
          uint(data["markers"], "markers") != self.marker_count or
          (status == "complete" and self.marker_count != self.args.chirps)):
        raise ValueError("scope footer disagrees with IMU footer or scope markers")
      self.scope["status"] = status
      return
    raise ValueError(f"unknown scope record {event!r}")

  def consume(self, lines):
    for line in lines:
      if line.startswith("# "):
        event = line[2:].partition("=")[0]
        if event.startswith("imu"):
          self.read_motion(event, line)
        elif event.startswith("scope_"):
          self.read_scope(event, line)
        else:
          raise ValueError(f"unexpected stream record {event!r}")
      elif line:
        print(line, file=sys.stderr)
        if line.startswith(("Scope capture rejected", "Unknown command", "scope-sweep <", "imu-usb <")):
          raise ValueError(f"firmware rejected the capture: {line}")
      if "status" in self.imu and (not self.scope_mode or "status" in self.scope):
        states = {self.imu["status"], self.scope.get("status", "complete")}
        self.report["status"] = next(status for status in ("error", "stopped", "complete") if status in states)
        return
    raise ValueError("USB stream ended before all required footers")


def collect(lines, args, port=None, command=None):
  args.output.mkdir()
  with ExitStack() as files:
    session = Session(args, files)
    session.write_report()
    try:
      if port is not None:
        port.write(command.encode("ascii"))
      session.consume(lines)
    except (OSError, ValueError, KeyboardInterrupt) as error:
      session.report["reason"] = str(error) or "interrupted"
      if port is not None and (session.scope or "start_us" in session.imu):
        try:
          port.write(b"scope-sweep stop\r")
        except OSError:
          pass
      raise
    finally:
      session.write_report()
  return session.report


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("port", help="board USB CDC port, such as COM4")
  mode = parser.add_mutually_exclusive_group(required=True)
  mode.add_argument("--chirps", type=int, help="number of scope sweep markers, 1 through 64")
  mode.add_argument("--imu-only", type=int, metavar="MS", help="IMU-only recording duration, 1 through 600000 ms")
  parser.add_argument("--interval-us", type=int, help="sweep repetition interval, 500 through 1000000 µs")
  parser.add_argument("--timeout", type=float, default=5, help="USB inactivity timeout in seconds")
  parser.add_argument("-o", "--output", type=Path, required=True, help="new output directory")
  args = parser.parse_args()
  if args.chirps is not None:
    if not 1 <= args.chirps <= 64 or args.interval_us is None or not 500 <= args.interval_us <= 1000000:
      parser.error("use 1 through 64 chirps and --interval-us 500 through 1000000")
    command = f"scope-sweep {args.chirps} {args.interval_us}\r"
  else:
    if not 1 <= args.imu_only <= 600000 or args.interval_us is not None:
      parser.error("--imu-only takes 1 through 600000 ms and no sweep interval")
    command = f"imu-usb {args.imu_only}\r"
  if not math.isfinite(args.timeout) or args.timeout <= 0:
    parser.error("timeout must be positive and finite")
  if args.output.exists() or not args.output.parent.is_dir():
    parser.error("choose a new output directory in an existing parent")
  try:
    import serial
  except ImportError:
    parser.exit(2, "pySerial is required. Install it with python -m pip install pyserial\n")
  try:
    with serial.Serial(args.port, 115200, timeout=0.2, write_timeout=1) as port:
      port.reset_input_buffer()
      report = collect(receive_lines(port, args.timeout, PROGRESS), args, port, command)
  except KeyboardInterrupt:
    parser.exit(130, "Capture interrupted. Completed rows were kept.\n")
  except (OSError, ValueError) as error:
    parser.exit(2, f"{parser.prog}: {error}\n")
  print(f"{report['status']}: {args.output}")
  for sensor in report["imu"]["sensors"].values():
    stats = sensor["stats"]
    print(f"{sensor['name']}: {sensor['rows']} rows, {sensor['sequence_gaps']} sequence gaps, "
          f"{stats['missed']} missed, {stats['overruns']} overruns, {stats['errors']} errors")
  return 0 if report["status"] == "complete" else 1


if __name__ == "__main__":
  sys.exit(main())
