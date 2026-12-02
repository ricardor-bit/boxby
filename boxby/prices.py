"""Read-only crypto price glance from CoinGecko's free public API.

No account, no key, no wallet: the request carries only coin ids and the
currency. Cached for 15 minutes and fetched only when something asks for
it (a hover glance, the briefing, or glance's `crypto_every_min` alert,
which is off unless set).
"""
import json
import threading
import time
import urllib.parse
import urllib.request

URL = "https://api.coingecko.com/api/v3/simple/price"
TTL = 15 * 60
SYMBOLS = {"bitcoin": "BTC", "ethereum": "ETH", "solana": "SOL", "cardano": "ADA",
           "ripple": "XRP", "dogecoin": "DOGE", "litecoin": "LTC"}
SIGNS = {"gbp": "£", "usd": "$", "eur": "€"}

_lock = threading.Lock()
_cache = {}  # (coins, currency) -> (fetched_at, data)


def fetch(coins=("bitcoin", "ethereum"), currency="usd", opener=urllib.request.urlopen,
          now=None) -> dict:
    """{coin: (price, change_24h_pct)}; raises OSError/ValueError on failure."""
    key, now = (tuple(coins), currency), now or time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < TTL:
            return hit[1]
    q = urllib.parse.urlencode({"ids": ",".join(coins), "vs_currencies": currency,
                                "include_24hr_change": "true"})
    req = urllib.request.Request(f"{URL}?{q}", headers={"User-Agent": "Boxby/0.1",
                                                        "Accept": "application/json"})
    with opener(req, timeout=8) as r:
        raw = json.loads(r.read())
    data = {}
    for c in coins:
        row = raw.get(c) or {}
        if currency in row:
            data[c] = (float(row[currency]), float(row.get(f"{currency}_24h_change") or 0))
    if not data:
        raise ValueError("no prices in the reply")
    with _lock:
        _cache[key] = (now, data)
    return data


def line(data: dict, currency="usd") -> str:
    sign = SIGNS.get(currency, currency.upper() + " ")
    parts = []
    for coin, (price, chg) in data.items():
        sym = SYMBOLS.get(coin, coin.upper())
        amount = f"{price:,.0f}" if price >= 100 else f"{price:,.2f}"
        parts.append(f"{sym} {sign}{amount} ({chg:+.1f}%)")
    return ", ".join(parts)
