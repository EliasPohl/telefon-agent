# Schritt 1: ROFL-App im Testnetz registrieren und bauen. Fragt nach dem Wallet-Passwort.
$ErrorActionPreference = 'Stop'
Set-Location 'C:\Brain\telefon-agent'
$oasis = Join-Path $env:LOCALAPPDATA 'Programs\oasis\oasis_cli_0.25.0_windows_amd64\oasis.exe'

& $oasis rofl create --network testnet --account telefon
if ($LASTEXITCODE -ne 0) { throw "oasis rofl create fehlgeschlagen ($LASTEXITCODE)" }

& $oasis rofl build
if ($LASTEXITCODE -ne 0) { throw "oasis rofl build fehlgeschlagen ($LASTEXITCODE)" }

Write-Host "Fertig: App registriert und gebaut."
