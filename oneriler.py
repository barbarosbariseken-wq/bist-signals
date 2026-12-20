"""Sitenin "Alternatifler" sırası tek yerde: önce testi geçen ajanların seçimi (güven: yüksek), sonra ⭐ puan listesi
(güven: düşük). Canlı öneri karnesi testi yalanlarsa (docs/oneri_takip.json "oncelik" = "puan") sıra yer değiştirir.
Site robotu ve diğer betikler buradan okur; böylece robot da sitenin gerçekten önerdiğini uygular."""
import json
import os


def _oku(ad):
    try:
        return json.load(open(os.path.join("docs", ad), encoding="utf-8"))
    except Exception:
        return {}


def plan_stop(p, atrp):
    pct = min(10.0, max(3.0, 2 * (atrp or 3.0)))
    return p * (1 - pct / 100)


def sirali_adaylar(data):
    by = {x["s"]: x for x in data.get("stocks", [])}
    lab = {r["key"]: r for r in _oku("strateji_lab.json").get("stratejiler", [])}
    aj = _oku("ajanlar.json").get("ajanlar", {})
    kanitli = []
    for k, a in aj.items():
        if not (lab.get(k) or {}).get("canli"):
            continue
        for sy in [x["sym"] for x in a.get("pozlar", [])] + [x["sym"] for x in a.get("bekleyen", [])]:
            s = by.get(sy)
            if not s or any(z["s"] == sy for z in kanitli):
                continue
            st = plan_stop(s["p"], s.get("atrp"))
            kanitli.append({"s": sy, "p": s["p"], "stop": round(st, 4), "hedef": round(s["p"] + 2 * (s["p"] - st), 4),
                            "kaynak": [lab[k]["ad"]], "alinabilirlik": (s.get("buy") or {}).get("sc"), "cik_risk": s.get("cik_risk"), "guven": "yuksek"})
    puan = [dict(a, guven="dusuk") for a in data.get("adaylar", []) if not any(z["s"] == a["s"] for z in kanitli)]
    if _oku("oneri_takip.json").get("oncelik") == "puan":
        return puan + kanitli
    return kanitli + puan
