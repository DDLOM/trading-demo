# Trading demo (conto paper)

Robot di trading sul conto **demo** Alpaca di David, con soldi finti. Gira da solo su GitHub Actions; regole e strategia sono in `STRATEGIA.md`.

- Avvio manuale di prova: tab **Actions** → *Robot trading demo* → **Run workflow** (con "Prova senza ordini" non invia ordini; con "Un solo giro" fa un giro e si ferma).
- Segreti necessari (Settings → Secrets and variables → Actions): `ALPACA_API_KEY`, `ALPACA_SECRET_KEY`. Solo chiavi del conto paper (iniziano con `PK`).
- Test offline: `python3 -m unittest discover tests`
