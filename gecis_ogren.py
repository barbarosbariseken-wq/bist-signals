"""TUT -> ÇIK geçiş analizi: "bugün alınabilir, TUT" görünen hisse neden 1-3 gün içinde ÇIK'a dönüyor?
Her cumartesi çalışır (kendi kendine güncellenir). Son ~120 işlem gününün her günü için, likit her hissede:
  1) O güne kadarki veriyle kayıt (sitedeki build) -> "bugün kapanıştan alsaydım" kararı TUT mu? (karar, days_held=0)
  2) TUT ise sonraki 3 günün kaydıyla aynı pozisyonu izle (maliyet, başlangıç stopu, zirve, açılışa göre günlük stop):
     3 gün içinde ÇIK geldi mi, geldiyse hangi kuraldan?
  3) Alış günündeki ölçümlerden (ortalamalara uzaklık, RSI, 5 günlük değişim, oynaklık, risk...) hangilerinin ÇIK'ı önceden
     haber verdiğini bul: her ölçüm için dilimlere göre ÇIK oranı + basit bir olasılık modeli (lojistik regresyon).
  4) Modeli zamana göre ayrılmış (eski günlerle öğren, yeni günlerde dene) veriyle sına; işe yarıyorsa siteye "ÇIK riski"
     olarak uygula: geçiş adaylarından riskli olanlar elenir, Tut listesinde ve adaylarda risk yüzdesi görünür.
Çıktı: docs/gecis.json. Kullanım: python gecis_ogren.py [GUN=120]"""
import json
import math
import os
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import RISK_MIN, build, clean, download_frames
from tut_karar import karar

OUT = os.path.join("docs", "gecis.json")
UFUK = 3

# özellikler: alış günündeki kayıttan (site_uret ile AYNI fonksiyon kullanılır)
OZ = ["e20_m", "e10_m", "e1020", "rsi", "rsi5", "d1", "d5", "atrp", "risk", "hacim_log", "stop_m", "hi10_m"]
OZ_AD = {"e20_m": "fiyatın 20 günlük ortalamaya uzaklığı %", "e10_m": "fiyatın 10 günlük ortalamaya uzaklığı %",
         "e1020": "10g ortalamanın 20g ortalamaya uzaklığı %", "rsi": "RSI (14)", "rsi5": "RSI (5)", "d1": "günlük değişim %",
         "d5": "5 günlük değişim %", "atrp": "günlük ortalama hareket %", "risk": "risk puanı", "hacim_log": "hacim (log)",
         "stop_m": "stopa uzaklık %", "hi10_m": "10 günlük zirveden uzaklık %"}
NEDEN = [("stop seviyende", "stop"), ("bugünkü stop", "gunluk_stop"), ("grafik bozuldu", "grafik"), ("RSI", "rsi_guc"),
         ("düşüş trendinde", "dus"), ("risk puanı", "risk"), ("5 günde", "sert_dusus"), ("yerinde sayıyor", "yatay"),
         ("eriyor", "eriyor")]
NEDEN_AD = {"stop": "kademeli stop", "gunluk_stop": "günlük stop (açılışa göre)", "grafik": "grafik bozuldu (20g ort. altı)",
            "rsi_guc": "RSI 40 altı + 10g ort. altı", "dus": "düşüş trendine girdi", "risk": "risk puanı yükseldi",
            "sert_dusus": "5 günde sert düşüş", "yatay": "yerinde sayma", "eriyor": "yavaş erime", "diger": "diğer"}


def plan_stop(p, atrp):
    a = (atrp or 4.0) / 100
    return min(p * 0.97, max(p * (1 - 2 * a), p * 0.90))


def features(x, stop0=None):
    p = x["p"]
    stop0 = stop0 or plan_stop(p, x.get("atrp"))
    f = {
        "e20_m": (p / x["e20"] - 1) * 100 if x.get("e20") else 0.0,
        "e10_m": (p / x["e10"] - 1) * 100 if x.get("e10") else 0.0,
        "e1020": (x["e10"] / x["e20"] - 1) * 100 if x.get("e10") and x.get("e20") else 0.0,
        "rsi": x.get("rsi") if x.get("rsi") is not None else 50.0,
        "rsi5": x.get("rsi5") if x.get("rsi5") is not None else 50.0,
        "d1": x.get("d1") or 0.0, "d5": x.get("d5") or 0.0, "atrp": x.get("atrp") or 3.0,
        "risk": (x.get("risk") or {}).get("score", 0) or 0.0,
        "hacim_log": math.log10(max(1.0, (x.get("hacim") or 1.0))),
        "stop_m": (p - stop0) / p * 100,
        "hi10_m": (p / x["hi10"] - 1) * 100 if x.get("hi10") else 0.0,
    }
    return [float(f[k]) for k in OZ]


def neden_key(txt):
    for frag, k in NEDEN:
        if frag in txt:
            return k
    return "diger"


def sigmoid(z):
    return 1 / (1 + np.exp(-z))


def fit_logit(X, y, l2=1.0, it=3000, lr=0.1):
    mu, sd = X.mean(0), X.std(0) + 1e-9
    Z = (X - mu) / sd
    w, b = np.zeros(Z.shape[1]), math.log((y.mean() + 1e-6) / (1 - y.mean() + 1e-6))
    n = len(y)
    for _ in range(it):
        pr = sigmoid(Z @ w + b)
        g = pr - y
        w -= lr * ((Z.T @ g) / n + l2 * w / n)
        b -= lr * g.mean()
    return mu, sd, w, b


def auc(p, y):
    order = np.argsort(p)
    r = np.empty(len(p))
    r[order] = np.arange(1, len(p) + 1)
    n1, n0 = y.sum(), len(y) - y.sum()
    if n1 == 0 or n0 == 0:
        return None
    return float((r[y == 1].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


def main(n_days=120):
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "2y")
    raw = yf.download(INDEX_SYMBOL, period="2y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    days = sorted(set(d for df in frames.values() for d in df.index[-(n_days + UFUK):]))[-(n_days + UFUK):]
    rows = []
    for t, df in frames.items():
        if len(df) < 260:
            continue
        pos0 = df.index.searchsorted(days[0])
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
        for i in range(max(pos0, 60), len(df) - UFUK):
            dd = df.iloc[max(0, i - 19):i + 1]
            if float((dd["Close"] * dd["Volume"]).mean()) < MIN_AVG_TL_VOLUME:
                continue
            x = rec(i)
            if not x or (x.get("risk") or {}).get("score", 0) >= RISK_MIN or x.get("dus"):
                continue
            p = x["p"]
            stop0 = plan_stop(p, x.get("atrp"))
            tgt = p + 2 * (p - stop0)
            try:
                k0 = karar(x, p, stop0, RISK_MIN, days_held=0, target=tgt, peak=p)
            except Exception:
                continue
            if k0["seviye"] != "tut":
                continue
            peak, flip, why, gun = p, 0, None, None
            for j in range(1, UFUK + 1):
                xj = rec(i + j)
                if not xj:
                    break
                op = float(df["Open"].iloc[i + j]) if "Open" in df else None
                try:
                    kj = karar(xj, p, stop0, RISK_MIN, days_held=j, target=tgt, peak=peak, acilis=op)
                except Exception:
                    break
                peak = max(peak, xj["p"])
                if kj["seviye"] == "cik":
                    flip, why, gun = 1, neden_key(kj["cik"][0]), j
                    break
            rows.append({"t": t, "gun": str(df.index[i].date()), "x": features(x, stop0), "y": flip, "neden": why, "j": gun,
                         "r3": (float(df["Close"].iloc[i + UFUK]) / p - 1) * 100})
    if len(rows) < 200:
        print("yetersiz örnek:", len(rows))
        return
    rows.sort(key=lambda r: r["gun"])
    X = np.array([r["x"] for r in rows])
    y = np.array([r["y"] for r in rows], dtype=float)
    base = float(y.mean())
    # nedenler
    nd = {}
    for r in rows:
        if r["y"]:
            nd[r["neden"]] = nd.get(r["neden"], 0) + 1
    nflip = int(y.sum())
    nedenler = sorted([{"key": k, "ad": NEDEN_AD.get(k, k), "adet": v, "pay": round(100 * v / max(1, nflip), 1)} for k, v in nd.items()],
                      key=lambda z: -z["adet"])
    # özellik dilimleri (5'li)
    dilim = []
    for j, k in enumerate(OZ):
        col = X[:, j]
        qs = np.quantile(col, [0.2, 0.4, 0.6, 0.8])
        b = np.digitize(col, qs)
        rates = [round(100 * float(y[b == q].mean()), 1) if (b == q).sum() else None for q in range(5)]
        spread = (max(r for r in rates if r is not None) - min(r for r in rates if r is not None)) if any(r is not None for r in rates) else 0
        dilim.append({"key": k, "ad": OZ_AD[k], "sinirlar": [round(float(v), 2) for v in qs], "cik_orani": rates, "fark": round(spread, 1)})
    dilim.sort(key=lambda z: -z["fark"])
    # zamana göre ayrılmış test: ilk 2/3 öğren, son 1/3 dene
    cut = int(len(rows) * 2 / 3)
    mu, sd, w, b0 = fit_logit(X[:cut], y[:cut])
    pt = sigmoid(((X[cut:] - mu) / sd) @ w + b0)
    auc_t = auc(pt, y[cut:])
    # riskli dilim (en riskli %20) testte ne yaptı?
    q80 = float(np.quantile(pt, 0.8))
    hi, lo = y[cut:][pt >= q80], y[cut:][pt < q80]
    r3 = np.array([r["r3"] for r in rows[cut:]])
    test = {"auc": round(auc_t, 3) if auc_t else None, "riskli_cik": round(100 * float(hi.mean()), 1) if len(hi) else None,
            "diger_cik": round(100 * float(lo.mean()), 1) if len(lo) else None,
            "riskli_r3": round(float(r3[pt >= q80].mean()), 2) if len(hi) else None,
            "diger_r3": round(float(r3[pt < q80].mean()), 2) if len(lo) else None, "n": int(len(pt))}
    # son model: tüm veriyle
    mu, sd, w, b0 = fit_logit(X, y)
    pall = sigmoid(((X - mu) / sd) @ w + b0)
    esik = float(np.quantile(pall, 0.8))
    # eleme sadece riskli grup GETİRİ olarak da kötüyse yapılır (seçim testi: ÇIK'ı iyi tahmin etmek tek başına yetmedi,
    # elenenler kalanlardan daha az kaybettirdi). Aksi halde risk sadece bilgi olarak gösterilir.
    kullan = bool(test["auc"] and test["auc"] >= 0.58 and (test["riskli_cik"] or 0) > (test["diger_cik"] or 0) * 1.3
                  and test["riskli_r3"] is not None and test["diger_r3"] is not None and test["riskli_r3"] < test["diger_r3"] - 0.3)
    agirlik = sorted([{"key": k, "ad": OZ_AD[k], "etki": round(float(wi), 3)} for k, wi in zip(OZ, w)], key=lambda z: -abs(z["etki"]))
    out = {"tarih": rows[-1]["gun"], "gun_sayisi": n_days, "ufuk": UFUK, "ornek": len(rows), "cik_orani": round(100 * base, 1),
           "nedenler": nedenler, "dilimler": dilim, "test": test, "kullan": kullan, "esik": round(esik, 4),
           "model": {"oz": OZ, "mu": [float(v) for v in mu], "sd": [float(v) for v in sd], "w": [float(v) for v in w], "b": float(b0)},
           "agirlik": agirlik}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("ornek", "cik_orani", "nedenler", "test", "kullan")}, ensure_ascii=False, indent=1))
    print("en ayırt edici ölçümler:", [(d["ad"], d["cik_orani"]) for d in dilim[:5]])


def risk_of(x, model):
    """site_uret için: bugünkü kayıttan 3 gün içinde ÇIK olasılığı (0-1)."""
    m = model["model"]
    v = np.array(features(x))
    z = ((v - np.array(m["mu"])) / np.array(m["sd"])) @ np.array(m["w"]) + m["b"]
    return float(sigmoid(z))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 120)
