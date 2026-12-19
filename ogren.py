"""Kendini geliştiren katman: her hafta Kanıt testinin hafta hafta sonuçlarına bakar, hangi listenin SON DÖNEMDE ve
UZUN DÖNEMDE tutarlı çalıştığını ölçer ve sitenin önerilerini buna göre ayarlar.
- Ölçü: listedeki hisselerin, aynı dönemde tüm likit hisselerin ortalamasına göre fazla getirisi (4 haftalık tutuş).
- Son 12 hafta ve tüm yıl ayrı ölçülür; az veride skor sıfıra doğru çekilir (şansa kanmamak için).
- Sadece önceden tanımlı listeler arasında seçim yapar; yeni kural uydurmaz. Her kararı ve değişikliği kaydeder.
Çıktı: docs/ogren.json. site_uret.py geçiş adaylarını bu dosyadaki 'güvenilen' listelerden seçer."""
import json
import math
import os
from datetime import date

KANIT = os.path.join("docs", "kanit.json")
OUT = os.path.join("docs", "ogren.json")
BUY_LISTS = ["al", "tavan", "trade", "tir", "yatay", "kalkis", "hf", "trader", "mom", "dip", "tut"]
AVOID_LISTS = ["risk", "dus"]          # bunlarda listedekilerin KÖTÜ gitmesi istenen sonuçtur
RECENT = 12
SHRINK = 8


def stats(xs):
    xs = [x for x in xs if x is not None]
    n = len(xs)
    if n == 0:
        return 0.0, None, 0
    m = sum(xs) / n
    if n < 3:
        return m, None, n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return m, (m / (sd / math.sqrt(n)) if sd else None), n


def main():
    with open(KANIT, encoding="utf-8") as f:
        k = json.load(f)
    prev = {}
    if os.path.exists(OUT):
        with open(OUT, encoding="utf-8") as f:
            prev = json.load(f)
    rows = []
    for key, v in k["listeler"].items():
        seri = v.get("seri") or []
        if not seri:
            continue
        ex4 = [x[2] for x in seri]
        ex1 = [x[1] for x in seri]
        m_all, t_all, n_all = stats(ex4)
        m_rec, t_rec, n_rec = stats(ex4[-RECENT:])
        m1_rec, _, _ = stats(ex1[-RECENT:])
        sign = -1 if key in AVOID_LISTS else 1
        sh = lambda m, n: m * n / (n + SHRINK)
        score = sign * (0.6 * sh(m_rec, n_rec) + 0.4 * sh(m_all, n_all))
        if key in AVOID_LISTS:
            durum = "kaçın (çalışıyor)" if score > 0.3 else "kaçın (zayıf)"
        elif score > 0.5 and sign * m_rec > 0 and sign * m_all > 0:
            durum = "güvenilir"
        elif score < -0.3:
            durum = "şu an çalışmıyor"
        else:
            durum = "belirsiz"
        rows.append({"key": key, "ad": v["ad"], "skor": round(score, 2), "durum": durum,
                     "son12": round(m_rec, 2), "son12_t": None if t_rec is None else round(t_rec, 2), "son12_1h": round(m1_rec, 2),
                     "tum": round(m_all, 2), "tum_t": None if t_all is None else round(t_all, 2), "hafta": n_all})
    rows.sort(key=lambda r: -r["skor"])
    trusted = [r["key"] for r in rows if r["key"] in BUY_LISTS and r["durum"] == "güvenilir"][:3]
    today = str(date.today())
    log = prev.get("gecmis", [])
    old = prev.get("guvenilen")
    if old != trusted:
        eklenen = [x for x in trusted if x not in (old or [])]
        cikan = [x for x in (old or []) if x not in trusted]
        log.append({"tarih": today, "guvenilen": trusted, "eklenen": eklenen, "cikan": cikan})
    out = {"tarih": today, "kanit_son": k.get("son"), "guvenilen": trusted, "siralama": rows, "gecmis": log[-30:]}
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print("güvenilen:", trusted)
    for r in rows:
        print(f"  {r['ad']:32} skor {r['skor']:+.2f}  {r['durum']:18} son12 {r['son12']:+.2f}  tüm {r['tum']:+.2f}")


if __name__ == "__main__":
    main()
