# Field Cart outdoor recordings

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
