# Richtet das Android-Handy als Gateway ein (Shizuku + android-voice-sip-agent) und macht den Echo-Test.
# Handy und PC im selben WLAN. Auf dem Handy vorher:
#   Einstellungen > Sicherheit und Datenschutz > Auto Blocker: aus
#   Entwickleroptionen (7x auf Buildnummer) > Wireless-Debugging: an
# Aufruf: .\handy-einrichten.ps1          (Kopplung, Installation, Shizuku, Akku, SIP-Konto, Echo-Test)
#         .\handy-einrichten.ps1 -Weiter  (schon gekoppelt: nur verbinden und weitermachen)
# Den Kopplungscode tippst du selbst ein; das Skript sieht und speichert ihn nicht.
param([switch]$Weiter, [string]$Ziel, [string]$NamiServer = '100.74.130.16')
$ErrorActionPreference = 'Stop'

$adb = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'
$apks = 'C:\Brain\tools\apks'
# Eigene Version von android-voice-sip-agent 0.4.4 (GPL-2.0): uebernimmt Anrufe nur, wenn Nami per SIP angemeldet ist,
# sonst klingelt das Handy normal. Quelle: C:\Brain\tools\voice-sip-agent, Branch nur-wenn-registriert.
$gatewayApk = Join-Path $apks 'voice-sip-agent-0.4.4-nami.1.apk'
$shizukuApk = Join-Path $apks 'shizuku-v13.6.0.r1086.2650830c-release.apk'
# Shizuku geprueft am 16.12.2026 (Pruefsumme und Signaturzertifikat, apksigner); Gateway-App am 23.12.2026 selbst gebaut
$erwartet = @{
    $gatewayApk = '8e30e2bac318d242f49cb0ba87cd5be88ec42a0c1eabbe63d2ebb0006e8c8247'
    $shizukuApk = '6e273ab0e991c4e79bc8b1bbb9b9dd739ccac1a8712a541a214078886b7b790f'
}
$gateway = 'io.github.sparkcyf.voicesipagent'
$shizuku = 'moe.shizuku.privileged.api'
$empfaenger = "$gateway/$gateway.app.AdbControlReceiver"

function Invoke-Adb { & $adb @args; if ($LASTEXITCODE) { throw "adb $($args -join ' ') ist fehlgeschlagen." } }
function Wait-Enter([string]$text) { Read-Host "`n>> $text  (danach Enter)" | Out-Null }
function Send-Befehl([string[]]$rest) { Invoke-Adb shell am broadcast -n $empfaenger @rest | Out-Null }

if (-not (Test-Path $adb)) { throw "adb fehlt: $adb" }
foreach ($f in $erwartet.Keys) {
    if ((Get-FileHash $f -Algorithm SHA256).Hash.ToLower() -ne $erwartet[$f]) { throw "Pruefsumme passt nicht: $f. Abbruch." }
}
Write-Host 'APK-Pruefsummen ok.'

# 1. Koppeln und verbinden
if (-not $Weiter) {
    Write-Host "`nAm Handy: Wireless-Debugging > 'Geraet mit Kopplungscode koppeln'. Dort stehen Adresse:Port und ein Code."
    $paar = Read-Host 'Adresse:Port aus dem Kopplungsfenster (z. B. 192.168.178.23:37099)'
    & $adb pair $paar   # fragt hier nach dem Code; den tippst du selbst
    if ($LASTEXITCODE) { throw 'Kopplung fehlgeschlagen. Code abgelaufen? Einfach neu starten.' }
}
Write-Host "`nAm Handy im Wireless-Debugging-Fenster oben: 'IP-Adresse und Port' (nicht der Kopplungs-Port)."
$ziel = if ($Ziel) { $Ziel } else { Read-Host 'Adresse:Port fuer die Verbindung' }
if ($ziel -match ':') { Invoke-Adb connect $ziel }  # sonst schon per mDNS verbunden (Seriennummer)
$env:ANDROID_SERIAL = $ziel
$modell = (& $adb shell getprop ro.product.model).Trim(); $android = (& $adb shell getprop ro.build.version.release).Trim()
Write-Host "Verbunden: $modell, Android $android"

# 2. Installieren (bestehende Installationen bleiben, -r aktualisiert)
Invoke-Adb install -r $shizukuApk | Out-Null; Write-Host 'Shizuku installiert.'
$ErrorActionPreference = 'Continue'
$ausgabe = & $adb install -r $gatewayApk 2>&1 | Out-String
$ErrorActionPreference = 'Stop'
if ($ausgabe -match 'INSTALL_FAILED_UPDATE_INCOMPATIBLE') {
    # Die offizielle App ist mit einem anderen Schluessel signiert; Android laesst sie nur ersetzen, nicht aktualisieren
    Write-Host "`nAuf dem Handy ist die offizielle Gateway-App. Die eigene Version kann sie nur ersetzen:"
    Write-Host 'Deinstallieren loescht die Einstellungen der App (SIP-Konto, Schalter). Das Skript traegt sie danach neu ein.'
    if ((Read-Host '>> Offizielle Gateway-App jetzt deinstallieren? (j/n)') -notmatch '^j') { throw 'Abgebrochen, nichts geaendert.' }
    Invoke-Adb uninstall $gateway | Out-Null
    Invoke-Adb install $gatewayApk | Out-Null
} elseif ($ausgabe -notmatch 'Success') { throw "Installation fehlgeschlagen: $($ausgabe.Trim())" }
Write-Host 'Gateway-App (eigene Version) installiert.'

# 3. Shizuku starten. Selbststart nach einem Neustart (ab 13.6, ohne PC, im Heim-WLAN) braucht WRITE_SECURE_SETTINGS
#    und einen Start in der Shizuku-App ueber kabelloses Debugging; ein Start vom PC zaehlt dafuer nicht.
Invoke-Adb shell pm grant $shizuku android.permission.WRITE_SECURE_SETTINGS
& $adb shell monkey -p $shizuku -c android.intent.category.LAUNCHER 1 | Out-Null
Wait-Enter "Am Handy in Shizuku: 'Ueber kabelloses Debugging starten' > koppeln (falls gefragt) > Starten. Laeuft es, zeigt Shizuku 'laeuft'."
$ErrorActionPreference = 'Continue'  # PowerShell 5.1 macht aus stderr von adb sonst einen Abbruch
# Der Start in Shizuku startet adb am Handy neu (neuer Port): alte Verbindung trennen, ueber mDNS neu verbinden
if ($ziel -match ':') { & $adb disconnect $ziel 2>&1 | Out-Null }
Remove-Item Env:ANDROID_SERIAL
& $adb wait-for-device
$env:ANDROID_SERIAL = (& $adb get-serialno).Trim()
$ausgabe = if ((& $adb shell ps -A 2>&1 | Out-String) -match 'shizuku_server') { 'already running' } else { '' }
if ($ausgabe -notmatch 'already running') {
    Write-Host 'Shizuku laeuft noch nicht; ich starte es vom PC. Dann startet es nach einem Neustart nicht von selbst.'
    $ausgabe = & $adb shell 'sh /sdcard/Android/data/moe.shizuku.privileged.api/start.sh' 2>&1 | Out-String
}
if ($ausgabe -notmatch 'exit with 0|already running') {
    # Shizuku 13.6 legt start.sh erst beim Start ueber die App an; der Starter liegt im App-Verzeichnis
    $apkPfad = ((& $adb shell pm path $shizuku | Select-Object -First 1) -replace '^package:', '').Trim()
    $ausgabe = & $adb shell ($apkPfad -replace '/base\.apk$', '/lib/arm64/libshizuku.so') 2>&1 | Out-String
}
$ErrorActionPreference = 'Stop'
if ($ausgabe -notmatch 'exit with 0|already running') { Write-Host ($ausgabe | Out-String); throw 'Shizuku startet nicht.' }
Write-Host 'Shizuku laeuft.'

# 4. Akku: beide Apps vom Doze-Schlaf ausnehmen
foreach ($p in $shizuku, $gateway) { Invoke-Adb shell dumpsys deviceidle whitelist "+$p" | Out-Null }
Write-Host 'Akku-Ausnahmen gesetzt (Shizuku, Gateway-App).'

# 5. App oeffnen, Freigabe durch dich
& $adb shell monkey -p $gateway -c android.intent.category.LAUNCHER 1 | Out-Null
Wait-Enter "Am Handy in der App: Status > Health > 'Grant Shizuku' tippen und erlauben. 'Take over calls' muss an sein."

# 6. Ton wie auf den getesteten Samsung-Geraeten: Direct telephony, lokale Stummschaltung aus
Send-Befehl '--es', 'op', 'provision', '--ei', 'audio_method', '2'
Send-Befehl '--es', 'op', 'earpiece-mute', '--ez', 'on', 'false'
Invoke-Adb logcat -c
Send-Befehl '--es', 'op', 'status'
Start-Sleep 2
Write-Host "`nStatus der App:"
$appPid = (& $adb shell pidof $gateway).Trim()  # nur Zeilen der Gateway-App, keine anderen Apps
if ($appPid) { & $adb logcat -d --pid=$appPid | Select-Object -Last 12 }

# 7. Namis SIP-Konto eintragen. Das Passwort geht nur aus der .env an adb und wird nie ausgegeben.
$w = @{}
Get-Content (Join-Path $PSScriptRoot '.env') | ForEach-Object { if ($_ -match '^(SIP_GATEWAY_BENUTZER|SIP_GATEWAY_PASSWORT)=(.*)$') { $w[$Matches[1]] = $Matches[2].Trim() } }
if (-not $w.SIP_GATEWAY_BENUTZER -or $w.SIP_GATEWAY_PASSWORT -notmatch '^[A-Za-z0-9]+$') { throw 'SIP_GATEWAY_* in der .env fehlt oder hat ein unerwartetes Format.' }
$ca = '/data/local/tmp/nami.pem'  # dort darf die App lesen; ihr eigener Ordner unter /sdcard nicht
Invoke-Adb push (Join-Path $PSScriptRoot 'nami-sip-zertifikat.pem') $ca | Out-Null; Invoke-Adb shell chmod 644 $ca
Send-Befehl '--es', 'op', 'provision', '--es', 'server', $NamiServer, '--ei', 'port', '5061', '--es', 'transport', 'tls', '--es', 'srtp', 'optional',
    '--es', 'domain', $NamiServer, '--es', 'user', $w.SIP_GATEWAY_BENUTZER, '--es', 'password', "'$($w.SIP_GATEWAY_PASSWORT)'",
    '--es', 'target', $w.SIP_GATEWAY_BENUTZER, '--es', 'tls_ca', $ca, '--ez', 'tls_verify', 'true'
$w.Clear()
Write-Host "SIP-Konto fuer Nami ($NamiServer) eingetragen."

# 8. Machbarkeitstest: Echo
Send-Befehl '--es', 'op', 'loopback', '--ez', 'on', 'true'
Write-Host "`nEcho-Modus ist AN. Ruf jetzt von einem anderen Telefon deine Handynummer an."
Write-Host 'Die App nimmt ab und spielt alles zurueck: Hoerst du deine eigene Stimme, klappt der Anrufton in beide Richtungen.'
$ergebnis = Read-Host "`n>> Eigene Stimme gehoert? (j/n)"
Send-Befehl '--es', 'op', 'loopback', '--ez', 'on', 'false'
Write-Host 'Echo-Modus wieder AUS.'
if ($ergebnis -match '^j') {
    Write-Host "`nMachbarkeitstest bestanden. Weiter mit ANLEITUNG.md, Abschnitt 'Handy als Gateway', Schritt 3 (Tailscale)."
} else {
    Write-Host "`nKein Ton: Dann blockiert das Handy den Anrufton. Einmal mit '--ei audio_method 0' (Automatic) wiederholen; sonst SIP-Nummer nehmen."
}
