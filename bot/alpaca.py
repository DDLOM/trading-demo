"""Client minimo per le API Alpaca (solo libreria standard).

Usa SOLO l'ambiente paper: l'URL di trading è fisso e il client rifiuta di
partire se qualcuno prova a cambiarlo verso il conto reale.
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

TRADING_URL = "https://paper-api.alpaca.markets"
DATA_URL = "https://data.alpaca.markets"


class AlpacaError(Exception):
    pass


class Alpaca:
    def __init__(self, key=None, secret=None, trading_url=TRADING_URL, data_url=DATA_URL):
        self.key = key or os.environ.get("ALPACA_API_KEY", "")
        self.secret = secret or os.environ.get("ALPACA_SECRET_KEY", "")
        if "paper-api" not in trading_url:
            raise AlpacaError("questo robot lavora solo sul conto paper")
        if not self.key or not self.secret:
            raise AlpacaError("mancano ALPACA_API_KEY / ALPACA_SECRET_KEY nei segreti")
        if not self.key.startswith("PK"):
            raise AlpacaError("la chiave non è di un conto paper (deve iniziare con PK)")
        self.trading_url = trading_url
        self.data_url = data_url

    def _req(self, method, url, params=None, body=None, tries=3):
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        data = json.dumps(body).encode() if body is not None else None
        headers = {"APCA-API-KEY-ID": self.key, "APCA-API-SECRET-KEY": self.secret,
                   "Accept": "application/json"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        last = None
        for i in range(tries):
            req = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    txt = r.read().decode() or "null"
                    return json.loads(txt)
            except urllib.error.HTTPError as e:
                msg = e.read().decode(errors="replace")[:300]
                if e.code in (429, 500, 502, 503, 504) and i < tries - 1:
                    time.sleep(2 * (i + 1))
                    last = msg
                    continue
                raise AlpacaError("%s %s -> %s %s" % (method, url.split("?")[0], e.code, msg))
            except urllib.error.URLError as e:
                last = str(e)
                time.sleep(2 * (i + 1))
        raise AlpacaError("rete non raggiungibile: %s" % last)

    # --- trading
    def account(self):
        return self._req("GET", self.trading_url + "/v2/account")

    def clock(self):
        return self._req("GET", self.trading_url + "/v2/clock")

    def calendar(self, start, end):
        return self._req("GET", self.trading_url + "/v2/calendar", {"start": start, "end": end})

    def positions(self):
        return self._req("GET", self.trading_url + "/v2/positions")

    def open_orders(self):
        return self._req("GET", self.trading_url + "/v2/orders", {"status": "open", "nested": "true", "limit": 100})

    def cancel_all_orders(self):
        return self._req("DELETE", self.trading_url + "/v2/orders")

    def close_all_positions(self):
        return self._req("DELETE", self.trading_url + "/v2/positions", {"cancel_orders": "true"})

    def submit_order(self, order):
        return self._req("POST", self.trading_url + "/v2/orders", body=order)

    def fills(self, date):
        """Tutte le esecuzioni (FILL) di un giorno, con paginazione."""
        out, token = [], None
        while True:
            page = self._req("GET", self.trading_url + "/v2/account/activities/FILL",
                             {"date": date, "direction": "asc", "page_size": 100, "page_token": token})
            page = page or []
            out.extend(page)
            if len(page) < 100:
                return out
            token = page[-1]["id"]

    # --- dati
    def bars(self, symbols, timeframe, start, end=None, feed="iex"):
        out, token = {}, None
        while True:
            page = self._req("GET", self.data_url + "/v2/stocks/bars",
                             {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start,
                              "end": end, "feed": feed, "limit": 10000, "adjustment": "raw",
                              "page_token": token})
            for s, bs in (page.get("bars") or {}).items():
                out.setdefault(s, []).extend(bs)
            token = page.get("next_page_token")
            if not token:
                return out
