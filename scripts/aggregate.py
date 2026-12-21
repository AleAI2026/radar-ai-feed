"""Raccoglie le fonti di sources.json e scrive site/feed.json.

Uso: python scripts/aggregate.py [--precedente URL_O_FILE] [--out site/feed.json]
Il feed precedente (quello pubblicato) viene fuso con il nuovo, cosi' lo storico
dei 7 giorni sopravvive ai run senza fare commit nel repository.
"""
from __future__ import annotations

import argparse
import calendar
import concurrent.futures as cf
import hashlib
import html
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests

ROOT = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (compatible; RadarAI/1.0; +https://github.com/AleAI2026)"
GIORNI = 7
GIORNI_CAT = {"podcast": 30}  # categorie con finestra piu' lunga di GIORNI
MAX_VOCI = 3000
TIMEOUT = 20

# Simbolo -> parole che lo identificano in un titolo (minuscolo, confronto a parola intera).
TICKER = {
    "NVDA": ["nvidia", "jensen huang", "blackwell", "vera rubin", "cuda"],
    "AMD": ["amd", "lisa su", "instinct mi"],
    "AVGO": ["broadcom", "hock tan"],
    "MU": ["micron"],
    "QCOM": ["qualcomm"],
    "INTC": ["intel"],
    "LRCX": ["lam research"],
    "SNDK": ["sandisk"],
    "CBRS": ["cerebras"],
    "ANT": ["anthropic", "claude", "dario amodei", "mike krieger"],
    "GOOGL": ["google", "alphabet", "gemini", "deepmind", "pichai", "hassabis", "waymo"],
    "MSFT": ["microsoft", "nadella", "azure", "copilot"],
    "META": ["meta platforms", "zuckerberg", "llama", "meta ai", "instagram"],
    "AMZN": ["amazon", "aws", "jassy"],
    "ORCL": ["oracle", "ellison"],
    "CRWV": ["coreweave"],
    "PLTR": ["palantir", "karp"],
    "NOW": ["servicenow"],
    "TEAM": ["atlassian"],
    "AAPL": ["apple", "iphone", "tim cook"],
    "TSLA": ["tesla", "optimus", "robotaxi"],
    "TSM": ["tsmc", "taiwan semiconductor"],
}
# OpenAI non e' quotata: la si lega al socio principale solo se nominata con lui.
PERSONE = {
    "builder": ["sam altman", "altman", "greg brockman", "brockman", "noam brown", "dario amodei",
                "amodei", "mike krieger", "krieger", "demis hassabis", "hassabis", "karpathy",
                "sutskever"],
    "leader": ["jensen huang", "elon musk", "musk", "peter thiel", "thiel", "satya nadella", "nadella",
               "sundar pichai", "pichai", "zuckerberg", "lisa su", "masayoshi son"],
    # Fondi speculativi, venture capital e investitori seguiti dal mercato (categoria "Hedge Fund").
    "hedge": ["hedge fund", "hedge funds", "short seller", "13f", "blackrock", "larry fink",
                   "michael burry", "burry", "scion", "bill ackman", "ackman", "pershing square",
                   "ray dalio", "dalio", "bridgewater", "ken griffin", "citadel", "steve cohen", "point72",
                   "david tepper", "appaloosa", "druckenmiller", "duquesne", "cathie wood", "ark invest",
                   "tiger global", "coatue", "elliott management", "millennium management", "renaissance technologies",
                   "andreessen horowitz", "andreessen", "a16z", "sequoia capital", "chamath"],
    "banche": ["goldman", "jpmorgan", "jp morgan", "dimon", "morgan stanley", "bank of america",
               "bofa", "bernstein", "citigroup", "ubs", "barclays", "wells fargo"],
}
AI_PAROLE = ["ai", "a.i.", "artificial intelligence", "llm", "gpt", "chatgpt", "openai", "anthropic",
             "claude", "gemini", "grok", "xai", "agent", "agents", "agentic", "model", "models",
             "datacenter", "data center", "data centers", "gpu", "gpus", "chip", "chips",
             "semiconductor", "semiconductors", "capex", "inference", "training", "superintelligence",
             "agi", "hyperscaler", "hyperscalers", "copilot", "robotics", "humanoid"]


def ora_utc() -> datetime:
    return datetime.now(timezone.utc)


def giorni(cat: str) -> int:
    return GIORNI_CAT.get(cat, GIORNI)


def pulisci_testo(s: str, n: int) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or ""))
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[: n - 1].rsplit(" ", 1)[0] + "…"


def normalizza_url(u: str) -> str:
    """Toglie parametri di tracciamento per confrontare i link."""
    try:
        p = urlsplit(u)
        q = [(k, v) for k, v in parse_qsl(p.query) if not k.lower().startswith(("utm_", "ref", "fbclid", "gclid"))]
        return urlunsplit((p.scheme, p.netloc.lower().removeprefix("www."), p.path.rstrip("/"), urlencode(q), ""))
    except ValueError:
        return u


def parole(titolo: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9$]+", titolo.lower()) if len(w) > 2}


SOGLIA_SIMILI = 0.6


def parole_simili(pa: set[str], pb: set[str]) -> bool:
    """Titoli quasi uguali: almeno 4 parole e sovrapposizione (Jaccard) >= SOGLIA_SIMILI."""
    return len(pa) >= 4 and len(pa & pb) / max(1, len(pa | pb)) >= SOGLIA_SIMILI


def simili(a: str, b: str) -> bool:
    return parole_simili(parole(a), parole(b))


def contiene(testo: str, termine: str) -> bool:
    return re.search(r"(?<![a-z0-9])" + re.escape(termine) + r"(?![a-z0-9])", testo) is not None


def trova_ticker(testo: str) -> list[str]:
    t = testo.lower()
    trovati = [sym for sym, kws in TICKER.items() if any(contiene(t, k) for k in kws)]
    trovati += [m for m in re.findall(r"\$([A-Z]{2,5})\b", testo) if m in TICKER and m not in trovati]
    return trovati[:4]


def e_rilevante(testo: str) -> bool:
    t = testo.lower()
    return bool(trova_ticker(testo)) or any(contiene(t, k) for k in AI_PAROLE) or any(
        contiene(t, k) for lst in PERSONE.values() for k in lst)


def categoria(fonte: dict, testo: str) -> str:
    """Le fonti ufficiali, i podcast e i social tengono la loro categoria; le testate
    vengono spostate su hedge/banche/builder/leader se il titolo nomina quelle persone."""
    base = fonte["cat"]
    if base in ("podcast", "social", "prodotti") and not fonte.get("gnews"):
        return base
    t = testo.lower()
    for cat in ("hedge", "banche", "builder", "leader"):
        if any(contiene(t, k) for k in PERSONE[cat]):
            return cat
    return base


def scarica(url: str, headers: dict | None = None) -> bytes:
    r = requests.get(url, headers={"User-Agent": UA, **(headers or {})}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.content


def link_voce(e, d) -> str:
    """Link della voce; i feed podcast spesso non hanno <link> per episodio:
    si ripiega sull'id se e' un URL, poi sul file audio, poi sul sito del feed."""
    if e.get("link"):
        return e["link"]
    gid = e.get("id", "")
    if gid.startswith("http"):
        return gid
    for enc in e.get("enclosures", []):
        if enc.get("href"):
            return enc["href"]
    return d.feed.get("link", "")


IMG_ESTENSIONI = (".jpg", ".jpeg", ".png", ".webp", ".gif", ".avif")


def _img_ok(u) -> str:
    """Solo immagini https con un indirizzo plausibile (niente pixel di tracciamento o data:)."""
    u = html.unescape(str(u or "")).strip()
    if not u.startswith("https://") or len(u) > 500 or any(c in u for c in ' "<>'):
        return ""
    return u


def immagine_voce(e, d) -> str:
    """Anteprima della voce: media:thumbnail, media:content, enclosure immagine, itunes:image,
    prima <img> del testo; altrimenti l'immagine del feed (copertina del podcast o logo)."""
    for m in e.get("media_thumbnail", []) or []:
        if _img_ok(m.get("url")):
            return _img_ok(m["url"])
    for m in e.get("media_content", []) or []:
        tipo = (m.get("type") or "") + (m.get("medium") or "")
        u = _img_ok(m.get("url"))
        if u and ("image" in tipo or urlsplit(u).path.lower().endswith(IMG_ESTENSIONI)):
            return u
    for enc in e.get("enclosures", []) or []:
        if (enc.get("type") or "").startswith("image") and _img_ok(enc.get("href")):
            return _img_ok(enc["href"])
    if _img_ok((e.get("image") or {}).get("href")):
        return _img_ok(e["image"]["href"])
    corpo = " ".join([e.get("summary", "")] + [c.get("value", "") for c in e.get("content", []) or []])
    for m in re.finditer(r"<img[^>]+src=[\"']([^\"']+)[\"']", corpo, re.I):
        u = _img_ok(m.group(1))
        if u and not re.search(r"(pixel|tracking|feeds\.feedburner|1x1|spacer)", u, re.I):
            return u
    return _img_ok((d.feed.get("image") or {}).get("href"))


def leggi_rss(fonte: dict) -> list[dict]:
    d = feedparser.parse(scarica(fonte["url"]))
    if not d.entries and d.get("bozo"):
        raise ValueError(f"nessuna voce, feed non valido: {d.get('bozo_exception')}")
    voci = []
    for e in d.entries[:80]:
        # Data di pubblicazione; se manca, quella di aggiornamento (tq="agg"); se mancano entrambe,
        # nessuna data (ts None): raccogli_fonte usa l'ora di raccolta e lo dichiara (tq="vista").
        if e.get("published_parsed"):
            ts, tq = calendar.timegm(e["published_parsed"]), None
        elif e.get("updated_parsed"):
            ts, tq = calendar.timegm(e["updated_parsed"]), "agg"
        else:
            ts, tq = None, "vista"
        titolo = e.get("title", "")
        nome = fonte["nome"]
        if fonte.get("gnews"):
            # Google News: "Titolo - Testata"; la testata vera e' in <source>.
            src = e.get("source", {}) or {}
            nome = src.get("title") or (titolo.rsplit(" - ", 1)[-1] if " - " in titolo else nome)
            if titolo.endswith(" - " + nome):
                titolo = titolo[: -len(nome) - 3]
            dominio = urlsplit(src.get("href", "")).netloc
        else:
            dominio = urlsplit(e.get("link", "")).netloc
        voci.append(dict(titolo=titolo, url=link_voce(e, d), testo=e.get("summary", ""),
                         ts=ts, tq=tq, fonte_nome=nome, dominio=dominio.removeprefix("www."),
                         img="" if fonte.get("gnews") else immagine_voce(e, d)))  # Google News non ha immagini vere
    return voci


def raccogli_fonte(fonte: dict, cfg: dict) -> tuple[str, list[dict], str | None, dict]:
    """Restituisce id, voci tenute, errore e un riepilogo per il log
    (voci grezze del feed, data della piu' recente, scarti per motivo)."""
    try:
        grezze = leggi_rss(fonte)
    except Exception as exc:  # una fonte che cade non deve fermare le altre
        return fonte["id"], [], f"{type(exc).__name__}: {str(exc)[:160]}", {}
    info = dict(grezze=len(grezze), recente=max((v["ts"] for v in grezze if v["ts"]), default=None),
                vecchie=0, scartate=0, filtro=0, incomplete=0)
    scartate = tuple(cfg["fonti_scartate"])
    primarie = {s.lower() for s in cfg["testate_primarie"]}
    limite = ora_utc().timestamp() - giorni(fonte["cat"]) * 86400
    out = []
    raccolta = int(ora_utc().timestamp())
    for v in grezze:
        if v["ts"] is None:
            v["ts"] = raccolta  # ora di raccolta al posto di una data che la fonte non da'
        if not v["titolo"] or not v["url"] or v["ts"] > time.time() + 3600:
            info["incomplete"] += 1
            continue
        if v["ts"] < limite:
            info["vecchie"] += 1
            continue
        if v.get("dominio", "").endswith(scartate):
            info["scartate"] += 1
            continue
        testo = f'{v["titolo"]} {pulisci_testo(v["testo"], 400)}'
        if (fonte.get("filtro") and not e_rilevante(testo)) or (fonte.get("gnews") and not e_rilevante(v["titolo"])):
            info["filtro"] += 1
            continue
        primaria = bool(fonte.get("primaria")) or v["fonte_nome"].lower() in primarie
        voce = dict(
            id=hashlib.sha1(normalizza_url(v["url"]).encode()).hexdigest()[:12],
            t=pulisci_testo(v["titolo"], 220),
            s=pulisci_testo(v["testo"], 280) if not fonte.get("gnews") else "",
            u=v["url"],
            f=pulisci_testo(v["fonte_nome"], 40),
            c=categoria(fonte, testo),
            k=trova_ticker(testo),
            ts=v["ts"],
            p=1 if primaria else 0,
        )
        if v.get("tq"):
            voce["tq"] = v["tq"]
        if v.get("img"):
            voce["img"] = v["img"]
        out.append(voce)
    return fonte["id"], out, None, info


# --- Copertine per le notizie Google News delle testate primarie ---
# Il feed di Google News non ha immagini e i suoi link non portano direttamente all'articolo:
# si decodifica il link (come fa la pagina di Google News), poi si legge og:image dall'articolo.
MAX_COPERTINE = 120         # articoli aperti per run (copertina, link diretto, controllo del paywall)
ORE_COPERTINE = 24          # solo notizie uscite nelle ultime ore
TEMPO_COPERTINE = 90        # secondi massimi per tutta la fase
COPERTINE_SALTA = {"bloomberg", "the wall street journal", "wsj", "financial times", "barron's",
                   "the new york times", "the economist", "the information"}  # paywall che bloccano sempre
PAGAMENTO_DOMINI = ("wsj.com", "bloomberg.com", "ft.com", "barrons.com", "theinformation.com", "nytimes.com", "economist.com")
# Le testate dichiarano gli articoli a pagamento ai motori di ricerca (schema.org isAccessibleForFree).
ACCESSO_CHIUSO = re.compile(r'isAccessibleForFree["\']?\s*:\s*["\']?false|isAccessibleForFree["\'][^>]*content=["\']false', re.I)


def a_pagamento(nome: str, url: str) -> bool:
    """Testata o dominio sempre a pagamento."""
    dominio = urlsplit(url or "").netloc.lower().removeprefix("www.")
    return (nome or "").lower() in COPERTINE_SALTA or dominio.endswith(PAGAMENTO_DOMINI)


# Paywall a contatore o solo sezioni premium: dichiarano "non gratuito" anche articoli che di solito si leggono.
PAGAMENTO_IGNORA_NOMI = {"the verge", "yahoo finance", "yahoo", "newsweek", "tradingview", "pymnts.com", "pymnts"}
PAGAMENTO_IGNORA_DOMINI = ("theverge.com", "finance.yahoo.com", "yahoo.com", "newsweek.com", "tradingview.com", "pymnts.com")


def lucchetto_ignorato(nome: str, url: str) -> bool:
    dominio = urlsplit(url or "").netloc.lower().removeprefix("www.")
    return (nome or "").lower() in PAGAMENTO_IGNORA_NOMI or dominio.endswith(PAGAMENTO_IGNORA_DOMINI)


def pagina_a_pagamento(pagina: str) -> bool:
    return bool(ACCESSO_CHIUSO.search(pagina))
GN_ARTICOLO = re.compile(r"^https://news\.google\.com/(?:rss/)?articles/([A-Za-z0-9_-]+)")


def decodifica_gnews(url: str) -> str:
    """Indirizzo reale dell'articolo dietro un link news.google.com/rss/articles/..."""
    m = GN_ARTICOLO.match(url)
    if not m:
        return ""
    gid = m.group(1)
    rp = requests.get(f"https://news.google.com/articles/{gid}", headers={"User-Agent": UA}, timeout=10)
    pagina = rp.text
    sg = re.search(r'data-n-a-sg="([^"]+)"', pagina)
    ts = re.search(r'data-n-a-ts="([^"]+)"', pagina)
    if not (sg and ts):  # di solito Google che limita le richieste (429) o una pagina di consenso
        raise RuntimeError(f"Google News {rp.status_code}: pagina senza firma ({urlsplit(rp.url).netloc})")
    req = ('["garturlreq",[["X","X",["X","X"],null,null,1,1,"US:en",null,1,null,null,null,null,null,0,1],'
           f'"X","X",1,[1,1,1],1,1,null,0,0,null,0],"{gid}",{ts.group(1)},"{sg.group(1)}"]')
    r = requests.post("https://news.google.com/_/DotsSplashUi/data/batchexecute",
                      data={"f.req": json.dumps([[["Fbv4je", req, None, "generic"]]])},
                      headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded;charset=UTF-8"},
                      timeout=10)
    r.raise_for_status()
    dati = json.loads(r.text.split("\n\n")[1])
    reale = json.loads(dati[0][2])[1]
    return reale if isinstance(reale, str) and reale.startswith("https://") else ""


def og_image(pagina: str) -> str:
    for nome in ("og:image", "twitter:image", "og:image:url"):
        for pat in (rf'<meta[^>]+(?:property|name)=["\']{re.escape(nome)}["\'][^>]*content=["\']([^"\']+)',
                    rf'<meta[^>]+content=["\']([^"\']+)["\'][^>]*(?:property|name)=["\']{re.escape(nome)}["\']'):
            m = re.search(pat, pagina, re.I)
            if m and _img_ok(m.group(1)):
                return _img_ok(m.group(1))
    return ""


def copertina(v: dict) -> tuple[str, str, bool]:
    """(indirizzo reale, immagine, a pagamento) di una voce: apre l'articolo, decodificando prima i link Google News."""
    if GN_ARTICOLO.match(v["u"]):
        reale = decodifica_gnews(v["u"])
        if not reale:
            raise RuntimeError("Google News: risposta senza indirizzo")
    else:
        reale = v["u"]
    r = requests.get(reale, headers={"User-Agent": UA}, timeout=10, stream=True)
    if not r.ok or "html" not in r.headers.get("content-type", ""):
        return reale, "", False
    pagina = r.raw.read(400_000, decode_content=True).decode(r.encoding or "utf-8", "replace")
    return reale, og_image(pagina), pagina_a_pagamento(pagina)


def aggiungi_copertine(voci: list[dict], con_gn: bool = True) -> dict:
    """Apre gli articoli recenti non ancora controllati: link diretto per Google News, immagine se manca,
    e se l'articolo e' a pagamento. Prima le notizie Google News senza immagine, poi le primarie, poi le piu' recenti.
    Le testate escluse dalla raccolta non arrivano fin qui; quelle sempre a pagamento non si aprono."""
    limite = time.time() - ORE_COPERTINE * 3600
    scelte = [v for v in voci if v["ts"] >= limite and not v.get("ck") and v["c"] != "social"
              and not a_pagamento(v["f"], v["u"]) and (con_gn or not GN_ARTICOLO.match(v["u"]))]
    scelte = sorted(scelte, key=lambda v: (-(bool(GN_ARTICOLO.match(v["u"])) and not v.get("img")),
                                           -v.get("p", 0), -v["ts"]))[:MAX_COPERTINE]
    esito = dict(tentate=len(scelte), link=0, immagini=0, pagamento=0, errori=0, motivi={})
    inizio = time.time()
    ex = cf.ThreadPoolExecutor(max_workers=6)
    futuri = {ex.submit(copertina, v): v for v in scelte}
    try:
        for fut in cf.as_completed(futuri, timeout=TEMPO_COPERTINE):
            v = futuri[fut]
            try:
                reale, img, chiuso = fut.result()
            except Exception as exc:
                esito["errori"] += 1
                motivo = f"{type(exc).__name__}: {str(exc)[:90]}"
                esito["motivi"][motivo] = esito["motivi"].get(motivo, 0) + 1
                continue
            v["ck"] = 1
            if reale and reale != v["u"]:
                esito["link"] += 1
                v["u"] = reale  # link diretto all'articolo; l'id resta quello del link Google
            if img and not v.get("img"):
                esito["immagini"] += 1
                v["img"] = img
            if chiuso:
                esito["pagamento"] += 1
                v["pw"] = 1
    except cf.TimeoutError:
        esito["errori"] += sum(1 for f in futuri if not f.done())
    finally:
        ex.shutdown(wait=False, cancel_futures=True)
    esito["secondi"] = round(time.time() - inizio)
    return esito


def carica_precedente(sorgente: str | None) -> dict:
    """Il feed pubblicato dal run precedente (voci e campi di servizio come gn_agg); {} se non c'e'."""
    if not sorgente:
        return {}
    try:
        dati = scarica(sorgente + f"?t={int(time.time())}") if sorgente.startswith("http") else Path(sorgente).read_bytes()
        return json.loads(dati)
    except Exception as exc:
        print(f"[avviso] feed precedente non letto: {exc}", file=sys.stderr)
        return {}


# Google News limita le richieste (429) se lo si interroga a ogni run: le sue ricerche si leggono al massimo
# una volta ogni GNEWS_MINUTI; nei run intermedi restano le notizie gia' raccolte (feed precedente).
GNEWS_MINUTI = int(os.environ.get("RADAR_GNEWS_MINUTI", "55"))
GNEWS_PAUSA = float(os.environ.get("RADAR_GNEWS_PAUSA", "3"))  # secondi tra una ricerca e l'altra
GNEWS_ATTESA_429 = float(os.environ.get("RADAR_GNEWS_ATTESA_429", "20"))  # attesa prima di ritentare dopo un 429


def leggere_gnews(gn_agg: str | None, adesso: float) -> bool:
    if not gn_agg:
        return True
    try:
        ultimo = datetime.strptime(gn_agg, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return True
    return adesso - ultimo >= GNEWS_MINUTI * 60


def da_scartare(v: dict, scartate: tuple[str, ...]) -> bool:
    """Voce gia' pubblicata che viene da un dominio escluso: per link diretto o per nome della testata
    ("journalarta.com" oppure "Journal Arta")."""
    dominio = urlsplit(v.get("u", "")).netloc.lower().removeprefix("www.")
    nome = v.get("f", "").lower()
    compatto = re.sub(r"[^a-z0-9]", "", nome)
    return any(dominio.endswith(d) or nome == d or compatto == d.split(".")[0] for d in scartate)


def fondi(nuove: list[dict], vecchie: list[dict]) -> list[dict]:
    """Toglie i doppioni: stesso link, oppure titoli quasi uguali entro 36 ore.
    La voce che resta e' la piu' autorevole; le altre testate finiscono in 'alt'."""
    ora = ora_utc().timestamp()
    for v in vecchie:
        if v.get("c") == "finanziari":  # categoria divisa in "hedge" e "banche"
            t = v["t"].lower()
            v["c"] = "hedge" if any(contiene(t, k) for k in PERSONE["hedge"]) else "banche"
    tutte = sorted([v for v in nuove + vecchie if v["ts"] >= ora - giorni(v["c"]) * 86400],
                   key=lambda v: (-v.get("p", 0), v["ts"]))
    tenute: list[dict] = []
    per_id: dict[str, dict] = {}
    for v in tutte:
        if v["id"] in per_id:
            gia = per_id[v["id"]]
            if v.get("img") and not gia.get("img"):
                gia["img"] = v["img"]
            if GN_ARTICOLO.match(gia["u"]) and not GN_ARTICOLO.match(v["u"]):
                gia["u"] = v["u"]  # tiene il link diretto trovato in un run precedente
            for chiave in ("ck", "pw"):  # controllo del paywall fatto in un run precedente
                if v.get(chiave):
                    gia[chiave] = 1
            continue
        pw = parole(v["t"])
        doppio = None
        if v["c"] != "social":
            for w in tenute:
                if abs(w["ts"] - v["ts"]) > 36 * 3600 or w["c"] == "social":
                    continue
                qw = w.setdefault("_pw", parole(w["t"]))
                if parole_simili(pw, qw):
                    doppio = w
                    break
        if doppio:
            alt = doppio.setdefault("alt", [])
            if v["f"] != doppio["f"] and v["f"] not in [a[0] for a in alt] and len(alt) < 5:
                alt.append([v["f"], v["u"], 1 if v.get("pw") or a_pagamento(v["f"], v["u"]) else 0])
            doppio["k"] = list(dict.fromkeys(doppio["k"] + v["k"]))[:4]
            if v.get("img") and not doppio.get("img"):  # la voce tenuta prende l'immagine del doppione
                doppio["img"] = v["img"]
            per_id[v["id"]] = doppio
            continue
        v = {**v, "_pw": pw}
        tenute.append(v)
        per_id[v["id"]] = v
    # Qualita' della data dalla raccolta corrente: una data vera arrivata dopo sostituisce l'ora di raccolta;
    # una voce gia' pubblicata senza tq (prima di questa correzione) prende il tq attuale e tiene la prima ora vista.
    dal_run = {v["id"]: v for v in nuove}
    for v in tenute:
        v.pop("_pw", None)
        n = dal_run.get(v["id"])
        if not n or n is v:
            continue
        if not n.get("tq") and v.get("tq"):
            v["ts"] = n["ts"]
            v.pop("tq")
        elif n.get("tq") and not v.get("tq"):
            v["tq"] = n["tq"]
    tenute.sort(key=lambda v: -v["ts"])
    return tenute[:MAX_VOCI]


def segna_pagamento(voci: list[dict]) -> tuple[int, int]:
    """Segna le voci a pagamento e, se la stessa notizia c'e' su una testata gratuita, ne mette il link in 'ul'
    (testata in 'fl'): il sito, i segnali e il widget aprono quello."""
    chiuse = gratis = 0
    for v in voci:
        v.pop("ul", None)
        v.pop("fl", None)
        if a_pagamento(v["f"], v["u"]):
            v["pw"] = 1
        elif lucchetto_ignorato(v["f"], v["u"]):
            v.pop("pw", None)
        if not v.get("pw"):
            continue
        chiuse += 1
        for a in v.get("alt", []):
            if not (len(a) > 2 and a[2]) and not a_pagamento(a[0], a[1]):
                v["ul"], v["fl"] = a[1], a[0]
                gratis += 1
                break
    return chiuse, gratis


# Intestazioni che alcune testate (Yahoo Finance) mettono in testa al riassunto, attaccate al testo.
INTESTAZIONI_ESTRATTO = re.compile(r"^(?:key takeaways|key points|highlights|in this article)\s*:?\s*", re.I)


def pulisci_estratti(voci: list[dict]) -> int:
    n = 0
    for v in voci:
        nuovo = INTESTAZIONI_ESTRATTO.sub("", v.get("s") or "")
        if nuovo != (v.get("s") or ""):
            v["s"] = nuovo
            n += 1
    return n


def togli_immagini_ripetute(voci: list[dict], soglia: int = 3) -> int:
    """La stessa immagine su piu' articoli diversi e' un logo (della testata o del feed), non una copertina:
    meglio la sigla della testata. I podcast restano, la copertina dello show e' voluta."""
    conta: dict[str, int] = {}
    for v in voci:
        if v.get("img") and v["c"] != "podcast":
            conta[v["img"]] = conta.get(v["img"], 0) + 1
    tolte = 0
    for v in voci:
        if v.get("img") and v["c"] != "podcast" and conta[v["img"]] >= soglia:
            del v["img"]
            tolte += 1
    return tolte


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--precedente")
    ap.add_argument("--out", default=str(ROOT / "site" / "feed.json"))
    args = ap.parse_args()

    cfg = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    prec = carica_precedente(args.precedente)
    adesso = time.time()
    # Ultima lettura riuscita di ogni ricerca Google News: una ricerca bloccata (429) si ritenta al run
    # successivo, quelle riuscite aspettano GNEWS_MINUTI. Il vecchio campo gn_agg vale per tutte.
    vecchio = prec.get("gn_agg")
    gn_ultimi = {f["id"]: (prec.get("gn_ultimi") or {}).get(f["id"], vecchio) for f in cfg["fonti"] if f.get("gnews")}
    da_leggere = [f for f in cfg["fonti"] if not f.get("gnews") or leggere_gnews(gn_ultimi.get(f["id"]), adesso)]
    saltate = [f["id"] for f in cfg["fonti"] if f not in da_leggere]
    con_gn = any(f.get("gnews") for f in da_leggere)
    print(f"google news: {'letto' if con_gn else 'saltato'} ({sum(1 for f in da_leggere if f.get('gnews'))} ricerche"
          f" da leggere, {len(saltate)} lette da meno di {GNEWS_MINUTI} min)")
    nuove, stato, dettagli = [], {}, {}
    ritentate = []

    def leggi_gnews_in_fila(fonti: list[dict]) -> list[tuple]:
        # Una alla volta, con una pausa; dopo un 429 un secondo tentativo, GNEWS_ATTESA_429 secondi piu' tardi.
        esiti = []
        for i, f in enumerate(fonti):
            if i:
                time.sleep(GNEWS_PAUSA)
            esito = raccogli_fonte(f, cfg)
            if esito[2] and "429" in esito[2]:
                time.sleep(GNEWS_ATTESA_429)
                esito = raccogli_fonte(f, cfg)
                ritentate.append(f"{f['id']}={'ok' if not esito[2] else '429'}")
            esiti.append(esito)
        return esiti

    gn = [f for f in da_leggere if f.get("gnews")]
    altre = [f for f in da_leggere if not f.get("gnews")]
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        fila = ex.submit(leggi_gnews_in_fila, gn)  # in fila tra loro, in parallelo alle altre fonti
        esiti = list(ex.map(lambda f: raccogli_fonte(f, cfg), altre)) + fila.result()
    adesso_txt = ora_utc().strftime("%Y-%m-%dT%H:%M:%SZ")
    for fid, voci, err, info in esiti:
        nuove += voci
        stato[fid] = err or len(voci)
        dettagli[fid] = info
        if fid in gn_ultimi and not err:
            gn_ultimi[fid] = adesso_txt
    if ritentate:
        print(f"google news, secondo tentativo dopo 429: {', '.join(ritentate)}")
    for fid in saltate:  # non sono in errore: le loro notizie arrivano dal feed precedente
        stato[fid], dettagli[fid] = 0, {"saltata": True}
    scartate = tuple(cfg["fonti_scartate"])
    precedenti = prec.get("voci", [])
    tolte = [v for v in precedenti if da_scartare(v, scartate)]
    if tolte:
        print(f"tolte dal feed precedente {len(tolte)} voci di domini esclusi")
    voci = fondi(nuove, [v for v in precedenti if v not in tolte])
    cop = aggiungi_copertine(voci, con_gn)
    print(f"copertine: {cop['immagini']} immagini e {cop['link']} link diretti su {cop['tentate']} notizie tentate,"
          f" {cop['errori']} errori, {cop['secondi']} s")
    for motivo, n in sorted(cop["motivi"].items(), key=lambda x: -x[1])[:5]:
        print(f"  copertine, {n}x {motivo}")
    loghi = togli_immagini_ripetute(voci)
    estratti = pulisci_estratti(voci)
    print(f"immagini ripetute (loghi) tolte: {loghi}; estratti ripuliti: {estratti}")
    chiuse, gratis = segna_pagamento(voci)
    print(f"pagamento: {cop['pagamento']} trovati aprendo gli articoli; {chiuse} voci a pagamento,"
          f" {gratis} con la stessa notizia su una testata gratuita")
    for v in sorted((v for v in voci if v.get("pw")), key=lambda v: -v["ts"])[:25]:
        print(f"  a pagamento: {v['f']} | {time.strftime('%d/%m %H:%M', time.gmtime(v['ts']))} UTC | "
              f"{'gratis su ' + v['fl'] if v.get('ul') else 'solo originale'} | {v['t'][:70]}")

    ok = sum(1 for v in stato.values() if isinstance(v, int))
    out = dict(agg=ora_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), fonti_ok=ok, fonti_tot=len(stato),
               errori={k: v for k, v in stato.items() if isinstance(v, str)}, gn_ultimi=gn_ultimi, voci=voci)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"voci={len(voci)} nuove={len(nuove)} fonti_ok={ok}/{len(stato)} con_immagine={sum(1 for v in voci if v.get('img'))}"
          f" senza_data={sum(1 for v in voci if v.get('tq') == 'vista')} solo_aggiornamento={sum(1 for v in voci if v.get('tq') == 'agg')}")
    for k, v in stato.items():
        i = dettagli[k]
        if i.get("saltata"):
            print(f"  {k}: saltata (letta alle {(gn_ultimi.get(k) or '')[11:16]} UTC)")
            continue
        if not i:
            print(f"  {k}: {v}")
            continue
        rec = datetime.fromtimestamp(i["recente"], timezone.utc).strftime("%Y-%m-%d %H:%M") if i["recente"] else "-"
        print(f"  {k}: {v} | grezze={i['grezze']} piu_recente={rec} oltre_finestra={i['vecchie']}"
              f" filtro_ai={i['filtro']} dominio_scartato={i['scartate']} senza_titolo_o_link={i['incomplete']}")
    # Se cadono quasi tutte le fonti non pubblichiamo un feed impoverito.
    return 0 if ok >= len(stato) // 3 else 1


if __name__ == "__main__":
    sys.exit(main())
