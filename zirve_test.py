"""🔺 Yüklü alımla fırlayıp tepeden satış gelen hisseler: o an satmak doğru mu? (Yahoo 5 dk, son ~60 gün, tüm BIST)
Olay: ≤ 15 dk içinde dipten ≥ +YUK% fırlama, bu sırada 5 dk hacimleri günün ortalamasının ≥ HAC katı (yüklü alım);
ardından ≤ 15 dk içinde tepeden ≥ GERI% geri çekilme (satış geldi). Olay anında satılsa ne kaçırılır / ne kurtarılır?
  • kapanışa kadar getiri (eksi ise satmak doğru)   • tepe gün içinde tekrar aşıldı mı (aşıldıysa erken satılmış)
Çıktı: docs/zirve.json (oranlar; fiyat yok)."""
import json

import numpy as np
import pandas as pd
import yfinance as yf

BATCH = 60


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    R = {}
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
            for gun, g in d.groupby(d.index.date):
                if len(g) < 30:
                    continue
                c, lo, hi, v = (g[k].astype(float).values for k in ("Close", "Low", "High", "Volume"))
                vort = max(1.0, v.mean())
                for yuk in (2, 3, 5):
                    for hac in (0, 3):
                        for geri in (0.5, 1.0):
                            key = f"y{yuk}_h{hac}_g{geri}"
                            for j in range(3, len(c) - 4):
                                dip = lo[j - 3:j + 1].min()
                                if hi[j] < dip * (1 + yuk / 100) or (hac and v[j - 3:j + 1].mean() < hac * vort):
                                    continue
                                tepe = hi[j]
                                k = next((m for m in range(j + 1, min(j + 4, len(c))) if c[m] <= tepe * (1 - geri / 100) and hi[m] <= tepe), None)
                                if k is None or g.index[k].hour * 60 + g.index[k].minute > 17 * 60 + 40:
                                    continue
                                p = c[k]
                                z = R.setdefault(key, {"n": 0, "yeni_tepe": 0, "kap": [], "dip": []})
                                z["n"] += 1
                                z["yeni_tepe"] += int(hi[k + 1:].max() > tepe) if k + 1 < len(c) else 0
                                z["kap"].append((c[-1] / p - 1) * 100)
                                z["dip"].append((lo[k + 1:].min() / p - 1) * 100 if k + 1 < len(c) else 0)
                                break
        print(f"{min(i + BATCH, len(syms))}/{len(syms)}")
    out = {}
    for k, z in R.items():
        a = np.array(z["kap"])
        out[k] = {"n": z["n"], "tepe_asildi_%": round(z["yeni_tepe"] / z["n"] * 100, 1), "kapanisa_ort": round(float(a.mean()), 2),
                  "kapanis_eksi_%": round(float((a < 0).mean() * 100), 1), "sonra_en_dusuk_ort": round(float(np.mean(z["dip"])), 2),
                  "t": round(float(a.mean() / (a.std(ddof=1) / np.sqrt(len(a)))), 2) if len(a) > 2 and a.std() > 0 else 0}
    json.dump({"aciklama": __doc__.split("\n")[0], "sonuc": out}, open("docs/zirve.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k in sorted(out):
        print(k, out[k])


if __name__ == "__main__":
    main()
