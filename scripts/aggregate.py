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
               "sundar pichai", "pichai", "zuckerberg", "lisa su", "andreessen", "masayoshi son"],
    "banche": ["goldman", "jpmorgan", "jp morgan", "dimon", "morgan stanley", "bank of america",
               "bofa", "bernstein"],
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
    vengono spostate su builder/leader/banche se il titolo nomina quelle persone."""
    base = fonte["cat"]
    if base in ("podcast", "social", "prodotti") and not fonte.get("gnews"):
        return base
    t = testo.lower()
    for cat in ("banche", "builder", "leader"):
        if any(contiene(t, k) for k in PERSONE[cat]):
            return cat
    return base


def scarica(url: str, headers: dict | None = None) -> bytes:
    r = requests.get(url, headers={"User-Agent": UA, **(headers or {})}, timeout=TIMEOUT)
    r.raise_for_status()
    return r.content


_reddit_token: dict = {}


def reddit_token() -> str | None:
    cid, sec = os.environ.get("REDDIT_CLIENT_ID"), os.environ.get("REDDIT_CLIENT_SECRET")
    if not (cid and sec):
        return None
    if _reddit_token.get("exp", 0) > time.time():
        return _reddit_token["tok"]
    r = requests.post("https://www.reddit.com/api/v1/access_token", auth=(cid, sec),
                      data={"grant_type": "client_credentials"}, headers={"User-Agent": UA}, timeout=TIMEOUT)
    r.raise_for_status()
    j = r.json()
    _reddit_token.update(tok=j["access_token"], exp=time.time() + j.get("expires_in", 3600) - 60)
    return _reddit_token["tok"]


def leggi_reddit(fonte: dict) -> list[dict]:
    sub = fonte["reddit"]
    tok = reddit_token()
    if tok:
        j = json.loads(scarica(f"https://oauth.reddit.com/r/{sub}/top?t=day&limit=40",
                               {"Authorization": f"bearer {tok}"}))
        voci = []
        for c in j["data"]["children"]:
            d = c["data"]
            if d.get("stickied") or d.get("score", 0) < 25:
                continue
            voci.append(dict(titolo=d["title"], url="https://www.reddit.com" + d["permalink"],
                             testo=d.get("selftext", ""), ts=int(d["created_utc"]), fonte_nome=fonte["nome"],
                             punti=d.get("score", 0), commenti=d.get("num_comments", 0)))
        return voci
    # Senza credenziali: feed RSS pubblico (puo' essere bloccato dai server di GitHub).
    return leggi_rss({**fonte, "url": f"https://www.reddit.com/r/{sub}/top/.rss?t=day&limit=40"})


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


def leggi_rss(fonte: dict) -> list[dict]:
    d = feedparser.parse(scarica(fonte["url"]))
    if not d.entries and d.get("bozo"):
        raise ValueError(f"nessuna voce, feed non valido: {d.get('bozo_exception')}")
    voci = []
    for e in d.entries[:80]:
        tsrc = e.get("published_parsed") or e.get("updated_parsed")
        ts = calendar.timegm(tsrc) if tsrc else int(time.time())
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
                         ts=ts, fonte_nome=nome, dominio=dominio.removeprefix("www.")))
    return voci


def raccogli_fonte(fonte: dict, cfg: dict) -> tuple[str, list[dict], str | None, dict]:
    """Restituisce id, voci tenute, errore e un riepilogo per il log
    (voci grezze del feed, data della piu' recente, scarti per motivo)."""
    try:
        grezze = leggi_reddit(fonte) if fonte.get("reddit") else leggi_rss(fonte)
    except Exception as exc:  # una fonte che cade non deve fermare le altre
        return fonte["id"], [], f"{type(exc).__name__}: {str(exc)[:160]}", {}
    info = dict(grezze=len(grezze), recente=max((v["ts"] for v in grezze), default=None),
                vecchie=0, scartate=0, filtro=0, incomplete=0)
    scartate = tuple(cfg["fonti_scartate"])
    primarie = {s.lower() for s in cfg["testate_primarie"]}
    limite = ora_utc().timestamp() - giorni(fonte["cat"]) * 86400
    out = []
    for v in grezze:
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
        if "punti" in v:
            voce["r"] = [v["punti"], v["commenti"]]
        out.append(voce)
    return fonte["id"], out, None, info


def carica_precedente(sorgente: str | None) -> list[dict]:
    if not sorgente:
        return []
    try:
        dati = scarica(sorgente + f"?t={int(time.time())}") if sorgente.startswith("http") else Path(sorgente).read_bytes()
        return json.loads(dati).get("voci", [])
    except Exception as exc:
        print(f"[avviso] feed precedente non letto: {exc}", file=sys.stderr)
        return []


def fondi(nuove: list[dict], vecchie: list[dict]) -> list[dict]:
    """Toglie i doppioni: stesso link, oppure titoli quasi uguali entro 36 ore.
    La voce che resta e' la piu' autorevole; le altre testate finiscono in 'alt'."""
    ora = ora_utc().timestamp()
    tutte = sorted([v for v in nuove + vecchie if v["ts"] >= ora - giorni(v["c"]) * 86400],
                   key=lambda v: (-v.get("p", 0), v["ts"]))
    tenute: list[dict] = []
    per_id: dict[str, dict] = {}
    for v in tutte:
        if v["id"] in per_id:
            gia = per_id[v["id"]]
            if "r" in v:  # aggiorna punteggio Reddit
                gia["r"] = v["r"]
            continue
        pw = parole(v["t"])
        doppio = None
        if len(pw) >= 4 and v["c"] != "social":
            for w in tenute:
                if abs(w["ts"] - v["ts"]) > 36 * 3600 or w["c"] == "social":
                    continue
                qw = w.setdefault("_pw", parole(w["t"]))
                if len(pw & qw) / max(1, len(pw | qw)) >= 0.6:
                    doppio = w
                    break
        if doppio:
            alt = doppio.setdefault("alt", [])
            if v["f"] != doppio["f"] and v["f"] not in [a[0] for a in alt] and len(alt) < 5:
                alt.append([v["f"], v["u"]])
            doppio["k"] = list(dict.fromkeys(doppio["k"] + v["k"]))[:4]
            per_id[v["id"]] = doppio
            continue
        v = {**v, "_pw": pw}
        tenute.append(v)
        per_id[v["id"]] = v
    for v in tenute:
        v.pop("_pw", None)
    tenute.sort(key=lambda v: -v["ts"])
    return tenute[:MAX_VOCI]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--precedente")
    ap.add_argument("--out", default=str(ROOT / "site" / "feed.json"))
    args = ap.parse_args()

    cfg = json.loads((ROOT / "sources.json").read_text(encoding="utf-8"))
    nuove, stato, dettagli = [], {}, {}
    with cf.ThreadPoolExecutor(max_workers=8) as ex:
        for fid, voci, err, info in ex.map(lambda f: raccogli_fonte(f, cfg), cfg["fonti"]):
            nuove += voci
            stato[fid] = err or len(voci)
            dettagli[fid] = info
    voci = fondi(nuove, carica_precedente(args.precedente))

    ok = sum(1 for v in stato.values() if isinstance(v, int))
    out = dict(agg=ora_utc().strftime("%Y-%m-%dT%H:%M:%SZ"), fonti_ok=ok, fonti_tot=len(stato),
               errori={k: v for k, v in stato.items() if isinstance(v, str)}, voci=voci)
    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"voci={len(voci)} nuove={len(nuove)} fonti_ok={ok}/{len(stato)}")
    for k, v in stato.items():
        i = dettagli[k]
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
