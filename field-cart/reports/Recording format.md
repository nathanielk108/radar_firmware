# Field Cart recordings

Double-click **Launch Field Cart.cmd** with the adjacent **bin** folder in place. The runtime includes Python, NumPy, the graphical interface and acquisition code. The hardware path uses the laptop’s installed Windows VISA and USB drivers.

The opening **Live radar** tab waits for **Run**. Each new 40 ms window updates the 0–20 ft range-history heatmap with both receivers. Four consecutive good windows enable an experimental distance. Pause turns the RF load off and Resume starts a fresh group. In **Session log → Replay field checks**, the laptop reprocesses physical recordings with RF idle. **Field map → Scan field** opens the separate motion and bearing workflow.

## Files on this laptop

The default working layout is `%USERPROFILE%\Documents\radar-field-data\cart-j14-right-left`. Its physical connections are CH1 to J14B on the right receiver and CH2 to J14A on the left. Both probes use 10× attenuation. The selected layout is stored in `selected-layout.json` under the data root. A hardware change creates a separate revision. Synthetic fixtures use the separate `_simulation` folder.

| Path within a layout | Contents |
|---|---|
| `layout.json` | RX order and spacing, horn landmark and orientation, mounting notes, scope gain and operator geometry. Provisional values are identified in the layout. |
| `calibration/outdoor-work.json` | Recorded stages, surveyed marks or estimates, block-only status and source directories. |
| `calibration/block-background.json` | Two-view power floor with frozen thresholds, three clear-view spectra and independent third-view check. Used on compatible dual-channel IF recordings. |
| `calibration/imu-work.json` | Progress through RF-idle IMU calibration. The fitted filter parameters are saved to `imu.json` after the operator completes the observable calibration steps. |
| `calibration/mount-survey.json` | Mechanical measurements of the unchanged cart in right, forward, up order relative to the RX midpoint. Unknown heights and uncertainties are recorded as null. Each new session snapshots the current revision. |
| `calibration/*fit-frozen.json` | Fitted parameter estimates frozen before scoring held-out placements. |
| `calibration/*receiver.json` | Held-out results and permitted imaging modes for the applicable capture protocol. |
| `outdoor-study/` | Frozen target/control survey and reports. Reconstruction receives the scan and scene identifiers. Target coordinates enter during scoring. |
| `<session>/manifest.json` | Purpose, version, layout checksum, calibration snapshots, settings, burst order and acquisition state. |
| `<session>/calibration/` | Calibration files in effect when that session began. A first-use capture can have an empty calibration set. |
| `<session>/display.jsonl` | One line per acquisition display update, with display clock, update type, time since Start and available bounds on age. Windows performance-counter values are comparable within a run. |
| `<session>/burst-*/` | Scope and MCU data for each acquisition attempt, including failed and unregistered captures. |
| `<session>/slope-windows/window-*/` | Fresh triangle measurements for continuous range mode. Both original ADC byte streams, scope scaling and the programmed waveform are retained. Scale the raw bytes to recover the signed IF waveforms. |
| `<session>/slope-windows/live-windows.jsonl` | Chronological committed windows, elapsed-time bounds, continuity groups, clipping and scope rate. Pauses and gaps reset the estimator. |
| `<session>/live-range-readings.jsonl` | Distance estimates, reasons for missing estimates, receiver validity and source windows. Adjacent four-window estimates overlap. |

## Inside a burst

- **capture.json** records both channel settings, scope identity, sample scaling, requested and accepted counts, clipping, timing evidence, connection handling and the rejection reason. **session.json** contains the board’s actual waveform, sensor scales and stream statistics.
- **analog-ch1.bin** and **analog-ch2.bin** preserve the unsigned scope transfer codes. For each channel, convert to signed volts using `(code − Yreference) × Yincrement + Yorigin`. The scope preamble already accounts for probe attenuation. **analog-volts.npy** stores signed, unrectified voltages when produced by the collector.
- **scope_markers.csv** contains numbered hardware marker times from the board. **imu.csv** contains native DRDY timestamps, sequence numbers and signed raw accelerometer/gyro axes. Original USB traffic and host receipt times are retained separately.
- **waveforms.npz** exists for verified individual chirps. It contains `volts[chirp, receiver, sample]`, the relative `time_s` axis, `marker_index`, unwrapped `marker_us` and the independently observed scope timing. Missing or ambiguous events stay identifiable.
- **motion.json** records the field anchor, sensor/antenna geometry and active constraints. **poses.json** contains effective chirp times, pose and antenna coordinates, flags and uncertainty when pose estimation runs. A new burst after an unsupported motion gap requires an independent anchor.
- **block-observation.json**, when present, describes a complete RF-active time block. Its spectrum uses beat frequency on an apparent half-path range scale. Counts of MCU markers, joined IF chirps and valid field poses are separate quantities.
- **digital-motion.json** uses the actual MCU marker timestamps to compare ISM330IS, BMI323 and fused motion on the same samples. The continuous IMU profile preserves one uninterrupted train. Each signed scope window under **windows/** has its own preambles, clock bounds and clipping flags. Any available live motion preview uses the most recent complete DRDY samples and records their board-clock time independently of the scope window.

## Replay and export

Choose **Open recording** and select a session directory. Select a raw burst directory to inspect signed voltages directly. **Session log → Run synthetic turn** creates a deterministic, expressly simulated two-reflector session. **Replay with injected faults** can withhold a marker, a scope segment, an IMU stream and a disconnected burst without altering stored source voltages.

**Compare peaks** lists each receiver's local spectral maxima, prominence and matches in the original clear views. It includes weak candidates. A new peak may still be caused by another object or by multipath. A clipped channel cannot establish a qualified peak from its affected measurements.

Field Cart 1.2 uses a 20 ft working range. Original signed samples, scope preambles, and calibration spectra retain their full bandwidth. Replaying an old session applies the current 20 ft view. Each receiver spectrum, peak list and field-map look uses the range limit. A frequency trace with ambiguous chirp timing can show the band corresponding to 20 ft on the programmed sweep; its horizontal axis is measured IF frequency.

**Residual** displays target power minus compatible empty power, bin by bin, in linear units. The peak table includes local maxima in the difference spectrum, including small crests below zero. The local maximum, its height above the empty floor and its prominence are distinct quantities.

## Parked wall measurements

In **Field setup & calibration**, open **Parked wall check** and choose **Measure parked scene**. Leave the cart still for the recording. A parked session keeps 16 dual-receiver windows under `slope-windows` with scope scaling, actual waveform programming, clipping and playback timing bounds. This profile acquires four repeats each of a fixed carrier, two sawtooth speeds and a triangle. Each window retains both signed receiver waveforms. The ordinary moving-scan profile records the IMUs.

The parked range calculation uses the triangle recordings and a profile saved in `calibration/parked-range.json`. The empty and independently repeated empty are reusable for a compatible setup. **Open recording** can replay these sessions locally. The session snapshot retains the profile used at capture. For earlier test recordings which predate the profile, replay uses the layout's saved profile. Each reported range is relative to the receiver midpoint. A parked check measures distance along the illuminated scene and supplies no independent target bearing.

## Single-reflector bearing and cart-relative coordinates

**Calibrate bearing** accepts forward and signed right offsets from the receiver midpoint. Positive is right as viewed from behind the cart. Each placement uses a separate physical recording. The saved calibration attempt retains the survey coordinates, raw-window fingerprints and usable nonoverlapping groups. It records a frozen three-mark fit and the outcome of fresh left and right checks. A passing fit creates `calibration/live-bearing.json` for the layout. New sessions snapshot the active profile. Replay uses the snapshot for its bearing calculation.

For each live update, `live-range-readings.jsonl` records the range, bearing qualification and available cart-relative coordinates. `target_forward_ft` measures distance along the cart centerline. `target_right_ft` is signed distance perpendicular to it. `target_bearing_deg` measures the angle from straight ahead. The estimated reflector lies in the receiver-height plane. A missing or ambiguous angle leaves all three coordinates empty. The range-history display can continue reporting radial distance.

**Export map** writes a PNG with field axes, coverage and antenna tracks, numerical arrays in NPZ, and a JSON provenance file. Its `target_coordinates` list uses the displayed receiver pose. Human-readable distances use feet and whole inches. Array names identify SI or feet axes explicitly. Angles in stored pose records use a right-positive `heading_rad` for the map and a left-positive `yaw_deg` for the inertial filter.
# Experimental wall predictions in 1.5.1

Live range sessions append a row to `live-range-readings.jsonl` for each receiver window. The `experimental_bearing_*` fields retain the frozen predictor identity, input range profile, source sequence, usable group count, centroid, median and model decisions. A fresh `experimental_wall_point` contains cart-relative `forward_ft`, signed `right_ft`, `bearing_deg`, mean `range_ft`, empirical `group_span_deg`, and the model's reason. A tentative point uses the eligible full-visit centroid. Its data applies to a single stationary reflector and a compatible physical capture at 14–16 ft. A null point means that row carries no new supported position. Ordinary qualified bearing fields and world-map registration retain their independent calibration checks.

