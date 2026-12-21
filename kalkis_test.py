"""🚀 Tabandan / derin düşüşten güçlü kalkış testi (Yahoo 5 dk, son ~60 gün, tüm BIST).
Olay: gün içinde dünkü kapanışa göre ≤ −DERIN% görülmüş, sonra fiyat o dipten ≥ +KALK% (≤ 30 dk içinde) toparlamış ve bu sırada
5 dk hacimleri günün ortalamasının ≥ HACIM katı. Olay anında alınsa:
  • nötre (dünkü kapanışın %1 yakınına) gün içinde ulaşma oranı  • kapanışa kadar getiri  • olay dibine geri dönme (stop) oranı
Karşılaştırma: aynı derinlikte düşen ama güçlü kalkmayan (hacimsiz) anlar.
Çıktı: docs/kalkis.json (oranlar; fiyat yok)."""
import json

import numpy as np
import pandas as pd
import yfinance as yf

BATCH = 60


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    sonuc = {}
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="60d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:100]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Close", "Low", "High", "Volume"]].dropna()
            except Exception:
                continue
            if len(d) < 200:
                continue
            idx = pd.to_datetime(d.index)
            d.index = idx.tz_convert("Europe/Istanbul") if idx.tz is not None else idx.tz_localize("UTC").tz_convert("Europe/Istanbul")
            kap = d["Close"].groupby(d.index.date).last()
            onceki = kap.shift(1)
            for gun, g in d.groupby(d.index.date):
                c0 = onceki.get(gun)
                if c0 is None or c0 != c0 or c0 <= 0 or len(g) < 30:
                    continue
                c, lo, hi, v = (g[k].astype(float).values for k in ("Close", "Low", "High", "Volume"))
                vort = max(1.0, np.mean(v))
                tetik = set()
                for derin in (4, 6, 8):
                    for kalk in (1.5, 2.5):
                        for hac in (0, 2):
                            key = f"d{derin}_k{kalk}_h{hac}"
                            if key in tetik:
                                continue
                            dip, tdip = 1e18, 0
                            for j in range(len(c)):
                                if lo[j] < dip:
                                    dip, tdip = lo[j], j
                                if (dip / c0 - 1) * 100 > -derin or j - tdip > 6 or j == tdip:
                                    continue
                                if c[j] < dip * (1 + kalk / 100):
                                    continue
                                if hac and np.mean(v[tdip:j + 1]) < hac * vort:
                                    continue
                                if g.index[j].hour * 60 + g.index[j].minute > 17 * 60 + 30:
                                    break
                                p = c[j]
                                sonra_hi = hi[j + 1:].max() if j + 1 < len(c) else p
                                sonra_lo = lo[j + 1:].min() if j + 1 < len(c) else p
                                z = sonuc.setdefault(key, {"n": 0, "notr": 0, "stop": 0, "kap": []})
                                z["n"] += 1
                                z["notr"] += int(sonra_hi >= c0 * 0.99)
                                z["stop"] += int(sonra_lo < dip)
                                z["kap"].append((c[-1] / p - 1) * 100)
                                tetik.add(key)
                                break
        print(f"{min(i + BATCH, len(syms))}/{len(syms)}")
    out = {}
    for k, z in sonuc.items():
        a = np.array(z["kap"])
        out[k] = {"n": z["n"], "notr_%": round(z["notr"] / z["n"] * 100, 1), "stop_%": round(z["stop"] / z["n"] * 100, 1),
                  "kapanis_ort": round(float(a.mean()), 2), "kapanis_artı_%": round(float((a > 0).mean() * 100), 1),
                  "t": round(float(a.mean() / (a.std(ddof=1) / np.sqrt(len(a)))), 2) if len(a) > 2 and a.std() > 0 else 0}
    json.dump({"aciklama": __doc__.split("\n")[1], "sonuc": out}, open("docs/kalkis.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k in sorted(out):
        print(k, out[k])


if __name__ == "__main__":
    main()
