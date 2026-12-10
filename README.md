# RADAR firmware

## Field Cart for Windows

[Field Cart source and build instructions](field-cart/README.md) cover the standalone radar display, live range acquisition, and offline replay.
Field Cart 1.7.1 adds a 6–16 ft bearing fit trained on the cart's saved recordings. The live cone uses signed receiver phase and measured array response to report angle, forward distance and lateral offset. A blue center marker denotes a range-only result. [Download the Windows app](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.7.1) · [Field results by distance](field-cart/reports/6%E2%80%9316%20ft%20bearing%20fit.md)

The earlier mirror recordings and the matching 900 mA firmware image are available separately. [Mirror recordings](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.6.1) · [Firmware and base field recordings](https://github.com/nathanielk108/radar_firmware/releases/tag/field-cart-v1.5.1)
The [December field collection](data/field_cart_2026_12/README.md) describes the antenna layout and measurement results.

Bare-metal STM32H743 firmware using CMSIS, CMSIS-DSP, STM32CubeH7, TinyUSB CDC,
and FatFs.

## Startup

1. Inhibit charging, hold the display in reset with its backlight off, and
   disable the RF rails while the MCU clock, SysTick, MPU and caches start.
2. Start the shared microsecond clock on TIM5, configure the BQ25883, and
   mount a preformatted microSD card if present at boot.
3. On qualified USB input, sample the USB-C current advertisement before
   enabling the RF load. The default build limits charger input to 500 mA
   on every source. Battery-only startup skips this wait. Try the RF board's
   5 V rail, then its 15 V rail. After the rails settle,
   put the ADF4158 in software power-down. Configure the AD4683 for two-wire
   output with its external 3.3 V reference, then initialize its timer and DMA.
   Set the VGA DAC to 2.5 V on success. If ADC initialization fails, turn off
   both RF rails and continue in digital-only mode.
4. Start the ISM330IS and BMI323 motion streams.
5. Start USB CDC when the charger qualifies the input or a fresh BQ25883
   measurement confirms at least 4.0 V on the connector. The PCB's PA9
   divider produces about 1.6 V at 5 V input. Firmware also samples both
   USB-C CC pins to recognize unplugging while the battery powers the board.
   Open the native USB port to read the queued boot status messages.

`firmware_init()` and `firmware_poll()` handle board startup and foreground
services. Application code can use the drivers through the public `services`
headers. The LCD boots with reset asserted and its backlight off. Explicitly
enable it only when a panel is fitted. The two IMU samples use sensor-native
axes pending physical verification of their orientation on the assembled PCB.

## Console and SD recording

Open the digital board's native USB CDC port. Send `help` followed by Enter.
The `c` single-chirp shortcut works without Enter.

| Command | Behavior |
| --- | --- |
| `status`, `power`, `imu [1\|2]` | Read subsystem, USB-C/charger, and motion diagnostics. |
| `power adc` | Read the latest BQ25883 snapshot. `ibus_ma` is USB input current and `ichg_ma` is battery charge current. `iindpm=1` means input current limiting, `vindpm=1` means input voltage limiting, and `thermal=1` means thermal regulation at the sample time. |
| `rails [5v\|on\|off]` | Read regulator enable states, enable just 5 V or both regulators for bench testing, or shut down both and disable the LCD and RF services. |
| `rf on`, `rf off`, `g [mV]` | Probe or disable the RF board and configure IF gain. |
| `pll help`, `pll status` | List waveform commands or show the saved settings and playback state. |
| `pll cw [Hz]`, `pll saw`, `pll triangle`, `pll single-saw`, `pll single`, `pll fsk`, `pll psk` | Configure a waveform while playback is stopped. See the examples below. |
| `pll start`, `pll stop` | Start or stop playback of the saved waveform. `pll off` also stops playback. |
| `c` | Send one chirp as USB CSV. Also queue the raw capture if SD is mounted. |
| `save [chirps [interval_us]]` | Save one complete capture to SD. Train limits are 2–64 chirps at intervals of 500–10000 µs. The default interval is 1000 µs. |
| `run <tag> <captures> [chirps [interval_us [gap_ms]]]` | Record a named sequence of FMCW captures to SD. Use `run status` to check progress and `run stop` to stop. |
| `run-usb <tag> <captures> [chirps [interval_us [gap_ms]]]` | Stream full frames to the host collector over native USB. Defaults to 64 chirps at 781 µs spacing. |
| `scope-sweep <chirps> <interval_us>` | Run a finite chirp train for an external oscilloscope and stream both IMUs and the hardware trigger timestamps over USB. |
| `imu-usb <duration_ms>` | Stream both IMUs over USB for the requested duration, with RF idle. Use `scope-sweep stop` to end either recording early. |
| `live start`, `live status`, `live stop` | Run the range display and optionally export raw, FFT and distance records. Use `live help` for options. |
| `sd mount`, `sd test`, `sd eject` | Mount an existing FAT volume, write and read back a new scratch file, or flush and unmount. |
| `test dsp`, `test adc`, `test stream` | Check the CMSIS-DSP real FFT, a finite ADC-only DMA capture, or one second of continuous ADC DMA with USB and charger tasks active. |
| `test lcd`, `bl [0–100]`, `lcd off` | Draw solid RGB565 bars, read or set the backlight PWM duty in percent, or disable the panel. |
| `echo <text>` | Check the CDC receive and transmit paths. |

`test fault` deliberately triggers a UsageFault in Debug builds. Run it with a
debugger attached. `sd test` creates an `SDTESTnn.DAT` scratch file without
overwriting existing files. Use a preformatted FAT16/FAT32 card. If the card
was inserted after boot, run `sd mount`.

Diagnostics append to `DIAG.LOG`. Successful captures are saved as separate
`Cnnnnnnn.BIN` files with both channels, every retained sample, gain, programmed
sweep, and timing metadata. The foreground copies completed DMA views into a
four-capture queue. Run `recording_task()` after time-critical work. It writes
only while capture is idle. SDMMC1 uses internal DMA with a private cache-managed
AXI SRAM buffer. Card and FatFs waits still occupy the foreground during each
file write. `status` reports pending captures, losses, write errors, and the
last completed filename. Use `sd eject` before removing the card.

Convert the complete file on a host, or extract one chirp for the existing
range and spectrum tools.

```sh
python scripts/read_radar_capture.py C0000000.BIN --output train.csv
python scripts/read_radar_capture.py C0000000.BIN --chirp 0 --output chirp.csv
python scripts/plot_chirp_spectrum.py chirp.csv
```

## Live range display

With the RF board and LCD fitted, send `live start` over the USB console.
The default uses channel A and maps 1 m to the bottom row and 10 m to the
top row. A white line follows the strongest qualifying return. An empty screen
means there is no current, qualifying estimate. The app aims for one chirp
every 100 ms. It clears a stale line after 500 ms when foreground service
resumes. Use `live status` for validity, range, calibration progress, export
counts and errors. Use `live stop` to finish the session before changing gain
or starting a characterization run.

```text
live start a near=1 far=10 calibrate usb=distance sd=raw,fft,distance
live status
live stop
```

Choose `a` or `b` for range processing. Raw exports contain both signed ADC
channels. Each destination accepts `none` or a comma-separated selection of
`raw,fft,distance`. Both default to `none`. Mount the card before requesting
SD output. Add `headless` to skip LCD initialization and drawing. A display-only or SD-only
session continues when the USB terminal disconnects.

The processor removes the chirp mean, applies a Hann window and computes a
128-point real FFT. The 65 exported bins run from DC to Nyquist in dBFS.
Distance uses the interpolated peak frequency and the programmed sweep slope.
At the current 400 kS/s the FFT bins are 3.125 kHz apart, about 0.76 m in range.
Detection requires a local peak inside the distance gate that clears both a
level threshold and a local background threshold. For optional empty-scene
calibration, keep the scene empty for the first 32 chirps (about 3.2 s at the
nominal cadence). Those chirps still produce samples and spectra and report an
invalid distance. The application uses that session's per-bin background for
the remaining chirps. Check performance at a known distance on the fitted
receiver. In a replay of the archived channel-A 10 ft courtyard run, after
calibration with the first chirp from each of 32 empty-scene captures, only
6 of 6,400 chirps yielded an estimate within one FFT bin of 10 ft. Weak
returns can leave the screen blank, and bright clutter can qualify inside the gate.

### Collecting live data

Close the terminal before opening the USB collector. The first command below
collects 100 frames on the PC and records all three products on a mounted card.
The second converts the card's derived log to CSV.

```sh
python scripts/range_data.py capture COM13 -n 100 --usb raw,fft,distance --sd raw,fft,distance -o live-test
python scripts/range_data.py decode L0000000.RNG -o live-sd.csv
```

Use the actual port and the SD log name reported by `live status`.
The PC collector writes `frames.csv` and a standard `Cnnnnnnn.BIN` for
each requested raw frame. SD writes raw captures in the same RDR1 format.
Selecting FFT or distance on SD creates one `Lnnnnnnn.RNG` log per session.
Each derived record identifies the capture sequence, first-sample timestamp,
receiver and sweep. When raw is also written to the card, the record names its
raw file. Read `distance_m` only for rows with `valid=1`.

The foreground controller processes and exports a completed chirp before
rearming DMA. Slow transfers can increase the interval between samples.
A requested output failure ends the session and is visible in `live status`.
Stopping lets a completed frame finish its pending transfers.

For standalone operation on a board with a fitted LCD, configure a separate
build with `cmake --preset Debug -B build/live-display -DRADAR_LIVE_DISPLAY_AT_BOOT=ON`
and build with `cmake --build build/live-display`. That image starts the default
display after board initialization and works on battery with USB disconnected.
The ordinary Debug preset keeps LCD enable under console control.

## FMCW characterization runs

Mount the card with `sd mount` and check that `status` shows `radar=1` and
`sd_mounted=1`. Set the IF gain with `g` before each run. For example, collect
100 single chirps with no reflector, then repeat with one reflector at 15 ft
without moving the radar. Collect 64-chirp trains as a separate run.

```text
g 2200
run empty 100
run target15ft 100
run train15ft 32 64 781
run status
```

Wait for each run to finish before starting the next. A run accepts 1–1000
captures with a 1–16 character tag using letters, digits, underscores, and
hyphens. Each SD capture defaults to one chirp. For SD trains, the default chirp
interval is 1000 µs. Use interval 0 when specifying a gap for single chirps,
for example `run target15ft 100 1 0 50`. The optional gap is 0–60000 ms after
each write. The PLL stays powered at the start frequency between captures in
the same run. Time spent writing data and waiting for the gap counts toward
the 20 ms settling interval before the next capture.

`run status` shows the manifest filename and completed count. The run
continues after USB disconnect. `run stop` cancels the in-flight capture
and preserves the completed ones. Use `sd eject` after the run finishes.

Each `Rnnnnnnn.CSV` manifest records the tag, run settings, saved filenames,
capture sequence, and nominal first-sample timestamps. Timestamps are local
microseconds and wrap after about 72 minutes. Keep the manifest and its
`Cnnnnnnn.BIN` files together. The binaries contain both signed ADC channels
for every retained sample, including quiet captures. The run contains FMCW
data only. Hardware spacing is defined within each train.

```sh
python scripts/read_radar_capture.py --manifest R0000000.CSV --output target15ft
python scripts/read_radar_capture.py --manifest R0000001.CSV --chirp 0 --output first_chirps
```

Use the filename reported by the console and a new output directory. The
export validates each indexed binary and preserves the manifest. Full trains
export with a chirp index. `--chirp 0` exports the first chirp from each
capture in the format used by `chirp_range.py` and `plot_chirp_spectrum.py`.
After an interruption, the exporter reports the run status and recovers
complete manifest rows. If SD fails between saving a binary and updating
the manifest, decode any complete unindexed binary by filename.

The application lives in `src/app/radar_run.c` and uses the foreground chirp
and storage services. It waits for the SD result before rearming the ADC.
The recorder packs the borrowed DMA view into its existing staging buffer
for a contiguous write and returns the filename after close.

### Recording a run over USB

Connect the RF board and the digital board's native USB console. Close any
serial terminal before running the collector. Install `pyserial` if needed,
substitute the port Windows assigned, and choose a new output directory.

```sh
python -m pip install pyserial
python scripts/capture_radar_usb.py COM13 train15ft -n 20 -o data/usb-train15ft
python scripts/capture_radar_usb.py COM13 singles -n 10 --chirps 1 -o data/usb-singles
python scripts/read_radar_capture.py --manifest data/usb-train15ft/R0000000.CSV --output data/usb-train15ft-csv
```

The first capture command saves 20 full frames. Each frame contains 64 chirps
at 781 µs spacing, with 128 signed samples per channel per chirp. Each RDR1
file is 32,824 bytes including its 56-byte header. The train occupies 49.984 ms.
Use `--chirps` and `--interval-us` to override the frame settings.

The collector sends `run-usb` and writes the standard manifest and binary
captures to the PC. The firmware queues each finished frame before arming
the next one. USB transfer time can change the gap between captures. Timing
within each train still comes from the radar hardware timers. Closing the port
stops the USB run, and the collector keeps each complete capture it verified.
The `c` shortcut provides human-readable CSV for a single chirp.

Both the Python collector and the Windows PowerShell field collector save
firmware acquisition errors in `capture_error.txt` beside the manifest and
print the reason. With older firmware they request `run status` on the same
connection after a `capture_error` footer. If that query fails, send
`run status` from the USB console before another run or a reset.

For a kit already extracted from `Radar_COM5_Three_Hour_Field_Manual_Feet.pdf`,
update its USB collector from the repository root. This puts the updated
script where the manual's field cards and diagnostic commands load it.

```powershell
Copy-Item -LiteralPath .\scripts\field_campaign\Capture-RadarUsbNative.ps1 -Destination .\Radar_COM5_3Hour_Feet\scripts\field_campaign\Capture-RadarUsbNative.ps1
```

## USB-C charging

ADC1 reads CC1 on PF12 and CC2 on PF11 against the board's 3.3 V reference.
The default charger input limit is 500 mA, including on a source advertising
3 A. The console reports both `advertised_ma` and the verified
`input_limit_ma`. Configure CMake with `-DUSB_CHARGE_MAX_INPUT_MA=900` for a
900 mA USB input ceiling. On a 1.5 A or 3 A USB-C advertisement this build
sets a 900 mA limit. A configured default-current USB source gets 500 mA.
The other supported ceilings are 1500 and 3000 mA. Hardware ILIM remains enabled.
The Dantona L74A34-2-1-2W is a 7.4 V, 3400 mAh, 2S Li-ion pack. The charger
uses an 8.2 V ceiling, a 1.0 A nominal fast-charge target and 50 mA precharge
and termination settings. The 1.0 A target is the lower charger rating in
Dantona's 7.4 V pack-family catalog. USB input headroom and the system load
determine the actual battery current. [Dantona pack and charger catalog](https://www.farnell.com/datasheets/3759304.pdf)

The J4 pack thermistor feeds the BQ25883's JEITA protection. Cool charging
is limited to 20% of the current setting, and warm, hot and cold charging
are suspended. Charge termination and the 12-hour safety timer are enabled.
The charger also reduces current at its 80 °C die-temperature setting.
[BQ25883 datasheet](https://www.ti.com/lit/ds/symlink/bq25883.pdf)

Charging starts only after a fresh loaded BAT-pin measurement confirms a
plausible pack voltage with the J4 thermistor connected. The charger uses its
internal discharge load briefly while CE is inhibited to distinguish the pack
from the BAT-pin capacitor. During charging, firmware watches VBAT, the
thermistor, and charger status. A completed charge is rechecked before recharge
at 8.0 V. A missing or unconfirmed pack keeps charging inhibited while USB
continues to power the system.

On a battery-powered board, the native console remains accessible when VBUS
is present and the charger goes into high impedance. In `power`, `vbus`
reports connector power and `charger_pg` reports the charger's qualified
input. Each charger ADC scan has a 450 ms deadline. During charging, the next
valid result must arrive within 500 ms of the previous result. A timeout
inhibits charging until a fresh loaded measurement confirms the pack again.
The `adc_timeouts` and `charge_starts` counters accumulate from boot. In
`power adc`, `age_ms` is measured from the start of the scan.

Default-current sources enable charging after USB configuration and pause
during USB suspend. Explicit 1.5 A and 3 A sources can charge without a data
connection. In the 500 mA build, a configured, unsuspended host can also
authorize charging when the CC reading is unavailable or ambiguous. Without
either source of authorization, firmware inhibits charging. The BQ25883
system power path remains available with charging inhibited.
The firmware reads the 5 V advertisement without negotiating USB-PD.

## LCD bench power

`test lcd` requests the shared 5 V backlight supply and works with the RF board
disconnected. `bl 40` sets TIM4 CH1 on PD12 to 40% duty at 20 kHz. `bl` reads
the setting, and 0% turns the backlight off. The setting lasts until reset.
`lcd off` releases the LCD's 5 V request. An RF or manual request can keep the
regulator enabled. `rails 5v` and `rails on` assert regulator enables without
probing the RF board. `rails off` disables the panel and both regulator
enables. The reported enable states reflect GPIO commands.
The connector drawings label the high-voltage supply on power contact P3
as +14 V. The firmware calls its enable `15v_en`. P2 carries the nominal
+5 V rail and P4 is ground. Use the voltages measured at the connector
when correlating power disturbances with a capture.

## IF gain

PA4 (DAC1 channel 1) sets the nominal IF gain voltage. Send `g 2500` followed
by Enter over USB CDC to set the nominal DAC output in millivolts, or send
`g` followed by Enter to read the current setting. The buffered DAC accepts
200 to 3100 mV with the board's nominal 3.3 V reference. Adjust gain between
captures. Each capture records the setting as `gain_mv` in its CSV metadata.

The AD8337 gain is set relative to its VCOM pin. With VCOM at 2.5 V, a
1900 to 3100 mV DAC sweep covers the most linear part of the gain curve.
[AD8337 datasheet](https://www.analog.com/media/en/technical-documentation/data-sheets/AD8337.pdf)

### Rev 1 RF board checks for weak or missing returns

The Rev 1 RF Gerbers show series headers in the IF, gain and bias paths.
With power off and external test sources disconnected, check continuity
across the listed headers in the assembled configuration. Channel letters
below follow the ADC file format. The mixer suffixes cross over on this board.

| Captured channel | Mixer IF to VGA | VGA output to ADC driver | Driver to ADC positive input | VGA gain control |
| --- | --- | --- | --- | --- |
| A | J14B to IC3 | J7 | J8 to IC2 pin 8 | J9 to IC3 pin 7 |
| B | J14A to IC5 | J11 | J10 to IC2 pin 6 | J12 to IC5 pin 7 |

The Rev 1 layout specifies 50 Ω at R9 and R16, from each mixer IF node
to the common 2.5 V bias. The later schematic and procurement BOM specify
10 kΩ at those same locations. Verify the fitted parts on both channels
before using mixer data-sheet conversion loss to interpret ADC counts.
The October 4 schematic PDF also labels R13/R20 and C13/C20 as 10 kΩ and
100 nF. The later source, layout and BOM agree on 453 Ω and 1 nF there.
Those pairs give nominal unloaded RC corners of 159 Hz and 351 kHz,
respectively. An equal-level IF sweep from J14 through J8 or J10 can
resolve the difference on an assembled unit. Keep the IF bias in place.

A `radar=1` status means the ADC configuration and firmware acquisition
setup succeeded. On the powered board, check IC2 pins 5 and 7 (the two
negative inputs) against the measured REFIO voltage on pin 11. Both use the
J5 bias link and must sit within 75 mV of half of REFIO. At REFIO = 3.30 V
that is 1.575 to 1.725 V. [AD4683 datasheet](https://www.analog.com/media/en/technical-documentation/data-sheets/ad4682-ad4683.pdf)

To test the ADC independently of the RF chain, power down and open J8 to
isolate channel A from its driver. With the board powered again and J5 bias
verified, feed a 9.99 kHz sine into the ADC side of J8, referenced to board
ground. Set its midpoint to the measured ADC bias and use a scope to verify
50 mV peak-to-peak at the ADC pin. With a 3.30 V reference this corresponds
to about 990 ADC codes peak-to-peak. A capture should show this tone on A at
an apparent 8 ft with the default chirp profile. Repeat separately at J10
for B. Power down before restoring the shunts for a reflector measurement.

Send `g 2100`, then `g 2900`, and measure IC3 and IC5 pin 7 at each
setting. Both should move from about 2.1 V to 2.9 V. The firmware reads
back its DAC code. The two gain inputs have separate contacts on J2 and
separate links J9 and J12. Also check their shared VCOM bias on pin 2
through J6. Restore the field setting with `g 2500`.

On this RF revision, pin 5 of IC6A/B and IC8A/B (QPL9504) connects to the
ground plane. Pin 5 enables the amplifier at 0 to 0.63 V and shuts it down
at 1.17 V or higher. If an amplifier shows loss when powered, check its
pin-5 voltage, drain supply and bias current at the board.
[QPL9504 datasheet, page 2](https://mm.digikey.com/Volume0/opasdata/d220001/medias/docus/6296/QPL9504TR7.pdf)

## Single chirp range check

SPI5 drives the ADC clock and receives channel A. SPI4 receives channel B as a
hardware-NSS slave. PF6 is GPIO chip select during ADC configuration and
TIM16_CH1 chip select during capture. DMA2 stream 0 writes one 16-bit
command to SPI5 at the TIM16_CH1 compare, which also drives CS low. At
400 kSPS, CS is high for 1.6 µs and low for 0.9 µs. SPI5 runs at 30 MHz.

Send lowercase `c` over the digital board's native USB CDC port to capture one
chirp. The firmware sends a metadata line followed by 128 rows of signed ADC
codes. Save the terminal output as `capture.csv`. Run
`python scripts/chirp_range.py capture.csv --channel b --peaks 5` to compare
the main beat peaks and their levels on channel B. With no options, the tool
reports the strongest peak on each channel. For a range check, keep the radar
fixed and repeat captures with the reflector in place and removed. Check that a
peak near the expected frequency appears with the reflector and moves with it.

Run `python scripts/plot_chirp_spectrum.py` to plot channel B from the three
outdoor captures together. The script uses NumPy and Matplotlib. Pass CSV paths
to compare other captures, and use `--output spectrum.png` to save the plot.

For a CSV log containing several single-chirp shots, add `--shot 2` to either
Python tool to select the second shot. To compare entire binary runs, install
NumPy and pass the measured reflector distance and the two raw RDR1 manifests.
This example uses the archived 15 ft target and the initial empty run.

```powershell
python scripts/compare_radar_runs.py --empty data/nathaniel_house/nathaniel/R0000002.CSV --target data/nathaniel_house/nathaniel/R0000006.CSV --range-ft 15
```

For a fresh 8 ft check on Windows, run the following from the repository root.
The script identifies the connected radar COM port and prompts for empty,
reflector, then empty. It saves three raw runs in a new folder under `data` and
compares both backgrounds when Python with NumPy is available.

```powershell
.\scripts\field_campaign\Test-RadarAt8Ft.ps1
```

The comparison uses the recorded waveform and samples from both receivers.
It reports the median chirp power at the exact predicted beat, its change
relative to empty, and the strongest non-DC FFT bin in each scene. Quiet chirps
are included. An interrupted manifest contributes its indexed captures and the
output identifies the short run. For this data set, repeat with the ending
empty run `data/nathaniel_house/nathaniel/R0000009.CSV` to check for background drift.

Add `--high-rms-codes 1000` to report how many chirps exceed 1,000
mean-removed RMS ADC counts on both receivers and how many form a
consecutive burst starting at chirp 1. The median still includes every
chirp. In the archived 15 ft train (`data/nathaniel_house/nathaniel/R0000010.CSV`), 418
of 1,280 chirps exceed this example threshold on both channels. All 418
occur in prefixes of 14 of the 20 captures. The threshold describes
these recordings. A strong injected tone can also exceed it.

The ADF4158 uses TXDATA as its external step clock. After the initial 20 ms
settling interval, TIM2_CH1 on PA0 sends 254 rising edges at 800 kHz per sweep.
The programmed increment is approximately 767,707.825 Hz, sweeping from
5.705 GHz to 5.899998 GHz. TIM2_CH4 starts the ADC timer through DMA. For a
train, a separate TXDATA edge resets the sawtooth after the ADC readout. The
final timer interval stops in hardware.

The 128 retained conversions span 127 sample intervals, or 317.5 µs at
400 kSPS. The first conversion falls nominally 625 ns before the first step
and the last 625 ns after the last step. Each SPI transaction returns the
previous conversion. A single chirp uses 129 SPI frames. A train uses 144
per chirp to keep each DMA view aligned. USB and SD export the 128 valid
samples from each channel in acquisition order.

The programmed slope is 0.614166 MHz/µs and the ideal range resolution is
0.769 m for the 194.998 MHz sweep. A stationary reflector at 20 m corresponds
to a beat near 81.9 kHz. Scope TXDATA, PF6 and
SCLK together to measure the DMA start delay and ADC framing. Measure PLL
settling and RF tracking to establish the effective slope and sampled
bandwidth before interpreting a target measurement.

### Trigger the oscilloscope on the IF

Connect the scope trigger to digital **J1 pin 6** (PB3) and its ground to
**J1 pin 5**. Select a rising edge, DC coupling, high impedance (1 MΩ)
and a threshold of about 1.5 V. Probe the ADC side of RF **J8** for IF A
or **J10** for IF B with a 10× probe and a short ground connection. Leave
the signal shunts in place.

During ordinary repeating `pll saw` playback, J1 pin 6 is idle low and
pulses high on the final frequency step of every sweep. The next TXDATA
edge resets the sawtooth to its starting frequency and clears the marker.
With the 120-step, 240 µs saw and 50 µs delay below, expect a 2 µs pulse
every **292 µs** (240 µs sweep + 2 µs reset interval + 50 µs extra dwell).
Allow 250 µs of pretrigger to see the sweep and 55 µs after the trigger
to see the reset and dwell. `pll stop` returns pin 6 low.

For an ADC capture (`c` or a train such as `save 64 781`), the same pin
rises at the falling edge of the final TXDATA step pulse, 625 ns after the
final frequency step in the default capture profile.

### Record a sweep with an external oscilloscope

Use the USB logging build for the J1 pin 6 trigger. Arm the oscilloscope
before issuing the command. For example, select segmented acquisition with
32 segments and trigger on the rising edge of J1 pin 6. Keep at least 320 µs
of pretrigger in every segment to see the full programmed ramp. Connect the
scope signal channel to the IF test point used in your setup.

From the firmware checkout, run the collector on the radar's native USB port.
The first example records two seconds of motion with RF idle. The second
starts 32 chirps at 20 ms intervals and records motion throughout the train.
Choose a fresh output directory for each recording.

```sh
python scripts/capture_scope_imu.py COM4 --imu-only 2000 -o motion-check
python scripts/capture_scope_imu.py COM4 --chirps 32 --interval-us 20000 -o sweep-01
```

On Windows, `py -3` can be used in place of `python`. The collector uses
pySerial. It writes both sensors' native accelerometer and gyro counts,
data-ready sequence numbers and microsecond timestamps to `imu.csv`.
`scope_markers.csv` holds the numbered chirp markers. `session.json` records
the waveform, scale factors, completion status and loss counters. Check each
sensor's missed samples, overruns and I/O errors before using the recording
for motion estimation.

Save the oscilloscope's IF waveform separately. Match the first recorded J1
pulse to scope segment 1 and check the segment count and spacing before
pairing later segments. Each marker records the same timer compare that drives
J1 pin 6 at the **end** of the ramp. DMA reads the MCU's microsecond clock
at that event, subject to bus latency. The IMU data-ready interrupts use the
same clock, which wraps every 2³² µs. Use unsigned timestamp differences
within a run. The scope-sweep command uses the PLL and trigger timer without
starting the AD4683 acquisition.

### Program a bench waveform over USB

This sequence configures a sawtooth, starts it, stops it, and starts it again.

```text
pll saw 5725000000 150000000 120 240 delay 50
pll start
pll stop
pll start
```

The mode command validates and saves the settings in RAM. Start requires
`radar=1` and idle acquisition. Playback continues across USB disconnects
while the board stays powered. Stop playback before replacing its settings.
An invalid replacement preserves the previous waveform. RF shutdown stops
playback and retains the settings. Reset clears them.

Frequencies and spans are integer Hz. Sweep duration is the first leg in
microseconds. A negative span sweeps downward. `pll status` reports the
playback state, frequency range and quantized timing. Single and single-saw
perform one sweep per start. Use `pll stop` followed by `pll start` to replay.

| Configuration command | Output on start |
| --- | --- |
| `pll cw 5800000000` | 5.800 GHz carrier. Omitting the frequency selects the same carrier. |
| `pll saw 5725000000 150000000 120 240 delay 50` | Repeating 150 MHz rising sawtooth with 120 steps per sweep and a 50 µs inter-ramp delay. |
| `pll single 5875000000 -150000000 120 240` | Sweep down to 5.725 GHz and hold. `single-saw` returns to the start on the following step clock. |
| `pll triangle 5750000000 50000000 100 200 dual 50000000 50` | Alternate two complete triangles. Both span 50 MHz from the same start. The second uses half as many steps at the same clock rate. |
| `pll single 5750000000 50000000 100 200 parabolic` | Sweep with a progressively larger increment. Parabolic shaping is available for single bursts and triangles. |
| `pll saw 5750000000 50000000 100 200 fsk 25000` | Superimpose a 25 kHz frequency shift on the linear sweep. Use a negative offset for a downward shift. |
| `pll fsk 5800000000 100000 100 00101101` | Repeat eight symbols, 100 µs each, using frequencies 100 kHz on either side of 5.800 GHz. |
| `pll psk 5800000000 100 00101101` | Repeat the same pattern using 0° and 180° phase states. |

For an ordinary repeating saw, TIM2 drives the ADF4158 TXDATA step input.
TIM1 counts those same edges to generate the scope marker and insert the
requested base-frequency dwell. The other bench ramps use the ADF4158's
internal step clock. Standalone FSK and
PSK use TIM2 and circular DMA on TXDATA. Enter 1–32 bits in transmission
order and a symbol duration of 1–65535 µs. Leading zeros count. After a
20 ms settling interval, the timer holds TXDATA low for one symbol period
before the first pattern bit. RF lock and the shortest usable symbol time
depend on the assembled loop. The nominal programming range on this board is
5.705–6.100 GHz, from the HMC1166 RF/2 tuning range and ADF4158 feedback
limit. [ADF4158 datasheet, pp. 26–30](https://www.analog.com/media/en/technical-documentation/data-sheets/adf4158.pdf)
· [HMC1166 datasheet, Table 1](https://www.analog.com/media/en/technical-documentation/data-sheets/HMC1166.pdf)

The capture commands (`c`, `save`, `run`, and `run-usb`) own the PLL for
their synchronized TXDATA/ADC profile. Bench commands generate RF independently
of ADC sampling. Both paths use the same driver to check frequencies, step
sizes and clock divisors before writing the PLL.

### Isolate the PLL and mixer on the bench

With the RF board ready, send `pll cw` and then `pll start`. Measure the
carrier with an RF analyzer at an appropriately attenuated TX output. The
fixed profile also puts digital lock detect on IC10 pin 17, routed to J19.
Use a high-impedance probe on the PLL side of J19. The MCU has no lock feedback.
Send `pll stop` when the measurement is complete to restore PLL software
standby and release it for capture.
On the Rev 1 RF schematic the VCO supply and the PA enable remain tied
to powered rails. `pll off` returns the PLL to software standby. For an
external-generator antenna test, isolate the on-board TX feed and verify
the generator-off baseline at the analyzer before connecting the generator
to the transmit antenna.
During a sawtooth, probe the J20 VCO tuning node with a high-impedance probe
and trigger from J1 pin 6. Leave J20 unmated so its normal switch contact
continues to connect the loop filter to the VCO.

To check the mixer with an oscilloscope, apply a weak RF signal 25 kHz above
the **measured** CW carrier to one RX antenna input at a time. A 25 kHz IF
should appear on the mixer side of J14A for J4, or J14B for J3. Compare the
two sides of the corresponding J14 header and the downstream IF chain. CW
tests the carrier and mixer. The chirp measurement above tests sweep timing.

## Offline MATLAB processing

Run the original recordings in `data/original_courtyard/courtyard` through
`scripts/analyze_fmcw.m` with base MATLAB R2020a or newer. From the repository
root, run the following in MATLAB.

```matlab
run('scripts/analyze_fmcw.m')
```

The script processes channel B and writes plots, per-shot diagnostics, range
peaks, known-target comparisons and a MAT workspace under
`build/fmcw_analysis`. It runs both `allShots` and `activeOnly`, with the second
selection excluding shots below 200 ADC codes AC RMS. Every original shot
remains available for diagnostics. Change the cutoff or other settings through
`fmcwOptions` before running.

```matlab
fmcwOptions = struct('quietRmsCodes', 200, 'figureVisible', 'off');
run('scripts/analyze_fmcw.m')
```

Processing includes single-precision DC removal, optional linear detrending,
rectangular/Hann/Blackman spectra, incoherent power averaging, 64-point
CA-CFAR for the archived 61-sample records, interpolated peaks, harmonic flags,
and matched-gain empty-scene power comparisons. The analysis uses the corrected
9, 15 and 24 ft log distances. Legacy outdoor CSV distances are unspecified.

Ranges use the programmed slope. The report includes known-range gate metrics
and the strongest overall peak. The configured CFAR false-alarm probability and
candidate-screen thresholds require empirical validation. The current captures
support range and acquisition-repeatability checks. Doppler requires timed,
phase-coherent chirps, AoA requires populated calibrated receivers, and mapping
requires synchronized pose data. `analysis_notes.txt` records the assumptions,
metric definitions and processing references.

## Application hardware interfaces

Initialize the board with `firmware_init()`. Check `firmware_status().radar_ready`
and `motion_ready()` before using each sensor. The acquisition APIs run in the
foreground. Keep one consumer for each stream and finish reading a view within
its documented lifetime.

**Radar.** Use `chirp_capture_start()` or `chirp_capture_train_start()`, then
call `chirp_capture_poll()` until it returns a result. `chirp_capture_get_block()`
provides read-only channel A and B views for each chirp, as signed ADC codes in
32-byte-aligned, non-cacheable D2 SRAM. Process them before the next ADC burst
is armed. Convert directly into working storage if a CMSIS-DSP kernel
requires writable or floating-point input.

Each capture carries the programmed gain, sweep and relative hardware timing.
The sample rate remains 400 kSPS. A 64-chirp train at a 781 µs interval
covers approximately 50 ms. A standalone capture and the first capture of a
named run allow 20 ms for initial PLL settling. Subsequent captures in the
run reuse the programmed PLL. The firmware powers it down when the last
acquisition finishes, the run stops, or an error ends the run.
Verify RF sweep tracking, reset settling, and phase repeatability on the
assembled RF board before coherent processing.

**Waveform generation.** Pass a `waveform_config_t` and an optional
`waveform_result_t` output to `firmware_waveform_configure()`, then call
`firmware_waveform_start()` to play it. Both return NULL on success.
`firmware_poll()` handles PLL settling and symbol DMA faults.
`firmware_waveform_stop()` releases the PLL for capture and retains the
configuration for the next start.

**Motion.** `firmware_poll()` collects samples from both IMUs. The application
can call `motion_poll()` directly when servicing time-sensitive work. Use
`motion_peek()` and `motion_pop()` to consume raw samples in order without
copying. Each IMU queues up to 64 samples with a timestamp and sequence.
Finish reading a sample before the next poll or pop.
`motion_profile()` gives the scale and nominal rate. `motion_get_stats()`
reports missed events, queue overruns, and SPI errors. `motion_read()`
provides the latest scaled reading for diagnostics. Axes are sensor-native.

**Timing and scheduling.** Radar and motion timestamps use `time_us()`, a
32-bit microsecond counter that wraps about every 72 minutes. Use unsigned
subtraction for elapsed intervals. Radar timestamps are nominal sample times
derived from timer start. Motion timestamps record the gyro data-ready
interrupt. Use the capture timer ticks for precise relative radar timing.

Continuous ADC acquisition uses paired ping-pong DMA. Read and release each
block before the next one completes. Discard its processing result if release
fails. A 128-sample block gives 320 µs at 400 kSPS. Charger, console, and SD
calls can exceed that budget, so schedule housekeeping between captures.
Use burst capture when recording to SD. The optional `recording_capture()`
copies a finished view into its queue for deferred writing. RDR1 files
carry chirp-relative timing.

## Build

Install Arm GNU Toolchain, CMake and Ninja, then run:

```sh
git submodule update --init -- vendor/STM32CubeH7 vendor/tinyusb vendor/CMSIS-DSP
git -C vendor/STM32CubeH7 submodule update --init -- Drivers/CMSIS/Device/ST/STM32H7xx Drivers/STM32H7xx_HAL_Driver Middlewares/Third_Party/FatFs
cmake --preset Debug
cmake --build --preset Debug
```

Top-level Git status and diff report changes to vendor commit pins. To see local
edits in a vendor checkout, run `git -C vendor/tinyusb status` for that checkout.

The ELF, BIN, HEX and map files are under `build/Debug`. The preset uses USB for
boot logs and buffers diagnostics for SD. Selecting `-DPRINTF_OUT=SWO`
or `BOTH` assigns J1 pin 6 to trace. The default USB build uses it as the
scope trigger. SWD programming uses J1 pins 2 and 4 in both configurations.
