# Parked range measurements

Use the parked triangle diagnostic with the cart still and a broadside target held at receiver height. CH1 is J14B on the right and CH2 is J14A on the left. Both probes use 10×. These field measurements used a 16 V span on CH1 and a 1 V span on CH2, both centered at 0 V.

## What the field tests measured

The table lists the blind, repeat-supported triangle peak from each receiver after subtracting the fully empty scene in linear power. The independent second empty recording checks whether the same feature recurs without the target and provides an alternate subtraction. All four listed target pairs survived the alternate subtraction. The processing resolution cell is approximately **3 ft**.

| Tape mark | Right CH1 apparent range | Left CH2 apparent range | Target power above primary empty, CH1 / CH2 | Experimental corrected range |
|---|---:|---:|---:|---:|
| 10 ft, training | 12 ft 2 in | 12 ft 2 in | +21.57 / +17.27 dB | 10 ft 7 in |
| 20 ft, training | 20 ft 10 in | 21 ft 4 in | +13.19 / +13.75 dB | 19 ft 5 in |
| 15 ft, midpoint check | 16 ft 9 in | 17 ft 3 in | +25.93 / +23.89 dB | 15 ft 5 in |
| 17 ft 10 in, undisclosed before scoring | 18 ft 10 in | 19 ft 4 in | +31.20 / +28.89 dB | 17 ft 5 in |

The triangle frequency span was 194.998 MHz and each leg lasted 330.2 µs. Each placement and each empty set supplied four independently acquired windows per waveform condition. The two raised training marks set one constant offset of about **1 ft 8 in**. Both receivers must identify a repeatable positive peak above local empty variation. A competing pair within 3 dB blocks the experimental reading.

Before the 15 ft recording, the predicted apparent midpoint was 16 ft 8 in, with a tolerance of half a cell. The measured paired peak was 17 ft, about 5 in above that prediction. The competing peak near 2 ft 10 in added only 0.10 dB on its weaker receiver. The experimental correction was formalized after this recording. Its training inputs are the two original marks.

For the next test the operator withheld the tape distance until the app score was saved. The only qualifying pair yielded **17 ft 5 in** experimentally. The operator then reported **17 ft 10 in**, an error of about **5 in short**. This is one blind assessment of the frozen experimental estimator. A range-resolution cell describes the ability to separate neighboring returns and is distinct from the error of this individual estimate.

The same blind recording included two independently programmed sawtooth slopes. CH1 peaks moved from 11.60 to 22.58 kHz, and CH2 peaks moved from 12.21 to 23.80 kHz. Both ratios were approximately 1.95 against a programmed slope ratio of 1.923. Each pair passed both empty comparisons. This check used waveforms separate from those supplying the triangle estimate.

## Reading the 0–20 ft display

On **Run**, each completed 40 ms triangle recording adds one row to the range-history heatmap. Each receiver uses its own saved empty power spectrum. After four consecutive usable windows the app can show an experimental paired range. Later groups overlap, so adjacent readings share evidence. Pause, a sequence gap or a clipped receiver restarts the four-window reading. A usable receiver can still contribute its newest spectrum.

The app applies the operating limit to the **corrected estimate**. The 20 ft training peak is a recorded edge example. Its left and right apparent coordinates exceeded 20 ft before correction. The display retains that edge status and suppresses corrected estimates outside 0–20 ft. A suppressed or missing reading leaves the area unassessed.

Two stricter estimators each failed a training check, so their calibrated results remain unavailable. The location-only empty veto rejected the 10 ft CH1 peak because a small blank-to-blank feature occurred nearby. At 20 ft, the amplitude-aware rule found strong excess power on both receivers, while the repeated-window statistical test missed its threshold. The experimental result is a **parked, scene-level measurement** from the reflector and its holder. These recordings provide no per-chirp pose joins, bearing or field-map localization.

The earlier low-mounted 10 ft target is a separate scene. Its CH1 fast and slow sawtooth residual peaks gave apparent ranges of 12.71 and 12.22 ft. The alternate empty gave 12.20 and 12.22 ft. CH2 did not independently pass both sawtooth tests. The original marker-train acquisition also showed a broad peak near apparent 29 ft during the pre-sweep RF-on interval. Neither result sets the parked triangle offset.

The frozen profile is `calibration/parked-range.json` in the current layout under `Documents/radar-field-data`. It identifies the two empty sessions, both training sessions and their source-file checksums. Its identifier is `007c1bcc974dcf622b02cf93c9d8ba2f1af6da2b458e0b142f1e73a7fa44fc1e`. The experimental rule identifier is `a318ad12be1c9dad693bfc744319b00b11f5e431d6994f8fc091b7766aaea839`.
