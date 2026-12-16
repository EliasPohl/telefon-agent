# Schritt 2: Secrets aus .env in ROFL laden, Enclave-IDs eintragen, App starten.
# Fragt nach dem Wallet-Passwort. Zeigt nie Werte aus .env an.
$ErrorActionPreference = 'Stop'
Set-Location 'C:\Brain\telefon-agent'
$oasis = Join-Path $env:LOCALAPPDATA 'Programs\oasis\oasis_cli_0.25.0_windows_amd64\oasis.exe'

$pflicht = 'ANTHROPIC_API_KEY','DEEPGRAM_API_KEY','TWILIO_ACCOUNT_SID','TWILIO_AUTH_TOKEN',
           'TWILIO_NUMMER','EIGENTUEMER_NUMMERN','EIGENTUEMER_PIN'
$werte = @{}
foreach ($zeile in Get-Content .env) {
    if ($zeile -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)$') { $werte[$Matches[1]] = $Matches[2].Trim() }
}
$fehlt = $pflicht | Where-Object { -not $werte[$_] }
if ($fehlt) { throw "In .env fehlt noch ein Wert fuer: $($fehlt -join ', ')" }

function Invoke-Oasis([string[]]$argumente) {
    & $oasis @argumente
    if ($LASTEXITCODE -ne 0) { throw "oasis $($argumente -join ' ') fehlgeschlagen ($LASTEXITCODE)" }
}

Invoke-Oasis @('rofl', 'secret', 'import', '.env', '--force')
Invoke-Oasis @('rofl', 'update')
Invoke-Oasis @('rofl', 'deploy')
Invoke-Oasis @('rofl', 'machine', 'show')
Write-Host "Fertig: Secrets gesetzt, App aktualisiert und gestartet."
