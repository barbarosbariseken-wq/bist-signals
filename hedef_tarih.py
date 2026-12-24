"""📅 Hedef fiyata tahmini tarih ve bu tarihlerin karnesi.
Hesap: hisse günde tipik ne kadar yol alıyor (ATR'nin yarısı) → hedefe ilk değme süresi (yönsüz yürüyüş). Yarı ihtimalle o tarihe kadar gelir.
Neden momentum hesabın içinde değil: 60 günlük arşivde 59.792 tahminde denendi; son 5 ve 20 günün hızını eklemek tahmini her seferinde KÖTÜLEŞTİRDİ
(hata 0,556 → 0,56–0,75). Momentum sadece bilgi olarak yazılır. Yatırım tavsiyesi değildir."""
import math
from datetime import date, timedelta
from statistics import NormalDist

Z, YOL, UFUK = NormalDist(), 0.5, 60


def is_gunu_ekle(gun, n, tatil=()):
    d = date.fromisoformat(gun)
    while n > 0:
        d += timedelta(days=1)
        n -= d.weekday() < 5 and str(d) not in tatil
    return str(d)


def is_gunu_say(a, b, tatil=()):
    d, e, n = date.fromisoformat(a), date.fromisoformat(b), 0
    while d < e:
        d += timedelta(days=1)
        n += d.weekday() < 5 and str(d) not in tatil
    return n


def tahmin(p, hedef, atrp, bugun, tatil=(), d5=None):
    """p: şu anki fiyat · atrp: günlük ATR %. Hedef yakınsa 'gun' (yarı ihtimalle o güne kadar), uzaksa gun=None ve sadece 20 iş günlük ihtimal."""
    if not (p and hedef and atrp) or hedef <= p:
        return None
    a, s = math.log(hedef / p), YOL * atrp / 100
    ih = lambda t: 2 * (1 - Z.cdf(a / (s * math.sqrt(t))))
    sure = lambda q: max(1, math.ceil((a / (s * Z.inv_cdf(1 - q / 2))) ** 2))
    n, e = sure(.5), sure(.25)
    return {"gun": is_gunu_ekle(bugun, n, tatil) if n <= UFUK else None, "is_gunu": n if n <= UFUK else None, "erken": is_gunu_ekle(bugun, e, tatil) if e <= UFUK else None,
            "iht10": round(ih(10) * 100), "iht20": round(ih(20) * 100), "hiz": None if d5 is None else "yukarı" if d5 > 2 else "aşağı" if d5 < -2 else "yatay"}


def kaydet(L, bugun, sym, p, hedef, T, alis=None):
    """Her (hisse, alış, hedef) için İLK tahmin yazılır, sonradan değiştirilmez. Hedef elle değişirse eskisi 'değişti' olur. True: kayıt değişti."""
    for z in L:
        if z["sym"] == sym and z["alis"] == alis and z["durum"] == "bekliyor":
            if abs(z["hedef"] / hedef - 1) < .002:
                return False
            z["durum"] = "degisti"
    L.append({"sym": sym, "alis": alis, "t0": bugun, "p0": round(p, 4), "hedef": round(hedef, 4), "gun": T["gun"], "n": T["is_gunu"], "iht20": T["iht20"], "durum": "bekliyor"})
    del L[:-300]
    return True


def izle(L, bugun, tepe, tatil=()):
    """tepe(sym) → bugünün en yükseği. Hisse satılsa da tahmin sonuna kadar izlenir. True: kayıt değişti."""
    d = False
    for z in L:
        if z["durum"] != "bekliyor":
            continue
        h = tepe(z["sym"])
        gec = is_gunu_say(z["t0"], bugun, tatil)
        if h and h >= z["hedef"] and (gec > 0 or h > z["p0"]):
            z.update(durum="geldi", gelis=bugun, sure=max(gec, 0)); d = True
        elif gec > UFUK:
            z.update(durum="gelmedi", sure=gec); d = True
    return d


def karne(L, bugun, bas="0", tatil=()):
    """Tahmin tarihi dolmuş ya da hedefi gelmiş kayıtlar. Tarih 'yarı ihtimal' tarihidir: iyi ayarlı bir tahminde yaklaşık yarısı zamanında gelir."""
    X = [z for z in L if z["durum"] != "degisti" and z["t0"] >= bas]
    olc = [z for z in X if z.get("gun") and (z["durum"] == "geldi" or z["gun"] < bugun)]
    vak = [z for z in olc if z["durum"] == "geldi" and z["gelis"] <= z["gun"]]
    d20 = [z for z in X if is_gunu_say(z["t0"], bugun, tatil) >= 20]
    g20 = [z for z in d20 if z["durum"] == "geldi" and z["sure"] <= 20]
    sap = [abs(z["sure"] - z["n"]) for z in olc if z["durum"] == "geldi"]
    return {"n": len(X), "bekleyen": sum(z["durum"] == "bekliyor" for z in X), "olculen": len(olc), "vaktinde": len(vak), "gec": sum(z["durum"] == "geldi" for z in olc) - len(vak),
            "sapma": round(sum(sap) / len(sap), 1) if sap else None, "d20": [len(d20), round(len(g20) / len(d20) * 100), round(sum(z["iht20"] for z in d20) / len(d20))] if d20 else None}


def aylik(hold, ay, bugun, tatil=()):
    """Ayın özeti: kapanan işlemler + hedef tarihlerinin tutarlılığı."""
    T = [t for t in hold.get("islemler", []) if (t.get("satis_tarih") or "")[:7] == ay and t.get("net") is not None]
    kz = [t["net"] for t in T if t["net"] > 0]; ky = [t["net"] for t in T if t["net"] <= 0]
    ort = lambda v: round(sum(v) / len(v), 2) if v else None
    return {"ay": ay, "islem": len(T), "kazanan": len(kz), "ort_kazanc": ort(kz), "ort_kayip": ort(ky),
            "tl": round(sum(t["lot"] * (t["satis"] - t["alis"]) for t in T if t.get("lot") and t.get("alis"))), "hedef": karne([z for z in hold.get("hedef_log", []) if (z.get("gelis") or z.get("gun") or "")[:7] == ay or z["t0"][:7] == ay], bugun, tatil=tatil)}
