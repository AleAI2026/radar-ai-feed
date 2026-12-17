# Radar AI

Feed di notizie su AI e titoli AI: si aggiorna ogni 15 minuti e si scorre come un'app sul telefono.

- **Sito:** https://aleai2026.github.io/radar-ai-feed/ (su Android: menu di Chrome → *Aggiungi a schermata Home*)
- **Fonti:** `sources.json` (blog ufficiali, CNBC, The Verge, TechCrunch, Yahoo Finance, Google News per persone e banche, podcast, Stratechery, Hacker News, Reddit). X è escluso.
- **Raccolta:** `scripts/aggregate.py`, lanciato da `.github/workflows/feed.yml` ogni 15 minuti. Fonde il feed già pubblicato con le notizie nuove, toglie i doppioni e tiene 7 giorni.
- **Segnali:** `scripts/curate.py` fa scegliere a Claude i 15 fatti che contano per i titoli, con un riassunto in italiano. Parte solo se c'è il secret `ANTHROPIC_API_KEY`, una volta per fascia oraria: 7, 11, 15, 19 e 23 ora italiana (ora legale e solare gestite in automatico). Dalle 23 alle 7 ripubblica gli ultimi segnali; dal sito si vede a che ora arrivano i prossimi. Il lancio manuale con *Rigenera subito i segnali di Claude* genera a qualsiasi ora.

## Secret facoltativi (Settings → Secrets and variables → Actions)

| Secret | A cosa serve |
|---|---|
| `ANTHROPIC_API_KEY` | Attiva i segnali di Claude (chiave da console.anthropic.com, fatturata a consumo a parte rispetto al piano Max) |
| `REDDIT_CLIENT_ID`, `REDDIT_CLIENT_SECRET` | Lettura stabile di Reddit (app di tipo *script* su reddit.com/prefs/apps). Senza, Reddit spesso blocca i server di GitHub |

## Variabili

`RADAR_MODELLO` (default `claude-sonnet-5-5`) e `RADAR_FASCE_SEGNALI` (default `"7,11,15,19,23"`) si impostano nel workflow. Ogni fascia va dalla sua ora alla fascia successiva, l'ultima fino a mezzanotte; prima della prima fascia non si genera.

## Prova locale

```
pip install -r requirements.txt
python tests/test_aggregate.py          # senza rete
python tests/test_curate.py             # fasce dei segnali, senza rete
python scripts/aggregate.py             # con rete, scrive site/feed.json
python -m http.server -d site 8000
```
