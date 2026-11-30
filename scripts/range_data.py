#!/usr/bin/env python3
"""Collect live USB range frames or convert a card's Lnnnnnnn.RNG log to CSV."""

import argparse
import csv
from decimal import Decimal
from io import BytesIO
import math
from pathlib import Path
import re
import struct
import sys
import time

from capture_radar_usb import receive_lines
from read_radar_capture import read_header


RAW, FFT, DISTANCE = 1, 2, 4
PRODUCTS = {"raw": RAW, "fft": FFT, "distance": DISTANCE}
HEADER = struct.Struct("<4sHBB5I2H12s")
ESTIMATE = struct.Struct("<IIfff")
FFT_BINS = 65
BIN_COLUMNS = [f"bin_{k}_dbfs" for k in range(FFT_BINS)]
COLUMNS = ["sequence", "first_sample_us", "raw_filename", "channel", "sample_rate_hz",
           "step_hz", "step_rate_hz", "fft_length", "valid", "peak_bin", "peak_hz",
           "distance_m", "peak_dbfs"] + BIN_COLUMNS


def decode_record(source):
  header = source.read(HEADER.size)
  if not header:
    return None
  if len(header) != HEADER.size:
    raise ValueError("incomplete RNG1 header")
  magic, size, mask, channel, seq, t, fs, step, rate, n, bins, name = HEADER.unpack(header)
  if (magic != b"RNG1" or not mask or mask & ~(FFT | DISTANCE) or channel > 1 or
      n != 128 or bins != (FFT_BINS if mask & FFT else 0) or not min(fs, step, rate)):
    raise ValueError("invalid RNG1 header")
  data_size = (ESTIMATE.size if mask & DISTANCE else 0) + 4 * bins
  if size != HEADER.size + data_size:
    raise ValueError("invalid RNG1 record length")
  data = source.read(data_size)
  if len(data) != data_size:
    raise ValueError("incomplete RNG1 payload")
  name = name.rstrip(b"\x00").decode("ascii")
  if name and not re.fullmatch(r"C[0-9]{7}\.BIN", name):
    raise ValueError("invalid RNG1 raw filename")
  row = dict(sequence=seq, first_sample_us=t, channel="ab"[channel],
             sample_rate_hz=fs, step_hz=step, step_rate_hz=rate,
             fft_length=n, raw_filename=name)
  offset = 0
  if mask & DISTANCE:
    valid, peak_bin, hz, distance, dbfs = ESTIMATE.unpack_from(data)
    if valid > 1 or peak_bin >= FFT_BINS or not all(map(math.isfinite, (hz, distance, dbfs))):
      raise ValueError("invalid RNG1 distance estimate")
    row.update(valid=valid, peak_bin=peak_bin, peak_hz=hz, distance_m=distance,
               peak_dbfs=dbfs)
    offset = ESTIMATE.size
  if bins:
    levels = struct.unpack_from(f"<{bins}f", data, offset)
    if not all(map(math.isfinite, levels)):
      raise ValueError("nonfinite RNG1 spectrum")
    row.update(zip(BIN_COLUMNS, levels))
  return row


def usb_frame(line, products, channel):
  fields = line.split(",")
  if len(fields) != 5 or fields[0] != "# live1":
    raise ValueError("invalid live frame envelope")
  seq, t = (int(value) for value in fields[1:3])
  if not (0 <= seq <= 0xFFFFFFFF and 0 <= t <= 0xFFFFFFFF):
    raise ValueError("invalid live frame sequence or timestamp")
  raw, derived = (bytes.fromhex(field) for field in fields[3:])
  if bool(raw) != ("raw" in products) or bool(derived) != bool(set(products) - {"raw"}):
    raise ValueError("live payload disagrees with selected products")
  row = dict(sequence=seq, first_sample_us=t)
  if derived:
    source = BytesIO(derived)
    row = decode_record(source)
    if (source.read(1) or row["sequence"] != seq or row["first_sample_us"] != t or
        row["channel"] != channel or ("valid" in row) != ("distance" in products) or
        (BIN_COLUMNS[0] in row) != ("fft" in products)):
      raise ValueError("RNG1 disagrees with live frame metadata")
  if raw:
    header = read_header(BytesIO(raw))
    if header.sequence != seq or header.chirp_count != 1 or header.samples != 128:
      raise ValueError("RDR1 disagrees with live frame metadata")
    for key in ("sample_rate_hz", "step_hz", "step_rate_hz"):
      value = getattr(header, key)
      if key in row and row[key] != value:
        raise ValueError("RDR1 and RNG1 disagree on sweep metadata")
      row[key] = value
  return row, raw


def csv_writer(stream):
  writer = csv.DictWriter(stream, COLUMNS)
  writer.writeheader()
  return writer


def collect(port, args):
  command = f"live start {args.channel} usb={','.join(args.usb)} sd={','.join(args.sd) or 'none'}"
  if args.headless:
    command += " headless"
  if args.calibrate:
    command += " calibrate"
  for name in ("near", "far"):
    value = getattr(args, name)
    if value is not None:
      command += f" {name}={Decimal(str(value)):f}"
  if len(command) >= 192:
    raise ValueError("live start command exceeds console capacity")
  args.output.mkdir()
  count = 0
  started = False
  stopping = False
  port.reset_input_buffer()
  port.write((command + "\r").encode("ascii"))
  try:
    with (args.output / "frames.csv").open("x", newline="") as stream:
      writer = csv_writer(stream)
      for line in receive_lines(port, 10, (b"Live started", b"# live1,", b"Live active")):
        if stopping:
          if "Live range stopped:" in line:
            raise ValueError(line)
          if time.monotonic() >= stop_deadline:
            raise ValueError("timed out waiting for live capture to stop")
          if line.startswith("Live idle frames="):
            if not line.endswith(" error=-"):
              raise ValueError(line)
            return count
          if line in ("Live stop requested", "Live idle"):
            port.write(b"live status\r")
          elif line.startswith("Live active frames="):
            time.sleep(0.1)
            port.write(b"live status\r")
        elif line == "Live started":
          started = True
        elif line.startswith(("Live start:", "Unknown command", "Usage: live", "live start ")):
          raise ValueError(line)
        elif "Live range stopped:" in line:
          raise ValueError(line)
        elif started and line.startswith("# live1,"):
          row, raw = usb_frame(line, args.usb, args.channel)
          if raw:
            name = f"C{count:07d}.BIN"
            with (args.output / name).open("xb") as output:
              output.write(raw)
            row["raw_filename"] = name
          writer.writerow(row)
          stream.flush()
          count += 1
          if count == args.frames:
            port.write(b"live stop\r")
            stopping = True
            stop_deadline = time.monotonic() + 15
  finally:
    if started and not stopping:
      port.write(b"live stop\r")


def products(text):
  items = text.split(",")
  if items == ["none"]:
    return []
  if len(items) != len(set(items)) or any(item not in PRODUCTS for item in items):
    raise argparse.ArgumentTypeError("choose raw,fft,distance, a subset, or none")
  return items


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  commands = parser.add_subparsers(dest="action", required=True)
  capture = commands.add_parser("capture", help="start a live USB session; requires pySerial")
  capture.add_argument("port", help="native CDC port, for example COM13")
  capture.add_argument("-n", "--frames", type=int, default=100)
  capture.add_argument("-o", "--output", required=True, type=Path, help="new directory")
  capture.add_argument("--channel", choices=("a", "b"), default="a")
  capture.add_argument("--usb", type=products, default=["distance"])
  capture.add_argument("--sd", type=products, default=[])
  capture.add_argument("--headless", action="store_true")
  capture.add_argument("--calibrate", action="store_true")
  capture.add_argument("--near", type=float, help="near gate in metres")
  capture.add_argument("--far", type=float, help="far gate in metres")
  decode = commands.add_parser("decode", help="convert a card's binary range log to CSV")
  decode.add_argument("log", type=Path)
  decode.add_argument("-o", "--output", type=Path, required=True, help="new CSV file")
  args = parser.parse_args()
  try:
    if args.action == "decode":
      with args.log.open("rb") as source, args.output.open("x", newline="") as out:
        writer = csv_writer(out)
        while (row := decode_record(source)) is not None:
          writer.writerow(row)
      return
    if not args.usb or args.frames < 1:
      parser.error("capture needs at least one USB product and a positive frame count")
    try:
      import serial
    except ImportError:
      parser.exit(2, "USB capture requires pySerial. Install with python -m pip install pyserial\n")
    with serial.Serial(args.port, 115200, timeout=0.2, write_timeout=1) as port:
      count = collect(port, args)
    print(f"Saved {count} live frames to {args.output}")
  except KeyboardInterrupt:
    parser.exit(130, "Capture interrupted. Completed frames are in the output directory.\n")
  except (ValueError, OSError) as error:
    parser.exit(2, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
  main()
