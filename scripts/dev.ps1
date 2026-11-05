param([Parameter(ValueFromRemainingArguments = $true)][string[]]$DjangoArgs)
$ErrorActionPreference = 'Stop'
$ProjectRoot = Split-Path -Parent $PSScriptRoot
$ProjectPython = Join-Path $ProjectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $ProjectPython)) { $ProjectPython = 'python' }
if (-not $DjangoArgs) { $DjangoArgs = @('runserver') }
Push-Location -LiteralPath $ProjectRoot
try { & $ProjectPython manage.py @DjangoArgs; $DjangoExitCode = $LASTEXITCODE }
finally { Pop-Location }
exit $DjangoExitCode
