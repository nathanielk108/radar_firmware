# Outdoor measurements

Layout **cart-j14-right-left**. CH1 recorded J14B on the right receiver and CH2 recorded J14A on the left. Both physical probes and both scope readbacks used 10×. All antenna and scope measurements below come from this field session.

## Recorded stages

| Stage | Approximate mark | MCU markers | Verified IF chirp joins | CH1 / CH2 block measurement |
|---|---|---:|---:|---|
| Clear direction 1 of 3 | Clear direction | 64 | 0 | Usable / Usable |
| Clear direction 2 of 3 | Clear direction | 64 | 0 | Usable / Usable |
| Clear direction 3 of 3 | Clear direction | 64 | 0 | Usable / Usable |
| Center · near | 10 ft, +0° | 64 | 0 | Usable / Usable |
| Center · near, PLL restart | 10 ft, +0° | 64 | 0 | Usable / Usable |
| Center · far | 20 ft, +0° | 64 | 0 | Usable / Usable |
| Left · near | 10 ft, -20° | 64 | 0 | Usable / Usable |
| Left · far | 20 ft, -20° | 64 | 0 | Usable / Usable |
| Right · near | 10 ft, +20° | 64 | 0 | Usable / Usable |
| Right · far | 20 ft, +20° | 64 | 0 | Usable / Usable |
| Held-out check · left | 13 ft, -20° | 64 | 0 | Usable / Usable |
| Held-out check · right | 16 ft 6 in, +20° | 64 | 0 | Usable / Usable |

## Background and reflector peaks

The background estimate used the first two clear views. The independently reserved third view had zero threshold exceedances in eight time blocks on either receiver. The saved profile contains the floor, thresholds and all three clear-view spectra. The app also reports local maxima below the threshold.

On the center-far recording, the operator’s accepted mark was anywhere from 15 to 25 ft. CH1’s raw peak was at 20 ft 4 in. CH2’s was at 19 ft 6 in. Both had a corresponding clear-view peak within half of the approximately 3 ft comparison width. CH1 also had a new floor-normalized bump at 20 ft 8 in with 0.25 dB prominence. Reflector localization at the far mark remains unverified.

The strongest repeatable close-range change occurred at the 5 ft center mark. CH2 local maxima occurred at 7 ft 7 in, 5 ft 1 in and 5 ft 1 in. The corresponding increases at the 5 ft bin were 3.81, 3.40 and 3.04 dB over the fitted floor. A clear view already contained a local maximum near 6 ft 3 in, within the comparison width of all three. The reflector could contribute power there. These records alone cannot assign the peak to it. CH1 clipped at the matched setting. A separate 16 V span capture on CH1 retained the 10× factor and eliminated clipping on both receivers. The matched background uses the original 8 V setting.

The firmware README identifies J14B and J14A as mixer IF taps ahead of the respective variable-gain amplifiers. Readback scaling accounts for probe attenuation. The available measurements do not isolate attenuation as the cause of the missing 20 ft detection.

## Two-channel timing and pose

The physical acquisition armed the scope before the command. Both IF channels were recorded simultaneously. Stationary acquisitions covered whole RF trains. During the continuous IMU turn the scope captured successive windows with measured gaps. The MCU supplied numbered chirp markers and both IMU streams. Individual IF ramp boundaries remained ambiguous. The scope’s software trigger and USB arrival times do not assign chirp poses.

The 60-second RF-idle baseline recorded 51,969 ISM330IS samples and 48,063 BMI323 samples. Both streams reported zero loss. The signed RF-idle rotation checks measured 12.60° left and 33.16° right on ISM330IS, and 13.60° left and 31.78° right on BMI323. The saved profile qualifies planar yaw. Rolling translation still requires calibration and independently observed positions.

In the parked throughput check, three four-chirp bursts at 50 ms spacing took 1.125, 1.088 and 1.107 s to acquire and validate. The gaps from the preceding last MCU marker to the next first marker were 0.939 and 0.972 s. These timings describe raw acquisition.

## Held-out range check

The model was frozen after the six fitting placements and the center restart. On both independently held-out marks, neither receiver produced a qualifying raw local maximum at the surveyed range that was absent from the three empty directions and above the frozen threshold. The receiver delay, signed bearing and cross-channel phase remain unresolved. The raw records and subthreshold candidates remain available.

## Antenna mounting survey

The operator measured the unchanged mount from the receiver midpoint. Rounded to whole inches, the IMU board center sits 5 in left and 2 in behind it. The horn opening sits 9 in left and 4 in ahead. Receiver center spacing is about 1 in. The software retains the supplied precision. Both vertical offsets and mechanical measurement uncertainty are unknown. The horn opening supplies a physical reference for future fits. The original frozen reflector fit remains archived.

## Parked 5 ft reflector and chair removal test

Session `20261209T191722.939367Z-parked-reflector-comparison-f25ae`. The cart stayed on its forward mark. The chair supported the reflector about 1–2 ft behind it. The operator removed both for the two empty repeats, then replaced them together. Each placement used two 64-chirp trains per scope setting. The table gives power at the single 5 ft bin relative to the mean of the two empty readings in dB at the same setting. Peak selection uses full-spectrum local maxima.

| Receiver and scope span | First placement | Replaced on mark |
|---|---:|---:|
| CH1 · 8 V | +4.16 dB / +4.39 dB | Clipped |
| CH2 · 8 V | +2.45 dB / +2.44 dB | +2.37 dB / +2.53 dB |
| CH1 · 16 V | +4.10 dB / +4.10 dB | +3.53 dB / +3.23 dB |
| CH2 · 1 V | +3.38 dB / +2.92 dB | +3.45 dB / +3.06 dB |

On the adjusted 16 V right channel, the replacement yielded raw local maxima at 6 ft 11 in and 5 ft 1 in, each absent within one comparison cell in both same-heading empty repeats. Prominence was 0.05 and 0.10 dB. Neither first-placement repeat gave a nearby local maximum at this setting. On the left one matched-setting empty repeat itself had a maximum at 5 ft 1 in. Both receivers responded to the combined scene. The data cannot separate the chair’s contribution from the reflector’s.

## Parked displacement check at 10 ft

Session `20261209T192101.207224Z-parked-distance-check-5952c`. The cart was kept on the same heading. The spectrum was searched before comparison with the tape mark. A candidate below is within one window cell of the mark and absent within one cell in both corresponding empty repeats.

| Span setting | Receiver | Repeat | Candidate range | Change at mark |
|---|---|---:|---|---:|
| matched | CH1 | 1 | None | +1.78 dB |
| matched | CH2 | 1 | None | +0.59 dB |
| matched | CH1 | 2 | None | +1.93 dB |
| matched | CH2 | 2 | None | +0.23 dB |
| receiver spans | CH1 | 1 | None | +1.86 dB |
| receiver spans | CH2 | 1 | None | -0.15 dB |
| receiver spans | CH1 | 2 | None | +1.69 dB |
| receiver spans | CH2 | 2 | None | +0.00 dB |

## Continuous dual-IMU turn

Session `20261209T190620.662780Z-map-f286b`.

The operator display published 13 updates. Update types were raw IF. Time from acquisition start to first display was 1.11 s.

95th-percentile upper bound on scope sample-to-display age was 0.46 s. No individual field-registered chirps were available for measuring 2D map latency.

The uninterrupted right-to-left reference contained 64 MCU markers, 5,560 ISM330IS samples and 5,142 BMI323 samples with zero reported loss. All 64 times were supported by each single-sensor solution. The fused estimate qualified 49 marker headings and flagged disagreement at 15. The measured turns were 37.47° left, 38.04° left and 37.75° left for ISM, BMI and fusion, respectively. The nominal marked turn was about 40°. Its independent measurement uncertainty is unknown.

The two gyros followed the same motion throughout the turn. The two estimates of resting tilt change were 0.31° and 0.34°. The operator reported an arc on mud. The wheel pivot and the receiver’s end position were not independently measured, so a displacement or drift in feet cannot be scored from this turn.

[Measured cart turn and radar display times](Measured%20cart%20turn.png)

Using the later mounting survey on the same rigid cart, the measured turn changed the horizontal IMU-to-RX offset vector by about 3 in and the RX-to-horn offset vector by about 6 in. These geometric changes are relative to a translating reference on the cart. Ground displacement still depends on where that reference traveled.

## Power-floor return turn

Session `20261209T190714.996313Z-map-55383`.

The operator display published 8 updates. Update types were range. Time from acquisition start to first display was 1.58 s.

95th-percentile upper bound on board marker-to-display age was 0.91 s. No individual field-registered chirps were available for measuring 2D map latency.

## Live heading and spectra · left turn

Session `20261209T192157.688665Z-map-51495`.

The operator display published 12 updates. Update types were IF spectrum. Time from acquisition start to first display was 1.15 s.

95th-percentile upper bound on scope sample-to-display age was 0.52 s. No individual field-registered chirps were available for measuring 2D map latency.

On this left turn, version 1.1.0 generated 107 native heading estimates. The GUI displayed 42 valid headings at 6.3 Hz. The first appeared 0.05 s after the board command. The final live turn reading was 19.6° left. Independently processed at the last board marker, the ISM and BMI measured 19.1° and 19.8° left. Both streams recorded zero sequence gaps.

The GUI displayed 12 fresh paired IF spectra at 1.82 Hz, including 8 while measured yaw was changing. The field map received 0 spatially registered updates.

The operator estimated the RX midpoint ended 8 in left and 5 in forward, about 9 in from the start. With 19.5° of measured left yaw the surveyed 10 ft mark would be near 9 ft 7 in and 23° right in the cart frame. These are survey predictions. The radar supplied no localized peak. One pair of poses defines an effective rotation center for this turn. An independent return is needed to check repeatability.

## Live heading and spectra · return turn

Session `20261209T192540.949390Z-map-51b0b`.

The operator display published 12 updates. Update types were IF spectrum. Time from acquisition start to first display was 1.15 s.

95th-percentile upper bound on scope sample-to-display age was 0.52 s. No individual field-registered chirps were available for measuring 2D map latency.

On this right turn, version 1.1.0 generated 107 native heading estimates. The GUI displayed 43 valid headings at 6.6 Hz. The first appeared 0.08 s after the board command. The final live turn reading was 10.9° right. Independently processed at the last board marker, the ISM and BMI measured 11.5° and 10.2° right. Both streams recorded zero sequence gaps.

The GUI displayed 12 fresh paired IF spectra at 1.84 Hz, including 9 while measured yaw was changing. The field map received 0 spatially registered updates.

The return endpoint was unmeasured. Both gyros were still changing heading at roughly 2 degrees per second near the last marker. This run cannot validate a no-slip pivot or score position drift.

## Working range of 0–20 ft

Session `20261209T192953.375350Z-twenty-foot-wall-b6680`. The operator placed the entire wall-like assembly straight ahead at 20 ft, then brought it to 10 ft on the same line with the cart parked. Both receivers recorded 32 trains per scope setting at 20 ft and 24 per setting at 10 ft. This gives 4,096 board chirps at 20 ft and 3,072 at 10 ft. All 112 paired raw trains are saved. One adjusted-span 10 ft train lacked a usable RF-on interval; its signed voltages remain available. The three original clear directions and two fully empty adjusted-span recordings provided comparison spectra. These repeats quantify reproducibility on this setup.

Within the previously accepted 15–25 ft tolerance, neither receiver showed a local maximum on the full-grid mean raw spectrum in either half of the 20 ft series at either setting. The reported working range is now capped at 20 ft. No calibrated 20 ft distance was established.

A strong out-of-range feature near 29 ft appeared on both receivers. Before the target was brought closer, the analysis froze the prediction that a fixed ranging offset would move this feature to about 19 ft. All 94 usable receiver records at 10 ft retained a peak near the original feature. Zero had a peak within one comparison cell of the predicted shifted feature. The feature was already visible in the guarded period before the first board marker and timer-driven train.

A separate low-pass test on the saved voltages used a flat passband through 20 ft and a stopband beginning at 25 ft, according to the recorded waveform. It attenuated the original out-of-range spectral maximum by 43–53 dB across placements and receivers. Filtered local maxima near 18–19 ft also occurred in the matched empties and did not track the target. This test is diagnostic. Operational range limiting retains full input bandwidth for processing and suppresses out-of-range results.

[20 ft field test](20%20ft%20field%20test.html)

## Antenna-height reflector and new empty controls

The operator discovered that the chair put the reflector below the antennas. With the cart parked, two independent fully empty sets covered every bench waveform and twelve more empty trains covered the two ordinary scan gain settings. The operator then held the broad face of the reflector toward the receiver midpoint at antenna height, first at 20 ft and then at 10 ft. The person holding the reflector can contribute to these returns. The height and face angle were estimated.

The ordinary 64-chirp trains did not establish a peak that followed the 10 ft displacement. The adjusted right receiver's peak near 15 ft grew when the target moved closer but changed apparent position by only about 6 in. Frequency-by-frequency subtraction of the matching empty power retained signed local maxima, including very small crests below the average empty floor.

[Raised target and fully empty comparisons](Raised%20target%20field%20test.html)

On the parked triangle program, full-spectrum peak discovery gave about 12 ft 2 in on both receivers at the 10 ft mark. At 20 ft it gave 20 ft 10 in on the right and 21 ft 4 in on the left. The two-channel mean moved about 8 ft 11 in. Separate checks on the stationary sawtooth program recovered a 10 ft response from both receivers on the slower sweep. This program did not establish the corresponding 20 ft displacement. The parked waveform programs and the ordinary moving scan use different acquisition modes.

Before the independent 15 ft placement, the saved prediction put the apparent peak at 16 ft 8 in. The two receivers averaged 17 ft apparent, within 5 in of the prediction. Applying the two-mark offset produced an experimental 15 ft 5 in reading. On a separate blind placement the software recorded 17 ft 5 in before the operator disclosed the tape distance of 17 ft 10 in. This blind error was about 5 in. The two stricter qualification rules each failed at one of the training marks.

Field Cart 1.4 opens on the live range heatmap and waits for the operator to press Run. Controls were exercised with saved physical receiver voltages while the cart charged. The normal Run path processed two windows, paused, reset its group on Resume, and reported the original blind result after four new windows. Reopening the recording reproduced the same estimate using the raw ADC codes. The final continuous control loop has not been run on a transmitting cart in this charging session.

[Parked waveform measurements](FIELD-MEASUREMENTS.md) · [Live radar preview](Live%20radar%20preview.png)

## Field acceptance still open

Neither held-out target received a qualified range or bearing on the current two-wire setup. The ten two-reflector validation turns and six angular-separation turns are outstanding. Physical localization error, false peak rate, registered pass averaging, angular separation and chirp-to-2D-display latency remain unmeasured.

## Offline verification

The software tests cover capture, pose estimation, peak comparison, camera synchronization, study scoring, interrupted recordings and replay. The bundled launcher and GUI were tested inside a Windows AppContainer with network access blocked. A 64-chirp synthetic turn produced eight updates. Injected marker loss, segment loss, an interrupted IMU stream and a USB disconnect left 32 usable chirps and preserved the final field pose. Opening the unmodified source records twice reproduced the same power grid.

Raw recordings are in `Documents\radar-field-data\cart-j14-right-left`. Calibration state is in its `calibration` folder. Numerical fields in saved recordings and JSON reports carry explicit units. Operator directions and displayed positions use feet and whole inches.
