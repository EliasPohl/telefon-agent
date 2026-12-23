# Eigene Version der Gateway-App

Eine Kopie von [android-voice-sip-agent](https://github.com/sparkcyf/android-voice-sip-agent) v0.4.4 (GPL-2.0) mit einer kleinen Änderung. Sie ist nur für die private Nutzung gedacht.

**Warum:** Die offizielle App übernimmt einen Anruf auch dann, wenn Nami gerade nicht erreichbar ist. Sie kommt dann nicht zu Nami durch und legt auf, der Anrufer hört „besetzt“.
Die eigene Version lässt den Anruf beim Handy, solange das SIP-Konto nicht angemeldet ist. Dann klingelt das Handy ganz normal.

**Wie schnell sie merkt, dass Nami weg ist:** Der Registrar vergibt die Anmeldung nur für 60 s (`ANMELDE_DAUER` in `telefon_agent/adapter/sip_registrar.py`). Nach spätestens etwa einer Minute klingelt das Handy wieder normal.

## Bauen
1. Quellcode holen und den Patch einspielen:
   `git clone --branch v0.4.4 https://github.com/sparkcyf/android-voice-sip-agent` und danach `git am nur-wenn-registriert.patch`
2. Die SIP-Bibliothek in einem Linux-Container bauen. Das Skript `nativ-bauen.sh` holt NDK r28c, OpenSSL, Opus und PJSIP aus den offiziellen Quellen:
   `MSYS_NO_PATHCONV=1 docker run --rm -v vsa-bau:/work -v "<repo>:/repo" -v "<dieser Ordner>:/bau:ro" python:3.12-slim bash /bau/nativ-bauen.sh`
3. Das APK mit der Java-Laufzeit von Android Studio bauen:
   `gradlew :app:assembleRelease` mit den Signier-Angaben als `-Pvsa.signing.*`.
   - Der Schlüssel liegt nur lokal unter `%USERPROFILE%\.nami-app-schluessel\` und gehört nie ins Git.
   - Fehlt er, wird das APK unsigniert gebaut.

Ergebnis vom 23.12.2026:
- Datei: `C:\Brain\tools\apks\voice-sip-agent-0.4.4-nami.1.apk`
- SHA-256: `8e30e2bac318d242f49cb0ba87cd5be88ec42a0c1eabbe63d2ebb0006e8c8247`
- Zertifikat: `CN=Nami Gateway (privat)`, SHA-256 `30887b6dc92f8b4208dad1ec20a457755dd6c8623a677f359d3b1f877bf2ae08`

## Installieren
Das macht `handy-einrichten.ps1`. Die eigene Version ist anders signiert als die offizielle. Deshalb muss die offizielle App erst deinstalliert werden, und dabei gehen ihre Einstellungen verloren. Das Skript fragt vorher nach und trägt das SIP-Konto danach neu ein.
