"""📒 Öneri takibi ve kendi kendine öğrenme: sitenin her gün önerdiği hisseler (Alternatifler kutusundaki ilk 5) kaydedilir,
5 işlem günü sonra ne yaptıkları ölçülür: "bu hafta önerilerin 5'ten 3'ü iyi gitti" gibi.
Yeterli kayıt birikince (en az 60 değerlendirilmiş öneri) iyi gidenlerle kötü gidenlerin öneri anındaki özellikleri karşılaştırılır;
fark yaratan özelliklerle bir düzeltme puanı öğrenilir ve ESKİ kayıtlarla öğrenilip YENİ kayıtlarda sınanır. Sadece sınamada
sıralamayı gerçekten iyileştirirse açılır (aktif) ve Alternatifler sırası buna göre değişir. Her gün kendini yeniden hesaplar.
Çıktı: docs/oneri_takip.json. Bist-site iş akışında site_uret.py'den sonra çalışır."""
import json
import os
from datetime import date

import numpy as np

DOSYA = os.path.join("docs", "oneri_takip.json")
N_GUN = 5
MASRAF = 0.4
MIN_OGREN = 60
OZ = {"puan": "⭐ alınabilirlik", "d5": "son 1 hafta %", "d20": "son 1 ay %", "rsi": "RSI", "e20_m": "20g ortalamaya uzaklık %",
      "atrp": "günlük hareket %", "hr": "hacim oranı (5g/20g)", "pos": "52 haftalık aralıktaki yeri", "cik_risk": "ÇIK riski %"}


def is_gunu(a, b):
    return int(np.busday_count(a, b))


def ozellik(s, a):
    return {"puan": a.get("alinabilirlik"), "d5": s.get("d5"), "d20": s.get("d20"), "rsi": s.get("rsi"),
            "e20_m": (s["p"] / s["e20"] - 1) * 100 if s.get("e20") else None, "atrp": s.get("atrp"), "hr": s.get("hr"),
            "pos": s.get("pos"), "cik_risk": a.get("cik_risk")}


def main():
    data = json.load(open(os.path.join("docs", "data.json"), encoding="utf-8"))
    gun = data["referans_gun"]
    by = {x["s"]: x for x in data["stocks"]}
    try:
        T = json.load(open(DOSYA, encoding="utf-8"))
    except Exception:
        T = {"kayit": []}
    K = T["kayit"]
    # 1) bugünün önerileri iki grup: "ajan" = testi geçen ajanların seçimi (Alternatifler 1. bölüm), "puan" = ⭐ ilk 5 (yedek liste)
    #    (aynı hisse aynı grupta 5 gün içinde tekrar önerildiyse yeni kayıt açılmaz)
    ajan_sec = []
    try:
        lab = {r["key"]: r for r in json.load(open(os.path.join("docs", "strateji_lab.json"), encoding="utf-8")).get("stratejiler", [])}
        aj = json.load(open(os.path.join("docs", "ajanlar.json"), encoding="utf-8")).get("ajanlar", {})
        for k_, a_ in aj.items():
            if (lab.get(k_) or {}).get("canli"):
                for sy in [x["sym"] for x in a_.get("pozlar", [])] + [x["sym"] for x in a_.get("bekleyen", [])]:
                    if sy not in ajan_sec:
                        ajan_sec.append(sy)
    except Exception as e:
        print("ajan seçimi okunamadı:", repr(e))
    gruplar = [("ajan", [{"s": sy} for sy in ajan_sec[:5]]), ("puan", data.get("adaylar", [])[:5])]
    for grup, liste in gruplar:
        for sira, a in enumerate(liste, 1):
            s = by.get(a["s"])
            if not s or any(k["s"] == a["s"] and k.get("grup", "puan") == grup and is_gunu(k["gun"], gun) < N_GUN for k in K):
                continue
            if grup == "ajan":
                a = {"s": a["s"], "alinabilirlik": (s.get("buy") or {}).get("sc"), "cik_risk": s.get("cik_risk")}
            K.append({"s": a["s"], "gun": gun, "p": s["p"], "sira": sira, "grup": grup, "oz": ozellik(s, a)})
    # 2) 5 işlem günü dolanları değerlendir (sitenin kapanış serisinden)
    for k in K:
        if k.get("r5") is not None:
            continue
        yas = is_gunu(k["gun"], gun)
        s = by.get(k["s"])
        if yas < N_GUN or not s:
            continue
        sp = [x for x in (s.get("spark") or []) if x]
        geri = yas - N_GUN                                   # T+5 kapanışı serinin sonundan kaç gün önce
        if geri < len(sp):
            k["r5"] = round((sp[-1 - geri] / k["p"] - 1) * 100 - MASRAF, 2)
            # piyasa: aynı 5 günde tüm hisselerin ortalaması — "iyi gitti" = piyasayı yendi (düşen bir haftada her şey kötü görünmesin)
            pr = []
            for x in data["stocks"]:
                q = [v for v in (x.get("spark") or []) if v]
                if len(q) > geri + N_GUN:
                    pr.append(q[-1 - geri] / q[-1 - geri - N_GUN] - 1)
            if pr:
                k["piyasa"] = round(float(np.median(pr)) * 100, 2)
    K[:] = K[-1500:]
    deg = [k for k in K if k.get("r5") is not None]
    # 3) karne (grup grup): "iyi" = 5 günde kâr VE piyasayı (tüm hisselerin medyanı) yendi
    iyi = lambda k: k["r5"] > 0 and k["r5"] + MASRAF > (k.get("piyasa") if k.get("piyasa") is not None else -1e9)

    def karne(rows):
        return {"n": len(rows), "iyi": sum(1 for k in rows if iyi(k)),
                "ort": round(float(np.mean([k["r5"] for k in rows])), 2) if rows else None,
                "piyasa": round(float(np.mean([k["piyasa"] for k in rows if k.get("piyasa") is not None])), 2) if any(k.get("piyasa") is not None for k in rows) else None}
    son = [k for k in deg if is_gunu(k["gun"], gun) < N_GUN * 2]
    T["hafta"] = dict(karne([k for k in son if k.get("grup", "puan") == "puan"]),
                      liste=[{"s": k["s"], "gun": k["gun"], "r5": k["r5"], "grup": k.get("grup", "puan")} for k in son][-10:])
    T["toplam"] = karne([k for k in deg if k.get("grup", "puan") == "puan"])
    T["gruplar"] = {g: {"hafta": karne([k for k in son if k.get("grup", "puan") == g]), "toplam": karne([k for k in deg if k.get("grup", "puan") == g])}
                    for g in ("ajan", "puan")}
    # canlı sonuçlar testi yalanlarsa sıralama yer değiştirir: her iki grupta en az 40 sonuç ve yedek liste piyasaya göre
    # %0,5'ten fazla daha iyiyse "önce bunlara bak" bölümü ⭐ listesi olur (site bunu okur)
    def fazla(g):
        rows = [k for k in deg if k.get("grup", "puan") == g and k.get("piyasa") is not None]
        return (len(rows), float(np.mean([k["r5"] + MASRAF - k["piyasa"] for k in rows])) if rows else None)
    na, fa = fazla("ajan"); npu, fp = fazla("puan")
    T["oncelik"] = "puan" if (na >= 40 and npu >= 40 and fp - fa > 0.5) else "ajan"
    T["canli_fazla"] = {"ajan": None if fa is None else round(fa, 2), "puan": None if fp is None else round(fp, 2), "n_ajan": na, "n_puan": npu}
    deg = [k for k in deg if k.get("grup", "puan") == "puan"]      # ⭐ sıralamasını düzelten öğrenme sadece puan grubunda
    # 4) öğren: iyi giden vs kötü giden önerilerin ortak özellikleri; eski kayıtlarla öğren, yeni kayıtlarda sına
    og = {"aktif": False, "n": len(deg), "gerekli": MIN_OGREN}
    if len(deg) >= MIN_OGREN:
        deg.sort(key=lambda k: k["gun"])
        kes = int(len(deg) * 0.7)
        tr, te = deg[:kes], deg[kes:]

        def matris(rows, ort=None, sd=None):
            X = np.array([[r["oz"].get(f) if r["oz"].get(f) is not None else np.nan for f in OZ] for r in rows], dtype=float)
            if ort is None:
                ort, sd = np.nanmean(X, 0), np.nanstd(X, 0) + 1e-9
            Z = np.nan_to_num((X - ort) / sd)
            return Z, ort, sd
        Ztr, ort, sd = matris(tr)
        y = np.array([iyi(r) for r in tr])
        w = np.array([(Ztr[y, j].mean() - Ztr[~y, j].mean()) if y.any() and (~y).any() else 0 for j in range(len(OZ))])
        w[np.abs(w) < 0.2] = 0                              # küçük farklar gürültü sayılır
        Zte, _, _ = matris(te, ort, sd)
        adj = Zte @ w
        r = np.array([k["r5"] for k in te])
        # sınama: düzeltmenin üst yarısı alt yarısından iyi mi, ve orijinal sıraya (⭐) göre daha mı iyi ayırıyor?
        ust = r[adj >= np.median(adj)].mean() - r[adj < np.median(adj)].mean() if len(te) >= 10 else 0
        p0 = np.array([k["oz"].get("puan") or 0 for k in te])
        ust0 = r[p0 >= np.median(p0)].mean() - r[p0 < np.median(p0)].mean() if len(te) >= 10 else 0
        og.update({"agirlik": {f: round(float(v), 3) for f, v in zip(OZ, w) if v}, "ort": [round(float(x), 4) for x in ort],
                   "sd": [round(float(x), 4) for x in sd], "oz": list(OZ), "sinama_fark": round(float(ust), 2), "puan_fark": round(float(ust0), 2),
                   "aktif": bool(ust > 0.5 and ust > ust0 and np.any(w)),
                   "ortak": [{"oz": OZ[f], "yon": "yüksek" if v > 0 else "düşük", "guc": round(abs(float(v)), 2)} for f, v in
                             sorted(zip(OZ, w), key=lambda x: -abs(x[1])) if v][:5]})
    T["ogrenme"] = og
    T["guncel"] = str(date.today())
    json.dump(T, open(DOSYA, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("öneri kaydı:", len(K), "değerlendirilen:", len(deg), "hafta:", T["hafta"]["iyi"], "/", T["hafta"]["n"], "öğrenme:", og.get("aktif"))


if __name__ == "__main__":
    main()
