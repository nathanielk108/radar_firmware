# Parked reflector repeat measurements

Each row reports a separate outdoor placement. The tape offsets are measured from the receiver midpoint. Field Cart selects paired peaks using the saved empty-background profile. A dash means the app withheld that measurement. Select a visit to inspect all four receiver groups.

| Visit | App version | Operator placement | Range groups used | Radar range | Radar angle | Radar forward | Radar lateral |
|---|---|---|---:|---:|---:|---:|---:|
| [cone-repeat-01](cone-repeat-01-prediction.json) | 1.6.1 | 10 ft forward, 4 ft left | 0/4 | — | — | — | — |
| [cone-repeat-02](cone-repeat-02-prediction.json) | 1.6.1 | 10 ft forward, 4 ft right | 4/4 | 10 ft 7 in | 6.2° right | 10 ft 6 in | 1 ft 2 in right |
| [cone-repeat-03](cone-repeat-03-prediction.json) | 1.6.2 | 14 ft forward, 3 ft left | 3/4 | 14 ft 3 in | — | — | — |
| [cone-repeat-04](cone-repeat-04-prediction.json) | 1.6.2 | 14 ft forward, 3 ft right | 4/4 | 14 ft 7 in | 18.6° right | 13 ft 10 in | 4 ft 8 in right |
| [cone-repeat-05](cone-repeat-05-prediction.json) | 1.6.2 | 18 ft forward, 4 ft left | 4/4 | 18 ft 6 in | — | — | — |
| [cone-repeat-06](cone-repeat-06-prediction.json) | 1.6.2 | 18 ft forward, 4 ft right | 4/4 | 18 ft 1 in | — | — | — |

## Fresh checks with the range- and side-dependent model

The fixed 1.6.2 model gave a radial distance on 4 of 4 visits and a position on 1 of 4. The first two rows were collected with 1.6.1 before fitting the updated response.

The largest radial error on the fresh readings was 5 in, rounded to the nearest inch against the approximate tape geometry.

At 14 ft forward and 3 ft right, the angular error was 6.5° and the lateral error was 1 ft 8 in.

## Angular model decision

Of the four fresh placements, 1 supplied a numerical angle for refitting the independent left and right responses. The trial refit produced 10 positions in 26 visits. Mean absolute angular error on emitted positions went from 2.45° to 2.50° when each tape location was held out and each distinct location counted equally. Field Cart 1.6.2 remains installed.

Replaying the 14 ft forward, 3 ft right recording with 1.6.1 gave 16.0° right. The 1.6.2 result was 18.6° right, against the surveyed 12.1°. On the matching left visit, three range-supported groups individually indicated right. The app withheld the angle. At the two 18 ft placements all four range groups passed, and the far-range receiver responses fell outside the calibrated angular curve.

[Original waveforms and archived comparisons](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-cone-repeat-data-2026-12-09) · [Field Cart 1.6.2 for Windows](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.6.2)
