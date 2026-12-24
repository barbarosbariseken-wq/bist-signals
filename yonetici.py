"""🎛 Yönetici ajan: her akşam bütün sanal robotların GERÇEK (canlı sanal) işlemlerine karne verir, parayı kanıta göre dağıtır.
Kanıt şartı: en az 30 kapanan işlem + en az 20 işlem günü + ortalaması masraf sonrası artı + rastgele alım robotundan iyi (t ≥ 2) + işlemlerin iki yarısında da artı.
Rastgeleden belirgin kötü olan (n ≥ 30, t ≤ −2) DURDUR alır. Aradakiler 'ölçülüyor': az işlemle iyi görünen robota para verilmez, çünkü o şans olabilir.
Güç sepeti ayrıca Bozucu ajanın 5 yıllık sınavına bağlıdır. Kararlar docs/yonetici.json'a gerekçesiyle yazılır. Yatırım tavsiyesi değildir."""
import json
import math
import os
from datetime import date

OUT = os.path.join("docs", "yonetici.json")
MIN_N, MIN_GUN = 30, 20


def oku(ad, bos=None):
    try:
        return json.load(open(os.path.join("docs", ad), encoding="utf-8"))
    except Exception:
        return bos if bos is not None else {}


def ist(v):
    n = len(v); o = sum(v) / n if n else 0.0; s = math.sqrt(sum((x - o) ** 2 for x in v) / (n - 1)) if n > 1 else 0.0
    return n, o, s


def karar(net, rast, gun):
    """net: robotun kapanan işlemleri (%), rast: rastgele robotunkiler, gun: kaç işlem günüdür çalışıyor → (karar, neden, t)"""
    n, o, s = ist(net); m, r, q = ist(rast)
    t = (o - r) / math.sqrt(s * s / n + q * q / m + 1e-9) if n > 1 and m > 1 else None
    if n < MIN_N or gun < MIN_GUN:
        return "olculuyor", f"{n}/{MIN_N} işlem, {gun}/{MIN_GUN} gün: karar için erken", t
    if m < 10:
        return "olculuyor", "rastgele robotun işlemi az, kıyaslanamıyor", t
    y = n // 2; a, b = ist(net[:y])[1], ist(net[y:])[1]
    if t is not None and t <= -2:
        return "durdur", f"rastgele alımdan işlem başına {r - o:.1f} puan kötü", t
    if o > 0 and t >= 2 and a > 0 and b > 0:
        return "kanitli", f"rastgele alımdan {o - r:.1f} puan iyi, iki yarıda da artıda", t
    return "olculuyor", ("artıda ama rastgeleyi geçtiği kesin değil" if o > 0 else "ortalaması ekside, rastgeleden farkı belirsiz"), t


def topla():
    """[(anahtar, ad, tür, [net...], değer %, başlangıç günü sayısı)]"""
    out = []
    A = oku("ajanlar.json").get("ajanlar", {})
    for k, v in A.items():
        e = v.get("egri") or []
        out.append((f"ajan:{k}", v.get("ad", k), "haftalık strateji", [z["net"] for z in v.get("islemler", []) if z.get("net") is not None], round((e[-1][1] / 1000 - 100), 2) if e else 0.0, len(e)))
    S = oku("sanal.json"); G = S.get("gun_sayisi") or 0; st = (S.get("_state") or {})
    for k, v in (S.get("ozet") or {}).items():
        net = [z["net"] for z in ((st.get("s") or {}).get(k) or {}).get("closed") or v.get("son_kapanan", []) if z.get("net") is not None]
        out.append((f"liste:{k}", v["ad"], "site listesi", net, None, G))
    R = oku("site_robot.json"); T = (R.get("_state") or {}).get("islemler") or R.get("son_islemler") or []
    if R:
        out.append(("robot", "🧑‍💼 Site robotu", "haftalık seçim", [z["net"] for z in T if z.get("net") is not None], R.get("getiri"), len(R.get("egri") or [])))
    return out


def main():
    J, bugun = oku("yonetici.json"), str(date.today()); L = topla(); rast = next((x[3] for x in L if x[0] == "liste:rastgele"), [])
    P = oku("guc_sepeti.json"); isik, boz = P.get("isik") or {}, P.get("boz") or {}
    R, eski, gun_ = [], {r["k"]: r["karar"] for r in J.get("robot", [])}, J.get("gunluk", [])
    for k, ad, tur, net, deg, g in L:
        n, o, _ = ist(net)
        kr, ne, t = ("kontrol", "kıyas robotu: rastgele alır", None) if k == "liste:rastgele" else karar(net, rast, g)
        R.append({"k": k, "ad": ad, "tur": tur, "n": n, "ort": round(o, 2) if n else None, "kazanan": round(sum(x > 0 for x in net) / n * 100) if n else None, "deger": deg, "gun": g, "karar": kr, "neden": ne, "t": round(t, 1) if t is not None else None})
        if eski.get(k) and eski[k] != kr:
            gun_.append({"gun": bugun, "m": f"{ad}: {AD[eski[k]]} → {AD[kr]} ({ne})"})
    sira = {"kanitli": 0, "olculuyor": 1, "kontrol": 2, "durdur": 3}; R.sort(key=lambda r: (sira[r["karar"]], -(r["ort"] if r["ort"] is not None else -99)))
    KN = [r for r in R if r["karar"] == "kanitli"]; sepet_ok = bool(boz) and not boz.get("askida") and isik.get("renk") == "yesil"
    pay = []
    if sepet_ok:
        pay.append({"ad": "💪 Güç sepeti", "yuzde": 60 if not KN else 50, "neden": "5 yıllık sınavı geçti ve ışık yeşil"})
    for r in KN[:3]:
        pay.append({"ad": r["ad"], "yuzde": 10, "neden": r["neden"]})
    pay.append({"ad": "💵 Nakit", "yuzde": 100 - sum(p["yuzde"] for p in pay), "neden": "ışık yeşil değil: güç sepeti beklemede" if not sepet_ok else "tek yönteme bütün para verilmez"})
    dun = J.get("pay")
    if dun and [(p["ad"], p["yuzde"]) for p in dun] != [(p["ad"], p["yuzde"]) for p in pay]:
        gun_.append({"gun": bugun, "m": "Sanal kasa: " + ", ".join(f"{p['ad']} %{p['yuzde']}" for p in pay)})
    json.dump({"guncel": bugun, "pay": pay, "robot": R, "gunluk": gun_[-40:], "sart": {"n": MIN_N, "gun": MIN_GUN}}, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print({r["ad"]: (r["karar"], r["n"], r["ort"]) for r in R}, pay)


AD = {"kanitli": "KANITLI", "olculuyor": "ölçülüyor", "durdur": "DURDUR", "kontrol": "kıyas"}
if __name__ == "__main__":
    main()
