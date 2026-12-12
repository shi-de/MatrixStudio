# Native display release gate for the final v1.0.3 package. Does not change Windows settings.
param([switch]$ResumeAfter100)
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$exe = Join-Path $root 'dist\releases\matrixstudio-1_0_3-release-final\MatrixStudio\MatrixStudio.exe'
$reports = Join-Path $root 'docs\release-validation\v1.0.3'
if (-not (Test-Path -LiteralPath $exe)) { throw "Final EXE not found: $exe" }
if ((Get-Item -LiteralPath $exe).VersionInfo.FileVersion -ne '1.0.3') { throw 'Unexpected EXE version' }
New-Item -ItemType Directory -Force -Path $reports | Out-Null
$hash = (Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash
$package = Get-Content -LiteralPath (Join-Path $reports 'final-package.json') -Raw -Encoding UTF8 | ConvertFrom-Json
if ($hash -ne $package.exe_sha256) { throw 'EXE does not match the verified final package' }
$keys = @('QT_QPA_PLATFORM', 'QT_SCALE_FACTOR', 'QT_SCREEN_SCALE_FACTORS', 'QT_AUTO_SCREEN_SCALE_FACTOR', 'QT_ENABLE_HIGHDPI_SCALING', 'QT_FONT_DPI')
$saved = @{}
foreach ($key in $keys) { $saved[$key] = [Environment]::GetEnvironmentVariable($key, 'Process'); [Environment]::SetEnvironmentVariable($key, $null, 'Process') }
$env:QT_QPA_PLATFORM = 'windows'
function Invoke-NativeSmoke([string]$Name, [double]$Dpr) {
    $path = Join-Path $reports $Name
    if (Test-Path -LiteralPath $path) {
        if (-not ($ResumeAfter100 -and $Name -eq 'final-native100.json')) { throw "Report already exists; ask maintainer to review it first: $path" }
        Write-Host 'Reusing the verified 100% report; continuing with 150%.'
    } else {
        $p = Start-Process -FilePath $exe -ArgumentList @('--smoke-test', ('"' + $path + '"')) -PassThru -Wait
        if ($p.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $path)) { throw "Smoke failed; exit=$($p.ExitCode), report=$path" }
    }
    $data = Get-Content -LiteralPath $path -Raw -Encoding UTF8 | ConvertFrom-Json
    if (-not $data.passed -or $data.platform -ne 'windows' -or $data.version -ne '1.0.3' -or [Math]::Abs([double]$data.device_pixel_ratio - $Dpr) -gt 0.01) { throw "Native gate not met: $path (DPR=$($data.device_pixel_ratio))" }
    if ((Get-FileHash -LiteralPath $exe -Algorithm SHA256).Hash -ne $hash) { throw 'EXE changed during validation' }
    Write-Host "PASS: $Name; platform=windows; DPR=$Dpr"
}
$restored = $false
try {
    Write-Host 'Record your original Windows display scaling before continuing. This script never changes it.'
    $original = Read-Host 'Original scaling (for example 100%)'
    if (-not $ResumeAfter100) { $null = Read-Host 'Set Windows Settings > System > Display > Scale to 100%, then press Enter' }
    Invoke-NativeSmoke 'final-native100.json' 1.0
    $null = Read-Host 'Set Windows display scaling to 150%, then press Enter'
    Invoke-NativeSmoke 'final-native150.json' 1.5
    $null = Read-Host 'Set Windows display scaling back to 100% for the restoration smoke, then press Enter'
    Invoke-NativeSmoke 'final-native100-restored.json' 1.0
    $null = Read-Host "Restore your ORIGINAL scaling ($original); after confirming it is restored, press Enter"
    $restored = $true
    [ordered]@{ passed = $true; original_scaling = $original; user_confirmed_original_scaling_restored = $true; exe_sha256 = $hash; report_names = @('final-native100.json', 'final-native150.json', 'final-native100-restored.json'); completed_at = (Get-Date).ToString('o') } | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $reports 'final-display-restoration.json') -Encoding UTF8
    Write-Host 'All native display reports saved. Tell the maintainer to verify them before publishing.'
} finally {
    foreach ($key in $keys) { [Environment]::SetEnvironmentVariable($key, $saved[$key], 'Process') }
    if (-not $restored) { Write-Warning 'Testing did not finish. Restore your ORIGINAL Windows display scaling now; do not leave it changed.' }
}
