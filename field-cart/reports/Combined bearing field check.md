# Blind reflector check with the combined bearing model

One reflector was placed at an undisclosed position. The cart recorded both receivers simultaneously for 16 live triangle windows and 16 separate waveform controls. The four live groups used separate windows. The operator supplied the tape coordinates after the prediction was saved.

| Quantity | Radar estimate | Tape geometry |
|---|---:|---:|
| Straight-line distance | 15 ft 10 in | 15 ft 10 in |
| Angle from straight ahead | 7.8° right | 18.4° right |
| Forward distance | 15 ft 8 in | 15 ft |
| Sideways distance | 2 ft 2 in right | 5 ft right |

The app withheld a plotted position. The numerical diagnostic used the median of three eligible groups, which gave 8.8° left, 7.8° right and 11.2° right. The fourth group fit more than one bearing. The four range estimates spanned 15 ft 8 in to 16 ft 2 in.

## Inward angular error

The three blind numerical angle estimates so far have all landed closer to straight ahead than the surveyed reflector. Scaling the third angle using only the first two errors gave 13.8° right. The three estimates used different methods. In a broader check that held out each of five earlier placements in turn, scaling increased the mean absolute angular error from 3.65° to 5.07°. The live estimator therefore keeps the measured scale. The new labeled measurement is saved for future fitting. Its original blind result is retained separately.

## Replaying this measurement

The Windows app and source use the same predictor for live range windows and saved sessions. The packaged executable reproduced the blind diagnostic at 7.8304° right. The frozen combined profile is `5f3722b80d6b9e9eecd25c907c5e471455ca073f3bfdfcfe58c2343825d1af78`. The raw session, original predictions and post-reveal analysis are preserved separately in the [Field Cart 1.6.0 release](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.6.0).
