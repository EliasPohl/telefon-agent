"""Baut die Kostenkarte "Je Dienst" ins Nami-Dashboard ein. Idempotent, legt .alt-kosten-Sicherungen an.
Aufruf: python einbau.py <jarvis-code-Ordner>"""
import shutil, sys
from pathlib import Path

wurzel = Path(sys.argv[1])
paket = wurzel / "jarvis"
quelle = next(q for q in (Path(__file__).with_name("kosten_dienste.py"), Path(__file__).with_name("jarvis_kosten_dienste.py")) if q.exists())
shutil.copy(quelle, paket / "kosten_dienste.py")

py = paket / "dashboard.py"
s = py.read_text(encoding="utf-8")
MARKE = "# kosten-je-dienst"
if MARKE not in s:
    anker = '        return ergebnis or {"fehler": "Noch keine Kostendaten."}'
    assert s.count(anker) == 1, "Anker in dashboard.py nicht eindeutig"
    neu = f'''        try:  {MARKE}: Telefon-Agent, nur lesend, nur Beträge
            from . import kosten_dienste
            d = kosten_dienste.fuer_anzeige(kosten_dienste.holen(self.telefon, einstellungen.WURZEL),
                                            api_denken.KostenBuch(einstellungen.WURZEL / "api-kosten.json").lesen() or None)
            if d:
                ergebnis["dienste"] = d
        except Exception as fehler:
            print(f"Hinweis: Kosten je Dienst nicht verfügbar ({{type(fehler).__name__}}).", file=sys.stderr)
'''
    shutil.copy(py, py.with_suffix(".py.alt-kosten"))
    py.write_text(s.replace(anker, neu + anker), encoding="utf-8")

html = paket / "dashboard" / "index.html"
h = html.read_text(encoding="utf-8")
if "kosten-je-dienst" not in h:
    skript = """<script>/* kosten-je-dienst: Karte je Dienst, hängt sich an kostenLaden */
(function(){const alt=kostenLaden;kostenLaden=async function(){await alt();try{
 const k=await (await fetch('/api/kosten')).json();if(!k.dienste)return;const d=k.dienste,box=$('kosten');
 $('kostenheute').textContent=d.summe.heute;
 const zeile=(a,b)=>el('div',{class:'zeile'},el('b',{style:'width:auto;flex:1;white-space:nowrap'},a),el('span',{style:'text-align:right'},b));
 const teile=[el('h2',{},'Je Dienst (heute · Monat · gesamt)')];
 for(const z of d.zeilen){teile.push(zeile(z.name,z.heute+' · '+z.monat+' · '+z.gesamt));
  const info=[z.rolle,'Anbieter: '+z.echt,z.fix?'fest: '+z.fix:'',z.notiz,z.hinweis].filter(Boolean).join(' · ');
  const p=el('p',{class:'leer',style:'margin:0 0 6px'},info+' ');
  if(z.konsole)p.append(el('a',{href:z.konsole,target:'_blank',rel:'noopener',style:'color:inherit;text-decoration:underline'},'Konto öffnen'));teile.push(p)}
 teile.push(zeile('Summe gezählt',d.summe.heute+' · '+d.summe.monat+' · '+d.summe.gesamt),
  el('p',{class:'leer'},'Gezählt = eigene Rechnung je Gespräch. Anbieter = echte Zahlen des Kontos. Fest = Grundgebühren.'));
 const alt2=document.getElementById('kostendienste');if(alt2)alt2.remove();
 box.prepend(el('div',{id:'kostendienste'},...teile))}catch(e){}};kostenLaden()})();
</script>
"""
    assert h.count("</body>") == 1
    shutil.copy(html, html.with_suffix(".html.alt-kosten"))
    html.write_text(h.replace("</body>", skript + "</body>"), encoding="utf-8")
print("ok")
