param([string]$OutputSubdirectory = '', [switch]$Release)
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $scratch = if ($env:PI_SCRATCH_DIR) { $env:PI_SCRATCH_DIR } else { $env:TEMP }
    $buildName = if ($Release) { 'MatrixStudio' } else { 'MatrixStudio-v3-preview' }
    $specName = "$buildName.spec"
    $work = Join-Path $scratch ('matrixstudio-build-' + $buildName)
    $outputRoot = Join-Path $PSScriptRoot $(if ($Release) { 'dist\releases' } else { 'dist\v3-preview' })
    if (-not $OutputSubdirectory -or $OutputSubdirectory -notmatch '^[A-Za-z0-9_-]+$') { throw 'OutputSubdirectory must be a new simple folder name.' }
    $distPath = Join-Path $outputRoot $OutputSubdirectory
    if (Test-Path -LiteralPath $distPath) { throw "Refusing to reuse existing preview directory: $distPath" }
    $destination = Join-Path $distPath $buildName
    $ErrorActionPreference = 'Continue'
    try {
        python -m PyInstaller --clean --workpath $work --distpath $distPath (Join-Path $PSScriptRoot $specName)
        $code = $LASTEXITCODE
    } finally { $ErrorActionPreference = 'Stop' }
    if ($code -ne 0) { throw "v3 preview build failed ($code)" }
    Copy-Item (Join-Path $PSScriptRoot 'docs\v3-user-guide.md') (Join-Path $destination 'README-v3.md')
    Copy-Item (Join-Path $PSScriptRoot 'THIRD_PARTY_NOTICES.md') (Join-Path $destination 'THIRD_PARTY_NOTICES.md')
    Copy-Item (Join-Path $PSScriptRoot 'LICENSE') (Join-Path $destination 'LICENSE')
    if ($Release) {
        Copy-Item (Join-Path $PSScriptRoot 'README.md') (Join-Path $destination 'README.md')
        Copy-Item (Join-Path $PSScriptRoot 'RELEASE_NOTES.md') (Join-Path $destination 'RELEASE_NOTES.md')
        Copy-Item (Join-Path $PSScriptRoot 'docs\legacy-migration.md') (Join-Path $destination 'LEGACY_MIGRATION.md')
    }
    python (Join-Path $PSScriptRoot 'tools\collect_licenses.py') --dist $destination --analysis (Join-Path $work "$buildName\Analysis-00.toc")
    if ($LASTEXITCODE -ne 0) { throw 'v3 preview license collection failed' }
    # Retire old previews only after the new frozen application has started successfully.
    $report = Join-Path $scratch ("matrixstudio-v3-smoke-{0}.json" -f [guid]::NewGuid().ToString('N'))
    $smokeProcess = Start-Process -FilePath (Join-Path $destination "$buildName.exe") -ArgumentList @('--smoke-test', ('"' + $report + '"')) -PassThru -Wait
    if ($smokeProcess.ExitCode -ne 0 -or -not (Test-Path -LiteralPath $report) -or -not (Get-Content -LiteralPath $report -Raw -Encoding UTF8 | ConvertFrom-Json).passed) {
        # Leave a visible unknown marker: later runs must not mistake this folder for a usable rollback.
        Set-Content -LiteralPath (Join-Path $distPath 'SMOKE-FAILED.txt') -Value "Frozen EXE smoke failed. Report: $report" -Encoding UTF8
        throw "New preview failed its smoke test; older previews were kept. Report: $report"
    }
    if ($Release) {
        Write-Host "Release frozen smoke passed: $report"
        Write-Host "Release ready: $destination"
        return
    }
    $expected = @('FontStudio-v3-preview.exe', 'MatrixStudio-v3-preview.exe', '_internal', 'README-v3.md', 'THIRD_PARTY_NOTICES.md', 'LICENSE', 'licenses')
    $unknownRoot = @(Get-ChildItem -LiteralPath $outputRoot -Force | Where-Object { -not $_.PSIsContainer -or ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) })
    if ($unknownRoot.Count -ne 0) { throw "Unknown contents in preview root; no older packages removed: $($unknownRoot[0].FullName)" }
    $oldPreviews = @(Get-ChildItem -LiteralPath $outputRoot -Directory -Force | Where-Object { $_.FullName -ne $distPath })
    foreach ($folder in $oldPreviews) {
        $items = @(Get-ChildItem -LiteralPath $folder.FullName -Force)
        $packageName = if ($items.Count -eq 1) { $items[0].Name } else { '' }
        $package = if ($packageName) { Join-Path $folder.FullName $packageName } else { $folder.FullName }
        if ($folder.Attributes -band [IO.FileAttributes]::ReparsePoint -or $packageName -notin @('FontStudio-v3-preview', 'MatrixStudio-v3-preview') -or
            $items[0].Attributes -band [IO.FileAttributes]::ReparsePoint -or
            -not (Test-Path -LiteralPath (Join-Path $package "$packageName.exe")) -or
            -not (Test-Path -LiteralPath (Join-Path $package 'README-v3.md')) -or
            @(Get-ChildItem -LiteralPath $package -Force | Where-Object { $_.Name -notin $expected -or ($_.Attributes -band [IO.FileAttributes]::ReparsePoint) }).Count -ne 0) {
            throw "Unknown contents in older preview; review before removing: $($folder.FullName)"
        }
    }
    # Keep the latest known-good preview as rollback beside the new build.
    $rollback = $oldPreviews | Sort-Object LastWriteTime -Descending | Select-Object -First 1
    foreach ($folder in $oldPreviews) {
        if ($rollback -and $folder.FullName -eq $rollback.FullName) { continue }
        Remove-Item -LiteralPath $folder.FullName -Recurse -Force
        Write-Host "Retired older v3 preview: $($folder.FullName)"
    }
    if ($rollback) { Write-Host "v3 rollback kept: $($rollback.FullName)" }
    Write-Host "v3 frozen smoke passed: $report"
    Write-Host "v3 preview ready: $destination"
} finally { Pop-Location }
