# Anleitung: Telefon-Agent im Oasis-Testnetz starten (Schritt S0)

Diese Schritte machst du selbst, weil sie Konten, Schlüssel oder Zustimmungen
brauchen. Schlüssel und Telefonnummern gibst du nie in den Chat, sondern nur in
dein eigenes Terminal.

**Was es kostet:** Das Testnetz ist kostenlos (Test-Tokens). Deepgram und
Anthropic geben Startguthaben; für die Tests reichen wenige Dollar
Anthropic-Guthaben. Telefoniert wird über einen beliebigen SIP-Anbieter
(Standard) oder optional über Twilio.

> **Kündigen nicht vergessen:** Viele SIP-Anbieter sind im ersten Jahr kostenlos
> und verlängern sich danach kostenpflichtig (z. B. sipload free: danach
> 14,99 €/Jahr, Kündigung 30 Tage vor Ablauf). Trag dir den Kündigungstermin
> gleich nach der Bestellung in den Kalender.

## Schnellstart (Windows, nach Schritt 5)

1. In `.env` einfügen: `ANTHROPIC_API_KEY`, `DEEPGRAM_API_KEY` und die
   SIP-Zugangsdaten deines Anbieters (`SIP_SERVER`, `SIP_BENUTZER`,
   `SIP_PASSWORT`, `SIP_NUMMER`, bei Bedarf `SIP_STUN`; siehe Abschnitt 8).
   Nur mit `TELEFONIE_ANBIETER=twilio`: stattdessen `TWILIO_AUTH_TOKEN`.
2. Speichern.
3. Ausführen:

```powershell
powershell -ExecutionPolicy Bypass -File los.ps1
```

Das Skript prüft die Formate (nur ok/falsch), setzt die Secrets, führt
`rofl update` und `rofl deploy` aus (fragt nach dem Wallet-Passwort) und wartet,
bis `/gesund` antwortet. Bei SIP meldet sich Nami selbst beim Anbieter an
(`sip_registriert: true`); nur bei Twilio setzt es zusätzlich den Webhook.
Mit `-Trocken` prüft es nur die Formate. Neu bauen unter Windows: `bauen-windows.ps1`.

## 1. Werkzeuge installieren (einmalig)

Auf deinem Rechner fehlt noch die Oasis CLI, Python 3.14 ist schon da.

1. Docker Desktop (Windows) installieren und starten.
2. Oasis CLI installieren: https://github.com/oasisprotocol/cli/releases
   (Windows-Zip entpacken, `oasis.exe` in einen Ordner im PATH legen).
   Test: `oasis --version`.

## 2. Wallet und Test-Tokens

```shell
oasis wallet create telefon --file.algorithm secp256k1-bip44
oasis wallet show telefon
```

Die Adresse (beginnt mit `oasis1…`) auf https://faucet.testnet.oasis.io
eintragen und Tokens anfordern. Eine Maschine kostet 5 TEST pro Stunde,
die App-Registrierung etwa 100 TEST. Bei Bedarf später nachfordern.

**Merk dir das Wallet-Passwort.** Ohne es kommst du nicht mehr an die App.

## 3. Konten für die Dienste

| Dienst | Wofür | Was du brauchst |
|---|---|---|
| Anthropic Console | Claude Haiku als Gehirn | API-Schlüssel |
| Deepgram | Spracherkennung (200 $ Startguthaben) | API-Schlüssel |
| SIP-Anbieter (Standard) | Telefonnummer und Anrufe | Server, Benutzer, Passwort, Nummer, ggf. STUN |
| Twilio (optional) | Telefonnummer und Anrufe | Account SID, Auth Token, eine Nummer |

Bei Twilio reicht für den Test das Probekonto mit einer günstigen US-Nummer.
Im Probekonto kann der Agent nur verifizierte Nummern anrufen, und vor jedem
Anruf läuft eine kurze Twilio-Ansage. Eine deutsche Nummer braucht Ausweis und
Adressnachweis und kommt erst später.

## 4. Image bauen

Am einfachsten über GitHub: Code in ein Repository legen, der Workflow
`.github/workflows/bauen.yml` testet und baut das Image und legt es auf
`ghcr.io` ab. Danach das Paket auf GitHub unter *Packages → telefon-agent →
Package settings* auf **Public** stellen (ROFL muss es laden können, Secrets
stehen nicht im Image).

In der Zusammenfassung des Workflow-Laufs steht die Zeile `Image: …@sha256:…`.
Diese komplette Zeile in `compose.yaml` bei `image:` eintragen. (Für den ersten
Stand ist das schon erledigt, das Image ist öffentlich.)

## 5. ROFL-App anlegen

Im Ordner mit `compose.yaml`:

```shell
oasis rofl init
oasis rofl create --network testnet --account telefon
```

In der neu entstandenen `rofl.yaml` die Ressourcen anpassen (Pocket TTS braucht
Speicher):

```yaml
resources:
  memory: 4096
  cpus: 2
  storage:
    kind: disk-persistent
    size: 4096
```

Dann bauen:

```shell
oasis rofl build
```

## 6. Secrets setzen

Jeden Wert so setzen (der Wert erscheint nirgends im Klartext auf der Chain):

```shell
echo -n "WERT" | oasis rofl secret set ANTHROPIC_API_KEY -
```

Nötig sind:

| Name | Inhalt |
|---|---|
| `ANTHROPIC_API_KEY` | Anthropic-Schlüssel |
| `DEEPGRAM_API_KEY` | Deepgram-Schlüssel |
| `TELEFONIE_ANBIETER` | `sip` (Standard) oder `twilio` |
| `SIP_SERVER`, `SIP_PORT` | Registrar des Anbieters, Port meist `5060` |
| `SIP_BENUTZER`, `SIP_PASSWORT` | SIP-Zugangsdaten (nicht das Login fürs Kundenportal, falls verschieden) |
| `SIP_NUMMER` | Rufnummer des SIP-Kontos, Format `+49…` |
| `SIP_STUN` | STUN-Server des Anbieters, z. B. `stun.anbieter.de:3478` (darf leer sein) |
| `SIP_TRANSPORT` | `udp` (Standard), `tcp` oder `tls` |
| `SIP_SRTP` | `pflicht`: jeder Anruf verschlüsselt (SRTP), nur zusammen mit `tls`; leer = aus |
| `TWILIO_ACCOUNT_SID` | nur für Twilio: beginnt mit `AC…` |
| `TWILIO_AUTH_TOKEN` | nur für Twilio: Auth Token |
| `TWILIO_NUMMER` | nur für Twilio: deine Twilio-Nummer, Format `+1…` |
| `EIGENTUEMER_NUMMERN` | deine eigene Handynummer, Format `+49…` |
| `KONTAKT_NUMMERN` | bekannte Nummern, mit Komma getrennt (darf leer sein) |
| `ANRUF_ZIELE_ERLAUBT` | Nummern, die der Agent anrufen darf (nur Leute, die zugestimmt haben) |
| `MAX_FREMDKOSTEN_PRO_TAG` | Tagesgrenze in US-Dollar für unbekannte Anrufer, Standard `0.25` (rund 50 Minuten). `0` = keine Grenze |
| `EIGENTUEMER_NAME` | dein Vorname, so nennt Nami dich am Telefon |
| `EIGENTUEMER_PIN` | 4–12 Ziffern; am Telefon über die Tasten eingeben und mit `#` abschließen (`*` löscht). Geht nicht durch Spracherkennung oder KI |
| `CODEWORT_GESPROCHEN` | nur als Rückfall: `1` erlaubt zusätzlich ein gesprochenes `CODEWORT` (Standard `0`) |
| `DEEPGRAM_HOST` | Standard `api.eu.deepgram.com` (EU); `api.deepgram.com` für die USA |
| `VERWALTUNG_TOKEN` | langes Zufallswort, z. B. `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `BRAIN_SCHLUESSEL_OEFFENTLICH` | erst für S2/S3 (siehe unten), vorerst weglassen |

Tipp: Statt einzeln geht auch `oasis rofl secret import .env` mit einer lokalen
`.env`-Datei (Vorlage: `.env.beispiel`). Die Datei danach löschen.

Danach:

```shell
oasis rofl update
```

## 7. Starten

```shell
oasis rofl deploy
oasis rofl machine show
```

Unter *Proxy* steht eine Adresse wie
`https://p8080.m123.test-proxy-a.rofl.app`. Der Agent erkennt seine Adresse
selbst, ein Neustart ist nicht nötig.

Prüfen: `https://<adresse>/gesund` im Browser öffnen. `"fehlt": []` heißt,
alles ist gesetzt.

## 8. Telefon verbinden

**SIP (Standard):** Nichts weiter zu tun.

Beispiel dus.net (öffentliche Werte, Zugangsdaten trägst du selbst ein):

| Variante | `SIP_SERVER` | `SIP_PORT` | `SIP_TRANSPORT` | `SIP_SRTP` | `SIP_STUN` |
|---|---|---|---|---|---|
| verschlüsselt (empfohlen) | `secure.dus.net` | `5061` | `tls` | `pflicht` | `stun.dus.net:3478` |
| Rückfall | `proxy.dus.net` | `5060` | `udp` oder `tcp` | leer | `stun.dus.net:3478` |

Die Tasten (PIN) gehen als RFC 4733 (Payload 101).
 Nami meldet sich mit den
`SIP_*`-Werten beim Anbieter an und hält die Anmeldung. Prüfen:
`https://<adresse>/gesund` zeigt `"sip_registriert": true`. Steht dort
`false`, nennt `sip_fehler` den Grund (meist Benutzer oder Passwort falsch).
Die PIN geht über die Tasten (RFC 4733), ausgehende Anrufe nur an
`ANRUF_ZIELE_ERLAUBT` und im Tageslimit.

**Twilio (optional, `TELEFONIE_ANBIETER=twilio`):** In der Twilio-Konsole bei deiner Nummer unter *Voice → A call comes in*:
Webhook, `https://<adresse>/twilio/anruf`, Methode `POST`. Speichern.

Jetzt Namis Nummer anrufen. Nami meldet sich, sagt dass sie eine KI ist,
und nimmt eine Nachricht auf.

## 9. Nachrichten und Messwerte abrufen

```shell
curl -H "Authorization: Bearer <VERWALTUNG_TOKEN>" https://<adresse>/verwaltung/nachrichten
curl -H "Authorization: Bearer <VERWALTUNG_TOKEN>" https://<adresse>/verwaltung/latenz
```

Die Nachrichten liegen verschlüsselt auf der Maschine. Der Schlüssel entsteht in
der Enklave und ist nur dort bekannt.

## 10. Ausgehender Anruf (nur mit Zustimmung des Angerufenen)

```shell
curl -X POST -H "Authorization: Bearer <VERWALTUNG_TOKEN>" -H "Content-Type: application/json" \
  -d '{"ziel": "+49…", "anlass": "Tisch für zwei am Freitag um 19 Uhr reservieren"}' \
  https://<adresse>/verwaltung/anruf
```

Nur Nummern aus `ANRUF_ZIELE_ERLAUBT`, höchstens 5 pro Tag.

## Aufräumen

Die Maschine ist für die bezahlte Zeit gemietet. Verlängern mit
`oasis rofl machine top-up`, anhalten mit `oasis rofl machine stop`
(wieder starten mit `oasis rofl machine restart`).
`oasis rofl machine remove` löscht die Maschine samt gespeicherten Nachrichten.

## Wenn etwas nicht geht

- `oasis rofl machine logs` zeigt nur Warnungen und Fehlerarten, nie Gesprächsinhalte
  (die Logs liegen unverschlüsselt beim Betreiber).
- Twilio-Fehler 11200: Adresse oder Webhook falsch. Notfalls die Adresse fest als Secret `OEFFENTLICHER_HOST` setzen.
- Anruf bricht nach 45 Sekunden ab: Die Zeitgrenzen in `compose.yaml`
  (`timeout_connection`) wurden nicht übernommen, `oasis rofl update` erneut ausführen.

---

# Handy als Gateway (kostenlos, eigene Nummer)

Statt einer gekauften SIP-Nummer kann dein eigenes Android-Handy Anrufe an Nami
weiterreichen: Die App [android-voice-sip-agent](https://github.com/sparkcyf/android-voice-sip-agent)
(Open Source, GPL) nimmt Mobilfunkanrufe an und gibt sie per SIP an Nami weiter, in beide
Richtungen. Nami läuft dafür auf deinem PC (oder später auf einem eigenen Server), nicht in
der Enklave: Die Enklave nimmt kein UDP an, der Ton braucht es aber.

So hängt es zusammen:

```
Anrufer ──Mobilfunk──▶ Handy (App + Shizuku) ──Tailscale (SIP/TLS, Ton SRTP)──▶ Nami auf dem PC
```

**Ehrlich vorweg:** Ein Galaxy S23+ mit Android 16 / One UI 8 ist für die App nicht getestet.
Getestet und mit Ton in beide Richtungen ist ein Galaxy A15 mit Android 16. Ob die
Aufnahme des Anruftons klappt, hängt vom Gerät ab (ein Redmi mit Android 16 lieferte vom
Anrufer nur Stille). Darum zuerst Schritt 1, bevor du irgendetwas anderes einrichtest.
Auch Anrufe nur über Mobilfunk (Handy nicht im WLAN) sind laut App noch nicht geprüft.

## 1. Machbarkeitstest (zuerst, ca. 15 Minuten)

1. **Samsung vorbereiten:**
   - *Einstellungen → Telefoninfo → Softwareinformationen* → 7× auf *Buildnummer* tippen.
   - *Einstellungen → Sicherheit und Datenschutz → Auto Blocker* → **aus**
     (sonst blockiert er Debugging und die Installation der App).
   - *Einstellungen → Entwickleroptionen* → *USB-Debugging* an, *Wireless-Debugging* an.
2. **Shizuku** aus dem Play Store installieren. In Shizuku *Kopplung* starten, dann unter
   *Wireless-Debugging → Gerät mit Kopplungscode koppeln* den Code in die
   Shizuku-Benachrichtigung tippen und in Shizuku *Start* wählen.
3. **Die App** (APK aus den Releases der GitHub-Seite oben) installieren und öffnen.
   Unter *Health* auf *Grant Shizuku* tippen. Der Status muss zeigen, dass der Anrufton
   abgegriffen werden kann (`isPstnCallAudioInterceptable` = ja).
4. **Ton einstellen:** *Cellular audio* auf **Direct telephony**,
   *Mute call audio on this phone* **aus**, speichern. Nur diese Kombination lieferte auf
   allen bisher getesteten Geräten Ton in beide Richtungen.
5. **Testanruf:** Mit dem Test der App (oder einem SIP-Programm am PC im selben WLAN) einen
   Anruf führen und prüfen: **Beide Seiten müssen sich hören.**

Hört eine Seite nichts, hier aufhören: Dann blockiert das Handy den Anrufton, und der Rest
lohnt sich nicht. Nimm dann eine SIP-Nummer (Abschnitt 8 oben).

## 2. Dauerbetrieb am Handy

- *Einstellungen → Akku → Hintergrundnutzungslimits → Nie in Standby versetzte Apps*:
  Shizuku, die App und Tailscale eintragen. Zusätzlich je App unter *Apps → … → Akku*
  „Nicht eingeschränkt“.
- *Einstellungen → Gerätewartung*: automatische Optimierung bzw. automatischen Neustart aus.
- **Nach jedem Neustart des Handys** Shizuku neu starten (Wireless-Debugging geht nur im
  WLAN, also zu Hause) und die App einmal öffnen. Sonst bleibt sie bei „Shizuku not running“.
- Achtung bei Updates auf One UI 8.5: Dort gibt es Berichte, dass Shizuku hängen bleibt.

## 3. Tunnel: Tailscale (kostenlos, auch unterwegs)

Tailscale verbindet Handy und Nami verschlüsselt, im WLAN wie im Mobilfunk. Am Router und in
der Windows-Firewall musst du nichts freigeben, auch nicht bei DS-Lite. Kostenlos ist der
Personal-Plan (privat, bis 6 Nutzer). Die Installation machst du selbst:

1. Auf [login.tailscale.com](https://login.tailscale.com) ein Konto anlegen.
2. Unter *Settings → Keys* einen Auth-Key erzeugen und in die `.env` als
   `TAILSCALE_AUTHKEY` eintragen. Damit meldet sich Namis Container selbst an.
3. Am Handy Tailscale aus dem Play Store installieren und mit demselben Konto anmelden.
   Kein Exit-Node. Unter *Einstellungen → Verbindungen → Weitere Verbindungseinstellungen →
   VPN → Zahnrad bei Tailscale* **„Always-on VPN“ an**, **„Verbindungen ohne VPN blockieren“
   aus** (sonst verlieren andere Apps das Internet).

Die App selbst nutzt kein VPN, der eine VPN-Platz unter Android bleibt also für Tailscale.
Ob Handy und PC direkt verbunden sind (gut für den Ton) oder über einen Ausweich-Server
(mehr Verzögerung, mögliche Ruckler), zeigt die Tailscale-App bzw. `tailscale status`
mit „direct“ oder „relay“.

## 4. Nami starten

Voraussetzung: Docker Desktop läuft. In der `.env` brauchst du `ANTHROPIC_API_KEY`,
`DEEPGRAM_API_KEY`, `EIGENTUEMER_PIN`, `EIGENTUEMER_NUMMERN` und `TAILSCALE_AUTHKEY`.
Den Rest erledigt das Skript:

```powershell
.\nami-telefon-start.ps1
```

Es erzeugt fehlende Zufallswerte (`SIP_GATEWAY_PASSWORT`, `LOKALER_SCHLUESSEL_HEX`) nur in
der `.env`, baut und startet Nami samt Tailscale (`compose.zuhause.yaml`) und zeigt am Ende:
SIP-Adresse (die Tailscale-Adresse von Nami), den SHA-256-Fingerabdruck des Zertifikats und
ob Nami und das Handy angemeldet sind. Mit `-Autostart` startet es bei jeder
Windows-Anmeldung mit, mit `-Stopp` hält es an.

Beim ersten Bau lädt Docker das Python-Grundimage und Pakete (einige GB, einmalig).

## 5. Die App mit Nami verbinden

In der App unter den SIP-Einstellungen:

| Feld | Wert |
|---|---|
| Server | die vom Skript gezeigte Adresse (`100.x.y.z`), Port `5061` |
| Transport | TLS |
| Benutzer / Passwort | `SIP_GATEWAY_BENUTZER` / `SIP_GATEWAY_PASSWORT` aus der `.env` |
| tlsVerify | an |
| tlsCa | Inhalt der Datei `nami-sip-zertifikat.pem` (liegt nach dem Start im Projektordner) |
| srtp | mandatory |

Prüfen: Der Fingerabdruck in der App muss dem vom Skript gezeigten entsprechen. Danach zeigt
`http://127.0.0.1:8080/gesund` am PC `"gateway_angemeldet": true`.

**Enger machen (empfohlen):** Nami nimmt Verbindungen nur aus dem Heimnetz und aus Tailscale
(`100.64.0.0/10`) an. Weil `100.64.0.0/10` auch das Netz mancher Internetanbieter ist, trage
in der `.env` die Tailscale-Adresse des Handys ein: `SIP_ERLAUBTE_NETZE=100.x.y.z/32`.

## Wie es sich verhält

- **Eingehend:** Die Nummer des Anrufers kommt vom Handy (`P-Asserted-Identity`) und zählt
  wie bisher: deine Nummern als Eigentümer (mit Tasten-PIN), alle anderen als unbekannt,
  höchstens 3 Anrufe je Nummer und Stunde.
- **Spam und Hinhalten:** gilt nur für unbekannte Nummern.
  - Werbung, Betrug, Bandansagen und Beschimpfungen: Nami legt mit einem festen Satz auf.
  - Stille: nach 12 Sekunden fragt sie nach, nach weiteren 12 legt sie auf (gilt für alle Anrufer).
  - Höchstens 4 Minuten je Gespräch, nach notierter Nachricht noch 1 Minute. Ständige Wiederholung beendet es früher.
  - Kurzmodus (100 Sekunden): ab der Tagesgrenze `MAX_FREMDKOSTEN_PRO_TAG` und für Nummern, die in 30 Tagen
    zweimal als Spam auffielen. Ab der doppelten Tagesgrenze hören Unbekannte „besetzt“.
  - Verstummt der Anrufer oder legt er auf, bevor etwas notiert ist, hält Nami das bisher Gesagte trotzdem fest.
  - Jedes automatische Ende steht mit Einstufung in den Nachrichten, damit ein Irrtum auffällt.
- **Abgehend:** Nami lässt das Handy wählen (`X-VSA-Dial`), weiterhin nur Nummern aus
  `ANRUF_ZIELE_ERLAUBT` und höchstens 5 pro Tag. Notrufnummern wählt die App nie.
- **Ein Gespräch gleichzeitig:** Das Handy kann nur eins, Nami auch.
- **Weiterleiten** an eine andere Nummer geht in diesem Modus (noch) nicht.
- Läuft der PC nicht, nimmt das Handy wieder normal ab.

## Später: eigener Server statt PC

Derselbe Aufbau läuft auf jedem Linux-Server mit Docker (`compose.zuhause.yaml`, gleiche
`.env`), dann darf der PC aus sein. Geprüft wurde Oracle Cloud „Always Free“ (Frankfurt,
2 ARM-Kerne, 12 GB): technisch passend (alle Teile gibt es für ARM, Sprachausgabe dort
besser über Deepgram), aber mit Haken: Kreditkarte nötig, Server mit wenig Last können
nach 7 Tagen zurückgenommen werden, freie Plätze in Frankfurt sind oft knapp, und der Ton
läge in einer fremden VM. Darum zuerst der PC zu Hause.

---

# S2 und S3: Brain anbinden

Danach kann Nami für dich im Brain suchen und dir Notizen in den Eingang legen,
beides nur nach PIN. Nachrichten von Anrufern gehen nicht ins Brain.

## Nami läuft auf demselben PC wie das Brain (compose.zuhause.yaml)

Oasis, Chain-Prüfung und `bruecke.toml` brauchst du dann nicht:

```powershell
.venv\Scripts\python.exe -m brain_bruecke frage "Was steht im Brain über Nami?"   # nur Motor testen
.\brain-bruecke-start.ps1            # verbinden, ab jetzt bei jeder Anmeldung
.\brain-bruecke-start.ps1 -Stopp     # trennen und Autostart entfernen
```

Voraussetzung: `brain-tunnel.key` und `BRAIN_SCHLUESSEL_OEFFENTLICH` (Schritt 1) sowie der
Zugang im Brain (Schritt 2). Die Brücke verbindet nur mit 127.0.0.1.

So rufst du an: PIN über die Tasten eingeben, mit Raute abschließen, dann fragen. Das
Handy-Gateway reicht Tasten nur als Ton weiter. Nami erkennt sie deshalb am Klang und
schaltet die Töne stumm, bevor der Ton zur Spracherkennung geht. Nach fünf falschen PINs
ist die Anmeldung für zwölf Stunden gesperrt, über alle Anrufe hinweg.

## Nami läuft in der Enklave

So funktioniert es: Auf dem Rechner mit dem Brain läuft die **Brain-Brücke**.
Sie wählt sich selbst in die Enklave ein (nur ausgehend, keine Portfreigabe im
Router). Vorher prüft sie auf der Oasis-Chain, dass dort nur dein Code
freigegeben ist und dass der Tunnel-Schlüssel von einer geprüften Enklave
stammt. Der Tunnel ist hybrid verschlüsselt (X25519 und ML-KEM-768). Die
Brücke gibt nur zwei Werkzeuge weiter: `suche` (dazu liest sie selbst die drei
besten Treffer nach) und `notiz_ablegen` (immer in den Eingang, nie mit Projekt).
Aus Fragen und Notizen entfernt sie Rufnummern und Mailadressen.

## 1. Brücke einrichten (auf dem Brain-Rechner)

```shell
pip install ".[bruecke]"
python -m brain_bruecke schluessel brain-tunnel.key
```

Die ausgegebene Zeile als Secret setzen und die App aktualisieren:

```shell
echo -n "<ausgabe>" | oasis rofl secret set BRAIN_SCHLUESSEL_OEFFENTLICH -
oasis rofl update
oasis rofl machine restart
```

Die Datei `brain-tunnel.key` bleibt auf dem Rechner und wird nie geteilt.

## 2. Zugang im Brain anlegen

In `~/.brain/policy.toml` einen eigenen Zugang eintragen (machst du selbst):

```toml
[zugang.telefon]
stufen = ["W"]
```

Nur Stufe W für den Anfang: Alles, was Nami liest, geht an Anthropic und den
Telefonie-Anbieter. P erst freigeben, wenn sie es wirklich braucht. Einzelne
Werkzeuge kann ein Zugang im Motor nicht sperren, deshalb lässt die Brücke
selbst nur `suche` und `notiz_ablegen` durch. Falls der Zugang danach noch
keine Rechte hat: in der Brain-App verbinden (oder `brain verbinden an --policy`).

## 3. Konfiguration

`brain_bruecke/bruecke.beispiel.toml` nach `bruecke.toml` kopieren und ausfüllen:

- `adresse`: `wss://<adresse aus Schritt 7>/brain/tunnel`
- `app_id`: steht in `rofl.yaml` (beginnt mit `rofl1`)
- `erwartete_enclaves`: die Code-Fingerabdrücke aus `rofl.yaml` unter `policy.enclaves`
- `[motor]`: Pfad zum Brain-Motor eintragen (`<LOCALAPPDATA>` ersetzen)

Prüfen und starten:

```shell
python -m brain_bruecke pruefen bruecke.toml
python -m brain_bruecke starten bruecke.toml
```

`https://<adresse>/gesund` zeigt dann `"brain_verbunden": true`.

Wenn der Rechner aus ist, arbeitet Nami einfach als Mailbox weiter.

## Kosten je Dienst

Zeigt pro Dienst (Claude API, Deepgram, Twilio, sipload, Oasis ROFL, ThunderPhone), was gezählt wurde
(heute, Monat, gesamt, je Gespräch) und was die Anbieter selbst melden (Monatskosten, Guthaben, Gratis-Rest),
dazu feste Gebühren. Nur Beträge, keine Gesprächsinhalte, keine Schlüssel.

- Kommandozeile: `.venv\Scripts\python.exe -m telefon_agent.kostenbericht` (liest `.env` und `lokal-daten\`)
- Laufender Agent: `GET /verwaltung/kosten/dienste` mit `Authorization: Bearer <VERWALTUNG_TOKEN>`
  (`?frisch=true` fragt die Anbieter sofort neu, sonst höchstens alle 10 Minuten)
- Nami-Dashboard: `python werkzeuge\jarvis_kosten_einbau.py C:\Brain\nami\jarvis-code` (Kostenkarte „Je Dienst“, legt .alt-kosten-Sicherungen an)

Optionale Schlüssel in `.env` (nur lesen):

| Variable | Wofür | Woher |
|---|---|---|
| `ANTHROPIC_ADMIN_KEY` | Claude-Kosten des Kontos (Cost API). Nur Admin-Schlüssel, der persönliche `sk-ant-usr…` bekommt 401; das Konto muss dafür eine Organisation sein | Console → Settings → Admin keys |
| `DEEPGRAM_ABRECHNUNG_KEY` | Deepgram-Restguthaben. Braucht Rolle Admin oder Owner, der normale Schlüssel bekommt 403 | Console → API Keys → Rolle Admin |
| `ANTHROPIC_GUTHABEN` | Restguthaben schätzen, z. B. `72.00@2026-12-15` (Stand laut Console und Datum) | Console → Billing |
| `DEEPGRAM_PROJEKT` | nur falls der Schlüssel mehrere Projekte sieht | Console → Projekt-ID |
| `THUNDERPHONE_API_KEY` | Guthaben und Test-Guthaben der alten Nami (`sk_live_…`) | ThunderPhone → API Keys |
| `ROFL_NETZ` | `testnet` (0 $) oder `mainnet` (~45 $/Monat geschätzt) | – |

Die Claude API liefert kein Restguthaben, nur Kosten; Deepgram liefert das Restguthaben direkt.
Feste Gebühren und Gratis-Stufen stehen mit Quelle in `telefon_agent/konten.json`.
