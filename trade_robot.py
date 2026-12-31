"""Trade robotu (arkadaş hesapları için): sadece herkese açık, ~15 dk gecikmeli veriyle seans içinde sanal al-sat yapar.
Site sahibinin portföyünü, listesini ya da Vur-Kaç kaydını OKUMAZ; girdisi docs/data.json (akşam adayları) ve docs/gunici.json.
- Alış: akşam adaylarından biri 10:15–17:00 arası planlanan fiyata yakınsa (-%2 ile +%1,5) ve tavanda değilse. En çok 4 hisse, günde 2 yeni.
- Lot: stop çalışırsa paranın %1'i kaybedilecek kadar; tek hisseye en çok paranın 1/4'ü.
- Satış: stop · hedef · 5. işlem gününün sonu. Kâr, riskin 1 katını geçtiyse ertesi gün stop alış fiyatına çıkar.
- Aynı gün hem stop hem hedef görüldüyse stop sayılır. Alış günü yalnızca son fiyata bakılır (en düşük alıştan önce olmuş olabilir). Masraf %0,2 + %0,2.
Simülasyondur, yatırım tavsiyesi değildir. Kullanım: site_gunici.py'den sonra `python trade_robot.py` -> docs/trade_robot.json"""
import json
import os
from datetime import date

FILE = os.path.join("docs", "trade_robot.json")
BAS, MAX_POZ, GUNLUK, RISK, PAY, MASRAF, SURE = 100_000.0, 4, 2, .01, .25, .002, 5
AL_SAAT, SON_SAAT = ("10:15", "17:00"), "17:15"
UST, ALT = 1.015, .98                      # planlanan fiyata göre alış aralığı


def lot_hesap(para, nakit, p, stop):
    return int(max(0, min(para * RISK / (p - stop), para * PAY / p, nakit / (p * (1 + MASRAF))))) if p > stop > 0 else 0


def sat(st, z, p, gun, saat, neden):
    gelir, gider = z["lot"] * p * (1 - MASRAF), z["lot"] * z["g"] * (1 + MASRAF)
    st["nakit"] = round(st["nakit"] + gelir, 2)
    st["islem"].append({"s": z["s"], "lot": z["lot"], "g": z["g"], "a": z["a"], "c": round(p, 2), "b": gun, "saat": saat,
                        "tl": round(gelir - gider), "net": round((gelir / gider - 1) * 100, 2), "neden": neden})


def adim(st, adaylar, gi):
    """Bir ölçüm (30 dk'da bir). st yerinde değişir."""
    F, gun = gi.get("hisseler") or {}, gi["gun"]
    yeni_gun = st.get("gun") != gun
    kalan = []
    for z in st["acik"]:
        q = F.get(z["s"])
        if not q:
            kalan.append(z)
            continue
        if yeni_gun:
            ara = (date.fromisoformat(gun) - date.fromisoformat(z["son_gun"])).days
            if ara <= 4 and q["o"] < z["son"] * .85:            # BIST'te bir günde %10'dan çok düşemez: bölünme/bedelsiz
                k = z["son"] / q["o"]
                z["lot"] = int(z["lot"] * k)
                for a in ("g", "stop", "hedef", "tepe", "risk"):
                    z[a] = round(z[a] / k, 4)
            if z["tepe"] - z["g"] >= z["risk"] and z["stop"] < z["g"]:
                z["stop"] = z["g"]
        if z["son_gun"] != gun:
            z["gun"] += 1
            z["son_gun"] = gun
        ilk = z["a"] == gun
        lo, hi, ac = (q["c"], q["c"], q["c"]) if ilk else (q["l"], q["h"], q["o"])
        z["son"], z["tepe"] = q["c"], max(z["tepe"], hi)
        if lo <= z["stop"]:
            sat(st, z, min(z["stop"], ac), gun, q["son"], "stop")
        elif hi >= z["hedef"]:
            sat(st, z, max(z["hedef"], ac), gun, q["son"], "hedef")
        elif z["gun"] >= SURE and q["son"] >= SON_SAAT:
            sat(st, z, q["c"], gun, q["son"], "süre")
        else:
            kalan.append(z)
    st["acik"] = kalan
    st["gun"] = gun

    para = st["nakit"] + sum(z["lot"] * z["son"] for z in st["acik"])
    elde, bugun = {z["s"] for z in st["acik"]}, sum(z["a"] == gun for z in st["acik"]) + sum(t["a"] == gun for t in st["islem"])
    satilan = {t["s"] for t in st["islem"] if (date.fromisoformat(gun) - date.fromisoformat(t["b"])).days < 5}
    liste = []
    for a in adaylar:
        q, stop, hedef = F.get(a["s"]), a.get("stop"), a.get("hedef")
        if not q or not stop or not hedef or a["s"] in elde or a["s"] in satilan or not stop < a["p"] < hedef:
            continue
        p = q["c"]
        durum = ("kacti" if p > a["p"] * UST else "bozuldu" if p <= stop or p < a["p"] * ALT else "tavan" if q["chg"] >= 9
                 else "uygun" if AL_SAAT[0] <= q["son"] <= AL_SAAT[1] else "bekle")
        if durum == "uygun" and len(st["acik"]) < MAX_POZ and bugun < GUNLUK:
            lot = lot_hesap(para, st["nakit"], p, stop)
            if lot:
                st["nakit"] = round(st["nakit"] - lot * p * (1 + MASRAF), 2)
                st["acik"].append({"s": a["s"], "lot": lot, "g": p, "a": gun, "saat": q["son"], "stop": round(stop, 2), "hedef": round(hedef, 2),
                                   "risk": round(p - stop, 4), "tepe": p, "son": p, "gun": 1, "son_gun": gun, "neden": (a.get("why") or [])[:2]})
                bugun += 1
                continue
        liste.append({"s": a["s"], "p": p, "alt": round(max(stop, a["p"] * ALT), 2), "ust": round(a["p"] * UST, 2), "stop": round(stop, 2),
                      "hedef": round(hedef, 2), "durum": durum, "neden": (a.get("why") or [])[:2]})
    st["aday"] = liste[:8]
    st["deger"] = round(st["nakit"] + sum(z["lot"] * z["son"] for z in st["acik"]))
    st["egri"] = ([e for e in st["egri"] if e[0] != gun] + [[gun, st["deger"]]])[-250:]
    st["islem"] = st["islem"][-300:]
    return st


def oku(yol):
    try:
        with open(yol, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def run():
    d, gi, st = oku(os.path.join("docs", "data.json")), oku(os.path.join("docs", "gunici.json")), oku(FILE)
    if not d.get("adaylar") or not gi.get("hisseler"):
        print("trade robotu: veri yok")
        return
    if st and gi["zaman"] <= st["zaman"]:
        print("trade robotu: yeni fiyat yok")
        return
    if os.path.exists(FILE) and not st:
        raise SystemExit("trade robotu: kayıt okunamadı, üstüne yazılmadı")
    st = st or {"basla": gi["gun"], "nakit": BAS, "acik": [], "islem": [], "egri": []}
    # bu akşamın listesi (referans günü = bugün) yarın içindir: bugün onunla alış yapılmaz
    adim(st, d["adaylar"] if d.get("referans_gun", "") < gi["gun"] else [], gi)
    st["zaman"] = gi["zaman"]
    with open(FILE + ".y", "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(FILE + ".y", FILE)
    print(f"trade robotu {gi['zaman']}: {st['deger']:,} TL, elde {[z['s'] for z in st['acik']]}, satılan {len(st['islem'])}")


if __name__ == "__main__":
    run()
