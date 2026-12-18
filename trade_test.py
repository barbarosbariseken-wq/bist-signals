"""Gün içi trade kuralı testi (geriye dönük, 5 dakikalık mumlar; Yahoo en fazla ~60 gün veriyor).
Her işlem günü için, O GÜNE KADARKİ günlük verilere göre Trade listesine girecek hisseleri seçer (site_uret.trade_profile
ile aynı eşikler; geleceği görmez). Sonra o hisselerin o günkü 5 dakikalık mumlarında üç yöntemi karşılaştırır:
  A) KURAL "dipten dönüş": 11:00'den sonra, günün aralığı en az %3,2 iken fiyat günün aralığının alt %25'ine iner,
     sonra bir mum bir öncekinin tepesinin üstünde kapanırsa (ve hâlâ aralığın alt %40'ındaysa) SONRAKİ mumun açılışında al.
     Hedef: alış + 10 günlük ortalama aralığın yarısı. Stop: günün dibinin %0,5 altı. Hiçbiri olmazsa 17:55'te sat.
  B) KONTROL "rastgele saat": aynı hisse-günlerde 11:00-16:00 arası rastgele bir mumda al, aynı hedef/stop/kapanış kuralı.
  C) KONTROL "11'de al, akşam sat": 11:00 mumunun açılışında al, 17:55'te sat.
Aynı mumda hem hedef hem stop görülürse temkinli davranılır: stop sayılır. Her işlemden COST (%) maliyet düşülür.
Çıktı: docs/trade_test.json. Kullanım: python trade_test.py"""
import json
import math
import os
import random
from datetime import time as dtime

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from sinyal import SYMBOLS, TZ
from site_uret import TRADE_MIN_DAYS, TRADE_MIN_RANGE, TRADE_MIN_TL, TRADE_MIN_TL_5, download_frames

COST = 0.4
OUT = os.path.join("docs", "trade_test.json")
START = dtime(11, 0)
LAST_ENTRY = dtime(16, 0)
EXIT = dtime(17, 55)
MIN_DAY_RANGE = 3.2
BATCH = 40
SEED = 7


def eligible(df, day):
    """O günden ÖNCEKİ 10 günlük veriye göre Trade listesine girer miydi? (eşikler site_uret ile aynı). (bool, ortalama aralık %)"""
    d = df[df.index < day]
    if len(d) < 25:
        return False, None
    pc = d["Close"].shift()
    x = d.iloc[-10:]
    p = pc.iloc[-10:]
    rng = (x["High"] - x["Low"]) / p * 100
    chg = (x["Close"] / p - 1) * 100
    inday = (x["High"] - x["Low"]) / x["Close"] * 100
    tl = x["Close"] * x["Volume"]
    ok = (tl.mean() >= TRADE_MIN_TL and tl.iloc[-5:].min() >= TRADE_MIN_TL_5 and rng.mean() >= TRADE_MIN_RANGE
          and (rng >= 3).sum() >= TRADE_MIN_DAYS and int(((chg.abs() >= 9.0) & (inday < 1.0)).sum()) == 0)
    return bool(ok), float(rng.mean())


def simulate(bars, i_entry, target_pct, stop_px):
    """i_entry mumunun açılışında al; hedef/stop/kapanış. Getiri % (maliyetsiz) ve sonuç."""
    entry = float(bars["Open"].iloc[i_entry])
    if not entry > 0:
        return None
    tgt = entry * (1 + target_pct / 100)
    for j in range(i_entry, len(bars)):
        lo, hi = float(bars["Low"].iloc[j]), float(bars["High"].iloc[j])
        if stop_px is not None and lo <= stop_px:
            return (min(stop_px, float(bars["Open"].iloc[j])) / entry - 1) * 100, "stop"
        if hi >= tgt:
            return (tgt / entry - 1) * 100, "hedef"
    return (float(bars["Close"].iloc[-1]) / entry - 1) * 100, "kapanış"


def rule_entry(bars):
    """Dipten dönüş kuralı: giriş mumu indeksi ya da None."""
    lo = hi = None
    touched = False
    t = bars.index.time
    for k in range(len(bars) - 1):
        l, h, c = float(bars["Low"].iloc[k]), float(bars["High"].iloc[k]), float(bars["Close"].iloc[k])
        lo = l if lo is None else min(lo, l)
        hi = h if hi is None else max(hi, h)
        if t[k] < START or t[k + 1] > LAST_ENTRY or k == 0:
            continue
        rng = (hi - lo) / lo * 100
        if rng < MIN_DAY_RANGE:
            continue
        pos = (c - lo) / (hi - lo)
        if (l - lo) / (hi - lo) <= 0.25:
            touched = True
        if touched and c > float(bars["High"].iloc[k - 1]) and pos <= 0.40:
            return k + 1, lo
    return None


def stats(rs):
    if not rs:
        return {"n": 0}
    net = [r - COST for r, _ in rs]
    n = len(net)
    w = [x for x in net if x > 0]
    ls = [-x for x in net if x <= 0]
    m = sum(net) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in net) / (n - 1)) if n > 1 else 0
    aw = sum(w) / len(w) if w else 0
    al = sum(ls) / len(ls) if ls else 0
    return {"n": n, "isabet": round(len(w) / n * 100, 1), "ort_kazanc": round(aw, 2), "ort_kayip": round(al, 2),
            "basabas": round(al / (aw + al) * 100, 1) if (aw + al) > 0 else None,
            "net_ort": round(m, 3), "t": round(m / (sd / math.sqrt(n)), 2) if sd else None,
            "kar_faktoru": round(sum(w) / sum(ls), 2) if ls and sum(ls) > 0 else None,
            "hedef": sum(1 for _, o in rs if o == "hedef"), "stop": sum(1 for _, o in rs if o == "stop"),
            "kapanis": sum(1 for _, o in rs if o == "kapanış")}


def main():
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    daily = download_frames(tickers, "1y")
    # 5 dakikalık veri gereken hisseler: son ~60 günde en az bir gün Trade listesine girecek olanlar
    last = max(df.index[-1] for df in daily.values())
    days = sorted({d for df in daily.values() for d in df.index if d > last - pd.Timedelta(days=58)})
    plan = {}
    for t, df in daily.items():
        for d in days:
            ok, avg = eligible(df, d)
            if ok:
                plan.setdefault(t, {})[d] = avg
    print(f"aday hisse: {len(plan)}, hisse-gün: {sum(len(v) for v in plan.values())}")
    rnd = random.Random(SEED)
    res = {"A": [], "B": [], "C": []}
    by_month = {}
    samples = []
    syms = sorted(plan)
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            data = yf.download([s + ".IS" for s in part], period="60d", interval="5m", group_by="ticker",
                               auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("5dk indirme hatası:", repr(e))
            continue
        for s in part:
            try:
                df = data[s + ".IS"] if len(part) > 1 else data
                df = df.dropna(subset=["Open", "High", "Low", "Close"])
                if df.empty:
                    continue
                idx = pd.to_datetime(df.index)
                idx = idx.tz_convert(TZ) if idx.tz is not None else idx.tz_localize("UTC").tz_convert(TZ)
                df = df.set_axis(idx.tz_localize(None))
            except Exception:
                continue
            for d, avg in plan[s].items():
                bars = df[(df.index.normalize() == d) & (df.index.time <= EXIT)]
                if len(bars) < 40:
                    continue
                tgt = avg / 2
                e = rule_entry(bars)
                if e:
                    k, lo = e
                    r = simulate(bars, k, tgt, lo * 0.995)
                    if r:
                        res["A"].append(r)
                        by_month.setdefault(str(d)[:7], []).append(r)
                        if len(samples) < 400:
                            samples.append({"d": str(d.date()), "s": s, "saat": bars.index[k].strftime("%H:%M"),
                                            "alis": round(float(bars["Open"].iloc[k]), 2), "net": round(r[0] - COST, 2), "sonuc": r[1]})
                cand = [k for k in range(1, len(bars)) if START <= bars.index[k].time() <= LAST_ENTRY]
                if cand:
                    k = rnd.choice(cand)
                    lo_so_far = float(bars["Low"].iloc[:k].min())
                    r = simulate(bars, k, tgt, lo_so_far * 0.995)
                    if r:
                        res["B"].append(r)
                    k0 = next((k for k in cand if bars.index[k].time() >= START), None)
                    if k0 is not None:
                        r = simulate(bars, k0, 1e9, None)
                        if r:
                            res["C"].append(r)
    out = {"maliyet": COST, "kural": stats(res["A"]), "rastgele": stats(res["B"]), "on_bir_al": stats(res["C"]),
           "aylik": {m: stats(v) for m, v in sorted(by_month.items())},
           "gun_sayisi": len(days), "ornekler": samples[-60:],
           "uretim": str(pd.Timestamp.now(tz=TZ).date())}
    os.makedirs("docs", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps({k: out[k] for k in ("kural", "rastgele", "on_bir_al", "aylik")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
