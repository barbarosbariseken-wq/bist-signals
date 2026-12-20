"""🤖 Canlı ajanlar: strateji.py'deki her strateji kendi 100.000 TL'lik sanal portföyüyle canlıda işlem yapar (ileriye dönük test).
  • Gün sonu (veri yenilenince, hisse_alarm seans dışı turunda): ÇIK kuralına ya da 10. güne gelen pozisyonu kapanıştan satar,
    yeni sinyalleri "yarın açılışta al" listesine yazar.
  • Seans içinde (sürekli izleme): bekleyen alımları GERÇEK açılış fiyatından doldurur (tavanda açılırsa almaz),
    fiyat stopa inerse stoptan satar; anlık değeri sadece sahibin hesabına (Supabase) yazar.
  • Lot: stop çalışırsa portföyün %1'i gider (piyasa zayıfken %0,5), en fazla 5 pozisyon. Masraf %0,2 alış + %0,2 satış.
docs/ajanlar.json herkese açık: sadece kapanış/açılış fiyatlarıyla dolan işlemler ve gün sonu değerleri (canlı fiyat yok)."""
import json
import math
import os
from datetime import date

import numpy as np
import pandas as pd

from strateji import ACIKLAMA, AD, gostergeler, kirilim_mi

DOSYA = os.path.join("docs", "ajanlar.json")
LAB = os.path.join("docs", "strateji_lab.json")
BAS = 100000.0
MAX_POZ = 5
RISK = 1.0
MASRAF = 0.2        # her yön
SURE = 10


def yukle():
    try:
        st = json.load(open(DOSYA, encoding="utf-8"))
    except Exception:
        st = {}
    st.setdefault("ajanlar", {})
    for k in AD:
        a = st["ajanlar"].setdefault(k, {})
        a.setdefault("nakit", BAS); a.setdefault("pozlar", []); a.setdefault("bekleyen", []); a.setdefault("islemler", []); a.setdefault("egri", [])
        a["ad"], a["aciklama"] = AD[k], ACIKLAMA[k]
    return st


def kaydet(st):
    with open(DOSYA, "w", encoding="utf-8") as f:
        json.dump(st, f, ensure_ascii=False, separators=(",", ":"))


def lab_durum():
    try:
        L = json.load(open(LAB, encoding="utf-8"))
        return {r["key"]: r for r in L.get("stratejiler", [])}
    except Exception:
        return {}


def plan_stop(p, atrp):
    return p * (1 - min(10.0, max(3.0, 2 * (atrp or 3.0))) / 100)


def deger(a, fiyat):
    return a["nakit"] + sum(p["lot"] * fiyat.get(p["sym"], p["giris"]) for p in a["pozlar"])


def _al(a, sym, fiyat, gun, atrp, fiyatlar, risk=RISK):
    if any(p["sym"] == sym for p in a["pozlar"]) or len(a["pozlar"]) >= MAX_POZ:
        return False
    stop0 = plan_stop(fiyat, atrp)
    eq = deger(a, fiyatlar)
    lot = math.floor(min(a["nakit"] / (1 + MASRAF / 100) / max(1, MAX_POZ - len(a["pozlar"])) * 1.0,
                         eq * risk / 100 / max(1e-9, fiyat - stop0) * fiyat) / fiyat)
    if lot < 1:
        return False
    a["nakit"] -= lot * fiyat * (1 + MASRAF / 100)
    a["pozlar"].append({"sym": sym, "giris": round(fiyat, 4), "lot": lot, "tarih": gun, "stop0": round(stop0, 4),
                        "hedef": round(fiyat + 2 * (fiyat - stop0), 4), "peak": fiyat, "kilit": round(stop0, 4)})
    return True


def _sat(a, poz, fiyat, gun, neden):
    a["nakit"] += poz["lot"] * fiyat * (1 - MASRAF / 100)
    net = (fiyat * (1 - MASRAF / 100)) / (poz["giris"] * (1 + MASRAF / 100)) * 100 - 100
    a["islemler"].append({"sym": poz["sym"], "alis": poz["giris"], "satis": round(fiyat, 4), "alis_gun": poz["tarih"], "satis_gun": gun,
                          "net": round(net, 2), "tl": round(poz["lot"] * (fiyat - poz["giris"]), 0), "neden": neden})
    a["islemler"] = a["islemler"][-300:]
    a["pozlar"] = [p for p in a["pozlar"] if p is not poz]


def gun_sonu(data, karar, risk_min, bd_held, indir):
    """data: docs/data.json (referans_gun'ün kapanış kayıtları). indir(semboller) -> {sym: günlük df}. Günde bir kez çalışır."""
    st = yukle()
    gun = data.get("referans_gun")
    if not gun or st.get("son_gun") == gun:
        return False
    by = {x["s"]: x for x in data["stocks"]}
    fiyat = {s: x["p"] for s, x in by.items() if x.get("p")}
    likit = [x["s"] for x in data["stocks"] if (x.get("hacim") or 0) >= 10]
    frames, xu = indir(likit)
    lab = lab_durum()
    for k, a in st["ajanlar"].items():
        # 1) bekleyen alım seansta dolmadıysa: günün resmi açılışından doldur
        for b in list(a["bekleyen"]):
            df = frames.get(b["sym"])
            if b["sinyal_gun"] < gun and df is not None and pd.Timestamp(gun) in df.index:
                row = df.loc[pd.Timestamp(gun)]
                onceki = df["Close"][df.index < pd.Timestamp(gun)]
                if len(onceki) and float(row["Open"]) < float(onceki.iloc[-1]) * 1.095:
                    _al(a, b["sym"], float(row["Open"]), gun, b.get("atrp"), fiyat, b.get("risk", RISK))
            a["bekleyen"] = [x for x in a["bekleyen"] if x is not b]
        # 2) çıkışlar (kapanışa göre, sitenin kuralları)
        for poz in list(a["pozlar"]):
            s = by.get(poz["sym"])
            if not s:
                continue
            poz["peak"] = max(poz["peak"], s["p"])
            gun_say = bd_held({"date": poz["tarih"]})
            try:
                kk = karar(s, poz["giris"], max(poz["stop0"], poz.get("kilit") or 0), risk_min, days_held=gun_say, target=poz["hedef"],
                           peak=poz["peak"], acilis=s.get("o"))
                poz["kilit"] = round(max(poz.get("kilit") or 0, kk["stop"] if s["p"] > kk["stop"] else 0), 4)
                if kk["seviye"] == "cik":
                    _sat(a, poz, s["p"], gun, (kk["cik"] or ["ÇIK"])[0][:80])
                elif gun_say >= SURE:
                    _sat(a, poz, s["p"], gun, f"{SURE} gün doldu")
            except Exception:
                pass
        # 3) yeni sinyaller → yarın açılışta al
        aday = []
        for sym, df in frames.items():
            if pd.Timestamp(gun) not in df.index or sym not in by or len(df) < 260:
                continue
            i = df.index.get_loc(pd.Timestamp(gun))
            g = gostergeler(df.iloc[:i + 1], xu)
            ok = False
            if k == "kirilim":
                ok = bool(g["trend"].iloc[-1]) and kirilim_mi(df["High"].values[:i + 1].astype(float), df["Low"].values[:i + 1].astype(float),
                                                              df["Close"].values[:i + 1].astype(float), i)
            elif k == "guc":
                ok = pd.Timestamp(gun).weekday() == 4 and pd.notna(g["guc_puan"].iloc[-1])
            else:
                ok = bool(g[k].iloc[-1])
            if ok:
                aday.append((float(g["guc_puan"].iloc[-1]) if k == "guc" else (by[sym].get("hacim") or 0), sym))
        aday.sort(reverse=True)
        bos = MAX_POZ - len(a["pozlar"])
        # 🛡 piyasa zayıfken (BIST 100, 50 günlük ortalamasının altında) yeni alımda risk yarıya iner — sitenin lot kuralıyla aynı
        zayif = ((data.get("piyasa") or {}).get("endeks") or {}).get("piyasa_ok") is False
        a["bekleyen"] = [{"sym": s_, "sinyal_gun": gun, "atrp": by[s_].get("atrp"), "risk": RISK / 2 if zayif else RISK} for _, s_ in aday[:max(0, bos)]]
        # 4) değer eğrisi
        eq = deger(a, fiyat)
        if not a["egri"] or a["egri"][-1][0] != gun:
            a["egri"].append([gun, round(eq, 0)])
        a["egri"] = a["egri"][-400:]
        L = lab.get(k, {})
        a["test"] = {x: L.get(x) for x in ("durum", "fark", "t", "n", "ort", "kazanan_%", "canli")}
        kap = a["islemler"]
        a["ozet"] = {"deger": round(eq, 0), "getiri_%": round((eq / BAS - 1) * 100, 2), "islem": len(kap),
                     "kazanan_%": round(100 * sum(1 for x in kap if x["net"] > 0) / len(kap), 1) if kap else None,
                     "ort_%": round(float(np.mean([x["net"] for x in kap])), 2) if kap else None}
    st["son_gun"] = gun
    st["guncel"] = str(date.today())
    kaydet(st)
    return True


def seans(q, gun, karar_yok=None):
    """Seans içinde: bekleyen alımları gerçek açılıştan doldurur, stopa inen pozisyonu stoptan satar.
    q: {sym: {c, o, h, l, chg}} gerçek zamanlı. Dönen: (değişti mi, sahibe özel canlı özet)."""
    st = yukle()
    degisti = False
    canli = {}
    for k, a in st["ajanlar"].items():
        for b in list(a["bekleyen"]):
            g = q.get(b["sym"])
            if b["sinyal_gun"] < gun and g and g.get("o"):
                onceki = g["c"] / (1 + (g.get("chg") or 0) / 100)
                if g["o"] < onceki * 1.095:
                    _al(a, b["sym"], g["o"], gun, b.get("atrp"), {x: (q.get(x) or {}).get("c", 0) for x in q}, b.get("risk", RISK))
                a["bekleyen"] = [x for x in a["bekleyen"] if x is not b]
                degisti = True
        for poz in list(a["pozlar"]):
            g = q.get(poz["sym"])
            if not g:
                continue
            stp = max(poz["stop0"], poz.get("kilit") or 0)
            if g.get("l") and g["l"] <= stp and poz["tarih"] < gun:
                _sat(a, poz, min(stp, g.get("o") or stp), gun, f"stop {stp:.2f}")
                degisti = True
        fy = {s: (q.get(s) or {}).get("c") for s in {p["sym"] for p in a["pozlar"]}}
        canli[k] = {"deger": round(deger(a, {s: v for s, v in fy.items() if v}), 0),
                    "pozlar": [{"sym": p["sym"], "giris": p["giris"], "lot": p["lot"], "p": fy.get(p["sym"]), "stop": max(p["stop0"], p.get("kilit") or 0)}
                               for p in a["pozlar"]]}
    if degisti:
        kaydet(st)
    return degisti, canli


def semboller():
    st = yukle()
    out = set()
    for a in st["ajanlar"].values():
        out |= {p["sym"] for p in a["pozlar"]} | {b["sym"] for b in a["bekleyen"]}
    return sorted(out)
