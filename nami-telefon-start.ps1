# Startet Nami zu Hause mit dem Handy als Gateway (SIP_MODUS=server, compose.zuhause.yaml).
#   .\nami-telefon-start.ps1              starten bzw. aktualisieren, Status zeigen
#   .\nami-telefon-start.ps1 -Autostart   zusaetzlich bei jeder Windows-Anmeldung starten
#   .\nami-telefon-start.ps1 -Stopp       anhalten
# Gibt nie Schluessel, Passwoerter oder Nummern aus. Fehlende Zufallswerte (Gateway-Passwort,
# lokaler Datenschluessel) erzeugt es selbst und schreibt sie nur in die .env.
param([switch]$Autostart, [switch]$Stopp)
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$envDatei = Join-Path $PSScriptRoot '.env'
$compose = @('compose', '-f', 'compose.zuhause.yaml')

function Read-EnvDatei {
    $w = @{}
    foreach ($z in [IO.File]::ReadAllLines($envDatei)) {
        if ($z -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)$') { $w[$Matches[1]] = $Matches[2].Trim() }
    }
    $w
}
function Set-EnvWert([string]$name, [string]$wert) {
    $zeilen = [Collections.Generic.List[string]]([IO.File]::ReadAllLines($envDatei))
    $i = $zeilen.FindIndex([Predicate[string]] { param($z) $z -match "^$name=" })
    if ($i -ge 0) { $zeilen[$i] = "$name=$wert" } else { $zeilen.Add("$name=$wert") }
    [IO.File]::WriteAllLines($envDatei, [string[]]$zeilen, (New-Object Text.UTF8Encoding($false)))
}
function New-Zufall([int]$zeichen) {
    $abc = 'ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz23456789'
    $b = New-Object byte[] $zeichen
    [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    -join ($b | ForEach-Object { $abc[$_ % $abc.Length] })
}

if ($Stopp) { docker @compose down; return }
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw 'Docker Desktop fehlt oder laeuft nicht.' }

$w = Read-EnvDatei
if (-not $w.SIP_GATEWAY_BENUTZER) { Set-EnvWert 'SIP_GATEWAY_BENUTZER' 'handy'; Write-Host 'SIP_GATEWAY_BENUTZER=handy eingetragen.' }
if (-not $w.SIP_GATEWAY_PASSWORT) { Set-EnvWert 'SIP_GATEWAY_PASSWORT' (New-Zufall 24); Write-Host 'SIP_GATEWAY_PASSWORT zufaellig erzeugt (steht nur in der .env, fuer die App dort abschreiben).' }
if ($w.LOKALER_SCHLUESSEL_HEX -notmatch '^[0-9a-fA-F]{64,}$') {
    if ($w.LOKALER_SCHLUESSEL_HEX) { throw 'LOKALER_SCHLUESSEL_HEX hat ein falsches Format; nicht ueberschrieben, bitte pruefen.' }
    $b = New-Object byte[] 32; [Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($b)
    Set-EnvWert 'LOKALER_SCHLUESSEL_HEX' (-join ($b | ForEach-Object { $_.ToString('x2') }))
    Write-Host 'LOKALER_SCHLUESSEL_HEX erzeugt (verschluesselt Namis Notizen; nicht verlieren).'
}
$w = Read-EnvDatei

# Formatpruefung, nur ok/falsch
$regeln = [ordered]@{
    ANTHROPIC_API_KEY = '^sk-ant-\S+$'
    DEEPGRAM_API_KEY  = '^\S{32,}$'
    EIGENTUEMER_PIN   = '^[0-9]{4,12}$'
    TAILSCALE_AUTHKEY = '^tskey-auth-\S+$'
}
$falsch = @($regeln.Keys | Where-Object { $w[$_] -notmatch $regeln[$_] })
foreach ($n in $regeln.Keys) { Write-Host ("{0,-20} {1}" -f $n, $(if ($falsch -contains $n) { 'falsch/leer' } else { 'ok' })) }
if ($falsch) { throw "Bitte in der .env eintragen: $($falsch -join ', ')" }

$ErrorActionPreference = 'Continue'  # PowerShell 5.1 macht aus Docker-Fortschritt auf stderr sonst einen Abbruch
docker @compose up -d --build 2>&1 | Out-Host
$ErrorActionPreference = 'Stop'
if ($LASTEXITCODE) { throw 'docker compose ist fehlgeschlagen.' }

$gesund = $null
foreach ($i in 1..60) {
    try { $gesund = Invoke-RestMethod -Uri 'http://127.0.0.1:8080/gesund' -TimeoutSec 3; break } catch { Start-Sleep 2 }
}
if (-not $gesund) { throw 'Nami antwortet nicht. Log: docker compose -f compose.zuhause.yaml logs telefon-agent' }

# Zertifikat fuer die Gateway-App (oeffentlich, kein Geheimnis)
$id = (docker @compose ps -q telefon-agent)
docker cp "${id}:/daten/sip/sip-zertifikat.pem" (Join-Path $PSScriptRoot 'nami-sip-zertifikat.pem') | Out-Null
$zeile = docker @compose logs telefon-agent 2>&1 | Select-String 'SIP-Server bereit' | Select-Object -Last 1
Write-Host ''
Write-Host "SIP-Server:          $(if ($zeile) { ($zeile -split 'bereit auf ')[1] -replace ' \(TLS\).*', '' } else { 'noch nicht bereit' })  (Transport TLS)"
Write-Host "Zertifikat fuer App: nami-sip-zertifikat.pem  $(if ($zeile) { 'SHA-256 ' + ($zeile -split 'SHA-256 ')[1] })"
Write-Host "Nami registriert:    $($gesund.sip_registriert)"
Write-Host "Handy angemeldet:    $($gesund.gateway_angemeldet)"
if ($gesund.sip_fehler) { Write-Host "Fehler:              $($gesund.sip_fehler)" }

if ($Autostart) {
    $aktion = New-ScheduledTaskAction -Execute 'powershell.exe' -Argument "-NoProfile -WindowStyle Hidden -File `"$PSCommandPath`""
    $ausloeser = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
    $ausloeser.Delay = 'PT1M'  # Docker Desktop braucht nach der Anmeldung etwas
    Register-ScheduledTask -TaskName 'Nami Telefon' -Action $aktion -Trigger $ausloeser -Force | Out-Null
    Write-Host "Autostart eingerichtet (Aufgabenplanung: 'Nami Telefon'). Entfernen: Unregister-ScheduledTask 'Nami Telefon'"
}
