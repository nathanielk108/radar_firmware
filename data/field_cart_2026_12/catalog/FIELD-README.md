# Field recording archive

The December 9 collection covers the cart layout named `cart-j14-right-left`, the initial interface check, and the field analysis files. Each `field-20261209-*.zip` is an independent ZIP archive. Extract these into the same directory to reconstruct the `radar-field-data`, `derived`, and `provenance` trees. Session subdirectories preserve the scope codes, voltage preambles, calibrated voltage arrays where recorded, MCU marker and IMU timestamps, operating settings, calibration snapshots, and fit and replay results. Partial acquisitions and failed checks remain identifiable from their metadata.

**Start with `FIELD-RELEASE.json`** for the session list, file and byte totals, historical ZIP identity and archive names. `FIELD-FILES.csv` maps each extracted path to its containing archive, original length and SHA-256. Use `FIELD-SHA256SUMS.txt` to verify the downloaded assets. `HISTORICAL-FILES.csv` lists every member of the older collection with its verified original SHA-256.

## Independent verification

Extract the December 9 ZIPs in their numbered order as listed in `FIELD-RELEASE.json`. Group 09 contains subsequent blind field trials and their score-before-reveal records. If a note, report or status file was updated, the earlier archive retains its original bytes and the later archive supplies the updated version at the same relative path. Allow those files to be overwritten when extracting in order. The `current` column in `FIELD-FILES.csv` identifies the version present at the final census.

Download all field assets into one folder. From that folder run:

```console
python verify_field_release.py .
```

The standard-library verifier checks every asset and every extracted December 9 member in memory. It also hashes the historical parts in sequence to verify their combined bytes against the original ZIP. To write that original archive to a new file, run:

```console
python verify_field_release.py . --join-historical Radar-field-all-oscilloscope-data.zip
```

Each `field-historical-20261205.zip.partNNN` is a consecutive piece of the exact original collection. Reassemble in ascending part number. The original ZIP contains 2,159 paired scope acquisitions in 13 series and its own checksums, scope metadata, and acquisition table. Its earlier antenna setup and earlier trigger protocol apply only to that collection. All December 9 fits and validation use the current layout’s recordings.

## Reading the data

The December 9 physical source tree is preserved byte for byte. Device serial identifiers and original source paths in the acquisition metadata support traceability. The physical cart tests include empty checks, multiple target placements, signal and timing diagnostics, cart turns, comparison batches, parked range trials, and angular checks. The scope's raw channel data and preambles provide primary waveform evidence. Scope trigger and ramp matching support differs between sessions. Recorded targets combine the reflector and any holder or support present in that session. Assessment of bearing, RF timing and map coverage is given in the field reports. Retain the explicit validity and uncertainty fields when replaying.

`derived/reports` contains operator-facing field reports and plotted exports. `derived/work` holds the recorded notes, protocols, predictions, profiles, comparisons, numerical results, and intermediate physical analysis arrays. These sources also include independent negative controls. `provenance` supplies the earlier marker-plus-IMU bench recording, December 5 operator sequence notes, and the prior Git firmware data collection index. The older cable, courtyard, NI and RF laboratory datasets already tracked in that repository remain available at the commit recorded in the index.

The release omits duplicate standalone application bundles, development environments, disposable synthetic replay fixtures, and hardware-unrelated machine settings. Physical calibration snapshots inside individual sessions are preserved even when their bytes match other sessions.
