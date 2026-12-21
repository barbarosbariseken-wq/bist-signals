"""🌙 Gece testi: bugün kapanışa yakın alınan (ya da tutulan) hisse YARIN nasıl açılır? (2 yıl, tüm BIST, günlük OHLC — Yahoo)
Bugünün özellikleri (17:45'te canlı fiyatla da hesaplanabilenler):
  • chg  : bugünkü değişim %             • kc : kapanışın gün aralığındaki yeri (0 = dipte, 1 = tepede)
  • tv   : tavanda mı kapandı            • hc : hacim / son 20 gün ortalaması
Sonuçlar: gece = yarın açılış / bugün kapanış − 1 ;  gun2 = yarın kapanış / yarın açılış − 1 (açılışta satmak mı, tutmak mı?)
Her kova için: n, ortalama, yükselen %, t; ilk yıl / ikinci yıl ayrı (iki yarıda da aynı yönde mi?). Masraf (al-sat %0,4) ayrıca düşülür.
Çıktı: docs/gece.json (sadece oranlar; fiyat yok)."""
import json
import math

import numpy as np
import pandas as pd
import yfinance as yf

BATCH = 120
CHG = [-11, -6, -3, -1, 1, 3, 6, 9.4, 11]
KC = [0, 0.33, 0.67, 0.9, 1.01]
HC = [0, 0.7, 1.5, 3, 1e9]


def kova(v, s):
    for i in range(len(s) - 1):
        if s[i] <= v < s[i + 1]:
            return i
    return 0 if v < s[0] else len(s) - 2


def ozet(v):
    v = np.array(v, dtype=float)
    if len(v) < 2:
        return None
    m, sd = v.mean(), v.std(ddof=1)
    return {"n": int(len(v)), "ort": round(float(m), 3), "yuk": round(float((v > 0).mean() * 100), 1), "t": round(float(m / (sd / math.sqrt(len(v)))) if sd > 0 else 0, 2)}


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    likit = {x["s"] for x in data["stocks"] if (x.get("hacim") or 0) >= 20}
    K = {}
    orta = None
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="2y", interval="1d", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:120]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Open", "High", "Low", "Close", "Volume"]].dropna()
            except Exception:
                continue
            if len(d) < 60:
                continue
            o, h, l, c, v = (d[k].astype(float).values for k in ("Open", "High", "Low", "Close", "Volume"))
            tarih = [str(x.date()) for x in pd.to_datetime(d.index)]
            orta = orta or tarih[len(tarih) // 2]
            vm = pd.Series(v).rolling(20).mean().shift(1).values
            L = s in likit
            for j in range(21, len(d) - 1):
                c0, c1 = c[j - 1], c[j]
                if c0 <= 0 or c1 <= 0 or h[j] <= 0:
                    continue
                chg = (c1 / c0 - 1) * 100
                gece = (o[j + 1] / c1 - 1) * 100
                gun2 = (c[j + 1] / o[j + 1] - 1) * 100 if o[j + 1] > 0 else None
                if abs(chg) > 10.6 or abs(gece) > 10.6 or gun2 is None or abs(gun2) > 21:
                    continue
                kc = (c1 - l[j]) / (h[j] - l[j]) if h[j] > l[j] else 0.5
                hc = v[j] / vm[j] if vm[j] and vm[j] > 0 else 1
                tv = chg >= 9.4
                yari = 0 if tarih[j] < orta else 1
                hi_ = (h[j] / c0 - 1) * 100
                if hi_ >= 9.4 and chg < 9.0:                 # tavanı gördü ama bozdu (tavan altında kapattı)
                    z = K.setdefault((L, "tavan_bozan", kova(chg, CHG), -1), {"g": [[], []], "d": [[], []]})
                    z["g"][yari].append(gece); z["d"][yari].append(gun2)
                    z = K.setdefault((L, "tavan_bozan", -1, -1), {"g": [[], []], "d": [[], []]})
                    z["g"][yari].append(gece); z["d"][yari].append(gun2)
                for key in ((L, kova(chg, CHG), kova(kc, KC), kova(hc, HC)), (L, kova(chg, CHG), kova(kc, KC), -1), (L, kova(chg, CHG), -1, -1)):
                    z = K.setdefault(key, {"g": [[], []], "d": [[], []]})
                    z["g"][yari].append(gece); z["d"][yari].append(gun2)
        print(f"{min(i + BATCH, len(syms))}/{len(syms)}")
    tablo = []
    for k, z in K.items():
        g = z["g"][0] + z["g"][1]
        if len(g) < 40:
            continue
        tablo.append({"likit": k[0], "c": k[1], "k": k[2], "h": k[3], "gece": ozet(g), "gece_y1": ozet(z["g"][0]), "gece_y2": ozet(z["g"][1]),
                      "gun2": ozet(z["d"][0] + z["d"][1])})
    out = {"aciklama": "Bugünkü değişim, kapanışın gün aralığındaki yeri ve hacme göre ertesi gün açılış boşluğu (gece) ve açılıştan kapanışa (gun2)",
           "chg": CHG, "kc": KC, "hc": HC, "masraf": 0.4, "orta": orta, "tablo": tablo}
    json.dump(out, open("docs/gece.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    for r in tablo:
        if r["c"] == "tavan_bozan":
            print("TAVAN BOZAN", "likit" if r["likit"] else "sığ", r["k"], r["gece"], "gun2", r["gun2"]["ort"])
    for r in sorted(tablo, key=lambda r: -(r["gece"]["ort"])):
        if r["likit"] and r["h"] == -1 and not isinstance(r["c"], str):
            print("chg", CHG[r["c"]], "kc", r["k"], r["gece"], "y1", r["gece_y1"] and r["gece_y1"]["ort"], "y2", r["gece_y2"] and r["gece_y2"]["ort"], "gun2", r["gun2"]["ort"])


if __name__ == "__main__":
    main()
