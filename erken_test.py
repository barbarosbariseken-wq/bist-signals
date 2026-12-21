"""⚡ Erken kalkış testi (Yahoo 5 dk, son ~60 gün, tüm BIST): ENDAE (21.12) gibi ani kalkışlar en erken nasıl yakalanır?
Tetik (sadece o ana kadarki veriyle, geleceğe bakmadan): bir 5 dk mumunda
  • hacim ≥ K × günün O ANA KADARKİ 5 dk hacimlerinin medyanı (ani hacim patlaması)
  • kapanış ≥ son 60 dk'nın en yükseği × (1 + B%) (yatay/düşen bandı yukarı kırdı) ve mum yeşil
  • (seçenek) gün o an dünkü kapanışa göre ≤ −D% (derinden dönüş)
Sonuç (tetik mumunun kapanışından alınsa): sonraki 1 saatte en yüksek %, ≥ +%3 görme oranı, önce −%2 görme oranı, gün sonuna getiri.
Çıktı: docs/erken.json (oranlar). Ayrıca ENDAE'nin son günü 5 dk mumları (yerel tekrar için) yazdırılır."""
import json

import numpy as np
import pandas as pd
import yfinance as yf

BATCH = 60


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    likit = {x["s"] for x in data["stocks"] if (x.get("hacim") or 0) >= 5}
    R = {}
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="60d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:100]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Open", "High", "Low", "Close", "Volume"]].dropna()
            except Exception:
                continue
            if len(d) < 200 or s not in likit:
                continue
            idx = pd.to_datetime(d.index)
            d.index = idx.tz_convert("Europe/Istanbul") if idx.tz is not None else idx.tz_localize("UTC").tz_convert("Europe/Istanbul")
            kap = d["Close"].groupby(d.index.date).last(); onceki = kap.shift(1)
            gunler = list(d.groupby(d.index.date))
            if s == "ENDAE":
                g = gunler[-1][1]
                print("ENDAE_BARS", json.dumps([[x.strftime("%H:%M"), round(float(r.Open), 2), round(float(r.High), 2), round(float(r.Low), 2), round(float(r.Close), 2), int(r.Volume)] for x, r in g.iterrows()]))
                print("ENDAE_ONCEKI", float(onceki.iloc[-1]))
            for gun, g in gunler:
                c0 = onceki.get(gun)
                if c0 is None or c0 != c0 or c0 <= 0 or len(g) < 30:
                    continue
                o, h, l, c, v = (g[k].astype(float).values for k in ("Open", "High", "Low", "Close", "Volume"))
                dak = [x.hour * 60 + x.minute for x in g.index]
                for K in (5, 10):
                    for B in (0.0, 1.0):
                        for D in (0, 3):
                            key = f"K{K}_B{B}_D{D}"
                            for j in range(12, len(c) - 1):
                                if dak[j] < 10 * 60 + 30 or dak[j] > 17 * 60 + 30:
                                    continue
                                med = np.median(v[:j]) or 1
                                if v[j] < K * med or c[j] <= o[j] or c[j] < h[j - 12:j].max() * (1 + B / 100):
                                    continue
                                if D and (l[:j + 1].min() / c0 - 1) * 100 > -D:
                                    continue
                                p = c[j]
                                ileri_h, ileri_l = h[j + 1:j + 13], l[j + 1:j + 13]
                                mx = (ileri_h.max() / p - 1) * 100
                                i3 = next((m for m, x in enumerate(ileri_h) if x >= p * 1.03), None)
                                i2 = next((m for m, x in enumerate(ileri_l) if x <= p * 0.98), None)
                                z = R.setdefault(key, {"n": 0, "mx": [], "u3": 0, "d2_once": 0, "kap": []})
                                z["n"] += 1; z["mx"].append(mx)
                                z["u3"] += int(i3 is not None)
                                z["d2_once"] += int(i2 is not None and (i3 is None or i2 < i3))
                                z["kap"].append((c[-1] / p - 1) * 100)
                                break
        print(f"{min(i + BATCH, len(syms))}/{len(syms)}")
    out = {}
    for k, z in R.items():
        a = np.array(z["kap"])
        out[k] = {"n": z["n"], "1s_en_yuksek_ort": round(float(np.mean(z["mx"])), 2), "1s_+3_gören_%": round(z["u3"] / z["n"] * 100, 1),
                  "once_-2_%": round(z["d2_once"] / z["n"] * 100, 1), "kapanisa_ort": round(float(a.mean()), 2),
                  "t": round(float(a.mean() / (a.std(ddof=1) / np.sqrt(len(a)))), 2) if len(a) > 2 and a.std() > 0 else 0}
    json.dump({"aciklama": __doc__.split("\n")[0], "sonuc": out}, open("docs/erken.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    for k in sorted(out):
        print(k, out[k])


if __name__ == "__main__":
    main()
