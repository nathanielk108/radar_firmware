# Field Cart 1.7.1 for the 6–16 ft test

Double-click **Field Cart** on the Windows desktop and press **Run**. Use the saved cart layout with CH1 on the right receiver and CH2 on the left, both probes at 10×. The cone reports forward distance, left or right offset, and angle for one stationary reflector. All distances start at the midpoint between the receivers.

The trained fit operates on **measured straight-line range**. The 6 ft boundary includes readings that round to 6 ft to the nearest inch. The original middle-range method keeps priority through its measured upper limit of about 16 ft 4 in. The range display extends to 20 ft. A blue **Center assumed** mark carries range only. Amber **Near center** means the receivers supported a centered return. An empty or stale return clears the point.

Each update starts from four groups of four simultaneous receiver windows and a paired peak above the saved empty backgrounds. At short range the app compares the electrical phase against centered field references near the measured distance. It estimates the angle on the supported side from the measured receiver response. New decisions arrive every four windows after the first sixteen. The **6–16 ft fit** row appears when the app consults the new model and it supplies the selected estimate or takes the place of an unavailable local-power reading.

## Replay on the saved reflector placements

| Tape forward | Placements | Valid ranges | Positions in 1.7.0 | Positions in 1.7.1 | Met field target in 1.7.1 |
|---|---:|---:|---:|---:|---:|
| 6 ft | 3 | 2 | 0 | 2 | 2 |
| 10 ft | 7 | 6 | 0 | 3 | 2 |
| 12 ft | 1 | 1 | 0 | 1 | 1 |
| 14 ft | 12 | 12 | 9 | 9 | 9 |
| 15 ft | 4 | 4 | 2 | 2 | 2 |

The field target is a slant-range error within 1 ft and a bearing error within 7°, with the correct side or a centered estimate for a centered target. The counts include every placement at the stated depth. An assumed center contributes no angular success. Some visits supplied training data or informed earlier model choices. This is a retrospective check of the installed method. Tomorrow's field trial will test fresh placements.

Twelve separately placed visits were excluded from the new fit. The selected rule produced a bearing on six, with six correct side or center calls and a mean absolute angle error of 4.1° on those six. Five met the joint field target. At 10 ft forward, all three numeric results were on right-hand placements. The 6 ft center and right results used those same tape marks during training.

## Angles added in 1.7.1

| Archived visit | Tape forward | Tape sideways | New estimate | Angle error |
|---|---:|---|---:|---:|
| blind-02 | 12 ft | 4 ft right | 21.8° right | 3.4° |
| cone-repeat-02 | 10 ft | 4 ft right | 12.9° right | 8.9° |
| ext-01 | 6 ft | Center | Near center | 0.0° |
| ext-03 | 6 ft | 2 ft right | 16.0° right | 2.4° |
| postext-blind-02-redo01 | 10 ft | 4 ft right | 21.8° right | 0.0° |
| short-train-right | 10 ft | 2 ft right | 17.9° right | 6.6° |

All previously resolved positions matched the 1.7.0 replay. The 48-window empty recording produced no target. The earlier 178-window operator recording provides a calibration-snapshot compatibility test. It has no surveyed positions.

## Individual placements

| Visit | Tape forward | Tape angle | Live result in replay |
|---|---:|---:|---|
| blind-01 | 10 ft | 11.3° left | Range only |
| blind-02 | 12 ft | 18.4° right | 21.8° right |
| center-repeat | 15 ft | Center | Range only |
| center | 15 ft | Center | 2.2° right |
| cone-repeat-01 | 10 ft | 21.8° left | No range |
| cone-repeat-02 | 10 ft | 21.8° right | 12.9° right |
| cone-repeat-03 | 14 ft | 12.1° left | Range only |
| cone-repeat-04 | 14 ft | 12.1° right | 18.4° right |
| ext-01 | 6 ft | Center | Near center |
| ext-02 | 6 ft | 18.4° left | No range |
| ext-03 | 6 ft | 18.4° right | 16.0° right |
| left | 14 ft | 19.7° left | 16.5° left |
| middle-01-center | 14 ft | Center | Near center |
| middle-02-left | 14 ft | 15.9° left | 17.9° left |
| middle-03-right | 14 ft | 15.9° right | 19.0° right |
| middle-04-center | 14 ft | Center | Near center |
| middle-05-right | 14 ft | 15.9° right | 19.0° right |
| middle-06-left | 14 ft | 15.9° left | Range only |
| mirror-01 | 10 ft | 21.8° left | Range only |
| mirror-02 | 10 ft | 21.8° right | Range only |
| postext-blind-01 | 15 ft | 18.4° right | 12.7° right |
| postext-blind-02-redo01 | 10 ft | 21.8° right | 21.8° right |
| repeatability-01 | 15 ft | Center | Range only |
| repeatability-02-redo | 14 ft | 19.7° left | 19.2° left |
| repeatability-03 | 14 ft | 19.7° right | Range only |
| right | 14 ft | 19.7° right | 19.6° right |
| short-train-right | 10 ft | 11.3° right | 17.9° right |
