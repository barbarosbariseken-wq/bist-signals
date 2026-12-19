"""Alınabilirlik puanı (0-100) ve ⭐ - sitedeki, geçiş adaylarındaki ve öğrenme testindeki TEK hesap.
puan = 40 + Σ ağırlık[k] × parça[k]. Parçalar varsayılan ağırlıkta (1,0) sitenin eski kurallarının aynısıdır.
Ağırlıkları puan_ogren.py her cumartesi geçmişe bakarak ayarlar (docs/puan_ayar.json); dosya yoksa hepsi 1,0."""
import json
import os

AYAR = os.path.join("docs", "puan_ayar.json")

PARCA_AD = {
    "liste": "şu an güvenilen listede", "trader": "Trader puanı", "rsi": "RSI", "uzama": "ortalamadan uzaklık",
    "risk": "risk puanı", "oynak": "oynaklık", "hacim": "hacim", "dus": "düşüş trendi", "tavanda": "bugün tavanda",
    "dusen_gun": "bugün sert düşüş",
}


def uyelik(x):
    """Listeye üyelik (site ve aday listesiyle aynı tanımlar)."""
    return {"al": bool(x.get("al")), "tavan": (x.get("tavan") or 0) >= 2, "trade": bool(x.get("trade")),
            "trader": bool(x.get("trader")), "tir": bool(x.get("tir")), "yatay": bool(x.get("yatay")),
            "kalkis": bool(x.get("kalkis")), "hf": bool(x.get("hf") and x["hf"]["score"] >= 60),
            "mom": bool(x.get("mom")), "dip": bool(x.get("dip")), "tut": bool(x.get("tut"))}


def parcalar(x, guvenilen):
    m = uyelik(x)
    c = {k: 0.0 for k in PARCA_AD}
    c["liste"] = 10.0 * sum(1 for k in guvenilen if m.get(k))
    if x.get("trader"):
        c["trader"] = round(x["trader"]["n"] * 1.5)
    r = x.get("rsi")
    if r is not None:
        c["rsi"] = 10 if 50 <= r <= 70 else -15 if r > 75 else -10 if r < 40 else 0
    if x.get("e20"):
        e = (x["p"] / x["e20"] - 1) * 100
        c["uzama"] = -20 if e > 15 else -8 if e > 10 else 5 if e >= 0 else -5
    if x.get("risk"):
        c["risk"] = -x["risk"]["score"] / 2
    if (x.get("atrp") or 0) > 7:
        c["oynak"] = -10
    h = x.get("hacim") or 0
    c["hacim"] = 5 if h >= 20 else -15 if h < 3 else 0
    if x.get("dus"):
        c["dus"] = -30
    if (x.get("d1") or 0) >= 9.4:
        c["tavanda"] = -10
    if (x.get("d1") or 0) <= -5:
        c["dusen_gun"] = -10
    return c


def puan(c, w=None):
    w = w or {}
    return max(0, min(100, round(40 + sum(w.get(k, 1.0) * v for k, v in c.items()))))


def ayar_oku():
    try:
        with open(AYAR, encoding="utf-8") as f:
            d = json.load(f)
        return d.get("agirlik") if d.get("kullan") else {}
    except Exception:
        return {}


def neden(c, w):
    out = []
    for k, v in sorted(c.items(), key=lambda z: -abs(z[1])):
        e = w.get(k, 1.0) * v
        if abs(e) >= 3:
            out.append(f"{PARCA_AD[k]} {e:+.0f}")
    return out[:5]
