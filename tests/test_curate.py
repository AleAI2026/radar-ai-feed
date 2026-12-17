"""Prova offline delle fasce dei segnali. python tests/test_curate.py"""
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import curate as C  # noqa: E402

ROMA = ZoneInfo("Europe/Rome")
UTC = ZoneInfo("UTC")
FASCE = C.leggi_fasce("7,11,15,19,23")


def roma(g, hh, mm):
    return datetime(2026, 12, g, hh, mm, tzinfo=ROMA)


# Segnali pubblicati: ieri alle 23:30, poi oggi alle 7:05, 11:02, 23:30.
IERI_2330 = roma(16, 23, 30)
CASI = [
    # ora italiana, ultimi segnali pubblicati, attesa
    (roma(17, 6, 59), IERI_2330, False),        # prima della prima fascia
    (roma(17, 7, 5), IERI_2330, True),          # inizio fascia delle 7
    (roma(17, 7, 20), roma(17, 7, 5), False),   # fascia delle 7 gia' generata
    (roma(17, 10, 59), roma(17, 7, 5), False),  # ancora fascia delle 7
    (roma(17, 11, 2), roma(17, 7, 5), True),    # fascia delle 11
    (roma(17, 23, 30), roma(17, 19, 4), True),  # fascia delle 23
    (roma(18, 3, 0), roma(17, 23, 30), False),  # notte: si ripubblica
    (roma(18, 3, 0), None, False),              # notte senza segnali: non si genera
    (roma(17, 7, 5), None, True),               # in fascia senza segnali: si genera
]
for ora, ultimi, atteso in CASI:
    # La funzione riceve l'ora in UTC, come nel workflow.
    esito = C.deve_generare(ora.astimezone(UTC), ultimi and ultimi.astimezone(UTC), FASCE)
    print(f"{ora:%d %H:%M}  ultimi={ultimi and f'{ultimi:%d %H:%M}'}  genera={esito}")
    assert esito is atteso, (ora, ultimi, esito)

# forza_segnali: genera a qualsiasi ora.
assert C.deve_generare(roma(18, 3, 0), roma(17, 23, 30), FASCE, forza=True)
assert C.deve_generare(roma(17, 7, 20), roma(17, 7, 5), FASCE, forza=True)

# Ora legale e solare: le 7:05 italiane sono 05:05 UTC a luglio e 06:05 UTC a dicembre.
estate = datetime(2026, 7, 15, 5, 5, tzinfo=UTC)
inverno = datetime(2026, 12, 15, 6, 5, tzinfo=UTC)
assert C.deve_generare(estate, datetime(2026, 7, 14, 21, 30, tzinfo=UTC), FASCE)
assert C.deve_generare(inverno, datetime(2026, 12, 14, 22, 30, tzinfo=UTC), FASCE)
assert not C.deve_generare(datetime(2026, 12, 15, 5, 5, tzinfo=UTC), None, FASCE)  # 6:05 in inverno

# Orario dei prossimi segnali.
assert C.prossima_fascia(roma(17, 7, 5), FASCE) == "11:00"
assert C.prossima_fascia(roma(17, 19, 4), FASCE) == "23:00"
assert C.prossima_fascia(roma(17, 23, 30), FASCE) == "07:00"
assert C.prossima_fascia(roma(18, 3, 0), FASCE) == "07:00"  # generati a mano di notte
assert C.leggi_fasce(" 23, 7,11 ") == [7, 11, 23]
print("OK fasce")
