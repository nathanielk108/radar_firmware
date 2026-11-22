<#
.SYNOPSIS
Capture an RDR1 radar run from USB using Windows PowerShell and .NET.

.DESCRIPTION
Uses the firmware's run-usb console protocol and the same manifest and raw
files as capture_radar_usb.py. Use a new output directory in an existing
parent directory. A failed run preserves every verified capture.
#>
[CmdletBinding()]
param(
    [ValidatePattern('^COM[1-9][0-9]*$')][string]$Port = 'COM5',
    [Parameter(Mandatory)][ValidatePattern('^[A-Za-z0-9_-]{1,16}$')][string]$Tag,
    [Parameter(Mandatory)][ValidateRange(1,1000)][int]$Captures,
    [Parameter(Mandatory)][ValidateRange(1,64)][int]$Chirps,
    [Parameter(Mandatory)][ValidateRange(0,10000)][int]$IntervalUs,
    [ValidateRange(0,60000)][int]$GapMs = 0,
    [Parameter(Mandatory)][string]$OutputPath,
    [ValidateRange(0.25,3600)][double]$TimeoutSeconds = 5
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if (($Chirps -eq 1 -and $IntervalUs -ne 0) -or ($Chirps -gt 1 -and $IntervalUs -lt 500)) {
    throw 'Use interval 0 for a single chirp or 500 to 10000 microseconds for a train.'
}
$output = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($OutputPath)
if ((Test-Path -LiteralPath $output) -or -not [IO.Directory]::Exists([IO.Path]::GetDirectoryName($output))) {
    throw 'Specify a new raw output directory under an existing directory.'
}

$readerSource = @'
using System;
using System.Globalization;
using System.IO;
using System.Text;
using System.Text.RegularExpressions;

// A field kit can already have the original RadarFieldUsb type loaded in this session.
namespace RadarFieldUsbV2 {
    public sealed class CaptureReader : IDisposable {
        private const int HeaderSize = 56;
        private const int MaxSamples = 128;
        private static readonly CultureInfo Invariant = CultureInfo.InvariantCulture;
        private static readonly Regex Run = new Regex(@"\A# radar_usb=1,tag=([A-Za-z0-9_-]{1,16}),gain_mv=([0-9]+),captures=([0-9]+),chirps=([0-9]+),interval_us=([0-9]+),gap_ms=([0-9]+)\z");
        private static readonly Regex Capture = new Regex(@"\A# capture=([0-9]+),first_sample_us=([0-9]+),bytes=([0-9]+)\z");
        private static readonly Regex Footer = new Regex(@"\A# status=(complete|stopped|capture_error|usb_error),saved=([0-9]+)\z");
        private readonly string output, tag, accepted;
        private readonly int captures, chirps, interval, gap;
        private readonly byte[] line = new byte[4096];
        private int lineLength, frameLength, gain;
        private uint timestamp;
        private byte[] frame;
        private StreamWriter manifest;

        public int Saved { get; private set; }
        public bool OwnsRun { get; private set; }
        public string Status { get; private set; }
        public string LastMessage { get; private set; }
        public string CaptureError { get; private set; }

        public CaptureReader(string outputPath, string runTag, int count, int train, int intervalUs, int gapMs) {
            output = outputPath;
            tag = runTag;
            captures = count;
            chirps = train;
            interval = intervalUs;
            gap = gapMs;
            accepted = String.Format(Invariant, "Run accepted, tag={0} captures={1} chirps={2} interval_us={3} gap_ms={4}", tag, captures, chirps, interval, gap);
        }

        private static uint Number(Match match, int field) {
            uint value;
            if (!match.Success || !UInt32.TryParse(match.Groups[field].Value, NumberStyles.None, Invariant, out value)) {
                throw new InvalidDataException("Invalid number in USB radar metadata.");
            }
            return value;
        }

        private void StartRun(string text) {
            if (manifest != null) throw new InvalidDataException("A second run header arrived before the footer.");
            Match fields = Run.Match(text);
            if (!fields.Success || fields.Groups[1].Value != tag || Number(fields, 3) != captures ||
                    Number(fields, 4) != chirps || Number(fields, 5) != interval || Number(fields, 6) != gap) {
                throw new InvalidDataException("USB run header does not match the requested tag, format or settings.");
            }
            uint runGain = Number(fields, 2);
            if (runGain == 0 || runGain > 65535) throw new InvalidDataException("Invalid USB run gain.");
            gain = (int)runGain;
            OwnsRun = true;
            Directory.CreateDirectory(output);
            manifest = new StreamWriter(new FileStream(Path.Combine(output, "R0000000.CSV"), FileMode.CreateNew,
                FileAccess.Write, FileShare.Read), Encoding.ASCII);
            manifest.NewLine = "\n";
            manifest.WriteLine("# radar_run=" + text.Substring("# radar_usb=".Length));
            manifest.WriteLine("index,file,sequence,first_sample_us");
            manifest.Flush();
        }

        private void StartFrame(string text) {
            Match fields = Capture.Match(text);
            if (frame != null || !fields.Success || Number(fields, 1) != Saved + 1 || Saved >= captures) {
                throw new InvalidDataException("Unexpected capture index or header.");
            }
            uint size = Number(fields, 3);
            if (size <= HeaderSize || size > HeaderSize + 4 * MaxSamples * chirps)
                throw new InvalidDataException("USB capture declares an invalid frame size.");
            timestamp = Number(fields, 2);
            frame = new byte[(int)size];
            frameLength = 0;
        }

        private static int Nibble(char value) {
            if (value >= '0' && value <= '9') return value - '0';
            if (value >= 'a' && value <= 'f') return value - 'a' + 10;
            if (value >= 'A' && value <= 'F') return value - 'A' + 10;
            throw new InvalidDataException("USB capture contains a non-hexadecimal data byte.");
        }

        private void AddData(string text) {
            const int prefix = 7; // "# data="
            int digits = text.Length - prefix;
            if (frame == null) {
                throw new InvalidDataException(String.Format(Invariant,
                    "USB data arrived without a capture header after {0} verified captures.", Saved));
            }
            if (digits < 2 || digits > 128 || digits % 2 != 0) {
                throw new InvalidDataException(String.Format(Invariant,
                    "Capture {0} has a USB data line with {1} hex digits; expected 2 to 128 in whole bytes.",
                    Saved + 1, digits));
            }
            if (frameLength + digits / 2 > frame.Length) {
                throw new InvalidDataException(String.Format(Invariant,
                    "Capture {0} declared {1} bytes. A {2}-byte USB data line followed {3} received bytes.",
                    Saved + 1, frame.Length, digits / 2, frameLength));
            }
            for (int pos = prefix; pos < text.Length; pos += 2) {
                frame[frameLength++] = (byte)((Nibble(text[pos]) << 4) | Nibble(text[pos + 1]));
            }
            if (frameLength == frame.Length) SaveFrame();
        }

        private void SaveFrame() {
            // On Windows, BitConverter reads the firmware's little-endian header.
            ushort samples = BitConverter.ToUInt16(frame, 6);
            uint sequence = BitConverter.ToUInt32(frame, 8);
            uint timer = BitConverter.ToUInt32(frame, 12);
            uint repetition = BitConverter.ToUInt32(frame, 48);
            if (frame[0] != 'R' || frame[1] != 'D' || frame[2] != 'R' || frame[3] != '1' ||
                    BitConverter.ToUInt16(frame, 4) != HeaderSize || samples == 0 || samples > MaxSamples ||
                    frame.Length != HeaderSize + 4 * samples * chirps || timer == 0 ||
                    BitConverter.ToUInt32(frame, 20) == 0 || BitConverter.ToUInt32(frame, 24) == 0 ||
                    BitConverter.ToUInt32(frame, 28) == 0 || BitConverter.ToUInt32(frame, 32) == 0 ||
                    BitConverter.ToUInt64(frame, 36) == 0 || BitConverter.ToUInt32(frame, 44) != gain ||
                    BitConverter.ToUInt32(frame, 52) != chirps || (ulong)repetition * 1000000 != (ulong)timer * (uint)interval) {
                throw new InvalidDataException("RDR1 header or payload does not match the run settings.");
            }
            string name = String.Format(Invariant, "C{0:D7}.BIN", Saved);
            string destination = Path.Combine(output, name);
            string temp = Path.ChangeExtension(destination, ".part");
            using (FileStream file = new FileStream(temp, FileMode.CreateNew, FileAccess.Write, FileShare.None)) {
                file.Write(frame, 0, frame.Length);
            }
            File.Move(temp, destination);
            manifest.WriteLine(String.Format(Invariant, "{0},{1},{2},{3}", Saved + 1, name, sequence, timestamp));
            manifest.Flush();
            Saved++;
            frame = null;
        }

        private bool ApplyLine(string text) {
            if (text.StartsWith("# radar_usb=", StringComparison.Ordinal)) {
                StartRun(text);
                return true;
            }
            bool frameHeader = text.StartsWith("# capture=", StringComparison.Ordinal);
            bool data = text.StartsWith("# data=", StringComparison.Ordinal);
            bool footer = text.StartsWith("# status=", StringComparison.Ordinal);
            if (frameHeader || data || footer) {
                if (manifest == null) return false; // Drain queued lines left by a previous reader.
                if (frameHeader) StartFrame(text);
                else if (data) AddData(text);
                else {
                    Match fields = Footer.Match(text);
                    if (!fields.Success || Number(fields, 2) != Saved ||
                            (fields.Groups[1].Value == "complete" && (frame != null || Saved != captures))) {
                        throw new InvalidDataException("USB footer does not match the number of verified captures.");
                    }
                    manifest.WriteLine(text);
                    manifest.Flush();
                    Status = fields.Groups[1].Value;
                }
                return true;
            }
            if (String.IsNullOrWhiteSpace(text)) return false;
            LastMessage = text;
            const string errorPrefix = "USB capture error: ";
            if (manifest != null && text.StartsWith(errorPrefix, StringComparison.Ordinal)) {
                CaptureError = text.Substring(errorPrefix.Length).Trim();
            }
            if (text == accepted) OwnsRun = true;
            if (manifest == null && (text.StartsWith("RADAR busy", StringComparison.Ordinal) ||
                    text.StartsWith("RADAR unavailable", StringComparison.Ordinal) ||
                    text.StartsWith("USB console unavailable", StringComparison.Ordinal) ||
                    text.StartsWith("Unknown command", StringComparison.Ordinal) ||
                    text.StartsWith("run-usb <tag>", StringComparison.Ordinal))) {
                throw new InvalidDataException("Firmware rejected the USB run. " + text);
            }
            return false;
        }

        public bool Feed(byte[] bytes, int count) {
            bool progress = false;
            for (int i = 0; i < count && Status == null; ++i) {
                if (bytes[i] == '\n') {
                    int length = lineLength;
                    while (length > 0 && line[length - 1] == '\r') --length;
                    string text = Encoding.ASCII.GetString(line, 0, length);
                    lineLength = 0;
                    progress = ApplyLine(text) || progress;
                } else {
                    if (lineLength == line.Length) throw new InvalidDataException("USB stream contained an overlong line.");
                    line[lineLength++] = bytes[i];
                }
            }
            return progress;
        }

        public void Dispose() {
            if (manifest != null) manifest.Dispose();
        }
    }
}
'@

if (-not ('RadarFieldUsbV2.CaptureReader' -as [type])) { Add-Type -TypeDefinition $readerSource -Language CSharp }
if (-not ('System.IO.Ports.SerialPort' -as [type])) { Add-Type -AssemblyName System.IO.Ports }

function Stop-InterruptedUsbRun($SerialPort, [byte[]]$Buffer) {
    try {
        $SerialPort.Write("run stop`r")
        $clock = [Diagnostics.Stopwatch]::StartNew()
        $tail = ''
        while ($clock.ElapsedMilliseconds -lt 2000) {
            $needed = [Math]::Min($Buffer.Length, [Math]::Max(1, $SerialPort.BytesToRead))
            try { $received = $SerialPort.Read($Buffer, 0, $needed) }
            catch [TimeoutException] { continue }
            $tail += [Text.Encoding]::ASCII.GetString($Buffer, 0, $received)
            if ($tail -cmatch '(?:\A|\n)(?:Run idle|# status=(?:stopped|complete|capture_error|usb_error),saved=[0-9]+)\r?\n') {
                return $true
            }
            if ($tail.Length -gt 512) { $tail = $tail.Substring($tail.Length - 512) }
        }
    } catch { return $false }
    return $false
}

function Get-UsbCaptureError($SerialPort, [int]$Saved, [int]$Requested) {
    # Older firmware reports the subtype only in its console status response.
    try {
        $SerialPort.Write("run status`r")
        $clock = [Diagnostics.Stopwatch]::StartNew()
        while ($clock.ElapsedMilliseconds -lt 1500) {
            try { $line = $SerialPort.ReadLine().TrimEnd([char]13) }
            catch [TimeoutException] { continue }
            if ($line -cmatch "^USB run capture_error $Saved/$Requested queued capture=(.+)$") {
                return $Matches[1]
            }
        }
    } catch {
        Write-Verbose "Could not read the radar status. $($_.Exception.Message)"
    }
}

$portName = $Port.ToUpperInvariant()
$serial = [System.IO.Ports.SerialPort]::new($portName, 115200, [System.IO.Ports.Parity]::None, 8, [System.IO.Ports.StopBits]::One)
$reader = [RadarFieldUsbV2.CaptureReader]::new($output, $Tag, $Captures, $Chirps, $IntervalUs, $GapMs)
$buffer = [byte[]]::new(4096)
try {
    $serial.Handshake = [System.IO.Ports.Handshake]::None
    $serial.DtrEnable = $true
    $serial.RtsEnable = $true
    # Accommodate a full hex-encoded 64-chirp train between host reads.
    $serial.ReadBufferSize = 131072
    $serial.ReadTimeout = 200
    $serial.WriteTimeout = 1000
    $serial.Open()
    $serial.DiscardInBuffer()
    $serial.Write("run-usb $Tag $Captures $Chirps $IntervalUs $GapMs`r")
    $timeout = [Math]::Max($TimeoutSeconds, $GapMs / 1000.0 + 2)
    $clock = [Diagnostics.Stopwatch]::StartNew()
    while (-not $reader.Status -and $clock.Elapsed.TotalSeconds -lt $timeout) {
        $needed = [Math]::Min($buffer.Length, [Math]::Max(1, $serial.BytesToRead))
        try { $received = $serial.Read($buffer, 0, $needed) }
        catch [TimeoutException] { continue }
        if ($reader.Feed($buffer, $received)) { $clock.Restart() }
    }
    if (-not $reader.Status) {
        $last = if ($reader.LastMessage) { " Last radar message: $($reader.LastMessage)" } else { '' }
        throw "Timed out waiting for radar data on $portName.$last"
    }
    if ($reader.Status -ceq 'capture_error') {
        $reason = $reader.CaptureError
        if (!$reason) { $reason = Get-UsbCaptureError $serial $reader.Saved $Captures }
        if ($reason) {
            $detail = "USB capture error: $reason"
            try {
                [IO.File]::WriteAllText((Join-Path $output 'capture_error.txt'), "$detail`n", [Text.UTF8Encoding]::new($false))
            } catch {
                Write-Warning "Could not save capture_error.txt. $($_.Exception.Message)"
            }
            throw $detail
        }
    }
    if ($reader.Status -cne 'complete') { throw "Firmware ended the run with status '$($reader.Status)'." }
    Write-Host "Saved $($reader.Saved) of $Captures captures to $output."
} catch {
    throw "USB capture on $portName failed after $($reader.Saved) verified capture(s) in '$output'. $($_.Exception.GetBaseException().Message)"
} finally {
    try {
        if ($serial.IsOpen -and $reader.OwnsRun -and -not $reader.Status) {
            if (Stop-InterruptedUsbRun $serial $buffer) { Write-Host 'Radar acknowledged the end of the interrupted run.' }
            else { Write-Warning 'Radar did not acknowledge the stop. Check the radar before starting another capture.' }
        }
    } finally {
        try { $reader.Dispose() }
        finally { $serial.Dispose() }
    }
}
