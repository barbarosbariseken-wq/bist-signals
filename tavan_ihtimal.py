"""Tavan / taban ihtimali tablosu (geçmiş 2 yıl, tüm BIST, günlük OHLC — Yahoo, herkese açık veri).
Soru: "Bugün açılış X% ve gün içinde şimdiye kadar en yüksek +Y% görülmüşse, geçmişte bu günlerin yüzde kaçı TAVANDA kapandı?"
Aynısı taban için (açılış + gün içi en düşük). Canlı sekmede her hissenin şu anki durumu bu tabloya bakılarak gösterilir.
Sınır: günlük veriyle "şu ana kadarki en yüksek" yerine günün en yükseği kullanılır (zamanı bilmez) — yaklaşık bir ihtimaldir.
Çıktı: docs/tavan_ihtimal.json (sadece oranlar ve sayılar; fiyat yok)."""
import json
import math

import pandas as pd
import yfinance as yf

ESIK = 9.4             # kapanış değişimi bunun üstü = tavan (fiyat adımı yüzünden %9,5–10 görünür)
BATCH = 120
GAP = [-99, -6, -3, -1, 1, 3, 6, 99]                 # açılış boşluğu %
UC = [0, 2, 4, 6, 8, ESIK, 99]                      # gün içi en yüksek (tavan) / en düşük (taban, mutlak) %


def kova(v, sinir):
    for i in range(len(sinir) - 1):
        if sinir[i] <= v < sinir[i + 1]:
            return i
    return len(sinir) - 2


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    likit = {x["s"] for x in data["stocks"] if (x.get("hacim") or 0) >= 20}
    T = {}      # (tip, likit, gapk, uck) -> [n, kapanis_hedefte]
    gun_say = 0
    for i in range(0, len(syms), BATCH):
        part = syms[i:i + BATCH]
        try:
            df = yf.download([s + ".IS" for s in part], period="2y", interval="1d", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:120]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Open", "High", "Low", "Close"]].dropna()
            except Exception:
                continue
            if len(d) < 30:
                continue
            o, h, l, c = (d[k].astype(float).values for k in ("Open", "High", "Low", "Close"))
            L = s in likit
            for j in range(1, len(d)):
                c0 = c[j - 1]
                if not c0 or c0 <= 0:
                    continue
                g, hi, lo, ch = (o[j] / c0 - 1) * 100, (h[j] / c0 - 1) * 100, (l[j] / c0 - 1) * 100, (c[j] / c0 - 1) * 100
                if max(abs(g), abs(hi), abs(lo), abs(ch)) > 10.6:      # bölünme/bedelsiz/hatalı gün
                    continue
                gun_say += 1
                for tip, uc, son in (("tavan", hi, ch >= ESIK), ("taban", -lo, ch <= -ESIK)):
                    k = (tip, L, kova(g, GAP), kova(max(0, uc), UC))
                    z = T.setdefault(k, [0, 0]); z[0] += 1; z[1] += int(son)
                    k2 = (tip, L, -1, kova(max(0, uc), UC))           # açılıştan bağımsız
                    z = T.setdefault(k2, [0, 0]); z[0] += 1; z[1] += int(son)
        print(f"{min(i + BATCH, len(syms))}/{len(syms)} hisse, {gun_say} gün")
    out = {"aciklama": __doc__.split("\n")[1], "esik": ESIK, "gap": GAP, "uc": UC, "gun": gun_say,
           "tablo": [{"tip": k[0], "likit": k[1], "gap": k[2], "uc": k[3], "n": v[0], "oran": round(v[1] / v[0] * 100, 1)} for k, v in T.items() if v[0] >= 20]}
    json.dump(out, open("docs/tavan_ihtimal.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    for tip in ("tavan", "taban"):
        print(tip, [(r["uc"], r["n"], r["oran"]) for r in out["tablo"] if r["tip"] == tip and r["likit"] and r["gap"] == -1])


if __name__ == "__main__":
    main()
