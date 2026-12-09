# Reproduce the six-placement refit

From the `field-cart` source directory, run `py calibration/angle-response/verify_six.py`. Use `--app-source PATH` to check a separate source tree. Add `--layout PATH_TO_CART_LAYOUT` to verify the bytes from both receiver channels, scope capture metadata and programmed waveform metadata in all 416 physical windows.

The original index identifies 22 physical sessions, including cone placements 01 and 02. The extension index adds 03 through 06. Every session has four disjoint groups of four consecutive waveforms. The verifier rejects a repeated session, fixture ID or placement key. It reproduces the shipped model from all 26 visits, including the 14 without an angular output. Ten visits supplied a primary experimental point; two supplied a diagnostic median at half the weight of a point.

| Field | Released value |
| --- | --- |
| Active combined profile | `b45a402b75a936dcf6955e7e102ab307e9a61c90022382490ffaefed6b7790cc` |
| Active angular response | `25056d7dc1674033779203b3acc8f7d7b252a90966a3481c30dd71fa3fb63657` |
| Parent 1.6.2 profile | `32fef293df59e8c883f0c23b380c5aa7e7fb9e50e8576eec59d5877a02838ada` |
| Four-visit extension index | `7a77574682c9446adbad17bb03725649f46acbbd890c5897ccf12ada398d867d` |
| Poststudy fit and mark-excluded evaluation | `bab4a434df4d3cb640600e704fed6cc991b687592212269701eac033f22faa2d` |

At the right-side intermediate range nodes, the new gains are 5.0982425093 and 3.3058012726. The study changed only these two gains. Of the four later placements, only the 14 ft forward, 3 ft right visit produced an angle. Including it in training moves the reading from 18.55° to 18.36° right against a nominal 12.09° right. When that mark is excluded from training, the reading remains 18.55° right. The 14 ft left mark and both 18 ft marks still withhold bearing.

The mean absolute angular error with all visits at each nominal mark held out was 2.50° across eight distinct marks with a point. The original fitting procedure gave 2.45°. The existing conditional receiver calibration includes historical sessions from the cohort, so the exclusions test the angular magnitude fit only. The full file preserves per-visit values, all abstentions and diagnostic-only errors. [Evaluation](evaluation.json)
