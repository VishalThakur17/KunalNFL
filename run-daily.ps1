$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
python nfl_report.py --send *>> "$PSScriptRoot\daily.log"
exit $LASTEXITCODE
