$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    python -m fontstudio @args
    if ($LASTEXITCODE -ne 0) { throw "FontStudio exited with code $LASTEXITCODE" }
} finally { Pop-Location }
