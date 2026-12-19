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

# --- Segnali: al massimo uno per societa' e per fatto ---
def voce(i, titolo, k):
    return dict(id=i, t=titolo, u=f"https://esempio.it/{i}", f="Reuters", ts=1797500000, k=k)


PER_ID = {v["id"]: v for v in [
    voce("mu1", "Micron beats estimates as AI memory demand lifts quarterly revenue", ["MU"]),
    voce("mu2", "Micron guides above consensus on HBM sales for next quarter", ["MU"]),
    voce("mu3", "Micron shares jump after record quarter driven by data center memory", ["MU"]),
    voce("nv1", "Nvidia wins approval to ship H200 chips to China", ["NVDA"]),
    voce("nv2", "Nvidia wins approval to ship H200 chips to China, sources say", ["NVDA"]),
    voce("ms1", "Microsoft raises Azure capex plan for 2027", ["MSFT"]),
    voce("go1", "Alphabet signs nuclear power deal for data centers", ["GOOGL"]),
]}
CANDIDATI = [
    {"id": "mu1", "titolo": "Micron batte le stime sul trimestre", "perche": "x", "tk": ["MU"], "peso": 3},
    {"id": "mu2", "titolo": "Micron alza la guidance su HBM", "perche": "x", "tk": ["MU", "NVDA"], "peso": 3},
    {"id": "mu3", "titolo": "Micron sale dopo il trimestre record", "perche": "x", "tk": ["mu"], "peso": 2},
    {"id": "ms1", "titolo": "Microsoft alza il capex Azure 2027", "perche": "x", "tk": ["MSFT"], "peso": 2},
    {"id": "inventato", "titolo": "Notizia che non esiste", "perche": "x", "tk": ["AMD"], "peso": 3},
    # Stessa notizia scelta due volte con un altro ticker principale: deve cadere.
    {"id": "go1", "titolo": "Alphabet firma accordo nucleare per i data center", "perche": "x", "tk": ["GOOGL"], "peso": 1},
    {"id": "go1", "titolo": "Alphabet firma accordo nucleare per i data center Google", "perche": "x", "tk": ["NEE"], "peso": 1},
]
tenuti, scarti = C.filtra_segnali(CANDIDATI, PER_ID)
print("segnali tenuti:", [(t["id"], t["tk"]) for t in tenuti], scarti)
micron = [t for t in tenuti if t["tk"] and t["tk"][0] == "MU"]
assert len(micron) == 1 and micron[0]["id"] == "mu1", micron  # 3 Micron in input, 1 in uscita
assert [t["id"] for t in tenuti] == ["mu1", "ms1", "go1"], tenuti
assert scarti == {"inventati": 1, "societa": 2, "fatto": 1}, scarti
# Stesso fatto da due testate con ticker principali diversi: titoli quasi uguali (Jaccard >= 0.6), resta il primo.
# La somiglianza e' quella di aggregate.py: prende i titoli quasi identici, le parafrasi le esclude Claude.
t2, s2 = C.filtra_segnali([
    {"id": "nv1", "titolo": "Via libera a Nvidia per H200 in Cina", "tk": ["NVDA"], "peso": 3},
    {"id": "nv2", "titolo": "Nvidia autorizzata a vendere H200 alla Cina", "tk": ["TSM"], "peso": 3},
], PER_ID)
assert [t["id"] for t in t2] == ["nv1"] and s2["fatto"] == 1, (t2, s2)
# Il limite resta 15 anche con 20 candidati validi.
molti = {f"x{i}": voce(f"x{i}", " ".join(f"{p}{i}" for p in ("nota", "fatto", "tema", "voce")), []) for i in range(20)}
t3, _ = C.filtra_segnali([{"id": f"x{i}", "titolo": f"Titolo {i}", "tk": [f"T{i}"], "peso": 1} for i in range(20)], molti)
assert len(t3) == 15

# --- Settori ---
settori = C.pulisci_settori([
    {"settore": "Chip e memorie", "sintesi": "Micron batte le stime. Nvidia ottiene il via libera.",
     "aziende": ["mu", "NVDA"], "fonti": ["mu1", "nv1", "inventato", "mu1"]},
    {"settore": "Laboratori AI", "sintesi": "Solo fonti inventate.", "aziende": ["OPENAI"], "fonti": ["zzz"]},
    {"settore": "Settore inventato", "sintesi": "x", "aziende": [], "fonti": ["ms1"]},
    {"settore": "Cloud e hyperscaler", "sintesi": "", "aziende": [], "fonti": []},
], PER_ID)
assert [s["settore"] for s in settori] == [n for n, _ in C.SETTORI]
assert {"Banche", "Hedge Fund"} <= {n for n, _ in C.SETTORI}
chip = settori[0]
assert chip["aziende"] == ["MU", "NVDA"] and [f["id"] for f in chip["fonti"]] == ["mu1", "nv1"], chip
assert chip["fonti"][0]["u"].startswith("https://")
assert all(not s["sintesi"] and not s["fonti"] for s in settori[1:]), settori
assert C.pulisci_settori("non una lista", PER_ID)[0]["sintesi"] == ""
# --- File del widget ---
ADESSO = 1_800_000_000
feed = {"agg": "2027-01-15T08:00:00Z", "voci": [
    {"id": "a", "t": "A", "u": "https://e.it/a", "f": "Reuters", "c": "testate", "k": ["MU"], "ts": ADESSO - 100, "p": 1},
    {"id": "b", "t": "B", "u": "https://e.it/b", "f": "Blog", "c": "banche", "k": ["GS"], "ts": ADESSO - 200, "p": 0},
    {"id": "c", "t": "C", "u": "https://e.it/c", "f": "HN", "c": "social", "k": [], "ts": ADESSO - 300, "p": 1},
    {"id": "d", "t": "D", "u": "https://e.it/d", "f": "CNBC", "c": "testate", "k": [], "ts": ADESSO - 90000, "p": 1}]}
seg = {"agg": "2027-01-15T07:05:00Z", "prossimi": "11:00", "segnali": [
    {"id": "a", "titolo": "Micron", "perche": "x", "u": "https://e.it/a", "f": "Reuters", "ts": ADESSO - 100, "tk": ["MU"], "peso": 3},
    {"id": "b", "titolo": "Goldman", "perche": "y", "u": "https://e.it/b", "f": "Blog", "ts": ADESSO - 200, "tk": ["GS"], "peso": 1},
    {"id": "z", "titolo": "Anthropic", "perche": "z", "u": "https://e.it/z", "f": "CNBC", "ts": ADESSO - 300, "tk": ["ANT"], "peso": 2}],
    "settori": [{"settore": "Chip e memorie", "sintesi": "Micron batte le stime. Altro.", "aziende": ["MU"], "fonti": [{"id": "a"}]},
                {"settore": "Banche", "sintesi": "", "aziende": [], "fonti": []}]}
w = C.componi_widget(seg, feed, ADESSO)
assert [x["settore"] for x in w["segnali"]] == ["Chip e memorie", "Banche", "Laboratori AI"], w["segnali"]
assert [x["nome"] for x in w["settori"]] == ["Chip e memorie"] and w["settori"][0]["frase"] == "Micron batte le stime."
assert [x["id"] for x in w["notizie"]] == ["a"], w["notizie"]  # solo primarie, 24 ore, niente Hacker News
assert w["totale_24h"] == 3 and {x["c"]: x["n"] for x in w["categorie"]} == {"testate": 1, "banche": 1, "social": 1}, w["categorie"]
assert w["prossimi"] == "11:00" and w["app_segnali"].endswith("#notizie/segnali")
vuoto = C.componi_widget(None, feed, ADESSO)
assert vuoto["segnali"] == [] and vuoto["settori"] == [] and vuoto["totale_24h"] == 3
print("OK segnali e settori")
