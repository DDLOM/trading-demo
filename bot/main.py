"""Un giro del robot. Lo lancia GitHub Actions ogni 10 minuti nei giorni feriali.

Ogni giro: controlla il conto (solo paper PA3WIY4DZ), il calendario di borsa,
le posizioni; chiude tutto prima della chiusura; cerca un ingresso; dopo la
chiusura scrive il report del giorno. Tutto finisce in state/ e reports/.

Variabili: ALPACA_API_KEY, ALPACA_SECRET_KEY (segreti), DRY_RUN=1 per una prova
senza ordini, BOT_NOW=ISO per simulare l'ora (solo test).
"""
import datetime as dt
import json
import os
import sys
from zoneinfo import ZoneInfo

from bot import strategia as S
from bot.alpaca import Alpaca, AlpacaError

ET = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def percorso(*p):
    return os.path.join(RADICE, *p)


def carica_json(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def salva_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


class Giro:
    def __init__(self, api, cfg, adesso_utc, prova=False):
        self.api, self.cfg, self.prova = api, cfg, prova
        self.adesso = adesso_utc.astimezone(ET)
        self.oggi = self.adesso.date().isoformat()

    # ------------------------------------------------------------ registro
    def log(self, evento, **dati):
        riga = {"ora_et": self.adesso.strftime("%Y-%m-%d %H:%M"), "evento": evento}
        riga.update(dati)
        if self.prova:
            riga["prova"] = True
        path = percorso("state", "log", self.oggi + ".jsonl")
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(riga, ensure_ascii=False) + "\n")
        print(json.dumps(riga, ensure_ascii=False))

    # ------------------------------------------------------------ giro
    def esegui(self):
        acc = self.api.account()
        if acc.get("account_number") != self.cfg["conto_atteso"]:
            self.log("ERRORE", motivo="conto %s diverso da %s: nessuna operazione"
                     % (acc.get("account_number"), self.cfg["conto_atteso"]))
            return 2
        if acc.get("status") != "ACTIVE" or acc.get("trading_blocked"):
            self.log("ERRORE", motivo="conto non attivo o bloccato")
            return 2

        cal = self.api.calendar(self.oggi, self.oggi) or []
        giorno = next((c for c in cal if c.get("date") == self.oggi), None)
        if not giorno:
            print("borsa chiusa oggi (%s)" % self.oggi)
            return 0
        apertura = dt.datetime.combine(self.adesso.date(), dt.time.fromisoformat(giorno["open"]), ET)
        chiusura = dt.datetime.combine(self.adesso.date(), dt.time.fromisoformat(giorno["close"]), ET)
        flat_da = chiusura - dt.timedelta(minutes=self.cfg["chiudi_minuti_prima"])
        stop_ingressi = chiusura - dt.timedelta(minutes=self.cfg["niente_ingressi_minuti_prima"])

        if self.adesso >= chiusura + dt.timedelta(minutes=5):
            if not os.path.exists(percorso("reports", self.oggi + ".md")):
                from bot.report import scrivi_report
                scrivi_report(self.api, self.cfg, self.oggi, acc, self.log)
            return 0
        if self.adesso < apertura:
            print("prima dell'apertura")
            return 0

        posizioni = self.api.positions() or []
        ordini = self.api.open_orders() or []

        if self.adesso >= flat_da:
            if posizioni or ordini:
                self.chiudi_tutto(posizioni, "chiusura di fine giornata")
            return 0

        fills = self.api.fills(self.oggi) or []
        if posizioni:
            comprati_oggi = {f["symbol"] for f in fills if f.get("side") == "buy"}
            vecchie = [p for p in posizioni if p["symbol"] not in comprati_oggi]
            if vecchie:
                self.chiudi_tutto(vecchie, "posizione rimasta dalla notte")
                return 0
            p = posizioni[0]
            self.log("posizione aperta", simbolo=p["symbol"], qty=p["qty"],
                     pl_usd=round(float(p.get("unrealized_pl") or 0), 2), nota="gestita da stop e target")
            return 0
        if ordini:
            self.log("attesa", motivo="ci sono ordini aperti")
            return 0

        ingressi = len({f.get("order_id") for f in fills if f.get("side") == "buy"})
        if ingressi >= self.cfg["max_trade_giorno"]:
            self.log("stop", motivo="raggiunto il massimo di %d trade" % ingressi)
            return 0
        pnl_giorno = float(acc.get("equity") or 0) - float(acc.get("last_equity") or 0)
        if pnl_giorno <= -self.cfg["max_perdita_giorno_usd"]:
            self.log("stop", motivo="perdita del giorno %.2f $ oltre il limite" % pnl_giorno)
            return 0
        if self.adesso >= stop_ingressi:
            self.log("nessun ingresso", motivo="troppo vicino alla chiusura")
            return 0
        if self.adesso < apertura + dt.timedelta(minutes=20):
            print("range iniziale non ancora completo")
            return 0
        return self.cerca_ingresso(acc, apertura)

    def chiudi_tutto(self, posizioni, motivo):
        if self.prova:
            self.log("PROVA chiusura", motivo=motivo, posizioni=[p["symbol"] for p in posizioni])
            return
        self.api.cancel_all_orders()
        self.api.close_all_positions()
        self.log("chiusura", motivo=motivo, posizioni=[p["symbol"] for p in posizioni])

    def cerca_ingresso(self, acc, apertura):
        wl = self.cfg["watchlist"]
        barre = self.api.bars(wl + [self.cfg["indice_filtro"]], "5Min",
                              apertura.astimezone(UTC).isoformat().replace("+00:00", "Z"))
        sess = {s: S.solo_sessione(b, apertura, self.adesso) for s, b in barre.items()}
        ok, info = S.filtro_mercato(sess.get(self.cfg["indice_filtro"], []))
        if not ok:
            self.log("nessun ingresso", motivo="filtro mercato negativo: " + info)
            return 0
        prima_ora = self.adesso < apertura + dt.timedelta(minutes=60)
        segnali = []
        for s in wl:
            b = sess.get(s) or []
            if not b or b[-1]["c"] < self.cfg["prezzo_minimo"]:
                continue
            sig = S.setup_orb(b) if prima_ora else None
            sig = sig or (S.setup_breakout(b) if len(b) >= 10 else None)
            if sig:
                sig["simbolo"] = s
                segnali.append(sig)
        scelto = S.scegli(segnali)
        if not scelto:
            self.log("nessun ingresso", motivo="nessun setup valido", filtro=info)
            return 0
        dim = S.dimensiona(scelto, float(acc["cash"]), self.cfg["max_perdita_trade_usd"], self.cfg["max_ordine_usd"])
        if not dim:
            self.log("nessun ingresso", motivo="dimensione non valida per " + scelto["simbolo"])
            return 0
        ordine = {"symbol": scelto["simbolo"], "qty": str(dim["qty"]), "side": "buy", "type": "market",
                  "time_in_force": "day", "order_class": "bracket",
                  "take_profit": {"limit_price": "%.2f" % dim["target"]},
                  "stop_loss": {"stop_price": "%.2f" % dim["stop"]},
                  "client_order_id": "demo-%s-%s-%s" % (self.oggi, scelto["simbolo"], self.adesso.strftime("%H%M"))}
        dettagli = dict(simbolo=scelto["simbolo"], setup=scelto["setup"], motivo=scelto["motivo"],
                        qty=dim["qty"], ingresso_circa=round(scelto["ingresso"], 2), stop=dim["stop"],
                        target=dim["target"], perdita_max_usd=dim["perdita_max"], controvalore_usd=dim["controvalore"],
                        vol_rel=round(scelto["vol_rel"], 2), candidati=len(segnali))
        if self.prova:
            self.log("PROVA ingresso", ordine=ordine, **dettagli)
            return 0
        try:
            r = self.api.submit_order(ordine)
        except AlpacaError as e:
            self.log("ordine rifiutato", errore=str(e), **dettagli)
            return 0
        self.log("ingresso", ordine_id=r.get("id"), stato=r.get("status"), **dettagli)
        return 0


def stato(api, cfg, adesso_utc):
    """Cosa deve fare la sessione adesso: 'giro', 'attendi' (con secondi) o 'fine'."""
    adesso = adesso_utc.astimezone(ET)
    oggi = adesso.date().isoformat()
    acc = api.account()
    if acc.get("account_number") != cfg["conto_atteso"]:
        return {"azione": "errore", "motivo": "conto diverso da quello atteso"}
    cal = api.calendar(oggi, oggi) or []
    giorno = next((c for c in cal if c.get("date") == oggi), None)
    if not giorno:
        return {"azione": "fine", "motivo": "borsa chiusa oggi"}
    apertura = dt.datetime.combine(adesso.date(), dt.time.fromisoformat(giorno["open"]), ET)
    chiusura = dt.datetime.combine(adesso.date(), dt.time.fromisoformat(giorno["close"]), ET)
    if adesso < apertura - dt.timedelta(minutes=10):
        attesa = (apertura - dt.timedelta(minutes=10) - adesso).total_seconds()
        return {"azione": "attendi", "attesa_s": int(min(max(attesa, 30), 1800)), "motivo": "prima dell'apertura"}
    if adesso <= chiusura + dt.timedelta(minutes=10):
        return {"azione": "giro", "motivo": "seduta in corso"}
    if os.path.exists(percorso("reports", oggi + ".md")):
        return {"azione": "fine", "motivo": "giornata chiusa e report scritto"}
    return {"azione": "giro", "motivo": "manca il report del giorno"}


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    cfg = carica_json(percorso("config.json"), None)
    if not cfg:
        print("manca config.json")
        return 2
    prova = os.environ.get("DRY_RUN") == "1" or "--prova" in argv
    adesso = dt.datetime.fromisoformat(os.environ["BOT_NOW"]) if os.environ.get("BOT_NOW") else dt.datetime.now(UTC)
    try:
        api = Alpaca()
    except AlpacaError as e:
        print(json.dumps({"azione": "errore", "motivo": str(e)}) if "--stato" in argv else "ERRORE: %s" % e)
        return 2
    try:
        if "--stato" in argv:
            s = stato(api, cfg, adesso)
            print(json.dumps(s, ensure_ascii=False))
            return 2 if s["azione"] == "errore" else 0
        return Giro(api, cfg, adesso, prova).esegui()
    except AlpacaError as e:
        print("ERRORE Alpaca:", e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
