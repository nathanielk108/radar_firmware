# Field Cart outdoor recordings

The December 9 collection covers the current cart layout. It includes signed dual-receiver oscilloscope samples, acquisition settings, empty scenes, tape marks, native IMU data from motion and sweep sessions, and reproducible calibration and replay evidence. CH1 recorded the right receiver on J14B and CH2 the left receiver on J14A. Both probes were set to 10×. The external trigger input was unused.

## Download and verify

Download the data assets, `FIELD-README.md`, `FIELD-RELEASE.json`, `FIELD-FILES.csv`, `FIELD-SHA256SUMS.txt`, and `verify_field_release.py` from the [Field Cart 1.5.0 release](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.5.0). The manifest lists the archive containing each file. The release readme explains verification, extraction, and reconstruction of the older December 5 scope archive. That archive used a different antenna layout.

For the standalone app on the original cart, restore the current layout under `Documents/radar-field-data/cart-j14-right-left`. The Windows package and the 900 mA firmware HEX have their own `SHA256SUMS.txt` in the release.

## Measured performance

The live display estimates radial range within 20 ft. On one blind mark, the frozen estimate was 17 ft 5 in and the tape read 17 ft 10 in. Across two separate visits to a nominal 15 ft center mark, the earlier average was 14 ft 9 in. Accuracy at other placements depends on the observed peak and the matched empty calibration. The original blind capture and later angle experiments are separate sessions.

[Outdoor measurement results](../../field-cart/reports/Outdoor%20measurement%20results.md) and [bearing field check](../../field-cart/reports/Bearing%20field%20check.md) describe the raw evidence and the limitations of the angular calibration. Distances use feet and whole inches. Survey and displayed angles are positive to the right from the cart's viewpoint.
