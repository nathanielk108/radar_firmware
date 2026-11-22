"""Host regressions for capture decoding, peak ranking and surveyed-range comparison."""
import io
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from chirp_range import SPEED_OF_LIGHT_M_S, beat_peaks, read_capture
from compare_radar_runs import analyze_run, compare_runs
from read_radar_capture import HEADER


def tone(frequency, amplitude, phase, samples=61):
  return amplitude * np.cos(phase + 2 * np.pi * frequency * np.arange(samples) / 400000)


def write_run(folder, measured_ft, *, amplitudes, gain=2500, interrupted=False):
  folder.mkdir()
  chirps = 8
  frequency = 2 * 1e12 * measured_ft * 0.3048 / SPEED_OF_LIGHT_M_S
  lines = [f"# radar_run=1,tag=test,gain_mv={gain},captures=2,chirps={chirps},interval_us=781,gap_ms=0",
           "index,file,sequence,first_sample_us"]
  for frame in range(1 if interrupted else 2):
    name = f"C{frame:07d}.BIN"
    header = HEADER.pack(b"RDR1", 56, 61, frame, 240000000, -150, 400000, 1250000,
                         800000, 150000000, 5725000000, gain, 187440, chirps)
    data = []
    for chirp in range(chirps):
      phase = np.pi * chirp  # coherent averaging across chirps would erase the target
      adc_a = 300 + tone(frequency, amplitudes[0], phase)
      adc_b = -1500 + tone(frequency, amplitudes[1], phase + np.pi / 4)
      data.extend((adc_a, adc_b))  # all A words then all B words for each chirp
    (folder / name).write_bytes(header + np.rint(data).astype("<i2").tobytes())
    lines.append(f"{frame+1},{name},{frame},{frame*50000}")
  if not interrupted:
    lines.append("# status=complete,saved=2")
  manifest = folder / "R0000000.CSV"
  manifest.write_text("\n".join(lines) + "\n", encoding="ascii")
  return manifest


class RadarRangeTests(unittest.TestCase):
  def test_real_fft_ranks_levels_after_nyquist_normalization(self):
    n = np.arange(64)
    samples = 200 * np.cos(2 * np.pi * 12 * n / 64) + 160 * (-1.)**n
    peaks = list(beat_peaks(samples, 64000, "rectangular"))
    self.assertAlmostEqual(peaks[0][0], 12000, delta=10)
    self.assertEqual(peaks[1][0], 32000)
    self.assertAlmostEqual(peaks[0][1] - peaks[1][1], 20 * np.log10(200 / 160), delta=0.02)
    adjacent = 200 * np.cos(2 * np.pi * 31 * n / 64) + 160 * (-1.)**n
    self.assertEqual(next(beat_peaks(adjacent, 64000, "rectangular"))[0], 31000)

  def test_multishot_log_is_not_silently_read_as_first_shot(self):
    shot = "# sample_rate_hz=400000,step_hz=1250000,step_rate_hz=800000,samples=5\nindex,adc_a,adc_b\n"
    shot += "".join(f"{i},100,50\n" for i in range(5))
    self.assertEqual(read_capture(io.StringIO(shot))[2][0], [100] * 5)
    with self.assertRaisesRegex(ValueError, "additional capture blocks"):
      read_capture(io.StringIO(shot + shot))
    two_shots = shot + shot.replace(",100,50", ",-20,-35")
    self.assertEqual(read_capture(io.StringIO(two_shots), shot=2)[2][1], [-35] * 5)
    with self.assertRaisesRegex(ValueError, "found only 2"):
      read_capture(io.StringIO(two_shots), shot=3)

  def test_weak_target_on_both_channels_and_partial_run(self):
    with tempfile.TemporaryDirectory() as directory:
      for ft in (8, 15):
        root = Path(directory)
        empty_path = write_run(root / f"empty{ft}", ft, amplitudes=(10, 5))
        target_path = write_run(root / f"reflector{ft}", ft, amplitudes=(100, 40),
                                interrupted=True)
        empty, target = compare_runs(empty_path, target_path, ft)
        self.assertEqual((empty.saved, target.saved, target.status), (2, 1, "interrupted"))
        expected_hz = {8: 16267.25, 15: 30501.1}[ft]
        self.assertAlmostEqual(target.frequency_hz, expected_hz, delta=0.1)
        self.assertTrue(np.allclose(np.sqrt(target.tone_power), [100, 40], atol=1))
        self.assertTrue(np.allclose(np.sqrt(empty.tone_power), [10, 5], atol=1))
        ranges = np.arange(31) * (400000 / 61) * SPEED_OF_LIGHT_M_S / (2e12 * 0.3048)
        for power in target.spectrum_power:
          self.assertAlmostEqual(ranges[np.argmax(power)], ft, delta=ranges[1] / 2)

  def test_comparison_requires_consistent_gain_and_valid_range(self):
    with tempfile.TemporaryDirectory() as directory:
      root = Path(directory)
      empty = write_run(root / "empty", 8, amplitudes=(10, 10))
      target = write_run(root / "target", 8, amplitudes=(40, 40), gain=1800)
      with self.assertRaisesRegex(ValueError, "different waveform"):
        compare_runs(empty, target, 8)
      with self.assertRaisesRegex(ValueError, "outside positive beat band"):
        analyze_run(empty, 150)

  def test_joint_rms_reports_prefixes_without_filtering_the_spectrum(self):
    with tempfile.TemporaryDirectory() as directory:
      folder = Path(directory) / "test"
      manifest = write_run(folder, 8, amplitudes=(20, 20))
      for frame in range(2):
        path = folder / f"C{frame:07d}.BIN"
        raw = path.read_bytes()
        data = np.frombuffer(raw[HEADER.size:], dtype="<i2").copy().reshape(8, 2, 61)
        data[:] += 2000  # Large DC offsets alone must not be counted.
        pattern = 3000 * (-1) ** np.arange(61)
        data[:2 if frame == 0 else 8] += pattern
        if frame == 0:
          data[3] += pattern
          data[5, 0] += pattern
        path.write_bytes(raw[:HEADER.size] + data.tobytes())
      plain = analyze_run(manifest, 8)
      report = analyze_run(manifest, 8, 1000)
      self.assertEqual(report.high_rms_counts, (11, 10, 2))
      np.testing.assert_array_equal(plain.spectrum_power, report.spectrum_power)


if __name__ == "__main__":
  unittest.main()
