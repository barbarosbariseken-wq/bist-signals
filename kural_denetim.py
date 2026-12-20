"""🧑‍⚖️ Haftalık kural denetimi: testten türetilmiş kurallar her hafta yeniden sınanır; tutmayan kendiliğinden kapanır, tutan açılır.
Girdi: docs/uyari_test.json, docs/sr_test.json (bu iş çalışmadan hemen önce yeniden üretilir) + docs/ajanlar.json (GERÇEK sonuçlar:
ajanların canlı işlemlerinde her ÇIK nedeniyle satıştan sonraki 5 günde fiyat ne yaptı?).
Çıktı: docs/kurallar.json → tut_karar.py ve site aynı anahtarlarla okur."""
import json
import os
from datetime import date, timedelta

import numpy as np

OUT = os.path.join("docs", "kurallar.json")


def oku(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return None


def uyari(u, key):
    for t in (u or {}).get("turler", []):
        if t["key"] == key:
            return t
    return None


def karar_cik(t):
    """ÇIK'a yükseltilen uyarı: kalmak ort. ≤ -%0,3 ve t ≤ -2 ise açık; t > -1 olursa kapanır; arada önceki durum korunur."""
    if not t or t.get("n", 0) < 40 or "kal_ort_%" not in t:
        return None
    if t["kal_ort_%"] <= -0.3 and t["t"] <= -2:
        return True
    if t["t"] > -1:
        return False
    return None


def gercek(ajan):
    """Ajanların gerçek çıkışları: satıştan 5 işlem günü sonra fiyat satış fiyatına göre ne oldu? (+ = satmak kötüymüş)"""
    try:
        import yfinance as yf
    except Exception:
        return {}
    isl = [t for a in (ajan or {}).get("ajanlar", {}).values() for t in a.get("islemler", [])]
    sinir = str(date.today() - timedelta(days=120))
    isl = [t for t in isl if t.get("satis_gun", "") >= sinir and str(date.today() - timedelta(days=8)) >= t.get("satis_gun", "")]
    if not isl:
        return {}
    syms = sorted({t["sym"] for t in isl})
    df = yf.download([s + ".IS" for s in syms], period="6mo", interval="1d", group_by="ticker", auto_adjust=True, progress=False, threads=True)
    kat = {"stop": "stop", "sahte kırılım": "sahte_cik", "son 5 günde": "d5_cik", "RSI": "rsi_yakin_cik", "destek": "destek_cik",
           "gün doldu": "sure", "grafik bozuldu": "grafik"}
    out = {}
    for t in isl:
        try:
            c = df[t["sym"] + ".IS"]["Close"].dropna()
            c.index = c.index.tz_localize(None) if c.index.tz is not None else c.index
            sonra = c[c.index > t["satis_gun"]]
            if len(sonra) < 5:
                continue
            r5 = (float(sonra.iloc[4]) / t["satis"] - 1) * 100
        except Exception:
            continue
        k = next((v for kk, v in kat.items() if kk in (t.get("neden") or "")), "diger")
        out.setdefault(k, []).append(r5)
    return {k: {"n": len(v), "satistan_sonra_5g_%": round(float(np.mean(v)), 2)} for k, v in out.items()}


def main():
    eski = oku(OUT) or {}
    K = eski.get("kurallar", {})
    u, sr, aj = oku(os.path.join("docs", "uyari_test.json")), oku(os.path.join("docs", "sr_test.json")), oku(os.path.join("docs", "ajanlar.json"))
    G = gercek(aj)
    tanim = {
        "d5_cik": ("⚠️→🚨 5 günde %4+ düşüşte ÇIK", karar_cik(uyari(u, "hafta_sert")), uyari(u, "hafta_sert")),
        "sahte_cik": ("↩️ sahte kırılımda ÇIK", karar_cik(uyari(u, "sahte")), uyari(u, "sahte")),
        "rsi_yakin_cik": ("🟠→🚨 RSI 40'a yaklaşınca ÇIK", karar_cik(uyari(u, "y_rsi")), uyari(u, "y_rsi")),
    }
    kt = uyari(u, "kar_temiz")   # kâr bölgesi + trend sağlam: kalmak kötü değilse KÂR AL denmez
    kd = None
    if kt and kt.get("t") is not None:
        kd = False if (kt["kal_ort_%"] <= -0.3 and kt["t"] <= -2) else (True if kt["kal_ort_%"] >= 0 else None)
    su = uyari(u, "sure")       # 10 günde hedef gelmedi: satmak mı, sistemle devam mı?
    sd = None
    if su and su.get("t") is not None:
        sd = False if (su["kal_ort_%"] >= 0.3 and su["t"] >= 2) else (True if (su["kal_ort_%"] <= -0.3 and su["t"] <= -2) else None)
    tanim["sure_cik"] = ("⏱ 10 işlem gününde hedef gelmezse ÇIK", sd, su)
    tanim["kar_akilli"] = ("💰 trend sağlamsa KÂR AL deme (kötüleşince de)", kd, kt)
    S = ((sr or {}).get("yukselis_trendi") or {}).get("S_kir")
    dk = None
    if S:
        dk = True if (S["r5_fark"] <= -0.3 and S["r5_t"] <= -2) else (False if S["r5_t"] > -1 else None)
    tanim["destek_cik"] = ("🧱 destek kırılımında ÇIK", dk, S)
    R = ((sr or {}).get("yukselis_trendi") or {}).get("R_ret")
    rk = None
    if R:
        rk = True if (R["r5_fark"] <= -0.3 and R["r5_t"] <= -2) else (False if R["r5_t"] > -1 else None)
    tanim["direnc_dikkat"] = ("🧱 dirence değip dönüşte DİKKAT", rk, R)
    gecmis = eski.get("gecmis", [])
    for key, (ad, yeni, kanit) in tanim.items():
        onceki = K.get(key, {}).get("acik", True)
        acik = onceki if yeni is None else yeni
        # gerçek sonuç: bu kuralla satılanlar sonra belirgin yükseldiyse (en az 15 işlem, +%1'den fazla) kural kapanır
        g = G.get(key)
        if g and g["n"] >= 15 and g["satistan_sonra_5g_%"] > 1.0:
            acik = False
        if acik != onceki:
            gecmis.append({"tarih": str(date.today()), "kural": key, "ad": ad, "acik": acik})
        K[key] = {"ad": ad, "acik": bool(acik), "test": kanit, "gercek": g}
    out = {"guncel": str(date.today()), "kurallar": K, "gercek_cikislar": G, "gecmis": gecmis[-50:]}
    json.dump(out, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: (v["ad"], v["acik"]) for k, v in K.items()}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
