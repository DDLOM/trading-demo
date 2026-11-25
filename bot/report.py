"""Report di fine giornata: operazioni, lordo, netto in tasca in euro, confronto con l'S&P 500."""
import csv
import datetime as dt
import json
import os
import urllib.request
from collections import defaultdict, deque
from zoneinfo import ZoneInfo

from bot import netto

ET = ZoneInfo("America/New_York")
RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BCE = "https://data-api.ecb.europa.eu/service/data/EXR/D.USD.EUR.SP00.A?lastNObservations=10&format=csvdata"


def p(*x):
    return os.path.join(RADICE, *x)


def leggi(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return default


def scrivi(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")


def aggiorna_cambi():
    """Ultimi cambi BCE (USD per 1 EUR). Se la BCE non risponde, restano quelli salvati."""
    path = p("state", "cambi.json")
    tab = leggi(path, {})
    try:
        with urllib.request.urlopen(BCE, timeout=20) as r:
            righe = list(csv.DictReader(r.read().decode().splitlines()))
        for riga in righe:
            if riga.get("TIME_PERIOD") and riga.get("OBS_VALUE"):
                tab[riga["TIME_PERIOD"]] = float(riga["OBS_VALUE"])
        scrivi(path, dict(sorted(tab.items())))
    except Exception as e:  # noqa: BLE001 - il cambio vecchio va bene lo stesso
        print("BCE non raggiungibile, uso i cambi salvati:", e)


def accumula_fill(fills, oggi):
    """Tiene in state/fills.json tutte le esecuzioni e rigenera state/broker.json per netto.py."""
    tutti = {f["id"]: f for f in leggi(p("state", "fills.json"), [])}
    for f in fills:
        tutti[f["id"]] = {"id": f["id"], "symbol": f["symbol"], "side": f["side"], "qty": f["qty"],
                          "price": f["price"], "transaction_time": f["transaction_time"],
                          "order_id": f.get("order_id")}
    lista = sorted(tutti.values(), key=lambda f: f["transaction_time"])
    scrivi(p("state", "fills.json"), lista)
    ordini = [{"status": "filled", "symbol": f["symbol"], "side": f["side"], "qty": f["qty"],
               "price": float(f["price"]), "at": f["transaction_time"],
               "date": dt.datetime.fromisoformat(f["transaction_time"].replace("Z", "+00:00")).astimezone(ET).date().isoformat()}
              for f in lista]
    scrivi(p("state", "broker.json"), {"orders": ordini})
    return [f for f in lista if f in lista and
            dt.datetime.fromisoformat(f["transaction_time"].replace("Z", "+00:00")).astimezone(ET).date().isoformat() == oggi]


def operazioni(fills_oggi):
    """Abbina acquisti e vendite del giorno (FIFO) in operazioni chiuse."""
    lotti, ops = defaultdict(deque), []
    for f in fills_oggi:
        q, prezzo = float(f["qty"]), float(f["price"])
        if f["side"] == "buy":
            lotti[f["symbol"]].append([q, prezzo])
            continue
        resto, costo = q, 0.0
        while resto > 1e-9 and lotti[f["symbol"]]:
            lot = lotti[f["symbol"]][0]
            presa = min(resto, lot[0])
            costo += presa * lot[1]
            lot[0] -= presa
            resto -= presa
            if lot[0] <= 1e-9:
                lotti[f["symbol"]].popleft()
        venduto = q - resto
        if venduto > 0:
            ops.append({"simbolo": f["symbol"], "qty": venduto, "acquisto": round(costo / venduto, 4),
                        "vendita": prezzo, "lordo_usd": round(venduto * prezzo - costo, 2)})
    return ops


def scrivi_report(api, cfg, oggi, acc, log):
    fills = api.fills(oggi) or []
    fills_oggi = accumula_fill(fills, oggi)
    ops = operazioni(fills_oggi)
    aggiorna_cambi()

    costi = netto.COSTI_DEFAULT.copy()
    costi.update(leggi(p("state", "costi.json"), {}))
    oggi_d = dt.date.fromisoformat(oggi)
    n = netto.calcola(costi, netto.Cambi(leggi(p("state", "cambi.json"), {})),
                      netto.leggi_fill(p("state", "broker.json")), oggi_d)

    equity = float(acc.get("equity") or 0)
    inizio = cfg["capitale_iniziale_usd"]
    rend = (equity / inizio - 1) * 100 if inizio else 0.0
    spy = api.bars(["SPY"], "1Day", cfg["data_riferimento_spy"]).get("SPY") or []
    spy_pct = (spy[-1]["c"] / spy[0]["c"] - 1) * 100 if len(spy) >= 2 else 0.0
    pnl_giorno = equity - float(acc.get("last_equity") or equity)

    righe_log = []
    try:
        with open(p("state", "log", oggi + ".jsonl"), encoding="utf-8") as fh:
            righe_log = [json.loads(x) for x in fh if x.strip()]
    except OSError:
        pass
    motivi = [r.get("motivo") for r in righe_log if r.get("evento") == "nessun ingresso" and r.get("motivo")]

    sintesi = {
        "data": oggi, "equity_usd": round(equity, 2), "pnl_giorno_usd": round(pnl_giorno, 2),
        "rendimento_totale_pct": round(rend, 2), "spy_dal_inizio_pct": round(spy_pct, 2),
        "n_operazioni": len(ops), "operazioni": ops,
        "in_tasca_eur": n["in_tasca_eur"], "guadagno_netto_eur": n["guadagno_netto_eur"],
        "rendimento_netto_pct": n["rendimento_netto_pct"], "voci_eur": n["voci_eur"],
        "ultimo_motivo_senza_ingresso": motivi[-1] if motivi else None,
    }
    scrivi(p("reports", "ultimo.json"), sintesi)

    csv_path = p("reports", "andamento.csv")
    nuovo = not os.path.exists(csv_path)
    with open(csv_path, "a", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        if nuovo:
            w.writerow(["data", "equity_usd", "pnl_giorno_usd", "rendimento_totale_pct", "spy_pct",
                        "in_tasca_eur", "guadagno_netto_eur", "n_operazioni"])
        w.writerow([oggi, sintesi["equity_usd"], sintesi["pnl_giorno_usd"], sintesi["rendimento_totale_pct"],
                    sintesi["spy_dal_inizio_pct"], sintesi["in_tasca_eur"], sintesi["guadagno_netto_eur"], len(ops)])

    md = ["# Report %s" % oggi, "",
          "- Capitale: **%.2f $** (%+.2f $ oggi, %+.2f%% dall'inizio)" % (equity, pnl_giorno, rend),
          "- S&P 500 (SPY) nello stesso periodo: %+.2f%%" % spy_pct,
          "- Se chiudessi tutto oggi, in tasca: **%s** (guadagno netto %s)" % (netto.euro(n["in_tasca_eur"]), netto.euro(n["guadagno_netto_eur"])),
          "", "## Operazioni"]
    md += ["- %s: %g az. %.2f -> %.2f $, lordo %+.2f $" % (o["simbolo"], o["qty"], o["acquisto"], o["vendita"], o["lordo_usd"]) for o in ops] or ["- nessuna"]
    if motivi:
        md += ["", "Ultimo motivo per non entrare: " + motivi[-1]]
    md += ["", "## Dal lordo al netto (EUR)"] + ["- %s: %s" % (v["voce"], netto.euro(v["eur"])) for v in n["voci_eur"]]
    with open(p("reports", oggi + ".md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(md) + "\n")
    log("report", equity=sintesi["equity_usd"], operazioni=len(ops), in_tasca_eur=n["in_tasca_eur"])
