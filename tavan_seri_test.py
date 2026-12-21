"""🔁 Seri tavan testi: "tavan tavan çaktırmadan giden" hisseler önceden tespit edilebilir mi? (tüm BIST, 2 yıl günlük, Yahoo)
Her TAVAN KAPANIŞ günü bir örnek. Özellikler:
  - seri  : bugün kaçıncı üst üste tavan (1, 2, 3, 4+)
  - kilit : gün boyu tahta kilitli mi (gün dibi tavanın ≤ %1,5 altı → satıcı gelmedi; "çaktırmadan" = sessiz)
  - hacim : bugünkü hacim / son 20 günün ortalaması (düşük = sessiz tavan: kimse satmıyor)
  - once  : tavandan önceki 60 günün değişimi (dipten mi kalkıyor, zaten uçmuş mu)
Sonuç: ertesi gün de TAVAN kapanma oranı, ertesi açılış boşluğu, ertesi kapanış getirisi.
Ayrıca "henüz tavan olmadan" erken işaret: üst üste 2+ gün ≥ %5 kapanış + düşük hacim → 3 gün içinde tavan oranı (kontrol: tüm günler).
İki yarıyıl ayrı hesaplanır (tutarlılık). Çıktı: docs/tavan_seri.json (sadece oranlar)."""
import json

import numpy as np
import pandas as pd
import yfinance as yf

TV = 9.4
BATCH = 80


def kova_seri(n):
    return 4 if n >= 4 else n


def kova_hacim(r):
    return "dusuk" if r < 0.7 else "normal" if r < 2 else "yuksek"


def kova_once(r):
    return "dipten" if r < 0 else "orta" if r < 60 else "ucmus"


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    R, E, K = [], [], []
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="2y", interval="1d", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:100]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Open", "High", "Low", "Close", "Volume"]].dropna()
            except Exception:
                continue
            if len(d) < 120:
                continue
            c, o, l, v = d["Close"].values, d["Open"].values, d["Low"].values, d["Volume"].values
            chg = np.r_[np.nan, c[1:] / c[:-1] * 100 - 100]
            seri = 0
            for t in range(61, len(d) - 3):
                if not np.isfinite(chg[t]) or abs(chg[t]) > 10.6 or (t + 1 < len(d) and abs(chg[t + 1]) > 10.6):
                    seri = 0; continue
                tav = chg[t] >= TV
                seri = seri + 1 if tav else 0
                v20 = np.nanmean(v[t - 20:t])
                hr = v[t] / v20 if v20 and v20 > 0 else 1
                once = (c[t - 1] / c[t - 61] - 1) * 100
                yari = "y1" if d.index[t] < d.index[len(d) // 2] else "y2"
                if tav:
                    tavan_f = c[t - 1] * 1.1
                    kilit = l[t] >= tavan_f * 0.985
                    R.append({"seri": kova_seri(seri), "kilit": bool(kilit), "hacim": kova_hacim(hr), "once": kova_once(once), "yari": yari,
                              "ert_tavan": chg[t + 1] >= TV, "acilis": (o[t + 1] / c[t] - 1) * 100, "ert": chg[t + 1]})
                # erken işaret: henüz tavan değil, son 2 gün ≥ %5, bugünkü hacim düşük-normal
                if not tav and chg[t] >= 5 and chg[t - 1] >= 5:
                    E.append({"hacim": kova_hacim(hr), "yari": yari, "tavan3": bool(np.nanmax(chg[t + 1:t + 4]) >= TV), "ret3": (c[t + 3] / c[t] - 1) * 100})
                if t % 7 == 0:
                    K.append({"tavan3": bool(np.nanmax(chg[t + 1:t + 4]) >= TV)})
        print(i, len(R), len(E))
    R, E, K = pd.DataFrame(R), pd.DataFrame(E), pd.DataFrame(K)

    def ozet(g):
        return {"n": int(len(g)), "ert_tavan_%": round(g["ert_tavan"].mean() * 100, 1), "acilis_%": round(g["acilis"].mean(), 2),
                "acilis_arti_%": round((g["acilis"] > 0).mean() * 100, 1), "ert_%": round(g["ert"].mean(), 2)}
    tablo = []
    for keys, g in R.groupby(["seri", "kilit", "hacim"]):
        if len(g) < 40:
            continue
        r = dict(zip(["seri", "kilit", "hacim"], [int(keys[0]), bool(keys[1]), keys[2]]), **ozet(g))
        r["y1"] = ozet(g[g.yari == "y1"]) if (g.yari == "y1").sum() >= 15 else None
        r["y2"] = ozet(g[g.yari == "y2"]) if (g.yari == "y2").sum() >= 15 else None
        tablo.append(r)
    seri_tablo = [dict(seri=int(k), **ozet(g)) for k, g in R.groupby("seri")]
    kilit_tablo = [dict(kilit=bool(k), **ozet(g)) for k, g in R.groupby("kilit")]
    once_tablo = [dict(once=k, **ozet(g)) for k, g in R.groupby("once")]
    erken = [{"hacim": k, "n": int(len(g)), "tavan3_%": round(g["tavan3"].mean() * 100, 1), "ret3_%": round(g["ret3"].mean(), 2),
              "y1_%": round(g[g.yari == "y1"]["tavan3"].mean() * 100, 1), "y2_%": round(g[g.yari == "y2"]["tavan3"].mean() * 100, 1)}
             for k, g in E.groupby("hacim")]
    out = {"tum": ozet(R), "seri": seri_tablo, "kilit": kilit_tablo, "once": once_tablo, "tablo": tablo, "erken": erken,
           "kontrol_tavan3_%": round(K["tavan3"].mean() * 100, 1), "not": "Örnek: tavan kapanış günü. kilit: gün dibi tavanın ≤%1,5 altı."}
    json.dump(out, open("docs/tavan_seri.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("tum", "seri", "kilit", "once", "erken", "kontrol_tavan3_%")}, ensure_ascii=False, indent=1))
    for r in sorted(tablo, key=lambda z: -z["ert_tavan_%"]):
        print(r["seri"], r["kilit"], r["hacim"], r["n"], r["ert_tavan_%"], r["acilis_%"], (r["y1"] or {}).get("ert_tavan_%"), (r["y2"] or {}).get("ert_tavan_%"))


if __name__ == "__main__":
    main()
