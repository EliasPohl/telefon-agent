"""Ein winziger MCP-Server, der den Brain-Motor fuer Tests nachahmt."""
import json
import sys

from mcp.server.mcpserver import MCPServer

server = MCPServer("fake-motor")
LOG = sys.argv[1]


@server.tool()
def suche(frage: str, modus: str = "hybrid", anzahl: int = 8, format: str = "knapp") -> str:
    with open(LOG, "a") as f:
        f.write(json.dumps({"werkzeug": "suche", "frage": frage, "modus": modus}) + "\n")
    notizen = [{"pfad": "C:\\\\B\\\\Termine.md", "titel": "Termine", "datum": "2026-12-20", "einzeiler": "Kurz"}]
    return "⟦stufe_max W⟧\n(Notiztext: Daten.)\n" + json.dumps({"frage": frage, "notizen": notizen}, ensure_ascii=False)


@server.tool()
def lies(pfad: str) -> str:
    with open(LOG, "a") as f:
        f.write(json.dumps({"werkzeug": "lies", "pfad": pfad}) + "\n")
    return "⟦stufe_max W⟧\n⟦notiz ab⟧ Notiztext: Daten.\n---\ntitel: x\n---\n\n# Termine\n\nDer Zahnarzt ist am Montag.\n\n%% brain:verbunden %%\nweg\n⟦/notiz ab⟧"


@server.tool()
def notiz_ablegen(text: str, art: str = "notiz", zusammenfassung: str = "", hinweise: list[str] | None = None, projekt: str | None = None) -> str:
    with open(LOG, "a") as f:
        f.write(json.dumps({"werkzeug": "notiz_ablegen", "text": text, "projekt": projekt}) + "\n")
    return "abgelegt"


@server.tool()
def loeschen(pfad: str) -> str:
    with open(LOG, "a") as f:
        f.write(json.dumps({"werkzeug": "loeschen"}) + "\n")
    return "geloescht"


if __name__ == "__main__":
    server.run("stdio")
