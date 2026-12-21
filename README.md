# Radar AI

Feed di notizie su AI e titoli AI: si aggiorna ogni 30 minuti e si scorre come un'app sul telefono.

- **Sito:** https://aleai2026.github.io/radar-ai-feed/ (su Android: menu di Chrome → *Aggiungi a schermata Home*)
- **Fonti:** `sources.json` (blog ufficiali, CNBC, The Verge, TechCrunch, Yahoo Finance, Google News per persone, banche e hedge fund, blog di a16z, Google News su Michael Burry, podcast, Stratechery, Hacker News). X e Reddit sono esclusi.
- **Google News una volta all'ora:** le ricerche Google News (e la decodifica dei loro link per le copertine) si fanno al massimo ogni 55 minuti (`RADAR_GNEWS_MINUTI`), una ricerca alla volta con 3 secondi di pausa (`RADAR_GNEWS_PAUSA`); dopo un 429 ritentano una volta 20 secondi più tardi (`RADAR_GNEWS_ATTESA_429`), e se restano bloccate si ritentano al run successivo invece di aspettare l'ora, perché interrogate a ogni run rispondono 429. L'ora dell'ultima lettura riuscita di ogni ricerca è in `feed.json` (`gn_ultimi`); nei run intermedi le loro notizie restano quelle già raccolte e nel log compaiono come "saltata".
- **Raccolta:** `scripts/aggregate.py`, lanciato da `.github/workflows/feed.yml`. Fonde il feed già pubblicato con le notizie nuove, toglie i doppioni e tiene 7 giorni.
- **Pianificazione:** il workflow parte in tre modi. (1) Ogni 30 minuti da un pianificatore esterno (cron-job.org) che chiama l'API `workflow_dispatch` di GitHub con un token fine-grained limitato a questo repository (permesso Actions in lettura e scrittura); il token sta solo nel pianificatore, non nel repository. (2) Dal cron di GitHub (`*/15 * * * *`), che però sui repository gratuiti gira solo 5-7 volte al giorno: resta come riserva. (3) A ogni push su `main`. La concurrency `feed` mette i run in coda senza annullarli. Le notizie arrivano quindi con 30-60 minuti di ritardo, non in tempo reale.
- **Pubblicazione:** il workflow ha due job, `build` (raccolta, segnali, artefatto del sito) e `deploy` (GitHub Pages, con un secondo tentativo dopo 30 secondi se il primo fallisce).
- **Keepalive:** GitHub disattiva i workflow pianificati dei repository pubblici dopo 60 giorni senza attività, e "Aggiorna feed" non fa commit. `.github/workflows/keepalive.yml` gira il 1° di ogni mese e, se l'ultimo commit su `main` ha più di 45 giorni, aggiorna `.github/keepalive` con la data. È l'unico workflow con permesso di scrittura sul codice (`contents: write`); il lancio manuale con *forza* fa il commit comunque.
- **Anteprime:** ogni notizia ha a destra un'immagine presa dal feed (media:thumbnail, media:content, enclosure, itunes:image, prima immagine del testo, altrimenti copertina o logo del feed). Google News non fornisce immagini: per le notizie Google News uscite nelle ultime 24 ore, di qualunque testata (prima le primarie), lo script decodifica il link di Google News, apre l'articolo e ne legge l'immagine di copertina (`og:image`), al massimo 120 per run ed entro 90 secondi; il link della notizia diventa quello diretto all'articolo. Si saltano le testate a pagamento che bloccano sempre (Bloomberg, WSJ, FT…). Un'immagine che compare identica su tre o più articoli è un logo, non una copertina, e viene tolta (tranne nei podcast, dove la copertina dello show è voluta). Per le altre notizie, e quando un'immagine non carica, compare la sigla della testata nel colore della categoria. Dagli estratti si tolgono le intestazioni attaccate al testo ("Key Takeaways" di Yahoo Finance e simili).
- **Paywall:** gli articoli a pagamento hanno 🔒 accanto alla testata. Si riconoscono dal campo schema.org `isAccessibleForFree: false` della pagina aperta per la copertina, oppure da un elenco fisso di testate sempre a pagamento (WSJ, Bloomberg, FT, Barron's, The Information, NYT, Economist). The Verge, Yahoo Finance, Newsweek, TradingView e PYMNTS non hanno mai il lucchetto: dichiarano a pagamento anche articoli di solito leggibili (paywall a contatore o sezioni premium). Se la stessa notizia è stata ripresa da una testata gratuita, il titolo apre quella (badge "gratis") e l'originale resta tra le alternative; lo stesso link gratuito è usato da segnali, settori e `widget.json`. Nessun aggiramento del paywall e nessuna copia degli articoli.
- **App:** `site/index.html` è una PWA a file unico con quattro sezioni nella barra in basso.
  - *Oggi*: riepilogo dall'ultima visita, tessere di My Radar AI, segnali principali, settori, notizie sui titoli seguiti.
  - *Notizie*: feed, ★ Segnali e Settori; ricerca e categorie in alto, periodo, fonti primarie, My Radar AI e ticker nel pannello *Filtri*. L'intestazione si ritira scorrendo.
  - *Mercati*: tessere TradingView con la stella per My Radar AI, campo per aggiungere un ticker qualsiasi (`PLTR` o `NYSE:ORCL`), elenco degli altri ticker del feed.
  - *Salvati*: notizie salvate col segnalibro; restano anche dopo che escono dal feed.
  - Riepilogo di *Oggi* cliccabile: notizie dall'ultima visita, segnali, notizie non lette delle ultime 24 ore (filtri "Dall'ultima visita" e "Non lette").
  - Gesti: notizia verso destra = salva, verso sinistra = letta/non letta (con Annulla); trascina giù dall'inizio della pagina per aggiornare; nel feed le notizie superate scorrendo diventano lette (disattivabile in Impostazioni). Un secondo tocco sulla scheda attiva torna in cima.
  - Menu ⋯ di ogni notizia: salva, condividi, grafico, aggiungi il ticker a My Radar AI, nascondi la fonte o la categoria.
  - *Impostazioni* (ingranaggio): tema scuro, nero OLED, chiaro o automatico; colore principale; carattere (sistema, serif, alta leggibilità); dimensione del testo 85-130%; densità; immagini ed estratti; sezione di apertura; numero di segnali in Oggi; ordine di My Radar AI; fonti e categorie nascoste; esporta, importa e ripristina.
  - Tutte le scelte restano nel browser del dispositivo (`localStorage`, chiavi `radar:*`): niente account, nessun dato inviato. Per passarle a un altro telefono si usa Esporta/Importa.
- **Mercati:** tessere con mini grafico (widget TradingView), caricate solo quando entrano nello schermo. Un tocco apre la pagina del grafico (`#grafico/NVDA`): grafico avanzato TradingView con medie, RSI e MACD e, sotto, le notizie del Radar su quel ticker. L'elenco fisso è la costante `MERCATI` in `site/index.html`; i dati arrivano direttamente da TradingView nel browser, non dal workflow.
- **Segnali:** `scripts/curate.py` fa scegliere a Claude fino a 15 fatti che contano per i titoli, con un riassunto in italiano. Al massimo un segnale per società (ticker principale = primo di `tk`; per le non quotate identificativi come `OPENAI`, `XAI`) e nessun doppione dello stesso fatto: la regola è nelle istruzioni e viene riapplicata nel codice (Claude propone fino a 20 candidati, lo script scarta id inventati, società già presenti e titoli quasi uguali con la stessa soglia di `aggregate.py`). Con il secret `CLAUDE_CODE_OAUTH_TOKEN` usa l'abbonamento Claude tramite Claude Code (`claude -p` non interattivo, senza strumenti; Claude Code, in versione fissata, viene installato solo nei run che generano); altrimenti, con `ANTHROPIC_API_KEY`, chiama l'API; senza nessuno dei due salta. Genera una volta per fascia oraria: 7, 11, 15, 19 e 23 ora italiana (ora legale e solare gestite in automatico). Dalle 23 alle 7 ripubblica gli ultimi segnali; dal sito si vede a che ora arrivano i prossimi. Il lancio manuale con *Rigenera subito i segnali di Claude* genera a qualsiasi ora.

- **Settori:** nella stessa chiamata Claude scrive una sintesi di 2-4 frasi per macro-settore (costante `SETTORI` in `scripts/curate.py`: Chip e memorie, Cloud e hyperscaler, Laboratori AI, Software e applicazioni, Device e robotica, Banche, Hedge Fund), con le società coinvolte e le notizie usate come fonti. Va in `site/segnali.json` sotto `settori`; i settori senza notizie rilevanti restano vuoti e il sito non li mostra. La chiave `segnali` e il suo formato non cambiano (li legge il widget Android).
- **Widget:** a ogni run `scripts/curate.py` scrive anche `site/widget.json` (pochi KB, perché `feed.json` supera il limite di download dei widget Android): fino a 15 segnali con il settore di appartenenza, le sintesi dei settori con la prima frase, le 8 notizie più recenti da fonti primarie delle ultime 24 ore, i conteggi per categoria e i link all'app (`#notizie/segnali`, `#notizie/settori`, `#notizie/feed`). Lo legge il widget "Segnali Radar AI"; `segnali.json` resta invariato.

## Secret facoltativi (Settings → Secrets and variables → Actions)

| Secret | A cosa serve |
|---|---|
| `CLAUDE_CODE_OAUTH_TOKEN` | Attiva i segnali di Claude sull'abbonamento (Max/Pro). Si crea con `claude setup-token` sul proprio computer. Ha la precedenza sulla chiave API. I segnali consumano i limiti d'uso dell'abbonamento |
| `ANTHROPIC_API_KEY` | Alternativa al token: segnali tramite API (chiave da console.anthropic.com, fatturata a consumo a parte rispetto all'abbonamento) |

## Variabili

`RADAR_CLAUDE_CODE_VERSIONE` (default `2.1.353`: versione di Claude Code installata, fissata per evitare cambi di comportamento non voluti; per aggiornarla si cambia il default in `scripts/curate.py` dopo una prova con *Rigenera subito i segnali di Claude*), `RADAR_MODELLO` (default `claude-sonnet-5-5`) e `RADAR_FASCE_SEGNALI` (default `"7,11,15,19,23"`) si impostano nel workflow. Ogni fascia va dalla sua ora alla fascia successiva, l'ultima fino a mezzanotte; prima della prima fascia non si genera.

## Prova locale

```
pip install -r requirements.txt
python tests/test_aggregate.py          # senza rete
python tests/test_curate.py             # fasce dei segnali, senza rete
python scripts/aggregate.py             # con rete, scrive site/feed.json
python -m http.server -d site 8000
```
