"""Text fürs Sprechen am Telefon: so geschrieben, wie man ihn auf Deutsch spricht.

`fuer_stimme` und seine Helfer sind aus Namis Code übernommen (C:\\Brain\\nami\\jarvis-code\\jarvis\\aussprache.py),
damit beide Namis gleich sprechen. Änderungen dort bitte hierher nachziehen.
`zusatz` (Markdown, Emojis, Gedankenstriche, Telefonnummern) läuft davor; geprüft mit Whisper in stimmproben/aussprache.
`umlaute` fängt ASCII-Umschriften („fuer“) ab, die das Modell aus dem ASCII-Systemprompt übernimmt.
"""
from __future__ import annotations

import re

MONATE = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"]

_EINER = ["null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun", "zehn", "elf", "zwölf",
          "dreizehn", "vierzehn", "fünfzehn", "sechzehn", "siebzehn", "achtzehn", "neunzehn"]
_ZEHNER = ["", "", "zwanzig", "dreißig", "vierzig", "fünfzig", "sechzig", "siebzig", "achtzig", "neunzig"]

# shortcut: nur die eingebaute Liste (Namis aussprache.toml wird hier nicht gelesen), bei Bedarf als Datei einbinden
WOERTER = {"Ski*": "Schi", "Skizz*": "Skizz", "Leihski": "Leih-Schi", "Langlaufski": "Langlauf-Schi", "Ikea": "Ikea", "WLAN": "Weh-Lan", "WhatsApp": "Wotsäpp",
           "YouTube": "Jutjub", "iPhone": "Eifon", "Google": "Gugel", "googeln": "gugeln", "Snowboard*": "Snoubord"}

_ABKUERZUNGEN = [(r"\bz\.\s?B\.", "zum Beispiel"), (r"\bca\.", "circa"), (r"\binkl\.", "inklusive"),
                 (r"\bexkl\.", "exklusive"), (r"\bbzw\.", "beziehungsweise"), (r"\busw\.", "und so weiter"),
                 (r"\bd\.\s?h\.", "das heißt"), (r"\bu\.\s?a\.", "unter anderem"), (r"\bNr\.", "Nummer"),
                 (r"(?<=[a-zäöü])str\.(?=\s?\d)", "straße"), (r"\bStr\.", "Straße"), (r"\bmind\.", "mindestens"), (r"\bmax\.", "maximal"), (r"\bevtl\.", "eventuell"),
                 (r"\bggf\.", "gegebenenfalls"), (r"\bvs\.", "gegen"), (r"\bSt\.", "Sankt"), (r"\bDr\.", "Doktor"),
                 (r"\bMwSt\.?", "Mehrwertsteuer"), (r"\bjhd\.", "Jahrhundert")]
# Endet ein Stück so, ist das kein Satzende („z. B. für“, „Hauptstr. 12“, „ca. 5 Euro“): nicht dort trennen
ABKUERZUNG_ENDE = re.compile(r"(?:\b[zdu]\.\s?|\b(?:[zdu]\.\s?)?[BhaÄ]\.|\b(?:ca|inkl|exkl|bzw|usw|Nr|[Ss]tr|mind|max|evtl|ggf|"
                             r"vs|St|Dr|Tel|Min|Std|MwSt|Jh|Jhd|Mio|Mrd|Tsd|Abs|Art|Bd|bspw|gem|sog|v\.\s?a)\.|[a-zäöü]str\.)$")
_EINHEITEN = {"km/h": "Kilometer pro Stunde", "km": "Kilometer", "m": "Meter", "cm": "Zentimeter", "mm": "Millimeter",
              "kg": "Kilo", "g": "Gramm", "l": "Liter", "ml": "Milliliter", "min": "Minuten", "Min.": "Minuten",
              "Std.": "Stunden", "h": "Stunden", "s": "Sekunden", "°C": "Grad", "°": "Grad", "GB": "Gigabyte",
              "MB": "Megabyte", "kWh": "Kilowattstunden", "kW": "Kilowatt", "ha": "Hektar", "m²": "Quadratmeter",
              "qm": "Quadratmeter"}
_WAEHRUNG = {"€": "Euro", "EUR": "Euro", "Euro": "Euro", "$": "Dollar", "USD": "Dollar", "Dollar": "Dollar",
             "CHF": "Franken", "£": "Pfund", "Kč": "Kronen", "CZK": "Kronen", "Kronen": "Kronen"}
_UNTER = {"Euro": "Cent", "Dollar": "Cent", "Franken": "Rappen", "Pfund": "Pence", "Kronen": ""}
_ZAHL = r"\d{1,3}(?:\.\d{3})+|\d+"


def zahl(n: int) -> str:
    """Ganze Zahl als Wort, auch große: 1299 → eintausendzweihundertneunundneunzig."""
    if n < 0:
        return "minus " + zahl(-n)
    if n >= 1_000_000:
        mio, rest = divmod(n, 1_000_000)
        vorne = "eine Million" if mio == 1 else f"{zahl(mio)} Millionen"
        return vorne + (" " + zahl(rest) if rest else "")
    if n >= 1000:
        tsd, rest = divmod(n, 1000)
        return ("ein" if tsd == 1 else zahl(tsd)) + "tausend" + (zahl(rest) if rest else "")
    if n >= 100:
        hund, rest = divmod(n, 100)
        return ("ein" if hund == 1 else zahl(hund)) + "hundert" + (zahl(rest) if rest else "")
    if n < 20:
        return _EINER[n]
    zehner, einer = divmod(n, 10)
    if not einer:
        return _ZEHNER[zehner]
    return ("ein" if einer == 1 else _EINER[einer]) + "und" + _ZEHNER[zehner]


def jahr(n: int) -> str:
    """1999 → neunzehnhundertneunundneunzig, 2026 → zweitausendsechsundzwanzig."""
    if 1100 <= n < 2000:
        hund, rest = divmod(n, 100)
        return zahl(hund) + "hundert" + (zahl(rest) if rest else "")
    return zahl(n)


def ordinal(n: int, endung: str = "te") -> str:
    """3 → dritte(n), 24 → vierundzwanzigste(n). endung "te" oder "ten"."""
    besonders = {1: "ers", 3: "drit", 7: "sieb", 8: "ach"}
    stamm = besonders.get(n) or zahl(n)
    return stamm + ("s" if n >= 20 else "") + endung


def _ganz(text: str) -> int:
    return int(text.replace(".", ""))


def _dezimal(ganz: str, komma: str) -> str:
    vorne = zahl(_ganz(ganz))
    return vorne + " Komma " + " ".join(_EINER[int(z)] for z in komma)


def _woerter(text: str, liste: dict[str, str]) -> str:
    """Wörterliste anwenden. „Ski*“ gilt auch als Wortanfang, dann mit Bindestrich: „Skiverleih“ → „Schi-Verleih“
    (zusammengeschrieben las die Stimme „Schivalei“). Längere Einträge zuerst, Ersetztes wird nicht noch einmal ersetzt."""
    fertig: list[str] = []

    def merken(neu: str) -> str:
        fertig.append(neu)
        return f"\x00{len(fertig) - 1}\x00"
    for k in sorted(liste, key=len, reverse=True):
        ersatz, wort = liste[k], re.escape(k.rstrip("*"))

        def ersetzen(m: re.Match, e=ersatz) -> str:
            gross = m.group(1)[0].isupper() or not e[:1].isalpha()
            vorne = e if gross else e[0].lower() + e[1:]
            rest = m.group(2) if m.lastindex and m.lastindex >= 2 else ""
            return merken(vorne + ("-" + rest[0].upper() + rest[1:] if rest and e != k.rstrip("*") else rest))
        muster = rf"\b({wort})([a-zäöüß]*)\b" if k.endswith("*") else rf"\b({wort})\b"
        text = re.sub(muster, ersetzen, text, flags=re.I)
    return re.sub(r"\x00(\d+)\x00", lambda m: fertig[int(m.group(1))], text)


def _geld(m: re.Match) -> str:
    betrag, komma, einheit = m.group("betrag"), m.group("komma"), _WAEHRUNG[m.group("w1") or m.group("w2")]
    worte = f"{zahl(_ganz(betrag))} {einheit}"
    if komma and komma.strip("-–") and int(komma) and _UNTER.get(einheit) is not None:
        cent = int(komma.ljust(2, "0")[:2])
        worte += f" {zahl(cent)}"
    return worte


def fuer_stimme(text: str) -> str:
    """Schreibt aus, was eine Stimme sonst falsch oder buchstabiert vorliest."""
    if not text or not re.search(r"[\d€$%°]|\b[A-Za-z]{1,4}\.|\b[A-ZÄÖÜ]{2,}|[a-z]\s*[A-Z]", text) and \
            not any(k.rstrip("*").lower() in text.lower() for k in WOERTER):
        return text
    t = text
    for muster, ersatz in _ABKUERZUNGEN:
        t = re.sub(muster, ersatz, t)
    t = _woerter(t, WOERTER)
    # Preise: „12,99 €“, „€ 12,99“, „ab 25 Euro“, „1.299 €“, „3,50 €/Tag“, „5,- €“
    w = "|".join(re.escape(k) for k in sorted(_WAEHRUNG, key=len, reverse=True))
    t = re.sub(rf"(?:(?P<w1>{w})\s?)?(?P<betrag>{_ZAHL})(?:,(?P<komma>\d{{1,2}}|-|–))?(?(w1)|\s?(?P<w2>{w})(?![a-zäöü]))",
               lambda m: _geld(m) if (m.group("w1") or m.group("w2")) else m.group(), t)
    t = re.sub(r"\s?/\s?(Tag|Nacht|Person|Stunde|Monat|Jahr|Woche|Stück|Kilo|Liter)\b", r" pro \1", t)
    # Prozent
    t = re.sub(rf"({_ZAHL}),(\d+)\s?%", lambda m: _dezimal(m.group(1), m.group(2)) + " Prozent", t)
    t = re.sub(rf"({_ZAHL})\s?%", lambda m: zahl(_ganz(m.group(1))) + " Prozent", t)
    # Uhrzeiten: „14:30 Uhr“, „14.30 Uhr“, „14:30“, „9 Uhr“
    def uhr(m: re.Match) -> str:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        stunde = "ein" if h == 1 else zahl(h)
        return f"{stunde} Uhr" + (f" {zahl(mi)}" if mi else "")
    t = re.sub(r"\b([01]?\d|2[0-3])[:.]([0-5]\d)\s?Uhr\b", uhr, t)
    t = re.sub(r"\b([01]?\d|2[0-3]):([0-5]\d)\b", uhr, t)
    t = re.sub(r"\b([01]?\d|2[0-3])\s?Uhr\b", lambda m: uhr(re.match(r"(\d+)()", m.group(1))), t)
    # Daten: „24.12.2026“, „am 24.12.“, „25. Dezember“
    def endung(vor: str) -> str:
        return "ten" if re.search(r"\b(am|vom|zum|ab|bis|seit|dem|den|des|im|beim)\s*$", vor, re.I) else "te"

    def datum(m: re.Match) -> str:
        tag, monat, j = int(m.group(1)), int(m.group(2)), m.group(3)
        if not (1 <= tag <= 31 and 1 <= monat <= 12):
            return m.group()
        worte = f"{ordinal(tag, endung(t[:m.start()]))} {MONATE[monat - 1]}"
        return worte + (f" {jahr(int(j) if len(j) == 4 else 2000 + int(j))}" if j else "")
    t = re.sub(r"\b(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2}(?!\d))?", datum, t)
    monate = "|".join(MONATE + ["Jan", "Feb", "Mär", "Apr", "Jun", "Jul", "Aug", "Sep", "Sept", "Okt", "Nov", "Dez"])
    t = re.sub(rf"\b(\d{{1,2}})\.\s?(?=({monate})\b)", lambda m: ordinal(int(m.group(1)), endung(t[:m.start()])) + " ", t)
    # Bereiche „10–12“ und „10-12 Uhr“
    t = re.sub(rf"({_ZAHL})\s?[–-]\s?({_ZAHL})\b", lambda m: f"{m.group(1)} bis {m.group(2)}", t)
    # Einheiten nach einer Zahl
    e = "|".join(re.escape(k) for k in sorted(_EINHEITEN, key=len, reverse=True))
    t = re.sub(rf"(\d)\s?({e})(?![\wäöü])", lambda m: f"{m.group(1)} {_EINHEITEN[m.group(2)]}", t)
    # Jahreszahlen, Dezimalzahlen, ganze Zahlen
    t = re.sub(r"\b(1[1-9]\d\d|20\d\d)\b(?![.,]\d)", lambda m: jahr(int(m.group(1))), t)
    t = re.sub(rf"\b({_ZAHL}),(\d+)\b", lambda m: _dezimal(m.group(1), m.group(2)), t)
    t = re.sub(r"\b(\d+)\.(\d{1,2})\b(?!\.)", lambda m: f"{zahl(int(m.group(1)))} Punkt {zahl(int(m.group(2)))}", t)
    t = re.sub(rf"(?:(?<=\s)|^)[-–−]({_ZAHL})\b", lambda m: "minus " + zahl(_ganz(m.group(1))), t)
    t = re.sub(rf"(?<!\d)(?<!\d[,.])({_ZAHL})(?!\d|,\d)", lambda m: zahl(_ganz(m.group(1))), t)
    return re.sub(r"\s{2,}", " ", t)

_ZIFFER = ["null", "eins", "zwei", "drei", "vier", "fünf", "sechs", "sieben", "acht", "neun"]


def zusatz(t: str) -> str:
    """Läuft vor fuer_stimme: entfernt, was die Stimme sonst mitliest, und liest Telefonnummern Ziffer für Ziffer."""
    t = re.sub(r"[*_`#]+", "", t)  # Markdown
    t = re.sub(r"^\s*[-•*]\s+", "", t, flags=re.M)  # Aufzählungszeichen
    t = re.sub(r"\s*\n+\s*", ". ", t)  # Zeilen → Sätze
    t = re.sub(r"[\U0001F000-\U0001FAFF\u2600-\u27BF\uFE0F]", "", t)  # Emojis
    t = re.sub(r"\s[–—]\s", ", ", t)  # Gedankenstrich → Komma

    def nummer(m: re.Match) -> str:  # ab 8 Zeichen: Gruppen mit Komma, „+“ → „plus“
        roh = m.group().strip()
        vorne = "plus " if roh.startswith("+") else ""
        gruppen = [g for g in re.split(r"[\s/\-]+", roh.lstrip("+")) if g]
        return " " + vorne + ", ".join(" ".join(_ZIFFER[int(z)] for z in g) for g in gruppen)

    t = re.sub(r"(?:\s|^)\+?\d[\d\s/\-]{6,}\d", nummer, t)
    return re.sub(r"([.:!?])\s*\.", r"\1", t).strip()


UMSCHRIFT = {
    "fuer": "für", "ueber": "über", "dafuer": "dafür", "moechte": "möchte", "moechten": "möchten", "koennen": "können",
    "koennte": "könnte", "Gespraech": "Gespräch", "spaeter": "später", "zurueck": "zurück", "naechste": "nächste",
    "naechsten": "nächsten", "Rueckruf": "Rückruf", "hoeren": "hören", "schoen": "schön", "waere": "wäre",
    "haette": "hätte", "muessen": "müssen", "wuerde": "würde", "heisst": "heißt", "gruesse": "grüße",
}


def umlaute(t: str) -> str:
    def wort(m: re.Match) -> str:
        w = m.group()
        neu = UMSCHRIFT.get(w) or UMSCHRIFT.get(w[0].lower() + w[1:])
        if not neu:
            return w
        return neu[0].upper() + neu[1:] if w[0].isupper() else neu

    return re.sub(r"\b[A-Za-z]+\b", wort, t)


def sprechtext(text: str) -> str:
    """Der ganze Weg vor der Stimme. Läuft nach dem Ausgabefilter (der prüft den Originaltext)."""
    return fuer_stimme(zusatz(umlaute(text))).strip()
