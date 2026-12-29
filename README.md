# Telefon-Agent

Eigener Telefon-Agent mit Claude Haiku als Gehirn. Nimmt Anrufe als Mailbox an,
stellt bekannte Kontakte bei Bedarf durch und ruft auf Auftrag an. Läuft als
einzelner Container in Oasis ROFL (Intel TDX), zuerst im kostenlosen Testnetz.

```
Anrufer ── Twilio ──WebSocket──▶ [ Enklave: FastAPI + Pipecat ]
                                   Deepgram (Erkennung)
                                   Claude Haiku 5.5 (+ Werkzeuge mit Rechtetabelle)
                                   Pocket TTS (Stimme, lokal)
                                   Nachrichten AES-GCM, Schlüssel aus rofl-appd
```

## Aufbau

| Ordner | Inhalt |
|---|---|
| `telefon_agent/ports.py` | Schnittstellen: Telefonie, Sprachdienste, Schlüssel, Brain |
| `telefon_agent/kern/` | Rechtetabelle, Gesprächsregeln, verschlüsselte Nachrichten, Latenzmessung |
| `telefon_agent/adapter/` | Twilio, Deepgram/Pocket/Claude, rofl-appd, Brain (noch nicht verbunden) |
| `telefon_agent/app.py` | Server mit Webhook, Medienkanal und Verwaltung |
| `telefon_agent/pipeline.py` | Ablauf eines einzelnen Anrufs |
| `telefon_agent/tunnel/` | S2: Handshake und verschlüsselter Kanal |
| `brain_bruecke/` | S3: läuft zu Hause, prüft die Chain, verbindet Tunnel und Brain-Motor |

## Sicherheit

- Rufnummer allein gilt nicht als Beweis: Eigentümer erst nach PIN über die Tasten (zwei Versuche je Anruf, nach fünf Fehlern zwölf Stunden Sperre).
- Brain nur für den Eigentümer nach PIN; Nachrichten von Anrufern gehen nicht ins Brain.
- Unbekannte können nur eine Nachricht hinterlassen, höchstens 3 Anrufe pro Stunde.
- Spam, Stille, Schleifen und Hinhalten beenden das Gespräch; Tagesgrenze für Kosten durch Unbekannte.
- Twilio-Webhooks mit Signaturprüfung, Medienkanal nur mit Einmal-Token.
- Ausgehende Anrufe nur an freigegebene Nummern, Tageslimit.
- KI-Hinweis im ersten Satz, keine Aufnahme, keine Gesprächsinhalte im Log.

## Testen

```shell
pip install ".[test]"
pytest -q
```

Einrichtung im Testnetz: siehe [ANLEITUNG.md](ANLEITUNG.md).

## Stufen

- **S0** Container im Testnetz
- **S1** Latenzmessung (`/verwaltung/latenz`, Ziel Median < 800 ms, p95 < 1400 ms)
- **S2** Tunnel Brain ⇄ Enklave (`telefon_agent/tunnel/`): X25519 + ML-KEM-768,
  Bindung an die Attestierung über den Fingerabdruck in der Replika-Registrierung (P3)
- **S3** MCP-Brücke (`brain_bruecke/`): nur `suche` und `notiz_ablegen`, zweite Rechteprüfung,
  Rufnummern werden entfernt

Alle vier Stufen sind gebaut und getestet (29 Tests, davon ein Ende-zu-Ende-Test
Enklave ⇄ Brücke ⇄ MCP-Motor). Echte Anrufe und echte Messwerte brauchen das Testnetz.
