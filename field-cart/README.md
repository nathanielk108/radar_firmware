# Field Cart

Field Cart is a standalone Windows x64 app for a dual-receiver FMCW radar cart. It records simultaneous signed oscilloscope traces, can record both native IMUs on the firmware's digital sweep path, and replays saved observations locally. Its live display estimates range over 0–20 ft. For a single stationary reflector, it also estimates bearing in degrees and distance forward and sideways in feet and inches. Field-fixed localization and independently validated bearing remain open for this layout.

## Use the Windows release

Extract **Field-Cart-1.6.0-Windows-x64.zip** and double-click **Launch Field Cart.cmd**. Leave the launcher beside the extracted **bin** folder. The packaged release uses its bundled Python and starts offline. A Windows VISA driver supporting the Keysight USB scope is required for physical acquisition.

Press **Run** once. The app chooses its angular calibration from the range measured by both receivers. A 13-point fit covers parts of the sector from about 6 ft outward, and a separate fit covers the far marks. The far fit takes over when all four group ranges are within its measured working interval of 16 ft 6 in to 20 ft. Coverage varies with range, target strength and bearing. At the closest distances it can be too narrow to resolve an angle.

The amber position is cart-relative. A **low-confidence angle estimate** gives the median of at least three individually usable group bearings when agreement is insufficient for a plotted point. The group spread shows how much the readings differ. One blind placement at 15 ft forward and 5 ft right gave 15 ft 10 in radial distance and a diagnostic angle of 7.8° right. The actual angle was 18.4° right. The app preserves the distinction between this numerical estimate and a qualified map position.

To score a closed physical recording offline using the same estimator, run `bin\FieldCart.exe --predict-recording "path\to\session" "new-prediction.json"`. The receipt records the first sixteen windows, signed position, diagnostic result, calibration IDs and range groups. It refuses to overwrite a previous prediction. Save it before revealing the tape measurements when evaluating a blind placement.

To verify the bundled calibration from the field data, extract the [base dataset](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.5.1) and [six-placement supplement](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-range-extension-2026-12-09) together. From this directory run `py calibration/verify_combined_profile.py "path\to\cart-j14-right-left"`. The [blind field check](reports/Combined%20bearing%20field%20check.md) records the held-out measurement and angular bias check.

For the field cart used in the release, restore the separate dataset under **Documents\radar-field-data\cart-j14-right-left**. Its **layout.json**, **calibration** directory, and individual session folders must be at this level. Select the layout matching the physical antenna arrangement. A changed cart needs its own measurements. The normal Run button activates the real radar and oscilloscope. Open recording replays a saved session folder.

See the [operator card](Outdoor%20operator%20card.html), [recording format](reports/Recording%20format.md) and [parked range measurements](reports/FIELD-MEASUREMENTS.md). [Bearing field checks](reports/Bearing%20field%20check.md) document the repeated center placement and its effect on angular qualification. The [offline validation](reports/Offline%20launch%20verification.json) identifies the exact tested binaries, network isolation and recorded-data checks.

## Run from source on Windows

Open PowerShell in the directory containing **field_cart.py**, **FieldCart.spec**, **radar** and **tests**. These commands use CPython 3.14 x64 with Tk.

```powershell
py -3.14 -m venv .venv
.\.venv\Scripts\python -m pip install -r requirements.txt
.\.venv\Scripts\python field_cart.py
```

## Build and test

```powershell
.\.venv\Scripts\python -m pip install -r requirements-build.txt
.\.venv\Scripts\python -m unittest discover -s tests -v
.\.venv\Scripts\python -m PyInstaller --noconfirm FieldCart.spec
Copy-Item -LiteralPath 'Launch Field Cart.cmd' -Destination dist
& '.\dist\Launch Field Cart.cmd' --self-test (Join-Path $PWD test-output)
& '.\dist\Launch Field Cart.cmd' --smoke (Join-Path $PWD smoke.json)
```

The spec builds **dist\bin\FieldCart.exe** and its adjacent runtime, including the operator card. The self-test writes a synthetic replay and fault-injection results under **test-output**. The smoke test opens the actual Tk interface and exits after recording its version and tab state. Carry the notices from **third-party-notices** when redistributing the bundled runtime. The published asset also includes the field reports and quick-start instructions.
