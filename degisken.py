"""🧪 Değişken karnesi: sitedeki HER hisse değişkeni her akşam kaydedilir, sonraki günlerde ne olduğu ölçülür.
kayit : docs/data.json'daki tüm hisselerin sayısal değişkenleri (puan, RSI, 5/20 gün, oynaklık, hacim, risk, konum…) ve liste
        üyelikleri (⭐ Al, Trader, Tut, Tavan serisi, Yükselişe geçen, Dipten kalkış, Düşüşte…) → docs/degisken/gun/GUN.json
analiz: biriken günlerden: sayısal değişkenler için 5 dilim (o günün içinde sıralı) × sonraki 1/5/10 gün piyasa ortancasına göre getiri;
        listeler için listede olan vs olmayan. Tutarlılık: haftadan haftaya aynı yönde mi. → docs/degisken.json
Fiyatlar herkese açık günlük kapanışlardır (canlı lisanslı veri değil)."""
import glob
import json
import os
import sys

import numpy as np

KLASOR = "docs/degisken/gun"
SAYISAL = ["d1", "d5", "d20", "rsi", "rsi5", "atrp", "hacim", "hr", "pos", "cik_risk", "mom", "momv", "dd", "tavanN", "tavanPct"]
LISTE = {"buy": "⭐ Al (puan)", "al": "Al listesi", "trader": "Trader", "tut": "Tut listesi", "tir": "Yükselişe geçenler", "kalkis": "Dipten kalkış",
         "yatay": "Dipte yatay", "dus": "Düşüşte", "dip": "Dip", "hf_pick": "Haftalık yükselebilecekler", "trade": "Gün içi trade", "liste": "📋 Düşük dolaşım", "netnet": "💎 Net-net (Graham)", "deger_iyi": "💎 Değer puanı ≥40"}


def kayit():
    d = json.load(open("docs/data.json", encoding="utf-8"))
    gun = d["referans_gun"]
    os.makedirs(KLASOR, exist_ok=True)
    try:
        BL = {z["s"] for z in json.load(open("docs/benim_liste.json", encoding="utf-8"))["liste"]}
    except Exception:
        BL = set()
    try:
        TM = {z["s"]: z for z in json.load(open("docs/temel.json", encoding="utf-8"))["hisseler"]}
    except Exception:
        TM = {}
    rows = []
    for x in d["stocks"]:
        t_ = TM.get(x["s"]) or {}
        x = dict(x, liste=x["s"] in BL, netnet=bool(t_.get("netnet") is not None and t_["netnet"] <= 0.67), deger_iyi=(t_.get("deger_puan") or 0) >= 40)
        r = {"s": x["s"], "p": x.get("p")}
        for k in SAYISAL:
            v = x.get(k)
            r[k] = round(float(v), 4) if isinstance(v, (int, float)) and v == v else None
        if isinstance(x.get("buy"), dict):
            r["puan"] = x["buy"].get("sc")
        if isinstance(x.get("risk"), dict):
            r["risk_puan"] = x["risk"].get("score")
        for k in LISTE:
            r["L_" + k] = bool(x.get(k))
        sr = x.get("sr") or {}
        if isinstance(sr, dict) and sr.get("R") and x.get("p"):
            r["direnc_uzak"] = round((sr["R"]["f"] / x["p"] - 1) * 100, 2)
        if isinstance(sr, dict) and sr.get("S") and x.get("p"):
            r["destek_uzak"] = round((x["p"] / sr["S"]["f"] - 1) * 100, 2)
        rows.append(r)
    json.dump({"gun": gun, "rows": rows}, open(os.path.join(KLASOR, gun + ".json"), "w"), separators=(",", ":"))
    print("kayıt:", gun, len(rows))


def analiz():
    F = sorted(glob.glob(os.path.join(KLASOR, "*.json")))
    G = [json.load(open(f)) for f in F]
    if len(G) < 3:
        json.dump({"gun_sayisi": len(G), "not": "en az 3 gün gerekli"}, open("docs/degisken.json", "w"))
        print("yeterli gün yok:", len(G)); return
    P = [{r["s"]: r["p"] for r in g["rows"] if r.get("p")} for g in G]
    out = {"gun_sayisi": len(G), "ilk": G[0]["gun"], "son": G[-1]["gun"], "sayisal": {}, "liste": {}}
    for ufuk in (1, 5, 10):
        for i, g in enumerate(G):
            if i + ufuk >= len(G):
                break
            ret = {s: (P[i + ufuk].get(s, 0) / p - 1) * 100 for s, p in P[i].items() if p and P[i + ufuk].get(s)}
            if not ret:
                continue
            med = float(np.median(list(ret.values())))
            ex = {s: v - med for s, v in ret.items()}
            rows = [r for r in g["rows"] if r["s"] in ex]
            hafta = g["gun"][:8] + ("1" if int(g["gun"][8:]) <= 15 else "2")      # yarım ay dilimi (tutarlılık için)
            for k in SAYISAL + ["puan", "risk_puan", "direnc_uzak", "destek_uzak"]:
                v = [(r[k], ex[r["s"]]) for r in rows if r.get(k) is not None]
                if len(v) < 50:
                    continue
                v.sort()
                n5 = len(v) // 5
                dil = [float(np.mean([e for _, e in v[j * n5:(j + 1) * n5]])) for j in range(5)]
                z = out["sayisal"].setdefault(k, {}).setdefault(str(ufuk), {"dilim": [[] for _ in range(5)], "fark_donem": {}})
                for j in range(5):
                    z["dilim"][j].append(dil[j])
                z["fark_donem"].setdefault(hafta, []).append(dil[4] - dil[0])
            for k in LISTE:
                ic = [ex[r["s"]] for r in rows if r.get("L_" + k)]
                dis = [ex[r["s"]] for r in rows if not r.get("L_" + k)]
                if len(ic) < 3 or len(dis) < 3:
                    continue
                z = out["liste"].setdefault(k, {}).setdefault(str(ufuk), {"ic": [], "dis": [], "isabet": [], "fark_donem": {}})
                z["ic"] += ic; z["dis"].append(float(np.mean(dis)))
                z["isabet"] += [e > 0 for e in ic]
                z["fark_donem"].setdefault(hafta, []).append(float(np.mean(ic)) - float(np.mean(dis)))
    # özet
    for k, U in out["sayisal"].items():
        for u, z in U.items():
            fd = [np.mean(v) for v in z["fark_donem"].values()]
            U[u] = {"dilim": [round(float(np.mean(d)), 2) for d in z["dilim"]], "gun": len(z["dilim"][0]),
                    "ust_eksi_alt": round(float(np.mean([z_ for d in z["fark_donem"].values() for z_ in d])), 2),
                    "tutarlilik_%": round(float(np.mean([f > 0 for f in fd]) * 100), 0) if fd else None, "donem": len(fd)}
    for k, U in out["liste"].items():
        for u, z in U.items():
            fd = [np.mean(v) for v in z["fark_donem"].values()]
            U[u] = {"ad": LISTE[k], "n": len(z["ic"]), "ort": round(float(np.mean(z["ic"])), 2), "isabet_%": round(float(np.mean(z["isabet"]) * 100), 1),
                    "fark": round(float(np.mean(z["ic"]) - np.mean(z["dis"])), 2), "tutarlilik_%": round(float(np.mean([f > 0 for f in fd]) * 100), 0) if fd else None, "donem": len(fd)}
    json.dump(out, open("docs/degisken.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("analiz:", out["gun_sayisi"], "gün")


if __name__ == "__main__":
    (kayit if (sys.argv[1:] or ["kayit"])[0] == "kayit" else analiz)()
