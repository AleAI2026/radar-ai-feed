"""Prova offline dell'aggregatore: fonti finte, nessuna rete. python tests/test_aggregate.py"""
import json
import sys
import time
from email.utils import formatdate
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import aggregate as A  # noqa: E402

ORA = time.time()


def rss(items):
    corpo = "".join(
        f"<item><title>{t}</title><link>{u}</link><description>{d}</description>"
        f"<pubDate>{formatdate(ORA - ore * 3600)}</pubDate>{src}</item>"
        for t, u, d, ore, src in items)
    return f'<?xml version="1.0"?><rss version="2.0"><channel><title>x</title>{corpo}</channel></rss>'.encode()


FINTE = {
    "https://cnbc/rss": rss([
        ("Nvidia halts China shipments of four AI chips", "https://www.cnbc.com/a?utm_source=x", "Reuters reported", 2, ""),
        ("Fed holds rates steady", "https://www.cnbc.com/b", "macro", 3, ""),
        ("Old story", "https://www.cnbc.com/c", "", 24 * 9, ""),
    ]),
    "https://gnews/rss": rss([
        ("Nvidia halts China shipments of four AI chips, sources say - Reuters", "https://news.google.com/1", "", 2,
         '<source url="https://www.reuters.com">Reuters</source>'),
        ("Goldman Sachs starts Anthropic at Buy with $164 target - Bloomberg", "https://news.google.com/2", "", 5,
         '<source url="https://www.bloomberg.com">Bloomberg</source>'),
        ("10 AI stocks to buy now - Motley Fool", "https://news.google.com/3", "", 1,
         '<source url="https://www.fool.com">Motley Fool</source>'),
    ]),
    "https://openai/rss": rss([("Introducing GPT-6.3 Astra", "https://openai.com/index/gpt-6-3", "New model", 30, "")]),
}


def finta_scarica(url, headers=None):
    for k, v in FINTE.items():
        if url.startswith(k):
            return v
    raise RuntimeError("rete bloccata nel test")


A.scarica = finta_scarica
cfg = {
    "fonti": [
        {"id": "cnbc", "nome": "CNBC", "url": "https://cnbc/rss", "cat": "testate", "primaria": True, "filtro": True},
        {"id": "gn", "nome": "Google News", "url": "https://gnews/rss", "cat": "testate", "gnews": True},
        {"id": "oai", "nome": "OpenAI", "url": "https://openai/rss", "cat": "prodotti", "primaria": True},
        {"id": "rotta", "nome": "Rotta", "url": "https://rotta/rss", "cat": "testate"},
    ],
    "fonti_scartate": ["fool.com"],
    "testate_primarie": ["Reuters", "Bloomberg"],
}

nuove, errori = [], {}
for f in cfg["fonti"]:
    fid, voci, err, _ = A.raccogli_fonte(f, cfg)
    nuove += voci
    if err:
        errori[fid] = err
voci = A.fondi(nuove, [])
for v in voci:
    print(v["c"], v["f"], v["k"], v["t"], v.get("alt"))

titoli = [v["t"] for v in voci]
assert "Fed holds rates steady" not in titoli, "filtro AI non applicato"
assert "Old story" not in titoli, "voce oltre 7 giorni"
assert not any("Motley" in v["f"] or "10 AI stocks" in v["t"] for v in voci), "fonte scartata passata"
nv = [v for v in voci if "Nvidia halts" in v["t"]]
assert len(nv) == 1 and nv[0]["alt"], "doppione non fuso"
assert nv[0]["k"] == ["NVDA"]
gs = [v for v in voci if "Goldman" in v["t"]][0]
assert gs["c"] == "banche" and gs["f"] == "Bloomberg" and gs["p"] == 1 and "ANT" in gs["k"], gs
assert gs["t"].endswith("target"), "suffisso testata non tolto"
assert "rotta" in errori
# Fusione con un feed precedente: nessun doppione e ordine per data.
voci2 = A.fondi(nuove, json.loads(json.dumps(voci)))
assert len(voci2) == len(voci), (len(voci2), len(voci))
assert [v["ts"] for v in voci2] == sorted([v["ts"] for v in voci2], reverse=True)
# Configurazione reale: niente Reddit, categoria social solo con Hacker News, ogni fonte ha un url.
reale = json.loads((Path(__file__).resolve().parent.parent / "sources.json").read_text(encoding="utf-8"))
assert not any("reddit" in f or "reddit.com" in f.get("url", "") for f in reale["fonti"]), "fonte Reddit rimasta"
assert all(f.get("url", "").startswith("https://") for f in reale["fonti"]), "fonte senza url"
assert [f["id"] for f in reale["fonti"] if f["cat"] == "social"] == ["hn"]
assert len({f["id"] for f in reale["fonti"]}) == len(reale["fonti"]), "id duplicati"
assert not hasattr(A, "leggi_reddit") and not hasattr(A, "reddit_token")
# Categorie Hedge Fund e Banche, e divisione delle voci "finanziari" gia' pubblicate.
cfg_f = {"fonti_scartate": [], "testate_primarie": []}
A.scarica = lambda url, headers=None: rss([
    ("Michael Burry bets against Nvidia with new puts", "https://x.com/burry", "", 3, ""),
    ("Andreessen Horowitz raises $15 billion for AI funds", "https://x.com/a16z", "", 3, ""),
    ("Morgan Stanley lifts Nvidia price target on AI demand", "https://x.com/ms", "", 3, ""),
])
_, vf, _, _ = A.raccogli_fonte({"id": "t", "nome": "CNBC", "url": "u", "cat": "testate"}, cfg_f)
assert [v["c"] for v in vf] == ["hedge", "hedge", "banche"], vf
vh = dict(voci[0], id="v1", c="finanziari", t="Ackman takes new stake in Alphabet")
vb = dict(voci[0], id="v2", c="finanziari", t="JPMorgan analysts upgrade Broadcom shares")
assert sorted(v["c"] for v in A.fondi([], [vh, vb])) == ["banche", "hedge"]
assert "finanziari" not in A.PERSONE and "andreessen" not in A.PERSONE["leader"]
assert not set(A.PERSONE["hedge"]) & set(A.PERSONE["banche"])
# Anteprime: media:thumbnail, enclosure immagine, <img> nel testo, copertina del podcast; mai da Google News.
FEED_IMG = (b'<?xml version="1.0"?><rss version="2.0" xmlns:media="http://search.yahoo.com/mrss/" '
            b'xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel><title>x</title>'
            b'<itunes:image href="https://cdn.es/copertina.jpg"/>'
            + "".join(
                f"<item><title>AI chip news {i}</title><link>https://es.it/{i}</link><pubDate>{formatdate(ORA - 3600)}</pubDate>{x}</item>"
                for i, x in enumerate([
                    '<media:thumbnail url="https://img.es/a.jpg"/>',
                    '<enclosure url="https://img.es/b.png" type="image/png" length="1"/>',
                    '<description>&lt;img src="https://img.es/c.webp"&gt; testo</description>',
                    '<description>&lt;img src="http://img.es/insicuro.jpg"&gt;</description>',
                ])).encode()
            + b"</channel></rss>")
A.scarica = lambda url, headers=None: FEED_IMG
_, vi, _, _ = A.raccogli_fonte({"id": "i", "nome": "Es", "url": "u", "cat": "podcast"}, cfg_f)
assert [v.get("img") for v in sorted(vi, key=lambda v: v["t"])] == [
    "https://img.es/a.jpg", "https://img.es/b.png", "https://img.es/c.webp", "https://cdn.es/copertina.jpg"], vi
_, vg, _, _ = A.raccogli_fonte({"id": "g", "nome": "Google News", "url": "u", "cat": "testate", "gnews": True}, cfg_f)
assert not any("img" in v for v in vg)
# Fusione: la voce tenuta eredita l'immagine del doppione.
senza = dict(voci[0], id="s1", p=1, c="testate", t="Nvidia halts China shipments of four AI chips now")
con = dict(senza, id="s2", p=0, f="Altra", img="https://img.es/d.jpg")
assert A.fondi([senza, con], [])[0].get("img") == "https://img.es/d.jpg"
# Copertine Google News: og:image, decodifica del link, scelta delle voci e conservazione tra un run e l'altro.
assert A.og_image('<meta property="og:image" content="https://img.es/og.jpg">') == "https://img.es/og.jpg"
assert A.og_image('<meta content="https://img.es/tw.jpg" name="twitter:image">') == "https://img.es/tw.jpg"
assert A.og_image('<meta property="og:image" content="http://img.es/no.jpg">') == ""


class Risposta:
    def __init__(self, text):
        self.text = text
        self.ok = True

    def raise_for_status(self):
        pass


vere_get, vere_post = A.requests.get, A.requests.post
A.requests.get = lambda url, **kw: Risposta('<c-wiz data-n-a-sg="FIRMA" data-n-a-ts="1797500000"></c-wiz>')
interno = json.dumps(["garturlres", "https://www.reuters.com/tech/articolo", 1])
A.requests.post = lambda url, **kw: Risposta(")]}'\n\n" + json.dumps([["wrb.fr", "Fbv4je", interno, None, None, None, "generic"]]))
assert A.decodifica_gnews("https://news.google.com/rss/articles/CBMiABC123?oc=5") == "https://www.reuters.com/tech/articolo"
assert A.decodifica_gnews("https://www.cnbc.com/x") == ""
A.requests.get, A.requests.post = vere_get, vere_post

recente = int(time.time()) - 3600
gn = lambda i, f, **kw: dict(id=i, t=f"Titolo diverso numero {i}", s="", u=f"https://news.google.com/rss/articles/CB{i}", f=f,
                            c="testate", k=[], ts=kw.get("ts", recente), p=kw.get("p", 1))
lista = [gn("a1", "Reuters"), gn("a2", "Bloomberg"), gn("a3", "Reuters", p=0), gn("a4", "CNBC", ts=recente - 86400),
         dict(gn("a5", "CNBC"), img="https://img.es/gia.jpg")]
vera_cop = A.copertina
A.copertina = lambda v: ("https://www.reuters.com/vero", "https://img.es/cop.jpg", v["id"] == "a5")
esito = A.aggiungi_copertine(lista)
A.copertina = vera_cop
# a1, a3 (anche non primaria) e a5 (ha l'immagine ma non e' ancora controllata); escluse a2 (sempre a pagamento), a4 (oltre 24 ore)
assert esito["tentate"] == 3 and esito["immagini"] == 2 and esito["pagamento"] == 1, esito
assert lista[0]["img"] == "https://img.es/cop.jpg" and lista[0]["u"] == "https://www.reuters.com/vero" and lista[0]["ck"] == 1
assert lista[4]["img"] == "https://img.es/gia.jpg" and lista[4]["pw"] == 1 and not lista[0].get("pw")
assert A.aggiungi_copertine(lista)["tentate"] == 0  # gia' controllate: non si riaprono
# Al run dopo la stessa notizia torna col link Google: tiene link diretto, immagine e controllo.
di_nuovo = gn("a1", "Reuters")
tenuta = [v for v in A.fondi([di_nuovo], [lista[0]]) if v["id"] == "a1"][0]
assert tenuta["u"] == "https://www.reuters.com/vero" and tenuta["img"] == "https://img.es/cop.jpg" and tenuta["ck"] == 1, tenuta

# --- Paywall ---
assert A.pagina_a_pagamento('<script type="application/ld+json">{"isAccessibleForFree": false}</script>')
assert A.pagina_a_pagamento('{"isAccessibleForFree":"False"}')
assert A.pagina_a_pagamento('<meta itemprop="isAccessibleForFree" content="false">')
assert not A.pagina_a_pagamento('{"isAccessibleForFree": true}') and not A.pagina_a_pagamento("<html></html>")
assert A.a_pagamento("Financial Times", "") and A.a_pagamento("Qualcuno", "https://www.wsj.com/x") and not A.a_pagamento("Reuters", "https://www.reuters.com/x")
# Stessa notizia su FT (a pagamento) e Reuters (gratuita): si apre Reuters.
ft = dict(id="p1", t="Nvidia wins approval to sell H20 chips to China again", s="", u="https://www.ft.com/content/1",
          f="Financial Times", c="testate", k=["NVDA"], ts=recente, p=1)
rt = dict(ft, id="p2", u="https://www.reuters.com/x", f="Reuters", ts=recente - 60)
bb = dict(ft, id="p3", u="https://www.bloomberg.com/x", f="Bloomberg", ts=recente - 120)
uniche = A.fondi([ft, bb, rt], [])
assert len(uniche) == 1 and uniche[0]["f"] in ("Financial Times", "Bloomberg"), uniche
assert {a[0]: a[2] for a in uniche[0]["alt"]}["Reuters"] == 0 and sum(a[2] for a in uniche[0]["alt"]) == 1, uniche[0]["alt"]
assert A.segna_pagamento(uniche) == (1, 1) and uniche[0]["ul"] == "https://www.reuters.com/x" and uniche[0]["fl"] == "Reuters"
sola = [dict(ft, id="p9")]
assert A.segna_pagamento(sola) == (1, 0) and "ul" not in sola[0] and sola[0]["pw"] == 1
# Paywall a contatore (The Verge, Yahoo Finance, Newsweek): niente lucchetto, anche se il feed precedente lo aveva.
vg = [dict(ft, id="p8", f="The Verge", u="https://www.theverge.com/x", pw=1), dict(ft, id="p7", f="Yahoo Finance", u="https://finance.yahoo.com/x", pw=1),
      dict(ft, id="p6", f="TradingView", u="https://news.google.com/rss/articles/x", pw=1), dict(ft, id="p5", f="PYMNTS.com", u="https://www.pymnts.com/x", pw=1)]
assert A.segna_pagamento(vg) == (0, 0) and not any(v.get("pw") for v in vg)
# Google News al massimo una volta ogni GNEWS_MINUTI.
assert A.leggere_gnews(None, time.time()) and A.leggere_gnews("rotto", time.time())
t0 = A.datetime(2026, 12, 19, 12, 0, tzinfo=A.timezone.utc).timestamp()
assert not A.leggere_gnews("2026-12-19T12:00:00Z", t0 + 30 * 60)
assert A.leggere_gnews("2026-12-19T12:00:00Z", t0 + 55 * 60)
# Loghi ripetuti e intestazioni attaccate agli estratti.
logo = "https://s.yimg.com/logo.png"
yv = [dict(id=f"y{i}", c="testate", img=logo, s="Key TakeawaysAdvanced Micro Devices (AMD) could benefit") for i in range(3)]
yv += [dict(id="y9", c="testate", img="https://img.es/foto.jpg", s="Testo normale"),
       dict(id="pd1", c="podcast", img=logo), dict(id="pd2", c="podcast", img=logo)]
assert A.togli_immagini_ripetute(yv) == 3 and not any(v.get("img") for v in yv[:3])
assert yv[3]["img"] == "https://img.es/foto.jpg" and yv[4]["img"] == logo and yv[5]["img"] == logo
assert A.pulisci_estratti(yv) == 3 and yv[0]["s"] == "Advanced Micro Devices (AMD) could benefit" and yv[3]["s"] == "Testo normale"
# Domini esclusi: anche le voci gia' pubblicate vengono tolte.
esclusi = tuple(json.loads((A.ROOT / "sources.json").read_text())["fonti_scartate"])
assert "journalarta.com" in esclusi and "rocknloadmag.com" in esclusi
assert A.da_scartare({"u": "https://www.journalarta.com/x", "f": "Qualcosa"}, esclusi)
assert A.da_scartare({"u": "https://news.google.com/rss/articles/x", "f": "Rock N Load Mag"}, esclusi)
assert A.da_scartare({"u": "https://news.google.com/rss/articles/x", "f": "journalarta.com"}, esclusi)
assert not A.da_scartare({"u": "https://www.reuters.com/x", "f": "Reuters"}, esclusi)
print("OK", len(voci), "voci")

# Date mancanti: mai l'ora di raccolta spacciata per pubblicazione.
from datetime import datetime as _dt, timezone as _tz
A.scarica = lambda url, headers=None: (
    '<?xml version="1.0"?><rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel><title>p</title>'
    '<item><title>Episode 12: AI inference economics</title><link>https://pod.example/12</link></item>'
    f'<item><title>Episode 11: GPU supply chains</title><link>https://pod.example/11</link><atom:updated>{_dt.fromtimestamp(ORA - 7200, _tz.utc).isoformat()}</atom:updated></item>'
    f'<item><title>Episode 10: training clusters</title><link>https://pod.example/10</link><pubDate>{formatdate(ORA - 3600)}</pubDate></item>'
    '</channel></rss>').encode()
pod = {"id": "pod", "nome": "Pod", "url": "https://pod.example/rss", "cat": "podcast"}
vecchio_orologio = A.ora_utc
A.ora_utc = lambda: _dt.fromtimestamp(ORA, _tz.utc)
_, r1, err, _ = A.raccogli_fonte(pod, cfg)
assert not err, err
q = {v["t"][:10]: v for v in r1}
assert q["Episode 12"]["tq"] == "vista" and q["Episode 12"]["ts"] == int(ORA), "senza data: ora di raccolta dichiarata"
assert q["Episode 11"]["tq"] == "agg" and q["Episode 11"]["ts"] == int(ORA - 7200), "solo aggiornamento: dichiarato"
assert "tq" not in q["Episode 10"] and q["Episode 10"]["ts"] == int(ORA - 3600), "data di pubblicazione vera"
# run successivo, un'ora dopo: la voce senza data tiene la prima ora vista, non quella del nuovo run
A.ora_utc = lambda: _dt.fromtimestamp(ORA + 3600, _tz.utc)
_, r2, _, _ = A.raccogli_fonte(pod, cfg)
legacy = dict(q["Episode 12"])
legacy.pop("tq")  # voce pubblicata prima della correzione, senza tq
f2 = {v["t"][:10]: v for v in A.fondi(r2, [legacy, q["Episode 11"], q["Episode 10"]])}
assert f2["Episode 12"]["ts"] == int(ORA) and f2["Episode 12"]["tq"] == "vista", "prima ora vista e tq anche sulla voce vecchia"
# la fonte aggiunge poi la data vera: sostituisce l'ora di raccolta
vero = dict(r2[0], ts=int(ORA - 600))
vero.pop("tq")
f3 = {v["t"][:10]: v for v in A.fondi([vero], list(f2.values()))}
assert f3["Episode 12"]["ts"] == int(ORA - 600) and "tq" not in f3["Episode 12"], "data vera arrivata dopo"
A.ora_utc = vecchio_orologio
print("OK date mancanti")
