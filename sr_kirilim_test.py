"""Direnç kırılımı sonrası ne yapmalı? (yükseliş trendindeki hisseler, taze kırılım: dün direncin altında, bugün üstünde kapanış)
Karşılaştırılan tepkiler (10 gün boyunca):
  tut10      : hiçbir şey yapma, 10 gün tut
  rol_stop   : kırılan direnç yeni destek → kapanış direncin 0,25 ATR altına inerse sat ("sahte kırılım" çıkışı)
  rol_stop_s : aynı, ama sıkı: kapanış direncin altına inerse sat
  yarim_kar  : kırılımda yarısını sat (kâr al), yarısını tut10
Ayrıca: sahte kırılım (3 gün içinde direncin altına dönüş) ne kadar sık ve sonrası ne oluyor?"""
import json
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from destek_direnc import seviyeler

N = int(sys.argv[1]) if len(sys.argv) > 1 else 200
H = 10


def main():
    d = json.load(open("docs/data.json"))
    syms = [x["s"] for x in sorted([x for x in d["stocks"] if (x.get("hacim") or 0) >= 10], key=lambda x: -x["hacim"])][:N]
    ev = []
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
            t = 260
            while t < len(c) - H - 1:
                if not e10[t] > e20[t]:
                    t += 1; continue
                sv = seviyeler(h[:t], l[:t], c[:t])
                R = sv["direnc"][0] if sv["direnc"] else None
                if not R or not (c[t] > R["fiyat"] >= c[t - 1]):
                    t += 1; continue
                Rf, a = R["fiyat"], (sv["atrp"] or 2) / 100 * c[t]
                yol = c[t + 1:t + H + 1] / c[t] - 1
                tut = yol[-1] * 100

                def cik(esik):
                    for j in range(H):
                        if c[t + 1 + j] < esik:
                            return yol[j] * 100, j + 1
                    return tut, None
                rs, rj = cik(Rf - 0.25 * a)
                rss, rsj = cik(Rf)
                sahte = any(c[t + 1 + j] < Rf for j in range(3))
                sonra5 = None
                if sahte:
                    j = next(j for j in range(3) if c[t + 1 + j] < Rf)
                    k = t + 1 + j
                    if k + 5 < len(c):
                        sonra5 = (c[k + 5] / c[k] - 1) * 100
                ev.append({"s": s, "guc": R["guc"], "tut10": tut, "rol_stop": rs, "rol_stop_s": rss, "yarim_kar": tut / 2,
                           "max10": float(yol.max() * 100), "sahte": sahte, "sonra5": sonra5, "uzak_atr": (c[t] / Rf - 1) / (a / c[t])})
                t += 3                                        # aynı kırılımı tekrar saymamak için
        print(i + len(ch), "hisse", len(ev), "kırılım")
    df = pd.DataFrame(ev)
    out = {"n": len(df)}
    for k in ("tut10", "rol_stop", "rol_stop_s", "yarim_kar"):
        out[k] = {"ort": round(float(df[k].mean()), 3), "medyan": round(float(df[k].median()), 3),
                  "kotu10": round(float(np.percentile(df[k], 10)), 2), "poz%": round(100 * float((df[k] > 0).mean()), 1)}
    for k in ("rol_stop", "rol_stop_s"):
        dif = df[k] - df["tut10"]
        out[k]["tut10a_gore"] = round(float(dif.mean()), 3)
        out[k]["t"] = round(float(dif.mean() / (dif.std(ddof=1) / np.sqrt(len(dif)))), 2)
    out["sahte_kirilim_%"] = round(100 * float(df.sahte.mean()), 1)
    sh = df[df.sahte & df.sonra5.notna()]
    out["sahte_sonrasi_5g"] = round(float(sh.sonra5.mean()), 3) if len(sh) else None
    out["gercek_kirilim_tut10"] = round(float(df[~df.sahte].tut10.mean()), 3)
    out["sahte_kirilim_tut10"] = round(float(df[df.sahte].tut10.mean()), 3)
    g = df[df.guc >= 3]
    out["guclu_direnc"] = {"n": int(len(g)), "tut10": round(float(g.tut10.mean()), 3), "rol_stop": round(float(g.rol_stop.mean()), 3)}
    json.dump(out, open("docs/sr_kirilim_test.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
