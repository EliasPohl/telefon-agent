# Richtet das Android-Handy als Gateway ein (Shizuku + android-voice-sip-agent) und macht den Echo-Test.
# Handy und PC im selben WLAN. Auf dem Handy vorher:
#   Einstellungen > Sicherheit und Datenschutz > Auto Blocker: aus
#   Entwickleroptionen (7x auf Buildnummer) > Wireless-Debugging: an
# Aufruf: .\handy-einrichten.ps1          (Kopplung, Installation, Shizuku, Akku, Echo-Test)
#         .\handy-einrichten.ps1 -Weiter  (schon gekoppelt: nur verbinden und weitermachen)
# Den Kopplungscode tippst du selbst ein; das Skript sieht und speichert ihn nicht.
param([switch]$Weiter, [string]$Ziel)
$ErrorActionPreference = 'Stop'

$adb = Join-Path $env:LOCALAPPDATA 'Android\Sdk\platform-tools\adb.exe'
$apks = 'C:\Brain\tools\apks'
$gatewayApk = Join-Path $apks 'voice-sip-agent-0.4.4.apk'
$shizukuApk = Join-Path $apks 'shizuku-v13.6.0.r1086.2650830c-release.apk'
# Geprueft am 16.12.2026: Datei-Pruefsummen und Signaturzertifikate (apksigner)
$erwartet = @{
    $gatewayApk = '14e0a3faf1aa3a4263537ddf84c50a4aad002c1150fbccdc3637854e8b9594b4'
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
Invoke-Adb connect $ziel
$env:ANDROID_SERIAL = $ziel
$modell = (& $adb shell getprop ro.product.model).Trim(); $android = (& $adb shell getprop ro.build.version.release).Trim()
Write-Host "Verbunden: $modell, Android $android"

# 2. Installieren (bestehende Installationen bleiben, -r aktualisiert)
Invoke-Adb install -r $shizukuApk | Out-Null; Write-Host 'Shizuku installiert.'
Invoke-Adb install -r $gatewayApk | Out-Null; Write-Host 'Gateway-App installiert.'

# 3. Shizuku starten (wie start.sh von Shizuku: den Starter aus dem App-Verzeichnis ausfuehren)
& $adb shell monkey -p $shizuku -c android.intent.category.LAUNCHER 1 | Out-Null
Start-Sleep 3
$ErrorActionPreference = 'Continue'  # PowerShell 5.1 macht aus stderr von adb sonst einen Abbruch
$ausgabe = & $adb shell 'sh /sdcard/Android/data/moe.shizuku.privileged.api/start.sh' 2>&1 | Out-String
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

# 7. Machbarkeitstest: Echo
Send-Befehl '--es', 'op', 'provision', '--es', 'target', 'handy'  # ohne Ziel weist die App jeden Anruf ab, auch im Echo-Modus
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
