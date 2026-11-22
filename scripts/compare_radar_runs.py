#!/usr/bin/env python3
"""Compare a surveyed reflector with an empty run at the programmed FMCW slope."""

import argparse
import csv
import math
from pathlib import Path
from typing import NamedTuple

import numpy as np

from chirp_range import SPEED_OF_LIGHT_M_S
from read_radar_capture import CaptureHeader, indexed_captures, read_manifest


METRES_PER_FOOT = 0.3048


class RunSpectrum(NamedTuple):
  profile: CaptureHeader
  status: str
  saved: int
  requested: int
  frequency_hz: float
  tone_power: np.ndarray
  spectrum_power: np.ndarray


def analyze_run(manifest, range_ft):
  run = read_manifest(manifest.read_bytes())
  if not run.entries:
    raise ValueError(f"{manifest}: {run.status}, no indexed captures")
  profile = None
  tones = []
  spectra = []
  for path, header in indexed_captures(manifest, run):
    # Sequence is different for every train. All measurement settings must match.
    current = header._replace(sequence=0)
    if profile is None:
      profile = current
      slope = header.step_hz * header.step_rate_hz
      beat_hz = 2 * slope * range_ft * METRES_PER_FOOT / SPEED_OF_LIGHT_M_S
      if not 0 < beat_hz < header.sample_rate_hz / 2:
        raise ValueError(f"{manifest}: requested range is outside positive beat band")
      if header.samples < 5:
        raise ValueError(f"{manifest}: too few samples for a Hann spectrum")
      index = np.arange(header.samples)
      window = np.hanning(header.samples)
      window /= window.sum()
      basis = 2 * np.exp(-2j * np.pi * index * beat_hz / header.sample_rate_hz)
    elif current != profile:
      raise ValueError(f"{path}: waveform, gain or sampling settings changed")

    values = np.fromfile(path, dtype="<i2", offset=header.header_bytes)
    samples = values.reshape(header.chirp_count, 2, header.samples)
    centered = (samples - samples.mean(axis=-1, keepdims=True)) * window
    # Direct evaluation avoids rounding the surveyed range to an FFT bin.
    tones.append(np.abs(centered @ basis) ** 2)
    bins = np.fft.rfft(centered, axis=-1)
    interior = bins[..., 1:-1] if header.samples % 2 == 0 else bins[..., 1:]
    interior *= 2
    spectra.append(np.abs(bins) ** 2)
  # Every indexed chirp contributes power independently on its own receiver.
  # Taking the median is robust to occasional strong interference.
  return RunSpectrum(profile, run.status, len(tones), run.requested, beat_hz,
                     np.median(np.concatenate(tones), axis=0),
                     np.median(np.concatenate(spectra), axis=0))


def compare_runs(empty_path, target_path, range_ft):
  empty = analyze_run(empty_path, range_ft)
  target = analyze_run(target_path, range_ft)
  if empty.profile != target.profile:
    raise ValueError("empty and target runs have different waveform, gain or sampling settings")
  return empty, target


def dominant_range_ft(power, ranges):
  if not np.any(power[1:] > 0):
    return float("nan")
  return ranges[np.argmax(power[1:]) + 1]


def change_db(target, empty):
  if target == 0 and empty == 0:
    return float("nan")
  if target == 0:
    return -math.inf
  if empty == 0:
    return math.inf
  return 10 * math.log10(target / empty)


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument("--empty", type=Path, required=True, help="empty-scene Rnnnnnnn.CSV manifest")
  parser.add_argument("--target", type=Path, required=True, help="reflector Rnnnnnnn.CSV manifest")
  parser.add_argument("--range-ft", type=float, required=True, help="surveyed reflector range in feet")
  args = parser.parse_args()
  try:
    empty, target = compare_runs(args.empty, args.target, args.range_ft)
  except (OSError, ValueError, csv.Error) as error:
    parser.exit(2, f"{parser.prog}: {error}\n")

  h = target.profile
  slope = h.step_hz * h.step_rate_hz
  frequencies = np.fft.rfftfreq(h.samples, d=1 / h.sample_rate_hz)
  ranges = SPEED_OF_LIGHT_M_S * frequencies / (2 * slope * METRES_PER_FOOT)
  for label, run in (("empty", empty), ("target", target)):
    print(f"{label}  {run.saved}/{run.requested} captures ({run.status}), "
          f"{run.saved * h.chirp_count} chirps")
  print(f"Surveyed range {args.range_ft:.3f} ft, expected beat {target.frequency_hz:.1f} Hz, "
        f"native FFT bin spacing {ranges[1]:.2f} ft.")
  print("At the surveyed beat (median chirp power, displayed as peak ADC codes):")
  for ch, name in enumerate(("A", "B")):
    e, t = empty.tone_power[ch], target.tone_power[ch]
    print(f"  {name}  empty {math.sqrt(e):.2f}  target {math.sqrt(t):.2f}  "
          f"change {change_db(t, e):+.2f} dB")
  print("Strongest non-DC FFT bin (apparent range):")
  for ch, name in enumerate(("A", "B")):
    e = dominant_range_ft(empty.spectrum_power[ch], ranges)
    t = dominant_range_ft(target.spectrum_power[ch], ranges)
    print(f"  {name}  empty {e:.2f} ft  target {t:.2f} ft")


if __name__ == "__main__":
  main()
