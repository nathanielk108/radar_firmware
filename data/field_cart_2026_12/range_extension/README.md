# Near and far reflector survey

One reflector was positioned at receiver height with the cart parked. Forward and sideways tape offsets refer to the midpoint between the receivers. The same field layout and reusable empty spectra were used throughout.

| Placement | Forward | Sideways | Tape range | Live range | Groups with a paired peak | Control range |
|---|---:|---|---:|---:|---:|---:|
| ext-01 | 6 ft | Centered | 6 ft | 6 ft | 4 of 4 | 6 ft |
| ext-02 | 6 ft | 2 ft left | 6 ft 4 in | 1 ft 8 in | 4 of 4 | 6 ft 3 in |
| ext-03 | 6 ft | 2 ft right | 6 ft 4 in | 6 ft 7 in | 3 of 4 | Unresolved |
| ext-04 | 18 ft | Centered | 18 ft | 18 ft 1 in | 4 of 4 | 18 ft 2 in |
| ext-05 | 18 ft | 6 ft left | 19 ft | 19 ft 6 in | 4 of 4 | 18 ft 11 in |
| ext-06 | 18 ft | 6 ft right | 19 ft | 19 ft 2 in | 4 of 4 | 18 ft 8 in |

The live range was within 1 ft of the tape on 5 of 6 placements. These were known training locations. Repeated groups at one location share the same scene.

Each placement supplied 16 simultaneous dual-channel live recordings and 16 separate control recordings. The live range averages accepted disjoint groups of four. The control range uses the four triangle windows from the separate control session. The peak detector used saved empty backgrounds and froze its range result before comparison with the tape.

At the 6 ft forward, 2 ft left mark, all four live groups selected a nearer peak. Only the left receiver reproduced a peak near the tape distance during live acquisition. Both found it in the control. The live result counts as a miss.

## Bearing

At the three near marks, the available phase averages ordered the placements from left through center to right. A separate recording at the center mark gave 19° left using phase and 13° right using the receiver strength and coherence fit. That repeat was at the same known center position. The near data therefore do not establish a dependable live bearing.

At 18 ft forward, the curve fitted to the live receiver strength and coherence gave 18.4° left, 4.2° left, and 18.4° right on separate recordings at the left, center, and right marks. The surveyed bearings were 18.4° left, 0°, and 18.4° right. The two outer predictions reached the ends of the fitted curve. The phase-only calculation missed by up to 13.7°. Each mark was occupied once, so these results only show agreement across recordings at the same placement.

In the reverse check, a curve fitted to the control recordings estimated 9° to 11° left at the 18° left mark, and 6° to 18° right at the 18° right mark. Neither sawtooth sweep independently reproduced a peak on both receivers at the expected delay at any of the far marks.

## Weak-return check

On these 24 live groups, requiring a peak at least 6 dB above the empty background on each receiver would have rejected the four false near-left ranges. All 19 groups that measured within 1 ft of the tape passed this gate. One additional group had already returned no measurement. Replaying both earlier blind visits reproduced all eight original group ranges. All eight passed the gate, with the weaker receiver at least 17.4 dB above the empty background. This threshold was examined after seeing the data and needs a fresh test before use in the live app.

## Frozen far-range predictor

The offline predictor estimates bearing from four disjoint groups and reports an angle only when at least three eligible estimates agree within 5° of their median. On the training recordings it reported 18° left at the far-left mark and 1° right at center. At the far-right mark the individual estimates spanned 10° to 18° right and the agreement rule withheld the angle. Range was still available. A new independent placement is needed to test bearing and the abstention rule.

## Recordings and verification

Each placement has an archive of both receiver channels, the separate waveform controls, frozen peak selections, and surveyed coordinates. Later revisions contain additional analysis. The campaign archive includes the acquisition index. Download the ZIPs and the matching `.sha256.json` files from the [supplemental release](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-range-extension-2026-12-09).

Keep each ZIP beside its index. To verify the archive and every member, run `py field_extension.py --verify field-extension-ext-01-r01.sha256.json` with Python 3.11 or later. Extract all revisions into the same directory as the base release. The supplemental archives have distinct file paths. The app, base recordings, calibration backgrounds, and firmware are available in [Field Cart 1.5.1](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.5.1).

The campaign archive includes the frozen experimental far-range bearing predictor in `radar-field-data/cart-j14-right-left/field-supplements/range-extension-after-blind-02/angle-features/far-predictor/`. It can be tested offline on a separate parked recording before the operator reveals the reflector coordinates.
