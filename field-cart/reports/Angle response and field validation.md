# Field Cart 1.6.2 angle response

The parked cart underestimated a reflector taped **10 ft forward and 4 ft right**. Version 1.6.1 reported **6.21° right** against **21.80° right** on the repeat visit. Version 1.6.2 reports **13.17° right** when replaying it. That visit contributed to the fit. When all visits at those tape coordinates were excluded from the response fit, the predicted angle was **7.22° right**. The full-fit improvement at this mark overstates how much new-placement accuracy the data establish.

## What the operator sees

Run estimates range from two simultaneous receiver recordings. For a single stationary reflector with enough angular evidence, the cone displays an experimental solid point and its forward and lateral offsets. An open diamond is a diagnostic group median. A range arc reports distance with unresolved direction. The unit of observation for the bearing check is a visit of sixteen windows, divided into four disjoint groups. Several groups from one hold share the same physical placement.

The angular response preserves the original sign, the central 2.5° and the limits of the surveyed sector. It varies by measured range and by side. The fit leaves the 6-foot knot and separate far-range response at unit gain. At intermediate ranges beyond the measured support of the two outer short-range marks, the app uses the earlier 13-anchor geometry. This recovered a **19.18° left** reading on the archived repeat at 14 ft forward and 5 ft left, where 1.6.1 withheld the angle. The original visit at the same nominal mark gave **16.50° left** with the new response. The tape angle was **19.65° left**.

## Retrospective checks

The input cohort contains 22 visits, including all unresolved results. After geometric routing, nine visits supplied a point estimate and two supplied only a diagnostic median. The other eleven supplied no angle for the response fit. The comparison below scores those eleven numerical observations. For each prediction, every visit at that same nominal forward/lateral mark was excluded from the response fit. The previously trained bearing geometry remained fixed. Some underlying geometry anchors came from these recordings, so this measures the added response calibration on archived evidence. Independent field validation of the complete 1.6.2 estimator remains pending.

| Response tested | Mean absolute error leaving each tape mark out |
| --- | ---: |
| Geometric routing before the magnitude correction | 3.12° |
| One pooled gain per broad operating region | 2.84° |
| Separate left/right gain per broad operating region | 2.41° |
| Released range- and side-dependent response | 2.67° |

The side-only comparison had the lowest mean error here. The released response preserves the unmeasured near-range behavior and allows the short- and middle-range corrections to differ. The comparison uses both point and diagnostic observations. A diagnostic stays labeled as such after correction.

| Archived visit | Survey angle | Before correction | Full fit | Tape mark left out | Output |
| --- | ---: | ---: | ---: | ---: | --- |
| 10 ft forward, 4 ft right, fresh repeat used in fit | +21.80° | +6.21° | +13.17° | +7.22° | Tentative point |
| 14 ft forward, 5 ft left, original | −19.65° | −15.88° | −16.50° | −15.88° | Point |
| 14 ft forward, 5 ft left, separate repeat | −19.65° | −19.18° | −19.18° | −19.18° | Tentative point |
| 15 ft forward, 5 ft right, earlier blind trial | +18.43° | +7.83° | +13.36° | +12.26° | Diagnostic diamond |

The fresh left repeat at 10 ft forward and 4 ft left had insufficient receiver contrast for a radial estimate. Its four weak groups remain in the fixture collection. It contributes no angular error observation. The independent right re-placement from the earlier mirror series retained a radial range and withheld an angle. These outcomes matter when interpreting the error table.

The calibration release includes all 22 visit fixtures, the reference outcome for every numerical visit and the full model identifier. The reproduction instructions also support an optional check of the native scope and waveform bytes for all 352 windows. [Calibration inputs and reproduction](../calibration/angle-response/README.md)
