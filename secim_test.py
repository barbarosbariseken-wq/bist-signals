"""Seçim testi: güvenilen listeler (Trader, Tavan) ve ÇIK riski filtresi kaybı ne kadar azaltıyor?
Aynı simülasyon (cikis_kural_test.py'nin "hepsi" varyantı = bugünkü sistem). Her işlem şu gruplara ayrılır:
  tümü · güvenilen listede (Trader ya da Tavan serisi) · ÇIK riski düşük · ikisi birden · aday filtreleri de (site adayları gibi)
ÇIK riski modeli DÜRÜST kurulur: günlerin ilk 2/3'ünde öğrenilir (etiket: ilk 3 günde ÇIK), son 1/3'ünde denenir;
risk filtresinin etkisi sadece bu görülmemiş son 1/3'te raporlanır.
(Aşağısı cikis_kural_test.py'den.) Erken ÇIK sinyalleri gürültü mü? Test:
Son ~120 işlem gününde "bugün alınabilir, TUT" görünen her hisse ertesi gün AÇILIŞTAN alınır, sonra her akşam
"Benim hissem" kararı (tut_karar.karar, açılışa göre günlük stop dahil) uygulanır:
  ÇIK -> kapanıştan hepsini sat · KÂR AL -> yarısını sat (bir kez) · 10 işlem günü dolunca sat.
Varyantlar (sadece ilk N gün için; stoplar ve sert düşüş HER ZAMAN geçerli):
  hepsi  : bütün ÇIK kuralları ilk günden geçerli (bugünkü sistem)
  tolere3: ilk 3 gün "grafik bozuldu", "RSI 40 altı", "yavaş erime" gibi ÇIK nedenleri yok sayılır, sadece stoplar çalışır
  tolere5: aynısı ilk 5 gün
Masraf %0,4. Çıktı: docs/cikis_kural_test.json. Kullanım: python secim_test.py [GUN=120]"""
import json
import math
import os
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from gecis_ogren import auc, features, fit_logit, neden_key, plan_stop, sigmoid
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import RISK_MIN, build, clean, download_frames
from tut_karar import karar

HOLD = 10
COST = 0.4
HER_ZAMAN = {"stop", "gunluk_stop", "sert_dusus"}       # bunlar asla yok sayılmaz
VARYANT = {"hepsi": 0}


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
                ilk3 = why not in ("süre",) and len(parts) >= 1 and (k_i - i) <= 3 if parts else False
                res[name].append({"r": ret, "neden": why, "gun": str(df.index[i].date()), "f": features(x, stop_x), "ilk3": bool(ilk3),
                                  "trader": bool(x.get("trader")), "tavan": (x.get("tavan") or 0) >= 2,
                                  "aday_ok": (x.get("d1") or 0) < 9.4 and (x.get("d1") or 0) > -5 and (x.get("atrp") or 0) <= 7
                                             and not (x.get("trade") or {}).get("warn")})
    rs = sorted(res["hepsi"], key=lambda z: z["gun"])
    gunler = sorted(set(z["gun"] for z in rs))
    cut_day = gunler[int(len(gunler) * 2 / 3)]
    tr = [z for z in rs if z["gun"] < cut_day]
    te = [z for z in rs if z["gun"] >= cut_day]
    X = np.array([z["f"] for z in tr]); y = np.array([1.0 if z["ilk3"] else 0.0 for z in tr])
    mu, sd, w, b0 = fit_logit(X, y)
    ptr = sigmoid(((X - mu) / sd) @ w + b0)
    esik = float(np.quantile(ptr, 0.8))
    for z in te:
        z["risk"] = float(sigmoid(((np.array(z["f"]) - mu) / sd) @ w + b0))
    pte = np.array([z["risk"] for z in te]); yte = np.array([1.0 if z["ilk3"] else 0.0 for z in te])

    def summ(g):
        r = [z["r"] for z in g]
        if len(r) < 5:
            return {"n": len(r)}
        return {"n": len(r), "ort": round(float(np.mean(r)), 2), "medyan": round(float(np.median(r)), 2),
                "isabet": round(100 * sum(1 for v in r if v > 0) / len(r), 1), "t": round(tstat(r), 2) if tstat(r) else None}
    guv = lambda z: z["trader"] or z["tavan"]
    dusuk = lambda z: z["risk"] < esik
    tum = {"tümü": summ(rs), "güvenilen listede (Trader/Tavan)": summ([z for z in rs if guv(z)]),
           "Trader": summ([z for z in rs if z["trader"]]), "Tavan serisi": summ([z for z in rs if z["tavan"]]),
           "güvenilen + aday filtreleri": summ([z for z in rs if guv(z) and z["aday_ok"]])}
    son = {"tümü": summ(te), "ÇIK riski düşük (en riskli %20 elendi)": summ([z for z in te if dusuk(z)]),
           "ÇIK riski yüksek (elenenler)": summ([z for z in te if not dusuk(z)]),
           "güvenilen listede": summ([z for z in te if guv(z)]),
           "güvenilen + ÇIK riski düşük": summ([z for z in te if guv(z) and dusuk(z)]),
           "güvenilen + risk düşük + aday filtreleri (site adayları gibi)": summ([z for z in te if guv(z) and dusuk(z) and z["aday_ok"]])}
    out = {"gun_sayisi": n_days, "ayrim_gunu": cut_day, "model_auc_test": round(auc(pte, yte), 3) if auc(pte, yte) else None,
           "tum_donem": tum, "son_ucte_bir": son}
    os.makedirs("docs", exist_ok=True)
    with open(os.path.join("docs", "secim_test.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 120)
