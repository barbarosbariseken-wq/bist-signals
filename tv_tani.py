"""TradingView tanı: açılış/kapanış seansında tarayıcı teorik eşleşmeyi veriyor mu? FİYAT YAZMAZ (günlük herkese açık),
sadece hangi kolonların dolu olduğunu ve dünkü kapanıştan farklı olup olmadığını yazar."""
import os, requests
COLS = ["close", "change", "open", "high", "low", "volume", "update_mode", "premarket_close", "premarket_change", "close[1]", "Value.Traded"]
r = requests.post("https://scanner.tradingview.com/turkey/scan", json={"symbols": {"tickers": ["BIST:SANFM", "BIST:THYAO", "BIST:XU100"]}, "columns": COLS},
                  headers={"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/", "Cookie": "sessionid=" + os.environ.get("TV_SESSION", "")}, timeout=20)
import json
ref = {x["s"]: x["p"] for x in json.load(open("docs/data.json"))["stocks"]}
for it in r.json().get("data", []):
    d = dict(zip(COLS, it["d"]))
    print(it["s"], "| update_mode:", d.get("update_mode"), "| close == close[1] (dünkü):", d.get("close") == d.get("close[1]"),
          "| change sıfır mı:", d.get("change") in (0, None), "| open dolu:", d.get("open") is not None, "| volume dolu:", bool(d.get("volume")),
          "| premarket_close dolu:", d.get("premarket_close") is not None,
          "| close == son resmi kapanış:", abs((d.get("close") or 0) - ref.get(it["s"].split(":")[1], -1)) < 1e-9,
          "| open == son resmi kapanış:", abs((d.get("open") or 0) - ref.get(it["s"].split(":")[1], -1)) < 1e-9)
