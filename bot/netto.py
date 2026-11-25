#!/usr/bin/env python3
"""
netto.py - Quanto ti metti davvero in tasca.

Legge i fill che trader-broker registra in trader/state/broker.json e calcola,
in euro:
  - guadagno lordo dei trade chiusi
  - fee USA sulle vendite (SEC Section 31, FINRA TAF) e commissioni
  - costo del cambio EUR->USD in entrata e USD->EUR in uscita
  - bonifico di prelievo
  - effetto del cambio sul capitale
  - imposta italiana 26% sulle plusvalenze (regime dichiarativo, quadro RT)
  - IVAFE stimata
  - netto in tasca e da quando i soldi sono disponibili

Uso (dalla cartella "Trading Demo"):
  python3 netto.py                                 report
  python3 netto.py --json                          report in JSON
  python3 netto.py --oggi 2026-11-19               fissa la data
  python3 netto.py --aggiungi-cambio 2026-11-18=1.0968   salva un cambio BCE (USD per 1 EUR)

File:
  trader/costi.json     parametri di costo e fisco (creato con i valori 2026 se manca)
  trader/cambi.json     cambi BCE EUR/USD per data
  trader/state/broker.json  i fill (lo scrive trader-broker)

Solo libreria standard. Stima, non consulenza fiscale: i numeri finali li
conferma il commercialista.
"""
import argparse
import datetime as dt
import json
import math
import os
import sys
from collections import defaultdict, deque

# Borsa USA chiusa (NYSE) e giorni in cui la borsa e aperta ma le banche USA
# no (Columbus Day, Veterans Day): in quei giorni non si regola nulla.
NYSE_CHIUSA = {
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19",
    "2026-07-03", "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
    "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24",
}
BANCHE_USA_CHIUSE = {"2026-10-12", "2026-11-11", "2027-10-11", "2027-11-11"}

COSTI_DEFAULT = {
    "_nota": "Valori verificati il 19/11/2026. Cambiali qui se cambiano broker, banca o regole.",
    "conto_demo": True,
    "budget_eur": 5000.0,
    "data_inizio": None,
    "broker": "Alpaca",
    "commissione_usd_per_ordine": 0.0,
    "_commissione": "Alpaca: 0 $ su azioni USA. Con Interactive Brokers circa 0,005 $/azione, minimo 1 $.",
    "sec_fee_usd_per_milione": 20.60,
    "_sec": "SEC Section 31, solo sulle vendite, dal 4/4/2026. Arrotondata al centesimo per eccesso.",
    "finra_taf_usd_per_azione": 0.000195,
    "finra_taf_min_usd": 0.01,
    "finra_taf_max_usd": 9.79,
    "_taf": "FINRA TAF 2026, solo sulle vendite. FINRA ha chiesto di sospenderla da ottobre a dicembre 2026: lasciata per prudenza.",
    "cambio_costo_pct": 0.5,
    "_cambio": "Spread della tua banca o di Wise per ogni conversione EUR<->USD. Stima: mettere quello reale.",
    "bonifico_prelievo_usd": 50.0,
    "_bonifico": "Alpaca: bonifico internazionale in uscita 50 $.",
    "giorni_bonifico": 3,
    "aliquota_plusvalenze_pct": 26.0,
    "minusvalenze_pregresse_eur": 0.0,
    "ivafe_conto_eur_annui": 34.20,
    "ivafe_soglia_giacenza_media_eur": 5000.0,
    "ivafe_titoli_pct": 0.2,
    "_ivafe": "Liquidita presso broker estero trattata come conto: 34,20 euro/anno se giacenza media > 5.000 euro. Titoli: 0,2% del valore.",
    "soglia_valuta_eur": 51645.69,
}


def leggi_json(path, default=None):
    if not os.path.exists(path):
        return default
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def scrivi_json(path, data):
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    os.replace(tmp, path)


def cent_su(x):
    """Arrotonda per eccesso al centesimo."""
    return math.ceil(round(x * 100, 6)) / 100.0


def euro(x):
    s = "{:,.2f}".format(abs(x)).replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < -0.004 else "") + s + " €"


def dollari(x):
    s = "{:,.2f}".format(abs(x)).replace(",", "X").replace(".", ",").replace("X", ".")
    return ("-" if x < -0.004 else "") + s + " $"


def data_it(d):
    return d.strftime("%d/%m/%Y")


def giorno_regolamento(d):
    """T+1: il primo giorno lavorativo USA dopo il trade (borsa e banche aperte)."""
    x = d
    while True:
        x += dt.timedelta(days=1)
        k = x.isoformat()
        if x.weekday() < 5 and k not in NYSE_CHIUSA and k not in BANCHE_USA_CHIUSE:
            return x


def piu_giorni_lavorativi(d, n):
    x = d
    while n > 0:
        x += dt.timedelta(days=1)
        if x.weekday() < 5:
            n -= 1
    return x


class Cambi:
    def __init__(self, tabella):
        self.t = {k: float(v) for k, v in (tabella or {}).items() if not k.startswith("_")}
        self.date = sorted(self.t)

    def per(self, giorno):
        """USD per 1 EUR: il cambio BCE del giorno, o l'ultimo prima."""
        if not self.date:
            raise SystemExit("Nessun cambio in trader/cambi.json. Aggiungilo: "
                             "python3 netto.py --aggiungi-cambio AAAA-MM-GG=1.0968")
        k = giorno.isoformat()
        prima = [x for x in self.date if x <= k]
        return self.t[prima[-1] if prima else self.date[0]]


def fee_vendita(cfg, qty, prezzo):
    nozionale = qty * prezzo
    sec = max(cent_su(nozionale * cfg["sec_fee_usd_per_milione"] / 1e6), 0.01) if nozionale > 0 else 0.0
    taf = cent_su(qty * cfg["finra_taf_usd_per_azione"])
    taf = min(max(taf, cfg["finra_taf_min_usd"]), cfg["finra_taf_max_usd"])
    return sec, taf


def leggi_fill(path):
    st = leggi_json(path, {}) or {}
    fill = []
    for r in st.get("orders", []):
        if r.get("status") != "filled" or r.get("price") is None:
            continue
        quando = str(r.get("at") or r.get("date"))
        fill.append({
            "quando": quando,
            "giorno": dt.date.fromisoformat(str(r.get("date") or quando[:10])),
            "simbolo": str(r["symbol"]).upper(),
            "lato": str(r["side"]).lower(),
            "qty": float(r["qty"]),
            "prezzo": float(r["price"]),
        })
    fill.sort(key=lambda f: f["quando"])
    return fill


def calcola(cfg, cambi, fill, oggi):
    lotti = defaultdict(deque)  # simbolo -> [qty, prezzo, giorno, commissione residua]
    trade, avvisi = [], []
    for f in fill:
        comm = cfg["commissione_usd_per_ordine"]
        if f["lato"] == "buy":
            lotti[f["simbolo"]].append([f["qty"], f["prezzo"], f["giorno"], comm])
            continue
        resto, costo_usd, costo_eur, comm_acq = f["qty"], 0.0, 0.0, 0.0
        while resto > 1e-9 and lotti[f["simbolo"]]:
            lot = lotti[f["simbolo"]][0]
            prendi = min(resto, lot[0])
            quota_comm = lot[3] * prendi / lot[0]
            costo_usd += prendi * lot[1]
            costo_eur += (prendi * lot[1] + quota_comm) / cambi.per(lot[2])
            comm_acq += quota_comm
            lot[0] -= prendi
            lot[3] -= quota_comm
            resto -= prendi
            if lot[0] <= 1e-9:
                lotti[f["simbolo"]].popleft()
        venduto = f["qty"] - resto
        if resto > 1e-9:
            avvisi.append("Vendita di %g %s senza acquisto registrato: ignorata la parte scoperta."
                          % (resto, f["simbolo"]))
        if venduto <= 1e-9:
            continue
        ricavo_usd = venduto * f["prezzo"]
        sec, taf = fee_vendita(cfg, venduto, f["prezzo"])
        commissioni = comm_acq + comm
        lordo = ricavo_usd - costo_usd
        netto_usd = lordo - sec - taf - commissioni
        r = cambi.per(f["giorno"])
        plus_eur = (ricavo_usd - sec - taf - comm) / r - costo_eur
        trade.append({
            "giorno": f["giorno"].isoformat(), "simbolo": f["simbolo"], "qty": venduto,
            "prezzo_medio_acquisto": round(costo_usd / venduto, 4), "prezzo_vendita": f["prezzo"],
            "lordo_usd": round(lordo, 2), "sec_usd": sec, "taf_usd": taf,
            "commissioni_usd": round(commissioni, 2), "netto_usd": round(netto_usd, 2),
            "plus_eur": round(plus_eur, 2),
            "disponibile_dal": giorno_regolamento(f["giorno"]).isoformat(),
        })
    aperte = [{"simbolo": s, "qty": sum(l[0] for l in q), "costo_usd": round(sum(l[0] * l[1] for l in q), 2)}
              for s, q in lotti.items() if q and sum(l[0] for l in q) > 1e-9]

    # Fisco per anno (quadro RT): plus e minus dello stesso anno si compensano,
    # le minus nette si riportano per 4 anni.
    per_anno = defaultdict(float)
    for t in trade:
        per_anno[int(t["giorno"][:4])] += t["plus_eur"]
    aliq = cfg["aliquota_plusvalenze_pct"] / 100.0
    riporto = [(None, float(cfg.get("minusvalenze_pregresse_eur") or 0))]
    fisco = []
    for anno in sorted(per_anno):
        netto = per_anno[anno]
        riporto = [(a, m) for a, m in riporto if a is None or anno - a <= 4]
        usate = 0.0
        if netto > 0:
            nuovo = []
            for a, m in riporto:
                u = min(m, netto - usate)
                usate += u
                if m - u > 0.004:
                    nuovo.append((a, m - u))
            riporto = nuovo
        imponibile = max(0.0, netto - usate)
        if netto < 0:
            riporto.append((anno, -netto))
        fisco.append({"anno": anno, "plus_minus_netta_eur": round(netto, 2),
                      "minus_compensate_eur": round(usate, 2), "imponibile_eur": round(imponibile, 2),
                      "imposta_eur": round(imponibile * aliq, 2),
                      "scadenza": "%d-06-30" % (anno + 1)})
    minus_riportabili = round(sum(m for _, m in riporto), 2)
    tasse = sum(x["imposta_eur"] for x in fisco)

    # Capitale e cambio
    B = float(cfg["budget_eur"])
    inizio = dt.date.fromisoformat(cfg["data_inizio"]) if cfg.get("data_inizio") else (
        dt.date.fromisoformat(fill[0]["giorno"].isoformat()) if fill else oggi)
    r0, r1, f = cambi.per(inizio), cambi.per(oggi), cfg["cambio_costo_pct"] / 100.0
    D = B * r0 * (1 - f)
    G = sum(t["lordo_usd"] for t in trade)
    F_sec = sum(t["sec_usd"] for t in trade)
    F_taf = sum(t["taf_usd"] for t in trade)
    F_comm = sum(t["commissioni_usd"] for t in trade)
    N = G - F_sec - F_taf - F_comm
    S = D + N
    W = float(cfg["bonifico_prelievo_usd"])
    eur_lordi = (S - W) / r1
    cambio_uscita = eur_lordi * f
    accreditati = eur_lordi - cambio_uscita

    # IVAFE stimata per l'anno in corso, pro rata ai giorni di detenzione
    da = max(inizio, dt.date(oggi.year, 1, 1))
    giorni = (oggi - da).days + 1
    giacenza_media_eur = S / r1
    ivafe_conto = cfg["ivafe_conto_eur_annui"] * giorni / 365.0 if giacenza_media_eur > cfg["ivafe_soglia_giacenza_media_eur"] else 0.0
    ivafe_titoli = sum(p["costo_usd"] for p in aperte) / r1 * cfg["ivafe_titoli_pct"] / 100.0
    ivafe = round(ivafe_conto + ivafe_titoli, 2)

    in_tasca = accreditati - tasse - ivafe
    voci = [
        ("Guadagno lordo dei trade", G / r1),
        ("Fee USA sulle vendite (SEC + FINRA)", -(F_sec + F_taf) / r1),
        ("Commissioni broker", -F_comm / r1),
        ("Cambio in entrata (EUR -> USD)", -B * f),
        ("Effetto cambio sul capitale", D / r1 - B * (1 - f)),
        ("Bonifico di prelievo", -W / r1),
        ("Cambio in uscita (USD -> EUR)", -cambio_uscita),
        ("Imposta 26% sulle plusvalenze", -tasse),
        ("IVAFE (stima, pro rata)", -ivafe),
    ]
    ultimo = max((t["disponibile_dal"] for t in trade), default=None)
    avvisi_extra = []
    if aperte:
        avvisi_extra.append("Posizioni ancora aperte (%s): non entrano nel netto finche non le chiudi."
                            % ", ".join("%g %s" % (p["qty"], p["simbolo"]) for p in aperte))
    if B > cfg["soglia_valuta_eur"]:
        avvisi_extra.append("Capitale sopra 51.645,69 euro in dollari: anche gli utili sul cambio "
                            "possono diventare tassabili. Da verificare col commercialista.")
    return {
        "oggi": oggi.isoformat(), "conto_demo": bool(cfg.get("conto_demo", True)), "broker": cfg.get("broker"),
        "budget_eur": B, "data_inizio": inizio.isoformat(), "cambio_inizio": r0, "cambio_oggi": r1,
        "trade_chiusi": trade, "posizioni_aperte": aperte,
        "totali_usd": {"lordo": round(G, 2), "sec": round(F_sec, 2), "taf": round(F_taf, 2),
                       "commissioni": round(F_comm, 2), "netto": round(N, 2)},
        "fisco": fisco, "minus_riportabili_eur": minus_riportabili, "ivafe_eur": ivafe,
        "voci_eur": [{"voce": v, "eur": round(x, 2)} for v, x in voci],
        "accreditati_eur": round(accreditati, 2), "in_tasca_eur": round(in_tasca, 2),
        "guadagno_netto_eur": round(in_tasca - B, 2),
        "rendimento_netto_pct": round((in_tasca - B) / B * 100, 2) if B else 0.0,
        "soldi_prelevabili_dal": ultimo,
        "sul_conto_italiano_circa_dal": piu_giorni_lavorativi(
            max(dt.date.fromisoformat(ultimo), oggi) if ultimo else oggi, int(cfg["giorni_bonifico"])).isoformat(),
        "avvisi": avvisi + avvisi_extra,
    }


def stampa(r):
    d = lambda s: data_it(dt.date.fromisoformat(s))
    out = []
    titolo = "CONTO DEMO (soldi finti)" if r["conto_demo"] else "CONTO REALE"
    out.append("NETTO IN TASCA - %s - %s - al %s" % (titolo, r["broker"], d(r["oggi"])))
    out.append("Capitale: %s dal %s | cambio EUR/USD %s all'inizio, %s oggi"
               % (euro(r["budget_eur"]), d(r["data_inizio"]), ("%.4f" % r["cambio_inizio"]).replace(".", ","),
                  ("%.4f" % r["cambio_oggi"]).replace(".", ",")))
    out.append("")
    if r["trade_chiusi"]:
        out.append("TRADE CHIUSI")
        for t in r["trade_chiusi"]:
            out.append("  %s  %-5s %g az.  %s -> %s  lordo %s  fee %s  netto %s  | plus fiscale %s | prelevabile dal %s"
                       % (d(t["giorno"]), t["simbolo"], t["qty"], dollari(t["prezzo_medio_acquisto"]),
                          dollari(t["prezzo_vendita"]), dollari(t["lordo_usd"]),
                          dollari(t["sec_usd"] + t["taf_usd"] + t["commissioni_usd"]),
                          dollari(t["netto_usd"]), euro(t["plus_eur"]), d(t["disponibile_dal"])))
    else:
        out.append("Nessun trade chiuso finora.")
    out.append("")
    out.append("DAL LORDO AL NETTO (se chiudi tutto e prelevi oggi)")
    for v in r["voci_eur"]:
        out.append("  %-40s %14s" % (v["voce"], euro(v["eur"])))
    out.append("  %-40s %14s" % ("= GUADAGNO NETTO", euro(r["guadagno_netto_eur"])))
    out.append("")
    out.append("  Ti arriva in banca:  %s" % euro(r["accreditati_eur"]))
    out.append("  Ti resta in tasca dopo tasse e IVAFE:  %s  (%s%% sul capitale)"
               % (euro(r["in_tasca_eur"]), ("%+.2f" % r["rendimento_netto_pct"]).replace(".", ",")))
    out.append("")
    out.append("QUANDO")
    if r["soldi_prelevabili_dal"]:
        out.append("  Soldi regolati e prelevabili dal broker: %s (T+1)" % d(r["soldi_prelevabili_dal"]))
    out.append("  Sul conto italiano, con bonifico internazionale: circa dal %s" % d(r["sul_conto_italiano_circa_dal"]))
    for x in r["fisco"]:
        if x["imposta_eur"] > 0:
            out.append("  Imposta %d: %s da versare entro il %s (Modello Redditi, quadro RT). Accantonala."
                       % (x["anno"], euro(x["imposta_eur"]), d(x["scadenza"])))
        elif x["plus_minus_netta_eur"] < 0:
            out.append("  %d in perdita fiscale: %s di minusvalenze riportabili per 4 anni."
                       % (x["anno"], euro(-x["plus_minus_netta_eur"])))
    for a in r["avvisi"]:
        out.append("  ! " + a)
    out.append("")
    out.append("Stima, non consulenza fiscale. Regime dichiarativo: il broker estero non trattiene nulla, "
               "dichiari tu (quadri RT e RW).")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Quanto ti metti davvero in tasca.")
    ap.add_argument("--costi", default="trader/costi.json")
    ap.add_argument("--cambi", default="trader/cambi.json")
    ap.add_argument("--fill", default="trader/state/broker.json")
    ap.add_argument("--oggi", help="AAAA-MM-GG (default: oggi)")
    ap.add_argument("--aggiungi-cambio", metavar="AAAA-MM-GG=TASSO", action="append",
                    help="cambio BCE, dollari per 1 euro (es. 2026-11-18=1.0968)")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(argv)

    if a.aggiungi_cambio:
        tab = leggi_json(a.cambi, {}) or {}
        for item in a.aggiungi_cambio:
            k, v = item.split("=", 1)
            dt.date.fromisoformat(k)
            tab[k] = float(v.replace(",", "."))
        scrivi_json(a.cambi, dict(sorted(tab.items())))
        print("Cambi salvati in %s" % a.cambi)
        return 0

    if not os.path.exists(a.costi):
        scrivi_json(a.costi, COSTI_DEFAULT)
        print("Creato %s con i valori 2026: controlla budget_eur e cambio_costo_pct." % a.costi, file=sys.stderr)
    cfg = dict(COSTI_DEFAULT)
    cfg.update(leggi_json(a.costi, {}) or {})
    oggi = dt.date.fromisoformat(a.oggi) if a.oggi else dt.date.today()
    r = calcola(cfg, Cambi(leggi_json(a.cambi, {})), leggi_fill(a.fill), oggi)
    print(json.dumps(r, indent=2, ensure_ascii=False) if a.json else stampa(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
