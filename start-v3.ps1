$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    $env:PYTHONPATH = Join-Path $PSScriptRoot 'src'
    python -m fontstudio.ui.v3_workbench @args
    if ($LASTEXITCODE -ne 0) { throw "MatrixStudio exited with code $LASTEXITCODE" }
} finally { Pop-Location }
