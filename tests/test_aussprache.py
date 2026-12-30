import pytest

from telefon_agent.kern.aussprache import sprechtext


@pytest.mark.parametrize("roh,gesprochen", [
    ("bei 1.500 Stück", "bei eintausendfünfhundert Stück"),
    ("Die Rückrufnummer ist 0170 1234567.", "Die Rückrufnummer ist null eins sieben null, eins zwei drei vier fünf sechs sieben."),
    ("unter +49 30 98765432.", "unter plus vier neun, drei null, neun acht sieben sechs fünf vier drei zwei."),
    ("Das macht 12,50 € und 3 $ Gebühr.", "Das macht zwölf Euro fünfzig und drei Dollar Gebühr."),
    ("Bring z. B. den Ausweis usw. mit.", "Bring zum Beispiel den Ausweis und so weiter mit."),
    ("um 10:30 Uhr", "um zehn Uhr dreißig"),
    ("**Wichtig:** morgen 😊", "Wichtig: morgen"),
    ("Optionen:\n- heute\n- morgen", "Optionen: heute. morgen"),
    ("Das Wetter – leider – wird besser.", "Das Wetter, leider, wird besser."),
    ("wird dafuer verarbeitet, Fuer spaeter", "wird dafür verarbeitet, Für später"),
    ("neue Feuerwehr", "neue Feuerwehr"),  # echte „ue“ bleiben
])
def test_sprechtext(roh, gesprochen):
    assert sprechtext(roh) == gesprochen
