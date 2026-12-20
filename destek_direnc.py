"""🧱 Destek / direnç ajanı: günlük mumlardan seviyeleri hesaplar (ileriye bakmadan).

Yöntem (teknik analizcilerin klasik yolu, sayıya dökülmüş hali):
  • Dönüş noktaları: her iki yanındaki 3 mumdan yüksek tepe (direnç adayı) / alçak dip (destek adayı), son ~6 ay.
  • Yakın seviyeler birleştirilir (günlük ortalama hareketin 0,6 katı içinde) → bölge; kaç kez test edildiği = gücü.
  • 52 haftalık zirve ayrıca direnç sayılır.
  • Fiyatın üstündeki en yakın bölge = direnç, altındaki en yakın bölge = destek.
Bir dönüş noktası, sağındaki 3 mum oluşmadan kesinleşmez; bu yüzden seviyeler sadece geçmiş veriyle hesaplanır."""
import numpy as np

K = 3            # dönüş noktası için iki yanda kaç mum
GERI = 130       # kaç gün geriye bakılır (~6 ay)
BIRLES = 0.6     # bölge genişliği: ATR'nin bu katı


def atr_pct(h, l, c, n=14):
    tr = np.maximum(h[1:] - l[1:], np.maximum(np.abs(h[1:] - c[:-1]), np.abs(l[1:] - c[:-1])))
    if len(tr) < n:
        return None
    return float(np.mean(tr[-n:]) / c[-1] * 100)


def seviyeler(h, l, c):
    """h, l, c: numpy dizileri (eskiden yeniye, BUGÜNE KADAR — bugünün mumu dahil olabilir). Dönen: {direnc:[...], destek:[...]}.
    Her seviye: {fiyat, guc (test sayısı), son (kaç gün önce), tur}."""
    n = len(c)
    if n < 40:
        return {"direnc": [], "destek": [], "atrp": None}
    a = atr_pct(h, l, c) or 2.0
    bas = max(0, n - GERI)
    tepe, dip = [], []
    for i in range(max(bas, K), n - K):
        if h[i] == h[i - K:i + K + 1].max():
            tepe.append((h[i], n - 1 - i))
        if l[i] == l[i - K:i + K + 1].min():
            dip.append((l[i], n - 1 - i))
    p = c[-1]
    tol = p * a / 100 * BIRLES

    def kumele(noktalar, tur):
        noktalar = sorted(noktalar)
        out = []
        for f, yas in noktalar:
            if out and abs(f - out[-1]["_ort"]) <= tol:
                b = out[-1]
                b["_f"].append(f); b["_ort"] = float(np.mean(b["_f"])); b["son"] = min(b["son"], yas)
            else:
                out.append({"_f": [f], "_ort": float(f), "son": yas})
        return [{"fiyat": round(b["_ort"], 4), "guc": len(b["_f"]), "son": b["son"], "tur": tur} for b in out]

    hepsi = kumele(tepe + dip, "donus")
    # 52 haftalık zirve
    z = float(h[max(0, n - 250):].max())
    direnc = sorted([x for x in hepsi if x["fiyat"] > p], key=lambda x: x["fiyat"])
    destek = sorted([x for x in hepsi if x["fiyat"] < p], key=lambda x: -x["fiyat"])
    if z > p and not any(abs(x["fiyat"] - z) <= tol for x in direnc):
        zi = int(np.argmax(h[max(0, n - 250):])) + max(0, n - 250)
        direnc.append({"fiyat": round(z, 4), "guc": 1, "son": n - 1 - zi, "tur": "52h_zirve"})
        direnc.sort(key=lambda x: x["fiyat"])
    return {"direnc": direnc[:3], "destek": destek[:3], "atrp": round(a, 2)}


def ozet(h, l, c):
    """En yakın destek/direnç ve fiyatın onlara uzaklığı (ATR cinsinden)."""
    sv = seviyeler(h, l, c)
    p, a = c[-1], sv["atrp"] or 2.0
    R = sv["direnc"][0] if sv["direnc"] else None
    S = sv["destek"][0] if sv["destek"] else None
    return {**sv, "R": R, "S": S,
            "R_uzak_atr": None if not R else round(float((R["fiyat"] / p - 1) * 100 / a), 2),
            "S_uzak_atr": None if not S else round(float((1 - S["fiyat"] / p) * 100 / a), 2)}
