# Schnellstart: Twilio-Nummer holen, Formate pruefen, schritt2.ps1 (Secrets, update, deploy),
# Twilio-Webhook auf die Proxy-Adresse setzen, auf /gesund warten.
# Gibt nie Schluessel, Tokens oder Nummern aus. Fragt (in schritt2.ps1) nach dem Wallet-Passwort.
param([switch]$Trocken)  # nur .env laden und Formate pruefen, nichts aendern
$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
$envDatei = Join-Path $PSScriptRoot '.env'
$oasis = Join-Path $env:LOCALAPPDATA 'Programs\oasis\oasis_cli_0.25.0_windows_amd64\oasis.exe'

function Read-EnvDatei {
    $w = @{}
    foreach ($z in [IO.File]::ReadAllLines($envDatei)) {
        if ($z -match '^\s*([A-Z0-9_]+)\s*=\s*(.*)$') { $w[$Matches[1]] = $Matches[2].Trim() }
    }
    $w
}
function Set-EnvWert([string]$name, [string]$wert) {
    $zeilen = [IO.File]::ReadAllLines($envDatei) | ForEach-Object { if ($_ -match "^$name=") { "$name=$wert" } else { $_ } }
    [IO.File]::WriteAllLines($envDatei, [string[]]$zeilen, (New-Object Text.UTF8Encoding($false)))
}
function Invoke-Twilio([string]$methode, [string]$pfad, $body = $null) {
    $paar = [Convert]::ToBase64String([Text.Encoding]::ASCII.GetBytes("$($script:w.TWILIO_ACCOUNT_SID):$($script:w.TWILIO_AUTH_TOKEN)"))
    $url = "https://api.twilio.com/2010-04-01/Accounts/$($script:w.TWILIO_ACCOUNT_SID)/$pfad"
    Invoke-RestMethod -Method $methode -Uri $url -Headers @{ Authorization = "Basic $paar" } -Body $body
}

$regeln = [ordered]@{
    ANTHROPIC_API_KEY   = '^sk-ant-\S+$'
    DEEPGRAM_API_KEY    = '^\S{32,}$'
    TWILIO_ACCOUNT_SID  = '^AC[0-9a-fA-F]{32}$'
    TWILIO_AUTH_TOKEN   = '^[0-9a-fA-F]{32}$'
    TWILIO_NUMMER       = '^\+[0-9]{8,15}$'
    EIGENTUEMER_NUMMERN = '^\+[0-9][0-9 ,+]{7,}$'
    EIGENTUEMER_PIN     = '^[0-9]{4,12}$'
    VERWALTUNG_TOKEN    = '^\S{32,}$'
}
$script:w = Read-EnvDatei

# b) Twilio-Nummer holen, falls leer oder falsch
$nummerSid = $null
if (-not $Trocken -and $w.TWILIO_ACCOUNT_SID -match $regeln.TWILIO_ACCOUNT_SID -and $w.TWILIO_AUTH_TOKEN -match $regeln.TWILIO_AUTH_TOKEN) {
    $liste = (Invoke-Twilio GET 'IncomingPhoneNumbers.json').incoming_phone_numbers
    if (-not $liste) { throw 'Twilio: keine aktive Nummer im Konto. Nichts gekauft.' }
    $nummerSid = $liste[0].sid
    if ($w.TWILIO_NUMMER -notmatch $regeln.TWILIO_NUMMER) {
        Set-EnvWert 'TWILIO_NUMMER' $liste[0].phone_number
        $script:w = Read-EnvDatei
        Write-Host 'TWILIO_NUMMER aus dem Twilio-Konto eingetragen.'
    }
}

# c) Formatpruefung, nur ok/falsch
$falsch = @()
foreach ($k in $regeln.Keys) {
    $ok = [string]$w[$k] -match $regeln[$k]
    Write-Host ("{0,-20} {1}" -f $k, $(if ($ok) { 'ok' } else { 'falsch' }))
    if (-not $ok) { $falsch += $k }
}
if ($falsch) { throw "Bitte in .env pruefen: $($falsch -join ', ')" }
if ($Trocken) { Write-Host 'Trockenlauf: Formate ok, nichts geaendert.'; return }

# d) Secrets, update, deploy
& powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'schritt2.ps1')
if ($LASTEXITCODE -ne 0) { throw "schritt2.ps1 fehlgeschlagen ($LASTEXITCODE)" }

# e) Proxy-Adresse (die Maschine braucht nach dem Deploy etwas Zeit)
$adresse = $null
for ($i = 0; $i -lt 18 -and -not $adresse; $i++) {
    $text = (& $oasis rofl machine show 2>&1) -join "`n"
    if ($text -match 'p8080\.[A-Za-z0-9.\-]+\.rofl\.app') { $adresse = $Matches[0] } else { Start-Sleep 10 }
}
if (-not $adresse) { throw 'Keine Proxy-Adresse p8080...rofl.app in "oasis rofl machine show" gefunden.' }
Write-Host "Proxy-Adresse: https://$adresse"

# f) Twilio-Webhook setzen
Invoke-Twilio POST "IncomingPhoneNumbers/$nummerSid.json" @{ VoiceUrl = "https://$adresse/twilio/anruf"; VoiceMethod = 'POST' } | Out-Null
Write-Host 'Twilio: eingehende Anrufe gehen jetzt an /twilio/anruf.'

# g) auf /gesund warten (max. 3 Minuten)
$ende = (Get-Date).AddMinutes(3)
while ($true) {
    try { $g = Invoke-RestMethod "https://$adresse/gesund" -TimeoutSec 10; break }
    catch { if ((Get-Date) -gt $ende) { throw "/gesund antwortet nach 3 Minuten nicht: $($_.Exception.Message)" }; Start-Sleep 10 }
}
Write-Host "/gesund: $($g | ConvertTo-Json -Compress -Depth 3)"
Write-Host 'Fertig. Ruf jetzt deine Twilio-Nummer an.'
