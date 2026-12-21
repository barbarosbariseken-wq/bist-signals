"""📐 Fibonacci testi (BIST, 2 yıl günlük, tüm hisseler): Fibonacci seviyeleri gerçekten destek/direnç mi, yoksa herhangi bir seviye kadar mı?
Salınım: son 60 günün en yüksek ve en düşüğü (aralık ≥ %15). Yükselişte (dip önce, tepe sonra) fiyat yukarıdan bir düzeltme seviyesine
ilk kez değdiğinde (dün seviyenin %1+ üstünde, bugün en düşük seviyenin %0,5 yakınında): sonraki 5/10 gün getirisi, seviye tuttu mu
(5 gün içinde seviyenin %3 altında kapanış yok), tepki (5 günde +%3). Düşüşte aynısı direnç olarak (aşağıdan değme, sonra reddedilme).
KONTROL: Fibonacci OLMAYAN ara seviyeler (%30, %44, %56, %70) aynı kuralla. Fibonacci kontrolden belirgin iyi değilse "özel" değildir.
Çıktı: docs/fib_test.json. Yatırım tavsiyesi değildir."""
import json

import numpy as np
import pandas as pd
import yfinance as yf

FIB = [0.236, 0.382, 0.5, 0.618, 0.786]
KONTROL = [0.30, 0.44, 0.56, 0.70]
BATCH = 120


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"] if (x.get("hacim") or 0) >= 5]
    R = {}
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="2y", interval="1d", group_by="ticker", auto_adjust=True, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:100]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["High", "Low", "Close"]].dropna()
            except Exception:
                continue
            if len(d) < 120 or (d["Close"].pct_change().abs().fillna(0) > 0.25).any():
                continue
            h, l, c = d["High"].values, d["Low"].values, d["Close"].values
            for t in range(60, len(c) - 10):
                w_h, w_l = h[t - 60:t], l[t - 60:t]
                iH, iL = int(w_h.argmax()), int(w_l.argmin())
                H, L = w_h[iH], w_l[iL]
                if H < L * 1.15:
                    continue
                yuk = iL < iH
                Rg = H - L
                for grup, oranlar in (("fib", FIB), ("kontrol", KONTROL)):
                    for o in oranlar:
                        lev = H - Rg * o if yuk else L + Rg * o
                        if yuk:
                            if not (c[t - 1] > lev * 1.01 and l[t] <= lev * 1.005 and l[t] >= lev * 0.97):
                                continue
                            tuttu = not (c[t + 1:t + 6] < lev * 0.97).any()
                            tepki = h[t + 1:t + 6].max() >= c[t] * 1.03
                            r5, r10 = (c[t + 5] / c[t] - 1) * 100, (c[t + 10] / c[t] - 1) * 100
                        else:
                            if not (c[t - 1] < lev * 0.99 and h[t] >= lev * 0.995 and h[t] <= lev * 1.03):
                                continue
                            tuttu = not (c[t + 1:t + 6] > lev * 1.03).any()          # direnç tuttu: üstünde kapanış yok
                            tepki = l[t + 1:t + 6].min() <= c[t] * 0.97
                            r5, r10 = (c[t + 5] / c[t] - 1) * 100, (c[t + 10] / c[t] - 1) * 100
                        k = f"{'destek' if yuk else 'direnc'}|{grup}|{o}"
                        z = R.setdefault(k, {"n": 0, "tuttu": 0, "tepki": 0, "r5": [], "r10": []})
                        z["n"] += 1; z["tuttu"] += int(tuttu); z["tepki"] += int(tepki); z["r5"].append(r5); z["r10"].append(r10)
        print(f"{min(i + BATCH, len(syms))}/{len(syms)}")
    out = {}
    for k, z in R.items():
        yon, grup, o = k.split("|")
        a = np.array(z["r10"])
        out.setdefault(yon, []).append({"grup": grup, "oran": float(o), "n": z["n"], "tuttu_%": round(z["tuttu"] / z["n"] * 100, 1),
                                        "tepki_%": round(z["tepki"] / z["n"] * 100, 1), "r5": round(float(np.mean(z["r5"])), 2), "r10": round(float(a.mean()), 2)})
    for yon in out:
        out[yon].sort(key=lambda r: r["oran"])
        for g in ("fib", "kontrol"):
            L_ = [r for r in out[yon] if r["grup"] == g]
            n = sum(r["n"] for r in L_)
            print(yon, g, "n", n, "tuttu", round(sum(r["tuttu_%"] * r["n"] for r in L_) / max(1, n), 1), "r10", round(sum(r["r10"] * r["n"] for r in L_) / max(1, n), 2))
        for r in out[yon]:
            print(" ", yon, r)
    json.dump({"aciklama": __doc__.split("\n")[0], "sonuc": out}, open("docs/fib_test.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
