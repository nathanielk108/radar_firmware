<#
.SYNOPSIS
Capture empty, 8 ft boresight reflector, and empty scenes using the current RF settings.
.PARAMETER Port
Use a known radar port. By default, find the single connected VID_CAFE/PID_4000 COM port.
#>
[CmdletBinding()]
param([ValidatePattern('^COM[1-9][0-9]*$')][string]$Port)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

if (!$Port) {
    if (!(Get-Command Get-PnpDevice -ErrorAction SilentlyContinue)) {
        throw 'Automatic port discovery needs Windows Get-PnpDevice. Specify the known radar COM port with -Port.'
    }
    $radars = @(Get-PnpDevice -Class Ports -PresentOnly -ErrorAction SilentlyContinue |
        Where-Object { $_.InstanceId -match '^USB\\VID_CAFE&PID_4000(?:&|\\)' })
    if ($radars.Count -ne 1) {
        throw "Found $($radars.Count) connected radar COM interfaces (VID_CAFE/PID_4000). Connect one radar, or specify its known COM port with -Port."
    }
    if ($radars[0].FriendlyName -notmatch '\((COM[1-9][0-9]*)\)\s*$') {
        throw 'Windows found the radar but did not report its COM number. Check Device Manager and use -Port.'
    }
    $Port = $Matches[1]
}

$scripts = Split-Path -Parent $PSScriptRoot
$data = Join-Path (Split-Path -Parent $scripts) 'data'
$folderName = '8ft_check_{0}_{1}' -f (Get-Date -Format 'yyyyMMdd_HHmmss'), ([guid]::NewGuid().ToString('N').Substring(0, 8))
$folder = (New-Item -ItemType Directory -Path (Join-Path $data $folderName)).FullName
Write-Host "Radar $Port. Saving to $folder"
$scenes = [ordered]@{
    empty_before = 'Clear the forward scene of people and reflectors.'
    target_8ft   = 'Place one reflector 8 ft straight ahead of the radar at antenna height, facing the radar. Step clear.'
    empty_after  = 'Remove the reflector and clear the forward scene again. Leave the radar in place.'
}
foreach ($scene in $scenes.Keys) {
    [void](Read-Host "$($scenes[$scene]) Press Enter to capture $scene")
    & "$PSScriptRoot/Capture-RadarUsbNative.ps1" -Port $Port -Tag $scene -Captures 10 -Chirps 64 -IntervalUs 781 -OutputPath (Join-Path $folder $scene)
}
Write-Host "All three captures completed. Raw data and manifests: $folder"

# The classic Windows launcher lists installed interpreters with -0p. Resolve
# those paths directly so selecting an interpreter cannot trigger an install.
$interpreters = @(Get-Command python,python3 -CommandType Application -ErrorAction SilentlyContinue |
    Select-Object -ExpandProperty Source)
$launcher = Get-Command py -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
if ($launcher) {
    try {
        $interpreters += @(& $launcher.Source -0p 2>$null | ForEach-Object {
            if ($_ -match '([A-Za-z]:\\.+?python(?:[0-9.]*)?\.exe)\s*$') { $Matches[1] }
        })
    } catch {
        Write-Verbose 'The Python launcher could not list installed runtimes.'
    }
}
foreach ($exe in ($interpreters | Select-Object -Unique)) {
    # Skip the Microsoft Store placeholder. The launcher supplies installed paths.
    if ($exe -match '\\Microsoft\\WindowsApps\\python(?:3)?\.exe$') { continue }
    try { & $exe -c 'import numpy' 2>$null } catch { continue }
    if ($LASTEXITCODE -ne 0) { continue }

    foreach ($empty in 'empty_before','empty_after') {
        Write-Host "Comparing target_8ft with $empty"
        & $exe "$scripts/compare_radar_runs.py" --range-ft 8 --target "$folder/target_8ft/R0000000.CSV" --empty "$folder/$empty/R0000000.CSV"
        if ($LASTEXITCODE -ne 0) { throw "Range comparison failed. Captures are saved in $folder" }
    }
    return
}
Write-Host "Python with NumPy was unavailable. The three captures are saved in $folder"
