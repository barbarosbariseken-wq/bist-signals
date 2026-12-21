"""TradingView canlı bağlantı (websocket) tanısı: emir toplama / devre kesici sırasında teorik eşleşme (TEF) geliyor mu?
FİYAT YAZMAZ (loglar herkese açık): sadece hangi alanların geldiğini, kaç kez güncellendiğini ve son işlem fiyatından (lp)
FARKLI olup olmadığını (evet/hayır) yazar. Ayrıca tarayıcıda (scanner) bid/ask kolonları dolu mu, ona bakar."""
import json
import os
import random
import re
import string
import time

import requests
import websocket

SYMS = [s.strip() for s in os.environ.get("SEMBOLLER", "BIST:THYAO,BIST:NETGL,BIST:SANFM,BIST:ASELS,BIST:XU100").split(",")]
ALANLAR = ["lp", "ch", "chp", "volume", "bid", "ask", "bid_size", "ask_size", "open_price", "high_price", "low_price", "prev_close_price",
           "lp_time", "current_session", "status", "trade_loaded", "rtc", "rtc_time", "rch", "rchp", "market_status", "indicative_price",
           "auction_price", "iep", "theoretical_price", "pre_market_price", "fundamental_data"]
SURE = int(os.environ.get("SURE_SN", "180"))


def rs(n=12):
    return "".join(random.choice(string.ascii_lowercase) for _ in range(n))


def paket(m, p):
    j = json.dumps({"m": m, "p": p}, separators=(",", ":"))
    return f"~m~{len(j)}~m~{j}"


def main():
    sess = os.environ.get("TV_SESSION", "").strip()
    tok = "unauthorized_user_token"
    if sess:
        for url in ("https://www.tradingview.com/chart/", "https://www.tradingview.com/", "https://tr.tradingview.com/chart/"):
            try:
                h = requests.get(url, headers={"Cookie": f"sessionid={sess}", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}, timeout=20).text
                m = re.search(r'"auth_token"\s*:\s*"([^"]+)"', h) or re.search(r'auth_token\\?"\s*:\s*\\?"([^"\\]+)', h)
                print("sayfa", url.split("/")[2] + "/" + url.split("/")[3], "| boyut", len(h), "| 'auth_token' geçiyor:", "auth_token" in h, "| giriş yapılmış:", '"is_pro"' in h or '"username"' in h)
                if m:
                    tok = m.group(1)
                    break
            except Exception as e:
                print("token alınamadı:", type(e).__name__)
    print("oturum çerezi var:", bool(sess), "| yetki jetonu alındı:", tok != "unauthorized_user_token")
    ws = websocket.create_connection("wss://data.tradingview.com/socket.io/websocket", header=["Origin: https://www.tradingview.com"], timeout=10)
    qs = "qs_" + rs()
    ws.send(paket("set_auth_token", [tok]))
    ws.send(paket("quote_create_session", [qs]))
    ws.send(paket("quote_set_fields", [qs] + ALANLAR))
    ws.send(paket("quote_add_symbols", [qs] + SYMS))
    say = {s: {} for s in SYMS}
    farkli = {s: {} for s in SYMS}
    son_lp = {}
    durum = {}
    bas = time.time()
    while time.time() - bas < SURE:
        try:
            ham = ws.recv()
        except Exception:
            continue
        for par in re.split(r"~m~\d+~m~", ham):
            if not par:
                continue
            if par.startswith("~h~"):
                ws.send(f"~m~{len(par)}~m~{par}")
                continue
            try:
                j = json.loads(par)
            except Exception:
                continue
            if j.get("m") != "qsd":
                continue
            d = j["p"][1]
            s, v = d.get("n"), d.get("v", {})
            if s not in say:
                continue
            if "lp" in v:
                son_lp[s] = v["lp"]
            for k, x in v.items():
                say[s][k] = say[s].get(k, 0) + 1
                if isinstance(x, (int, float)) and s in son_lp and k not in ("lp", "volume", "ch", "chp", "lp_time", "rtc_time", "bid_size", "ask_size"):
                    farkli[s][k] = farkli[s].get(k, False) or abs(x - son_lp[s]) > 1e-9
                if isinstance(x, str) and k in ("current_session", "status", "market_status"):
                    durum.setdefault(s, set()).add(f"{k}={x}")
    ws.close()
    for s in SYMS:
        print(f"\n{s}: güncellenen alanlar ->", {k: n for k, n in sorted(say[s].items())})
        print(f"   son fiyattan FARKLI değer taşıyan alanlar ->", {k: b for k, b in farkli[s].items()})
        print(f"   seans durumu ->", sorted(durum.get(s, [])))
    # tarayıcı: bid/ask ve bilinen ek kolonlar dolu mu
    try:
        r = requests.post("https://scanner.tradingview.com/turkey/scan", timeout=20,
                          headers={"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/", "Cookie": f"sessionid={sess}"},
                          json={"symbols": {"tickers": SYMS}, "columns": ["close", "bid", "ask", "update_mode", "premarket_close"]})
        for it in r.json().get("data", []):
            c, b, a = it["d"][0], it["d"][1], it["d"][2]
            print("TARAYICI", it["s"], "| bid dolu:", b is not None, "| ask dolu:", a is not None,
                  "| bid ≠ son:", b is not None and c is not None and abs(b - c) > 1e-9, "| ask ≠ son:", a is not None and c is not None and abs(a - c) > 1e-9,
                  "| mod:", it["d"][3])
    except Exception as e:
        print("tarayıcı:", type(e).__name__)


if __name__ == "__main__":
    main()
