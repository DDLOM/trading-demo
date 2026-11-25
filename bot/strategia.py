"""Strategia v1 (funzioni pure, testabili senza rete).

Barre: dizionari Alpaca {"t": ISO UTC, "o","h","l","c","v"} a 5 minuti,
solo sessione regolare (dalle 9:30 ET in poi).
"""
import datetime as dt
import math
from zoneinfo import ZoneInfo

ET = ZoneInfo("America/New_York")


def ora_et(t):
    return dt.datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(ET)


def solo_sessione(bars, apertura_et, adesso_et, minuti=5):
    """Barre regolari già chiuse: dalle 9:30 e terminate prima di adesso."""
    out = []
    for b in bars:
        inizio = ora_et(b["t"])
        if inizio >= apertura_et and inizio + dt.timedelta(minutes=minuti) <= adesso_et:
            out.append(b)
    return sorted(out, key=lambda b: b["t"])


def opening_range(bars, n=3):
    if len(bars) < n:
        return None
    rng = bars[:n]
    hi, lo = max(b["h"] for b in rng), min(b["l"] for b in rng)
    return {"high": hi, "low": lo, "mid": (hi + lo) / 2, "vol_media": sum(b["v"] for b in rng) / n}


def filtro_mercato(bars_qqq, n_or=3):
    """Vero se QQQ sta sopra l'apertura del giorno e sopra la metà del range iniziale."""
    orr = opening_range(bars_qqq, n_or)
    if not orr or len(bars_qqq) <= n_or:
        return False, "QQQ: dati insufficienti"
    apertura, ultimo = bars_qqq[0]["o"], bars_qqq[-1]["c"]
    ok = ultimo > apertura and ultimo > orr["mid"]
    return ok, "QQQ %.2f (apertura %.2f, metà range %.2f)" % (ultimo, apertura, orr["mid"])


def setup_orb(bars, n_or=3, vol_x=1.3, max_barre_fa=2, max_estensione=0.01):
    """Opening-range breakout: prima chiusura a 5' sopra il massimo dei primi 15'.

    Valido solo se la barra di rottura è fresca (al massimo max_barre_fa barre
    prima dell'ultima chiusa) e il prezzo non è scappato oltre max_estensione."""
    orr = opening_range(bars, n_or)
    if not orr:
        return None
    for i in range(n_or, len(bars)):
        if bars[i]["c"] > orr["high"]:
            if len(bars) - 1 - i > max_barre_fa:
                return None  # rottura vecchia: segnale scaduto
            if bars[i]["v"] < vol_x * orr["vol_media"]:
                return None
            ultimo = bars[-1]["c"]
            if ultimo > bars[i]["c"] * (1 + max_estensione) or ultimo <= orr["mid"]:
                return None
            return {"setup": "ORB", "ingresso": ultimo, "stop": orr["mid"],
                    "vol_rel": bars[i]["v"] / orr["vol_media"] if orr["vol_media"] else 0,
                    "motivo": "chiusura %.2f sopra il massimo dei primi 15' %.2f" % (bars[i]["c"], orr["high"])}
    return None


def setup_breakout(bars, consolidamento_min=30, vol_x=1.3, finestra_stop=6, rischio_min=0.003, rischio_max=0.03):
    """Rottura del massimo di giornata dopo almeno 30' di consolidamento."""
    if len(bars) < 10:
        return None
    ultima, prima = bars[-1], bars[:-1]
    massimo = max(b["h"] for b in prima)
    idx_max = max(i for i, b in enumerate(prima) if b["h"] == massimo)
    if ora_et(ultima["t"]) - ora_et(prima[idx_max]["t"]) < dt.timedelta(minutes=consolidamento_min):
        return None
    if ultima["c"] <= massimo:
        return None
    vol_media = sum(b["v"] for b in prima) / len(prima)
    if not vol_media or ultima["v"] < vol_x * vol_media:
        return None
    stop = min(b["l"] for b in prima[-finestra_stop:])
    ingresso = ultima["c"]
    rischio = (ingresso - stop) / ingresso
    if rischio < rischio_min or rischio > rischio_max:
        return None
    return {"setup": "BREAKOUT", "ingresso": ingresso, "stop": stop, "vol_rel": ultima["v"] / vol_media,
            "motivo": "chiusura %.2f sopra il massimo di giornata %.2f dopo consolidamento" % (ingresso, massimo)}


def dimensiona(segnale, cash, max_perdita, max_ordine, quota_cash=0.9, target_r=2.0):
    """Quantità e bracket. None se non ha senso (rischio nullo o 0 azioni)."""
    ingresso, stop = segnale["ingresso"], segnale["stop"]
    rischio = ingresso - stop
    if rischio <= 0:
        return None
    qty = math.floor(min(max_perdita / rischio, cash * quota_cash / ingresso, max_ordine / ingresso))
    if qty < 1:
        return None
    stop_p = math.floor(stop * 100) / 100
    target = math.ceil((ingresso + target_r * rischio) * 100) / 100
    if stop_p >= ingresso - 0.01 or target <= ingresso + 0.01:
        return None
    return {"qty": qty, "stop": round(stop_p, 2), "target": round(target, 2),
            "perdita_max": round(qty * (ingresso - stop_p), 2), "controvalore": round(qty * ingresso, 2)}


def scegli(segnali):
    """Il candidato con volume relativo più alto."""
    segnali = [s for s in segnali if s]
    return max(segnali, key=lambda s: s.get("vol_rel", 0)) if segnali else None
