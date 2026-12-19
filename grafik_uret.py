"""Hisse penceresindeki ayrıntılı grafik için veri: her hisseye bir dosya, docs/grafik/SEMBOL.json
  g: son 6 ayın günlük mumları   [["2026-12-18", açılış, yüksek, düşük, kapanış, hacim], ...]
  i: son 5 işlem gününün 30 dakikalık mumları  [[unix_saniye, açılış, yüksek, düşük, kapanış, hacim], ...]
  d: son işlem gününün 5 dakikalık mumları (aynı biçim)
Veri Yahoo'dan (~15 dk gecikmeli), son günlük kapanış sitedeki düzeltmeyle aynıdır (TradingView yaması).
Kullanım: python grafik_uret.py  (docs/data.json'daki hisseler için)"""
import json
import os
import time

import pandas as pd
import yfinance as yf

from site_uret import BATCH, download_frames

OUT = os.path.join("docs", "grafik")


def r(v):
    try:
        v = float(v)
    except (TypeError, ValueError):
        return None
    if v != v:
        return None
    return round(v, 4) if abs(v) < 1000 else round(v, 2)


def intraday(tickers, period="5d", interval="30m"):
    out = {}
    for i in range(0, len(tickers), BATCH):
        part = tickers[i:i + BATCH]
        data = None
        for attempt in range(2):
            try:
                data = yf.download([t + ".IS" for t in part], period=period, interval=interval, group_by="ticker",
                                   auto_adjust=True, progress=False, threads=True)
                if data is not None and not data.empty:
                    break
            except Exception as e:
                print("gün içi indirme hatası:", repr(e))
            time.sleep(3 * (attempt + 1))
        if data is None or data.empty:
            continue
        for t in part:
            try:
                df = data[t + ".IS"] if isinstance(data.columns, pd.MultiIndex) else data
                df = df.dropna(subset=["Close"])
                if df.empty:
                    continue
                idx = df.index if df.index.tz is not None else df.index.tz_localize("UTC")
                out[t] = [[int(ts.timestamp()), r(o), r(h), r(lo), r(c), int(v or 0)]
                          for ts, o, h, lo, c, v in zip(idx, df["Open"], df["High"], df["Low"], df["Close"], df["Volume"].fillna(0))]
            except Exception:
                continue
    return out


def main():
    with open(os.path.join("docs", "data.json"), encoding="utf-8") as f:
        d = json.load(f)
    tickers = [s["s"] for s in d["stocks"]]
    daily = download_frames(tickers, "6mo")
    intra = intraday(tickers)
    day5 = intraday(tickers, "1d", "5m")
    os.makedirs(OUT, exist_ok=True)
    n = 0
    for t in tickers:
        g = []
        df = daily.get(t)
        if df is not None:
            for ts, row in df.iterrows():
                g.append([str(pd.Timestamp(ts).date()), r(row["Open"]), r(row["High"]), r(row["Low"]), r(row["Close"]), int(row["Volume"] or 0)])
        if not g and t not in intra and t not in day5:
            continue
        with open(os.path.join(OUT, t + ".json"), "w", encoding="utf-8") as f:
            json.dump({"s": t, "guncelleme": d.get("guncelleme"), "g": g, "i": intra.get(t, []), "d": day5.get(t, [])}, f, separators=(",", ":"))
        n += 1
    print(f"grafik: {n} hisse, günlük {len(daily)}, 30 dk {len(intra)}, 5 dk {len(day5)}")


if __name__ == "__main__":
    main()
