"""Tavan / taban ihtimali tablosu — GÜN İÇİ veriyle (Yahoo 5 dk mumları, son ~60 işlem günü, tüm BIST).
Soru: "Saat şu aralıkta, hisse dünkü kapanışa göre %X'te ve son 30 dk'da şu yönde gidiyorsa, geçmişte bu anların yüzde kaçında
hisse günü TAVANDA (taban için TABANDA) kapattı?" Her 15 dk'lık an bir örnek. Canlı sekmede her hissenin şu anki hali bu tabloya bakılır.
Sınır: son ~60 gün (Yahoo'nun verdiği kadar); piyasa koşulu değişince oranlar değişir — her cumartesi yenilenir.
Çıktı: docs/tavan_ihtimal.json (sadece oranlar ve sayılar; fiyat yok)."""
import json

import pandas as pd
import yfinance as yf

ESIK = 9.4                     # kapanış değişimi bunun üstü = tavan (fiyat adımı yüzünden %9,5–10 görünür)
BATCH = 60
SAAT = [10, 12, 14, 16, 18.5]                          # saat kovaları (TSİ)
CHG = [-11, -8, -6, -4, -2, 0, 2, 4, 6, 8, 9.4, 11]   # şu anki değişim %
MOM = [-99, -1, 1, 99]                                 # son 30 dk değişimi (puan): düşüyor / yatay / yükseliyor


def kova(v, s):
    for i in range(len(s) - 1):
        if s[i] <= v < s[i + 1]:
            return i
    return 0 if v < s[0] else len(s) - 2


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    likit = {x["s"] for x in data["stocks"] if (x.get("hacim") or 0) >= 20}
    T, ornek, gunler = {}, 0, 0
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="60d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:120]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Close"]].dropna()
            except Exception:
                continue
            if len(d) < 200:
                continue
            idx = pd.to_datetime(d.index)
            idx = idx.tz_convert("Europe/Istanbul") if idx.tz is not None else idx.tz_localize("UTC").tz_convert("Europe/Istanbul")
            d.index = idx
            L = s in likit
            gun_kap = d["Close"].groupby(d.index.date).last()
            onceki = gun_kap.shift(1)
            for gun, g in d.groupby(d.index.date):
                c0 = onceki.get(gun)
                if c0 is None or c0 != c0 or c0 <= 0:
                    continue
                kap = (g["Close"].iloc[-1] / c0 - 1) * 100
                if abs(kap) > 10.6:
                    continue
                gunler += 1
                cl = g["Close"].astype(float)
                saat = cl.index.hour + cl.index.minute / 60
                for j in range(6, len(cl), 3):                # her 15 dk bir an (ilk 30 dk sonrası)
                    sa = saat[j]
                    if sa < 10.5 or sa > 17.9:
                        continue
                    ch = (cl.iloc[j] / c0 - 1) * 100
                    mo = ch - (cl.iloc[j - 6] / c0 - 1) * 100
                    if abs(ch) > 10.6:
                        continue
                    ornek += 1
                    k = (L, kova(sa, SAAT), kova(ch, CHG), kova(mo, MOM))
                    z = T.setdefault(k, [0, 0, 0]); z[0] += 1; z[1] += int(kap >= ESIK); z[2] += int(kap <= -ESIK)
                    k2 = (L, kova(sa, SAAT), kova(ch, CHG), -1)
                    z = T.setdefault(k2, [0, 0, 0]); z[0] += 1; z[1] += int(kap >= ESIK); z[2] += int(kap <= -ESIK)
        print(f"{min(i + BATCH, len(syms))}/{len(syms)} hisse · {gunler} hisse-gün · {ornek} an")
    out = {"aciklama": "Son ~60 işlem günü, 5 dk veri: aynı saat/değişim/son 30 dk yönündeki anlarda günün tavan/taban kapanma oranı",
           "esik": ESIK, "saat": SAAT, "chg": CHG, "mom": MOM, "gun": gunler, "an": ornek,
           "tablo": [{"likit": k[0], "s": k[1], "c": k[2], "m": k[3], "n": v[0], "tavan": round(v[1] / v[0] * 100, 1), "taban": round(v[2] / v[0] * 100, 1)}
                     for k, v in T.items() if v[0] >= 15]}
    json.dump(out, open("docs/tavan_ihtimal.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    for r in sorted(out["tablo"], key=lambda r: (r["likit"], r["s"], r["c"])):
        if r["m"] == -1 and r["s"] == 2:
            print("likit" if r["likit"] else "sığ", "14-16", CHG[r["c"]], "n", r["n"], "tavan%", r["tavan"], "taban%", r["taban"])


if __name__ == "__main__":
    main()
