"""Destek/direnç testi: dirence değen hisse gerçekten düşüyor mu? Desteğe değen sekiyor mu? Kırılımlar ne yapıyor?
Seviyeler her gün SADECE önceki günlere kadar olan veriyle hesaplanır (destek_direnc.seviyeler, dünkü kapanışa kadar).
Olaylar (t günü):
  R_ret  : gün içi direnci test etti (yüksek ≥ R - 0,25 ATR) ama altında kapandı (reddedildi)
  R_kir  : direncin üstünde kapandı (kırılım)
  S_sek  : desteği test etti (düşük ≤ S + 0,25 ATR) ama üstünde kapandı (sekme)
  S_kir  : desteğin altında kapandı (kırılım)
Sonuç: t kapanışından 1/3/5 gün sonrasına getiri; taban = aynı hisselerde tüm günler. Ayrıca sadece yükseliş trendindeyken (10>20 ort., bizim TUT hisseleri gibi)."""
import json
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from destek_direnc import seviyeler

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200


def main():
    d = json.load(open("docs/data.json"))
    syms = [x["s"] for x in sorted([x for x in d["stocks"] if (x.get("hacim") or 0) >= 10], key=lambda x: -x["hacim"])][:N]
    rows = []
    for i in range(0, len(syms), 40):
        ch = syms[i:i + 40]
        df = yf.download([s + ".IS" for s in ch], period="3y", interval="1d", group_by="ticker", auto_adjust=True, progress=False, threads=True)
        for s in ch:
            try:
                x = df[s + ".IS"].dropna(subset=["Close"])
            except Exception:
                continue
            if len(x) < 300:
                continue
            h, l, c = x["High"].values, x["Low"].values, x["Close"].values
            e10 = pd.Series(c).ewm(span=10, adjust=False).mean().values
            e20 = pd.Series(c).ewm(span=20, adjust=False).mean().values
            for t in range(260, len(c) - 5, 2):                       # iki günde bir (hız)
                sv = seviyeler(h[:t], l[:t], c[:t])                     # dünkü kapanışa kadar
                a = (sv["atrp"] or 2) / 100 * c[t - 1]
                R = sv["direnc"][0]["fiyat"] if sv["direnc"] else None
                S = sv["destek"][0]["fiyat"] if sv["destek"] else None
                Rg = sv["direnc"][0]["guc"] if sv["direnc"] else 0
                Sg = sv["destek"][0]["guc"] if sv["destek"] else 0
                ev = []
                if R:
                    if c[t] > R:
                        ev.append("R_kir")
                    elif h[t] >= R - 0.25 * a:
                        ev.append("R_ret")
                if S:
                    if c[t] < S:
                        ev.append("S_kir")
                    elif l[t] <= S + 0.25 * a:
                        ev.append("S_sek")
                f = {f"r{n}": (c[t + n] / c[t] - 1) * 100 for n in (1, 3, 5)}
                rows.append({"s": s, "trend": bool(e10[t] > e20[t]), "ev": "|".join(ev), "Rg": Rg, "Sg": Sg, **f})
        print(i + len(ch), "hisse", len(rows), "gün")
    df = pd.DataFrame(rows)
    out = {"gun": len(df), "hisse": int(df.s.nunique())}
    for alt, m in (("hepsi", df.index == df.index), ("yukselis_trendi", df.trend)):
        x = df[m]
        base = {k: float(x[k].mean()) for k in ("r1", "r3", "r5")}
        res = {"taban": {k: round(v, 3) for k, v in base.items()}, "n": int(len(x))}
        for e in ("R_ret", "R_kir", "S_sek", "S_kir"):
            y = x[x.ev.str.contains(e)]
            if len(y) < 30:
                continue
            r = {"n": int(len(y))}
            for k in ("r1", "r3", "r5"):
                dif = y[k] - base[k]
                r[k] = round(float(y[k].mean()), 3)
                r[k + "_fark"] = round(float(dif.mean()), 3)
                r[k + "_t"] = round(float(dif.mean() / (y[k].std(ddof=1) / np.sqrt(len(y)))), 2)
                r[k + "_poz%"] = round(100 * float((y[k] > 0).mean()), 1)
            # güçlü seviye (≥3 test)
            g = y[(y.Rg >= 3) if e.startswith("R") else (y.Sg >= 3)]
            if len(g) >= 30:
                r["guclu_n"] = int(len(g)); r["guclu_r3_fark"] = round(float(g["r3"].mean() - base["r3"]), 3)
            res[e] = r
        out[alt] = res
    json.dump(out, open("docs/sr_test.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
