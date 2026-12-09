# Six placements at 14 ft forward

The first time the reflector stood 4 ft left, Field Cart estimated **17.9° left, 13 ft 10 in forward and 4 ft 6 in left**. The reported range of **14 ft 7 in** matched the nominal tape geometry to the nearest inch. At the same left mark on the second visit, it measured **13 ft 6 in** and withheld bearing.

The parked cart recorded two visits each to center, 4 ft left and 4 ft right. Each visit used 16 simultaneous two-receiver windows plus a separate 16-window waveform control. Field Cart 1.6.3 used its saved empty reference and a model frozen before these visits. Approximate tape positions supplied truth only when scoring. The side bearings on tape were 15.95°.

| Placement | App range | App bearing | App forward and sideways | Receiver phase estimate |
| --- | --- | --- | --- | --- |
| Center, first visit | 13 ft 8 in | 18.9° right | 12 ft 11 in forward, 4 ft 5 in right | 2.8° left |
| Left, first visit | 14 ft 7 in | 17.9° left | 13 ft 10 in forward, 4 ft 6 in left | 2.9° left |
| Right, first visit | 13 ft 10 in | 19.0° right | 13 ft forward, 4 ft 6 in right | 14.8° right |
| Center, repeat | 13 ft 4 in | Unresolved | Blue center marker | 3.4° left |
| Right, repeat | 14 ft 3 in | 19.0° right | 13 ft 6 in forward, 4 ft 8 in right | 10.2° right |
| Left, repeat | 13 ft 6 in | Unresolved | Blue center marker | 11.7° left |

The app returned range on all six visits. Mean absolute range error was **6.3 in**. Four visits produced a numeric bearing, with **6.7°** mean absolute error on those four. Three of six met the field target of a range within 1 ft and a bearing within 7° on the correct side or near center. The two blue marks show why the cone distinguishes assumed center from measured bearing. One was centered and one was 4 ft left.

## Other ways of calculating bearing

**Receiver phase.** A geometric calculation used receiver spacing, RF frequency, and one electrical phase offset and channel orientation derived from four earlier visits. It estimated all six bearings with **5.1°** mean absolute error. On the four visits where the app also returned a bearing, phase averaged **5.7°** error and the app averaged **6.7°**. The phase calculation’s biggest miss was the first left placement. It put that reflector only 9 in left. On five earlier placements excluded from its calibration, phase produced four angles with 5.7° mean absolute error. This experimental comparison used recorded data.

**Receiver strength.** A rule fitted on the older measurements used the ratio of the two receivers’ powers after empty-background subtraction. It produced three of six angles with 7.4° mean absolute error. Its uncertainty intervals spanned both sides on all three. Within this session, all the left-visit ratios fell below both center ratios, and both right ratios fell above them. A local interpolation fitted to the first three visits gave 1.9° left at the center repeat and 8.8° left at the left repeat. The right repeat exceeded its calibration. This was an exploratory analysis at one forward distance.

**Range from each antenna.** At this geometry the one-inch receiver spacing predicts an apparent range difference of roughly 0.14 in between channels. The spectral peak spacing in these captures was 6.10 in. Among the 16 four-window groups at the two side marks, the peak difference had the correct sign four times, the wrong sign four times and tied eight times.

**Two ranges and a measured displacement.** With 8 ft of known sideways travel between reflector marks, circle intersection can locate the two endpoints from their ranges and the direction of travel. The computation used the forward intersection and the two measured ranges. The first pair gave 21.6° left and 11.1° right. The second gave 11.5° left and 21.9° right. Mean absolute error over the four endpoint angles was 5.2°. Each pair shares the same two inputs. Using this geometry with an unknown stationary object would require ranges from two measured cart positions that can be assigned to that same object.

For the next accuracy check, keep the app and phase rules frozen. Use one privately measured mark between center and the 4 ft side marks, then repeat it after lifting and replacing the reflector. This tests whether phase can distinguish a small real offset from a centered return. Separate moving-cart and far-range trials are needed to establish accuracy during a turn or near 20 ft.

The [physical recordings and locked predictions](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-163-bearing-repeatability-data-2026-12-09) include both probe channels and their acquisition metadata.
