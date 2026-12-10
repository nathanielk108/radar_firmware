# Field Cart outdoor recordings

Field Cart 1.7.1 replays the same recordings with a fit for 6–16 ft. It reports 17 positions on the 27 placements in that operating region. The other five surveyed visits were at 18 ft forward. The 48-window empty recording produced no target. [Results and tape marks](../../field-cart/reports/6%E2%80%9316%20ft%20bearing%20fit.md) · [Raw-waveform replay decisions](bearing_coverage/live-171-replay.json)

The 32-placement bearing replay tested whether Field Cart 1.7.0 could resolve angles over a wider distance range. At 18 ft forward, all five radial estimates were within 1 ft of the taped geometry. Phase identified both 6 ft sideways placements, and the array resolved an angle on the left visit. The two later 4 ft sideways placements returned range alone. [Bearing coverage study and per-visit results](bearing_coverage/README.md)

Six later placements at 14 ft forward tested repeatability at center, 4 ft left and 4 ft right. The released app supplied six ranges and four signed bearings. A receiver-phase estimate returned six angles with 5.1° mean absolute error. [Field comparison and all six positions](14ft_repeatability/README.md) · [Raw recordings](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-163-bearing-repeatability-data-2026-12-09)

Field Cart 1.6.3 incorporates all six cone visits in its 26-visit angular fit. A blue centerline marker in the live view denotes an assumed direction when the receivers supply range alone. [Refit results and example](../../field-cart/reports/Center%20assumption%20and%20model%20update.md)

The six-position cone study includes both receivers' raw windows, tape offsets, control acquisitions and locked predictions. The first two repeats were collected with version 1.6.1. Version 1.6.2 used their labeled evidence in the range- and side-dependent angular calibration and was then checked on the four new marks at 14 and 18 ft forward. It returned radial distance on all four and a position on one. [Six field readings and model comparison](cone_repeats/README.md) · [Raw data and receipts](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-cone-repeat-data-2026-12-09) · [Angular calibration](../../field-cart/reports/Angle%20response%20and%20field%20validation.md)

## Labeled mirror recordings and Field Cart 1.6.1 replay

The cart stayed parked while the operator placed the reflector 10 ft forward and 4 ft to either side of the receiver midpoint. Each placement produced 16 simultaneous two-receiver live windows and 16 separate waveform-control windows. The fit used the new left visit and the earlier revealed right visit. The operator then returned the reflector to the right mark for an independent test. The original right training recording and its pre-reveal prediction remain in the [data-only blind-trials release](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.6.0-blind-trials).

On that independent right visit, the packaged application retained 3 of 4 range groups and measured **12.08 ft** against a nominal slant range of **10.77 ft**. It reported radial range alone because the bearing evidence did not support a point. The same range rule rejected all four groups behind the earlier 1.66 ft false return at the 6 ft forward, 2 ft left mark. Each group's weaker receiver had only 3.25–5.20 dB of contrast against the matched empty scene. The rule requires at least 6 dB on both receivers and agreement within one range cell across at least three groups.

| Download | Contents | Integrity |
| --- | --- | --- |
| [field-cart-labeled-mirror-raw-r01.zip](https://github.com/nathanielk108/radar_firmware/releases/download/field-cart-v1.6.1/field-cart-labeled-mirror-raw-r01.zip) | 64 dual-receiver windows, scope settings, survey and acquisition records | [Raw file SHA-256 index](https://github.com/nathanielk108/radar_firmware/releases/download/field-cart-v1.6.1/field-cart-labeled-mirror-raw-r01.sha256.json) |
| [field-cart-labeled-mirror-evidence-r01.zip](https://github.com/nathanielk108/radar_firmware/releases/download/field-cart-v1.6.1/field-cart-labeled-mirror-evidence-r01.zip) | Frozen 15-anchor model, nine measured feature fixtures, per-group replay results, independent test and packaged executable receipt | [Evidence file SHA-256 index](https://github.com/nathanielk108/radar_firmware/releases/download/field-cart-v1.6.1/field-cart-labeled-mirror-evidence-r01.sha256.json) |

Open `REPRODUCE.md` in the evidence ZIP for the standard-library Python command to rebuild the model from the measured features. `SOURCE-REFERENCES.json` identifies the original ZIP and SHA-256 for every acquisition record and receiver file used by each fixture.

## Earlier field campaigns

The six additional parked placements at 6 ft and 18 ft forward have their own [measurement table and download instructions](range_extension/README.md).

The subsequent blind visit is bundled separately with its pre-reveal predictions, raw two-channel data and post-reveal training observation. The [combined bearing field check](../../field-cart/reports/Combined%20bearing%20field%20check.md) gives tape offsets, estimator decisions and the measured inward error. Both ZIPs and their file-level hash indexes are attached to [Field Cart 1.6.0](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.6.0).

The December 9 collection covers the current cart layout. It includes signed dual-receiver oscilloscope samples, acquisition settings, empty scenes, tape marks, native IMU data from motion and sweep sessions, and reproducible calibration and replay evidence. CH1 recorded the right receiver on J14B and CH2 the left receiver on J14A. Both probes were set to 10×. The external trigger input was unused.

## Download and verify

Download the data assets, `FIELD-README.md`, `FIELD-RELEASE.json`, `FIELD-FILES.csv`, `FIELD-SHA256SUMS.txt`, and `verify_field_release.py` from the [Field Cart 1.5.1 release](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.5.1). The manifest lists the archive containing each file. The release readme explains verification, extraction, and reconstruction of the older December 5 scope archive. That archive used a different antenna layout.

The [checked-in catalog](catalog/FIELD-README.md) contains the same manifest, per-file inventory and verification script as the release.

For the standalone app on the original cart, restore the current layout under `Documents/radar-field-data/cart-j14-right-left`. The Windows package and the 900 mA firmware HEX have their own `SHA256SUMS.txt` in the release.

## Measured performance

The live display estimates radial range within 20 ft. On one blind mark, the frozen estimate was 17 ft 5 in and the tape read 17 ft 10 in. Across two separate visits to a nominal 15 ft center mark, the earlier average was 14 ft 9 in. Accuracy at other placements depends on the observed peak and the matched empty calibration. The original blind capture and later angle experiments are separate sessions.

[Outdoor measurement results](../../field-cart/reports/Outdoor%20measurement%20results.md) and [bearing field check](../../field-cart/reports/Bearing%20field%20check.md) describe the raw evidence and the limitations of the angular calibration. Distances use feet and whole inches. Survey and displayed angles are positive to the right from the cart's viewpoint.

The [parked repeatability check](../../field-cart/reports/Parked%20repeatability%20check.md) and [two blind placements](../../field-cart/reports/Blind%20field%20predictions.md) include the point predictions, group agreement and approximate tape coordinates. Each blind recording kept its timestamped estimates before the operator revealed the position. The operator later approved those placements as training observations.

Field Cart 1.5.1 shows experimental live position after 16 usable triangle windows near the 14–16 ft surveyed arc. The approximately 10 ft and intermediate-range training data and exploratory prediction programs are in the data archives. The two blind observations provide an initial comparison across ranges. Future accuracy checks need placements held out of the updated training sets.

The latest offline candidate uses seven measured calibration points. The approximate 12 ft forward, 4 ft right placement contributes one point on the right side. After extraction, open `radar-field-data/cart-j14-right-left/calibration/bearing-training-multirange/README.md` to run `predict.py` against a new measurement feature record. The directory contains the fitted model, labeled observation, and original pre-reveal predictions.
