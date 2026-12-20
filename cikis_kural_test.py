"""Erken ÇIK sinyalleri gürültü mü? Test:
Son ~120 işlem gününde "bugün alınabilir, TUT" görünen her hisse ertesi gün AÇILIŞTAN alınır, sonra her akşam
"Benim hissem" kararı (tut_karar.karar, açılışa göre günlük stop dahil) uygulanır:
  ÇIK -> kapanıştan hepsini sat · KÂR AL -> yarısını sat (bir kez) · 10 işlem günü dolunca sat.
Varyantlar (sadece ilk N gün için; stoplar ve sert düşüş HER ZAMAN geçerli):
  hepsi  : bütün ÇIK kuralları ilk günden geçerli (bugünkü sistem)
  tolere3: ilk 3 gün "grafik bozuldu", "RSI 40 altı", "yavaş erime" gibi ÇIK nedenleri yok sayılır, sadece stoplar çalışır
  tolere5: aynısı ilk 5 gün
Masraf %0,4. Çıktı: docs/cikis_kural_test.json. Kullanım: python cikis_kural_test.py [GUN=120]"""
import json
import math
import os
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from gecis_ogren import neden_key, plan_stop
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import RISK_MIN, build, clean, download_frames
from tut_karar import karar

HOLD = 10
COST = 0.4
HER_ZAMAN = {"stop", "gunluk_stop", "sert_dusus"}       # bunlar asla yok sayılmaz
VARYANT = {"hepsi": 0, "tolere3": 3, "tolere5": 5}


def tstat(x):
    x = np.array(x)
    return float(x.mean() / (x.std(ddof=1) / math.sqrt(len(x)))) if len(x) > 2 and x.std() > 0 else None


def main(n_days=120):
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "2y")
    raw = yf.download(INDEX_SYMBOL, period="2y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    days = sorted(set(d for df in frames.values() for d in df.index[-(n_days + HOLD + 1):]))
    start_day = days[0]
    res = {k: [] for k in VARYANT}
    for t, df in frames.items():
        if len(df) < 260 or "Open" not in df:
            continue
        cache = {}

        def rec(i):
            if i not in cache:
                dd = df.iloc[max(0, i - 259):i + 1]
                ib = idx[idx.index <= df.index[i]]
                r20 = (float(ib.iloc[-1]) / float(ib.iloc[-21]) - 1) * 100 if len(ib) > 21 else 0.0
                try:
                    cache[i] = build(t, dd, r20)
                except Exception:
                    cache[i] = None
            return cache[i]
        pos0 = df.index.searchsorted(start_day)
        for i in range(max(pos0, 60), len(df) - 2):
            dd = df.iloc[max(0, i - 19):i + 1]
            if float((dd["Close"] * dd["Volume"]).mean()) < MIN_AVG_TL_VOLUME:
                continue
            x = rec(i)
            if not x or (x.get("risk") or {}).get("score", 0) >= RISK_MIN or x.get("dus"):
                continue
            stop_x = plan_stop(x["p"], x.get("atrp"))
            try:
                if karar(x, x["p"], stop_x, RISK_MIN, days_held=0, target=x["p"] + 2 * (x["p"] - stop_x), peak=x["p"])["seviye"] != "tut":
                    continue
            except Exception:
                continue
            # ertesi gün açılıştan al (açılış tavandaysa alınamaz)
            op = float(df["Open"].iloc[i + 1])
            if op >= float(df["Close"].iloc[i]) * 1.095 or op <= 0:
                continue
            cost = op
            stop0 = plan_stop(cost, x.get("atrp"))
            tgt = cost + 2 * (cost - stop0)
            for name, tol in VARYANT.items():
                peak, half, parts, why = cost, False, [], "süre"
                last_j = None
                for j in range(1, HOLD + 1):
                    k_i = i + j
                    if k_i >= len(df):
                        break
                    xj = rec(k_i)
                    if not xj:
                        break
                    last_j = k_i
                    try:
                        kj = karar(xj, cost, stop0, RISK_MIN, days_held=j - 1, target=tgt, peak=peak,
                                   acilis=float(df["Open"].iloc[k_i]) if j > 1 else None)
                    except Exception:
                        break
                    peak = max(peak, xj["p"])
                    reasons = [neden_key(r) for r in kj["cik"]]
                    if j <= tol:
                        reasons = [r for r in reasons if r in HER_ZAMAN]
                    if kj["seviye"] == "cik" and reasons:
                        parts.append((1.0 - (0.5 if half else 0.0), xj["p"]))
                        why = reasons[0]
                        break
                    if kj["seviye"] == "kar" and not half:
                        parts.append((0.5, xj["p"]))
                        half = True
                else:
                    pass
                if not parts or sum(w for w, _ in parts) < 0.999:
                    if last_j is None:
                        continue
                    rest = 1.0 - sum(w for w, _ in parts)
                    parts.append((rest, float(df["Close"].iloc[last_j])))
                ret = sum(w * (p / cost - 1) * 100 for w, p in parts) - COST
                res[name].append({"r": ret, "neden": why, "gun": str(df.index[i].date())})
    out = {"gun_sayisi": n_days, "varyantlar": {}}
    for name, rs in res.items():
        r = [z["r"] for z in rs]
        if not r:
            continue
        nd = {}
        for z in rs:
            nd[z["neden"]] = nd.get(z["neden"], 0) + 1
        out["varyantlar"][name] = {"n": len(r), "ort": round(float(np.mean(r)), 2), "medyan": round(float(np.median(r)), 2),
                                   "isabet": round(100 * sum(1 for v in r if v > 0) / len(r), 1), "t": round(tstat(r), 2) if tstat(r) else None,
                                   "en_kotu_5": round(float(np.percentile(r, 5)), 2),
                                   "cikis_nedenleri": {k: round(100 * v / len(rs), 1) for k, v in sorted(nd.items(), key=lambda z: -z[1])}}
    # eşleştirilmiş fark (aynı işlemler): tolere - hepsi
    if res["hepsi"] and res["tolere3"] and len(res["hepsi"]) == len(res["tolere3"]):
        for name in ("tolere3", "tolere5"):
            d = [a["r"] - b["r"] for a, b in zip(res[name], res["hepsi"])]
            out["varyantlar"][name]["fark_ort"] = round(float(np.mean(d)), 3)
            out["varyantlar"][name]["fark_t"] = round(tstat(d), 2) if tstat(d) else None
    os.makedirs("docs", exist_ok=True)
    with open(os.path.join("docs", "cikis_kural_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 120)
