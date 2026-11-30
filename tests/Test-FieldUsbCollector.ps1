<#
Replay the full PowerShell collector with an in-memory serial port.
Run with powershell -NoProfile -File tests\Test-FieldUsbCollector.ps1.
#>
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$source = Get-Content (Join-Path $root 'scripts/field_campaign/Capture-RadarUsbNative.ps1') -Raw
# Replace only the physical port construction. Leave the reader, query, file
# commits, exception handling and the Add-Type cache in the normal entry point.
$constructor = '(?m)^\$serial = \[System\.IO\.Ports\.SerialPort\]::new\([^\r\n]*\)'
if ([regex]::Matches($source, $constructor).Count -ne 1) { throw 'Could not locate the serial port constructor.' }
$run = [scriptblock]::Create([regex]::Replace($source, $constructor, '$$serial = $$replayPort'))
$work = Join-Path ([IO.Path]::GetTempPath()) ("radar-usb-" + [guid]::NewGuid())
New-Item -ItemType Directory -Path $work | Out-Null

function Invoke-Replay([string]$Name, [string]$Body, [string]$StatusReply) {
    $header = "# radar_usb=1,tag=probe,gain_mv=2500,captures=2,chirps=1,interval_us=0,gap_ms=0`r`n"
    $replayPort = [pscustomobject]@{
        DtrEnable=$false; RtsEnable=$false; Handshake=$null; ReadTimeout=0; WriteTimeout=0
        ReadBufferSize=0; IsOpen=$false; BytesToRead=0; Cursor=0; QueryCount=0
        Data=[Text.Encoding]::ASCII.GetBytes($header + $Body); Reply=$StatusReply
    }
    $replayPort | Add-Member ScriptMethod Open { $this.IsOpen = $true }
    $replayPort | Add-Member ScriptMethod Dispose { $this.IsOpen = $false }
    $replayPort | Add-Member ScriptMethod DiscardInBuffer {}
    $replayPort | Add-Member ScriptMethod Write { param($text)
        if ($text -eq "run status`r") { $this.QueryCount++ }
        elseif ($text -eq "run stop`r") {
            $this.Data = [Text.Encoding]::ASCII.GetBytes("Run idle`r`n"); $this.Cursor = 0
        }
        $this.BytesToRead = [Math]::Min(13, $this.Data.Length - $this.Cursor)
    }
    $replayPort | Add-Member ScriptMethod Read { param($bytes, $offset, $count)
        $size = [Math]::Min($count, $this.BytesToRead)
        if (!$size) { throw [TimeoutException]::new() }
        [Array]::Copy($this.Data, $this.Cursor, $bytes, $offset, $size)
        $this.Cursor += $size
        $this.BytesToRead = [Math]::Min(13, $this.Data.Length - $this.Cursor)
        return $size
    }
    $replayPort | Add-Member ScriptMethod ReadLine {
        if (!$this.Reply) { throw [IO.IOException]::new('Device disconnected') }
        return $this.Reply
    }
    $directory = Join-Path $work $Name
    $message = ''
    try { & $run -Port COM5 -Tag probe -Captures 2 -Chirps 1 -IntervalUs 0 -OutputPath $directory }
    catch { $message = $_.Exception.Message }
    if ($replayPort.IsOpen) { throw 'Collector did not close the serial port.' }
    [pscustomobject]@{ Directory=$directory; Message=$message; Queries=$replayPort.QueryCount }
}

function Format-Frame([string]$Path, [int]$Index, [int]$Timestamp) {
    $bytes = [IO.File]::ReadAllBytes($Path)
    $hex = [BitConverter]::ToString($bytes).Replace('-', '')
    $frame = "# capture=$Index,first_sample_us=$Timestamp,bytes=$($bytes.Length)`r`n"
    for ($i=0; $i -lt $hex.Length; $i+=128) {
        $frame += '# data=' + $hex.Substring($i, [Math]::Min(128, $hex.Length-$i)) + "`r`n"
    }
    return $frame
}

try {
    $fixtures = Join-Path $root 'data/original_courtyard/courtyard_filtered'
    if (-not (Test-Path -LiteralPath $fixtures)) { $fixtures = Join-Path $root 'data/courtyard_filtered' }
    $sample = Join-Path $fixtures 'C0000000.BIN'
    $frame = Format-Frame $sample 1 123
    $both = $frame + (Format-Frame (Join-Path $fixtures 'C0000001.BIN') 2 100123)
    $result = Invoke-Replay 'complete' ($both + "# status=complete,saved=2`r`n") ''
    if ($result.Message -or $result.Queries -or (Get-ChildItem $result.Directory -Filter '*.BIN').Count -ne 2) {
        throw "Valid run failed. $($result.Message)"
    }
    $result = Invoke-Replay 'current' ($frame + "USB capture error: DMA error`r`n# status=capture_error,saved=1`r`n") ''
    if ($result.Message -notlike '*USB capture error: DMA error*' -or $result.Queries -ne 0) { throw $result.Message }
    if ((Get-Content (Join-Path $result.Directory 'capture_error.txt')) -cne 'USB capture error: DMA error') { throw 'Missing diagnostic' }
    if ((Get-FileHash $sample).Hash -ne (Get-FileHash (Join-Path $result.Directory 'C0000000.BIN')).Hash) { throw 'Captured file changed' }
    $result = Invoke-Replay 'legacy' "# status=capture_error,saved=0`r`n" 'USB run capture_error 0/2 queued capture=SPI error'
    if ($result.Message -notlike '*USB capture error: SPI error*' -or $result.Queries -ne 1) { throw $result.Message }
    $result = Invoke-Replay 'disconnected' "# status=capture_error,saved=0`r`n" ''
    if ($result.Message -notlike "*status 'capture_error'*" -or $result.Queries -ne 1) { throw $result.Message }
    $badFrame = "# capture=1,first_sample_us=0,bytes=60`r`n# data=" + ('00' * 61) + "`r`n"
    $result = Invoke-Replay 'overrun' $badFrame ''
    if ($result.Message -notlike '*declared 60 bytes*61-byte USB data line*0 received bytes*') { throw $result.Message }
    if (Get-ChildItem $result.Directory -Filter '*.BIN') { throw 'Partial frame was published' }
    $result = Invoke-Replay 'missing-header' "# data=00`r`n" ''
    if ($result.Message -notlike '*without a capture header after 0 verified captures*') { throw $result.Message }
    $result = Invoke-Replay 'odd-hex' "# capture=1,first_sample_us=0,bytes=60`r`n# data=123`r`n" ''
    if ($result.Message -notlike '*3 hex digits*whole bytes*') { throw $result.Message }
    Write-Host 'Field collector replay passed.'
} finally {
    Remove-Item $work -Recurse -Force
}
