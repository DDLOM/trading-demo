# Robot trading demo: strategia e regole

Obiettivo dato da David (19/11/2026): far crescere il portafoglio **demo** (conto paper Alpaca `PA3WIY4DZ`, capitale iniziale 2.728 $ ≈ €2.500) con la strategia migliore, in autonomia e senza scadenza.

Il robot gira su GitHub Actions (`.github/workflows/robot.yml`), senza bisogno del Mac: una sessione per ogni giorno di borsa, che parte prima dell'apertura, fa un giro ogni 5 minuti e si spegne dopo il report serale. Claude legge i report ogni sera, manda il riepilogo a David e, ogni venerdì, rivede la strategia.

## Regole fisse (scritte nel codice, non si cambiano senza David)
1. Solo conto paper: l'URL è fisso su `paper-api`, la chiave deve iniziare con `PK` e il numero di conto deve essere `PA3WIY4DZ`. Altrimenti il robot si ferma e il giro risulta fallito (GitHub manda un'email).
2. Solo acquisti di azioni ed ETF USA. Niente short, opzioni, crypto o leva.
3. Perdita massima di 82 $ per trade e di 246 $ al giorno; al massimo 6 trade al giorno; una posizione alla volta.
4. Ogni ingresso è un ordine bracket, con stop e target già impostati presso Alpaca.
5. Nessun ingresso negli ultimi 90 minuti; tutto chiuso 30 minuti prima della chiusura (anche nei giorni a orario ridotto). Una posizione rimasta dalla notte viene chiusa al primo giro.

## Strategia v1 (dal 19/11/2026)
- **Filtro mercato:** si entra solo se QQQ è sopra il prezzo di apertura e sopra la metà del suo range dei primi 15 minuti.
- **Setup A, prima ora:** opening-range breakout a 15 minuti. La prima chiusura a 5 minuti sopra il massimo del range, con volume almeno 1,3 volte la media, va presa entro 10 minuti, e il prezzo non deve essere salito oltre l'1%. Stop a metà range, target 2R.
- **Setup B, poi:** rottura del massimo di giornata dopo almeno 30 minuti di consolidamento, con volume almeno 1,3 volte la media. Stop sul minimo degli ultimi 30 minuti (rischio tra lo 0,3% e il 3%), target 2R.
- **Scelta:** tra i candidati, quello con il volume relativo più alto.
- **Watchlist:** in `config.json`.

## File
- `state/log/AAAA-MM-GG.jsonl`: una riga per giro, con cosa ha visto e fatto il robot e perché.
- `reports/AAAA-MM-GG.md`, `reports/ultimo.json`, `reports/andamento.csv`: report serale con il netto in euro (dopo costi e tasse) e il confronto con l'S&P 500.
- `state/fills.json`, `state/broker.json`: le esecuzioni; `state/costi.json`, `state/cambi.json`: costi, fisco e cambi BCE.

## Registro modifiche
- 19/11/2026: v1 su Claude Desktop (Mac).
- 25/11/2026: v1 spostata su GitHub Actions, sempre online.
- 26/11/2026: sessione continua con un giro ogni 5 minuti; repository reso pubblico (minuti di GitHub illimitati, chiavi sempre segrete).
