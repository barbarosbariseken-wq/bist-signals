"""Site robotu: bir trader gibi SADECE sitenin söylediklerini uygular (sanal para, 100.000 TL ile başlar).
- Haftada bir (haftanın ilk işlem günü akşamı) sitenin Alternatifler sırasının en üstündeki hisseleri alır
  (oneriler.sirali_adaylar: önce testi geçen ajanların seçimi, sonra ⭐ puan listesi).
- En fazla 3 pozisyon. Lot: stop çalışırsa sermayenin %1'i kaybedilecek kadar, tek hisseye en fazla sermayenin 1/3'ü.
- Her akşam elindeki hisseler için "Benim hissem" panelinin kararını uygular (tut_karar.karar, kademeli stop):
  gün içinde stopa inen hisse stop fiyatından satılır (stopun altında açıldıysa açılıştan) · ÇIK -> hepsini satar · KÂR AL -> yarısını satar (bir kez) · 10 işlem günü dolunca satar.
- Her işlemde hissenin hangi listeden geldiğini yazar; zamanla hangi listelerin para kazandırdığı ortaya çıkar.
Alış ve diğer satışlar o akşamın kapanışından, %0,2 + %0,2 masraf. Simülasyondur, yatırım tavsiyesi değildir.
Kullanım: python site_robot.py  -> docs/data.json okur, docs/site_robot.json yazar"""
import json
import os
from datetime import date

import numpy as np

from tut_karar import acik, karar

FILE = os.path.join("docs", "site_robot.json")
START_CASH = 100_000.0
MAX_POS = 3
RISK_PCT = 1.0
COST_SIDE = 0.2          # her yön %0,2 (toplam %0,4)
HOLD_DAYS = 10


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def week_of(day):
    y, w, _ = date.fromisoformat(day).isocalendar()
    return f"{y}-{w:02d}"


def sell(st, pos, qty, price, day, why):
    qty = min(qty, pos["lot"])
    if qty <= 0:
        return
    gross = qty * price
    st["nakit"] += gross * (1 - COST_SIDE / 100)
    cost_basis = qty * pos["giris"] * (1 + COST_SIDE / 100)
    pnl = gross * (1 - COST_SIDE / 100) - cost_basis
    st["islemler"].append({"s": pos["s"], "kaynak": pos["kaynak"], "g": pos["g"], "c": day, "giris": pos["giris"],
                           "cikis": round(price, 4), "lot": qty, "kz_tl": round(pnl, 0),
                           "net": round(pnl / cost_basis * 100, 2), "neden": why, "gun": pos["gun"]})
    pos["lot"] -= qty


def gun_mumu(sym, day):
    """O günün [açılış, en düşük]'ü: docs/grafik (grafik_uret.py bu betikten önce çalışır); yoksa None."""
    g = (load(os.path.join("docs", "grafik", f"{sym}.json"), {}) or {}).get("g") or []
    r = next((x for x in reversed(g) if x[0] == day), None)
    return (r[1], r[3]) if r and r[1] and r[3] else None


def run():
    d = load(os.path.join("docs", "data.json"), None)
    if not d:
        return
    day = d["referans_gun"]
    by = {s["s"]: s for s in d["stocks"]}
    raw = load(FILE, {})
    st = raw.get("_state")
    if st and st.get("son_gun") == day:                    # aynı gün yeniden çalıştı: günü baştan işle
        st = raw.get("_onceki")
    if st and st.get("son_gun") and st["son_gun"] > day:
        print("Veri eski.")
        return
    st = st or {"basla": day, "son_gun": None, "nakit": START_CASH, "acik": [], "islemler": [], "hafta": None, "egri": [], "notlar": []}
    import copy
    before = copy.deepcopy(st)
    risk_min = d["ayar"]["risk_min"]
    notes = []

    # 1) her akşam: eldeki hisseler için sitenin kararı
    still = []
    for pos in st["acik"]:
        s = by.get(pos["s"])
        if not s:
            still.append(pos)
            continue
        if pos.get("son_gun") != day:
            pos["gun"] += 1
            pos["son_gun"] = day
        m = gun_mumu(pos["s"], day) if pos["g"] < day else None
        if m and m[1] <= pos["stop"]:                      # gün içinde stopa indi: kapanışı beklemez
            pos["son"], pos["durum"] = s["p"], "cik"
            sell(st, pos, pos["lot"], min(pos["stop"], m[0]), day, f"stop {pos['stop']:.2f} (gün içi)")
            continue
        pos["peak"] = max(pos.get("peak", pos["giris"]), s["p"])
        k = karar(s, pos["giris"], pos["stop"], risk_min, days_held=pos["gun"], target=pos["hedef"], peak=pos["peak"])
        pos["stop"] = max(pos["stop"], k["stop"])
        pos["son"] = s["p"]
        pos["durum"] = k["seviye"]
        if k["seviye"] == "cik":
            sell(st, pos, pos["lot"], s["p"], day, "ÇIK: " + "; ".join(k["cik"][:2]))
        elif pos["gun"] >= HOLD_DAYS and s["p"] < pos["hedef"] and acik("sure_cik"):
            sell(st, pos, pos["lot"], s["p"], day, f"süre: {HOLD_DAYS} işlem günü doldu")
        elif k["seviye"] == "kar" and not pos.get("yarim"):
            sell(st, pos, pos["lot"] // 2, s["p"], day, "KÂR AL: yarısı · " + "; ".join(k["kar"][:1]))
            pos["yarim"] = True
        if pos["lot"] > 0:
            still.append(pos)
    st["acik"] = still

    # 2) haftanın ilk işlem günü: yeni alımlar
    wk = week_of(day)
    if st.get("hafta") != wk:
        st["hafta"] = wk
        piyasa_ok = ((d.get("piyasa") or {}).get("endeks") or {}).get("piyasa_ok", True)
        equity = st["nakit"] + sum(p["lot"] * p["son"] for p in st["acik"])
        held = {p["s"] for p in st["acik"]}
        if True:                                     # piyasa filtresi kullanılmıyor: her hafta alım yapılır
            bought = []
            from oneriler import sirali_adaylar           # sitenin Alternatifler sırasıyla aynı (önce kanıtlı seçimler)
            for a in sirali_adaylar(d):
                if len(st["acik"]) >= MAX_POS:
                    break
                recent = any(t["s"] == a["s"] and np.busday_count(t["c"], day) < 10 for t in st["islemler"])
                if a["s"] in held or recent or not a.get("stop") or a["stop"] >= a["p"]:
                    continue                                   # son 10 işlem gününde satılanı hemen geri alma
                p, stop = a["p"], a["stop"]
                lot = int(min(equity * RISK_PCT / 100 / (p - stop), equity / MAX_POS / p, st["nakit"] / (p * (1 + COST_SIDE / 100))))
                if lot <= 0:
                    continue
                st["nakit"] -= lot * p * (1 + COST_SIDE / 100)
                st["acik"].append({"s": a["s"], "kaynak": a.get("kaynak") or [], "puan": a.get("alinabilirlik"), "g": day,
                                   "giris": p, "lot": lot, "stop": stop, "hedef": a["hedef"], "peak": p, "son": p,
                                   "gun": 0, "son_gun": day, "durum": "tut"})
                bought.append(f"{a['s']} ({', '.join(a.get('kaynak') or []) or '?'}) {lot} lot @ {p}")
            notes.append(f"{day}: haftalık alım: " + ("; ".join(bought) if bought else "uygun aday yok"))

    equity = st["nakit"] + sum(p["lot"] * p["son"] for p in st["acik"])
    st["egri"] = [e for e in st["egri"] if e[0] != day] + [[day, round(equity, 0)]]
    st["notlar"] = (st.get("notlar", []) + notes)[-60:]
    st["son_gun"] = day

    # özet: genel + liste (kaynak) bazında
    tr = st["islemler"]
    by_src = {}
    for t in tr:
        for k in (t["kaynak"] or ["?"]):
            by_src.setdefault(k, []).append(t)
    def summ(ts):
        n = [t["net"] for t in ts]
        return {"n": len(ts), "ort": round(float(np.mean(n)), 2) if n else None,
                "kazanan": round(100 * sum(1 for x in n if x > 0) / len(n)) if n else None, "tl": round(sum(t["kz_tl"] for t in ts), 0)}
    out = {"basla": st["basla"], "son_gun": day, "baslangic": START_CASH, "deger": round(equity, 0),
           "getiri": round((equity / START_CASH - 1) * 100, 2), "nakit": round(st["nakit"], 0),
           "kurallar": {"en_fazla_pozisyon": MAX_POS, "risk_yuzde": RISK_PCT, "sure": HOLD_DAYS, "masraf": COST_SIDE * 2},
           "acik": st["acik"], "son_islemler": tr[-30:][::-1], "genel": summ(tr),
           "listeler": {k: summ(v) for k, v in by_src.items()}, "egri": st["egri"][-260:], "notlar": st["notlar"][-12:][::-1],
           "_state": st, "_onceki": before}
    with open(FILE, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(f"Site robotu {day}: değer {equity:,.0f} TL ({out['getiri']:+.2f}%), açık {len(st['acik'])}, işlem {len(tr)}")
    for n in notes:
        print(" ", n)


if __name__ == "__main__":
    run()
