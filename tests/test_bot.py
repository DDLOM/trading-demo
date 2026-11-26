"""Test offline: strategia, giro completo con un'API finta, report."""
import datetime as dt
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from bot import main as M  # noqa: E402
from bot import report as R  # noqa: E402
from bot import strategia as S  # noqa: E402

UTC = dt.timezone.utc


def barra(hh, mm, o, h, l, c, v, giorno="2026-11-24"):
    t = dt.datetime.fromisoformat("%sT%02d:%02d:00-05:00" % (giorno, hh, mm)).astimezone(UTC)
    return {"t": t.isoformat().replace("+00:00", "Z"), "o": o, "h": h, "l": l, "c": c, "v": v}


def serie(prezzi, vol=1000, inizio=(9, 30)):
    out, h, m = [], *inizio
    for i, (o, hi, lo, c) in enumerate(prezzi):
        out.append(barra(h, m, o, hi, lo, c, vol if not isinstance(vol, list) else vol[i]))
        m += 5
        if m == 60:
            h, m = h + 1, 0
    return out


class TestStrategia(unittest.TestCase):
    def test_orb_valido(self):
        b = serie([(10, 10.2, 9.9, 10.1), (10.1, 10.3, 10.0, 10.2), (10.2, 10.25, 10.1, 10.2), (10.2, 10.5, 10.2, 10.45)],
                  vol=[1000, 1000, 1000, 2000])
        s = S.setup_orb(b)
        self.assertIsNotNone(s)
        self.assertAlmostEqual(s["stop"], (10.3 + 9.9) / 2)

    def test_orb_volume_basso(self):
        b = serie([(10, 10.2, 9.9, 10.1), (10.1, 10.3, 10.0, 10.2), (10.2, 10.25, 10.1, 10.2), (10.2, 10.5, 10.2, 10.45)],
                  vol=[1000, 1000, 1000, 1100])
        self.assertIsNone(S.setup_orb(b))

    def test_orb_scaduto(self):
        p = [(10, 10.2, 9.9, 10.1), (10.1, 10.3, 10.0, 10.2), (10.2, 10.25, 10.1, 10.2), (10.2, 10.5, 10.2, 10.45),
             (10.45, 10.5, 10.4, 10.46), (10.46, 10.5, 10.4, 10.47), (10.47, 10.5, 10.4, 10.48)]
        self.assertIsNone(S.setup_orb(serie(p, vol=[1000, 1000, 1000, 2000, 1000, 1000, 1000])))

    def test_breakout(self):
        p = [(10, 10.5, 9.9, 10.4)] + [(10.42, 10.48, 10.4, 10.45)] * 8 + [(10.45, 10.7, 10.44, 10.65)]
        s = S.setup_breakout(serie(p, vol=[1000] * 9 + [3000]))
        self.assertIsNotNone(s)
        self.assertEqual(s["stop"], 10.4)

    def test_filtro(self):
        su = serie([(100, 101, 99.5, 100.5), (100.5, 101, 100, 100.8), (100.8, 101.2, 100.5, 101), (101, 101.5, 100.9, 101.4)])
        giu = serie([(100, 100.2, 99, 99.2), (99.2, 99.5, 98.5, 98.8), (98.8, 99, 98, 98.2), (98.2, 98.4, 97.5, 97.8)])
        self.assertTrue(S.filtro_mercato(su)[0])
        self.assertFalse(S.filtro_mercato(giu)[0])

    def test_dimensiona(self):
        d = S.dimensiona({"ingresso": 25.80, "stop": 25.35}, cash=2728, max_perdita=82, max_ordine=2400)
        self.assertEqual(d["qty"], 93)  # limitato dal massimo per ordine
        self.assertEqual(d["stop"], 25.35)
        self.assertEqual(d["target"], 26.70)
        self.assertLessEqual(d["perdita_max"], 82)


class ApiFinta:
    def __init__(self, conto="PA3WIY4DZ", posizioni=None, fills=None, barre=None):
        self.conto, self.pos, self._fills, self._barre = conto, posizioni or [], fills or [], barre or {}
        self.inviati, self.chiusure = [], 0

    def account(self):
        return {"account_number": self.conto, "status": "ACTIVE", "cash": "2728", "equity": "2750",
                "last_equity": "2728", "trading_blocked": False}

    def calendar(self, a, b):
        return [{"date": a, "open": "09:30", "close": "16:00"}]

    def positions(self):
        return self.pos

    def open_orders(self):
        return []

    def fills(self, d):
        return self._fills

    def bars(self, simboli, tf, start, end=None, feed="iex"):
        if tf == "1Day":
            return {"SPY": [{"c": 600.0}, {"c": 606.0}]}
        return {s: self._barre[s] for s in simboli if s in self._barre}

    def submit_order(self, o):
        self.inviati.append(o)
        return {"id": "x1", "status": "accepted"}

    def cancel_all_orders(self):
        self.chiusure += 1

    def close_all_positions(self):
        self.chiusure += 1


CFG = json.load(open(os.path.join(M.RADICE, "config.json")))


class TestGiro(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        for d in ("state", "reports"):
            shutil.copytree(os.path.join(M.RADICE, d), os.path.join(self.tmp, d), dirs_exist_ok=True)
        self.p1 = mock.patch.object(M, "RADICE", self.tmp)
        self.p2 = mock.patch.object(R, "RADICE", self.tmp)
        self.p3 = mock.patch.object(R, "aggiorna_cambi", lambda: None)
        self.p1.start(), self.p2.start(), self.p3.start()

    def tearDown(self):
        mock.patch.stopall()
        shutil.rmtree(self.tmp)

    def ora(self, hh, mm, giorno="2026-11-24"):
        return dt.datetime.fromisoformat("%sT%02d:%02d:00-05:00" % (giorno, hh, mm)).astimezone(UTC)

    def test_conto_sbagliato_blocca(self):
        api = ApiFinta(conto="PA000000")
        self.assertEqual(M.Giro(api, CFG, self.ora(10, 0)).esegui(), 2)
        self.assertEqual(api.inviati, [])

    def test_ingresso_orb(self):
        qqq = serie([(500, 501, 499.5, 500.5), (500.5, 501, 500, 500.8), (500.8, 501.2, 500.5, 501), (501, 501.5, 500.9, 501.4)])
        smci = serie([(25.29, 25.37, 25.115, 25.36), (25.34, 25.495, 25.31, 25.395), (25.39, 25.59, 25.29, 25.505), (25.52, 25.8, 25.49, 25.795)],
                     vol=[17074, 24307, 11853, 39371])
        api = ApiFinta(barre={"QQQ": qqq, "SMCI": smci})
        M.Giro(api, CFG, self.ora(9, 52)).esegui()
        self.assertEqual(len(api.inviati), 1)
        o = api.inviati[0]
        self.assertEqual((o["symbol"], o["order_class"], o["stop_loss"]["stop_price"]), ("SMCI", "bracket", "25.35"))

    def test_filtro_blocca(self):
        qqq = serie([(500, 500.2, 499, 499.2), (499.2, 499.5, 498.5, 498.8), (498.8, 499, 498, 498.2), (498.2, 498.4, 497.5, 497.8)])
        smci = serie([(25.29, 25.37, 25.115, 25.36), (25.34, 25.495, 25.31, 25.395), (25.39, 25.59, 25.29, 25.505), (25.52, 25.8, 25.49, 25.795)],
                     vol=[17074, 24307, 11853, 39371])
        api = ApiFinta(barre={"QQQ": qqq, "SMCI": smci})
        M.Giro(api, CFG, self.ora(9, 52)).esegui()
        self.assertEqual(api.inviati, [])

    def test_prova_non_invia(self):
        qqq = serie([(500, 501, 499.5, 500.5), (500.5, 501, 500, 500.8), (500.8, 501.2, 500.5, 501), (501, 501.5, 500.9, 501.4)])
        smci = serie([(25.29, 25.37, 25.115, 25.36), (25.34, 25.495, 25.31, 25.395), (25.39, 25.59, 25.29, 25.505), (25.52, 25.8, 25.49, 25.795)],
                     vol=[17074, 24307, 11853, 39371])
        api = ApiFinta(barre={"QQQ": qqq, "SMCI": smci})
        M.Giro(api, CFG, self.ora(9, 52), prova=True).esegui()
        self.assertEqual(api.inviati, [])

    def test_chiusura_fine_giornata(self):
        api = ApiFinta(posizioni=[{"symbol": "SMCI", "qty": "93"}])
        M.Giro(api, CFG, self.ora(15, 35)).esegui()
        self.assertEqual(api.chiusure, 2)

    def test_posizione_della_notte(self):
        api = ApiFinta(posizioni=[{"symbol": "AMD", "qty": "4"}], fills=[])
        M.Giro(api, CFG, self.ora(10, 30)).esegui()
        self.assertEqual(api.chiusure, 2)

    def test_stato(self):
        api = ApiFinta()
        self.assertEqual(M.stato(api, CFG, self.ora(8, 0))["azione"], "attendi")
        self.assertEqual(M.stato(api, CFG, self.ora(9, 25))["azione"], "giro")
        self.assertEqual(M.stato(api, CFG, self.ora(15, 55))["azione"], "giro")
        self.assertEqual(M.stato(api, CFG, self.ora(16, 30))["azione"], "giro")  # manca il report
        open(os.path.join(self.tmp, "reports", "2026-11-24.md"), "w").close()
        self.assertEqual(M.stato(api, CFG, self.ora(16, 30))["azione"], "fine")
        self.assertEqual(M.stato(ApiFinta(conto="X"), CFG, self.ora(10, 0))["azione"], "errore")

    def test_stato_festivo(self):
        api = ApiFinta()
        api.calendar = lambda a, b: [{"date": "2026-11-27", "open": "09:30", "close": "13:00"}]
        self.assertEqual(M.stato(api, CFG, self.ora(10, 0, "2026-11-26"))["azione"], "fine")

    def test_report(self):
        fills = [{"id": "a", "symbol": "SMCI", "side": "buy", "qty": "93", "price": "25.80",
                  "transaction_time": "2026-11-24T14:51:00Z", "order_id": "o1"},
                 {"id": "b", "symbol": "SMCI", "side": "sell", "qty": "93", "price": "26.70",
                  "transaction_time": "2026-11-24T16:10:00Z", "order_id": "o2"}]
        api = ApiFinta(fills=fills)
        M.Giro(api, CFG, self.ora(16, 10)).esegui()
        u = json.load(open(os.path.join(self.tmp, "reports", "ultimo.json")))
        self.assertEqual(u["n_operazioni"], 1)
        self.assertAlmostEqual(u["operazioni"][0]["lordo_usd"], 83.7)
        self.assertTrue(os.path.exists(os.path.join(self.tmp, "reports", "2026-11-24.md")))
        


if __name__ == "__main__":
    unittest.main()
