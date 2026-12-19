"""Kanıt testi: sitedeki her liste geçmişte işe yarar mıydı?
Son N haftanın her pazartesisi için, O GÜNE KADARKİ verilerle her hissenin hangi listelere gireceğini hesaplar
(geleceği görmez), sonra listedeki hisselerin ertesi 1 hafta ve 4 hafta getirisini, AYNI dönemde tüm likit hisselerin
ortalamasıyla (kontrol) karşılaştırır. Listeler sitedekiyle aynı fonksiyonları kullanır.
Ek aday: MOMENTUM = son 6 ayın (son 1 ay hariç) en güçlü %10'u (akademik literatürde en çok sınanmış basit kurallardan).
Uyarılar: hisse listesi bugünün listesidir (borsadan çıkmışlar yok); 4 haftalık sonuçlarda t, örtüşmesin diye 4 haftada bir
örneklenir. Çıktı: docs/kanit.json. Kullanım: python kanit_test.py [HAFTA=52]"""
import json
import math
import os
import sys

import pandas as pd

from dipler import MIN_SCORE as DIP_MIN
from dipler import score as dip_score
from fiyat import all_bist
from haftalik import INDEX_SYMBOL, MIN_SCORE as WEEK_MIN, score_stock
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS, check_daily
from site_uret import base_breakout, bottom_flat, trader_check, TRADER_MIN, RISK_MIN, TAVAN_NEAR, clean, download_frames, risk_score, trade_profile, trend_class
from tavan_serisi import analyze as tavan_analyze
import yfinance as yf

COST = 0.4
OUT = os.path.join("docs", "kanit.json")
LISTS = {
    "al": "Al adayları", "trader": "Trader", "tavan": "Tavan serileri", "trade": "Trade", "tir": "Yükselişe geçenler",
    "yatay": "Dipte yatay bekleyenler", "kalkis": "Dipten kalkış", "dus": "Düşüşe devam edenler", "hf": "Bu hafta iyi gider (puan ≥ 60)",
    "dip": "Dipler", "risk": "Uzak dur", "mom": "Momentum (6 ay, aday)", "tut": "Tut listesi",
}


def tut_member(df, idx_ret20):
    """Sitedeki Tut listesi kuralı: trend sağlam (fiyat > 10g > 20g ort.), hacim >= 5 M TL, 'Benim hissem' kararı TUT."""
    from site_uret import RISK_MIN, build
    from tut_karar import karar
    t = df.attrs.get("sym", "X")
    x = build(t, df, idx_ret20)
    if not (x.get("e10") and x.get("e20") and x["p"] > x["e10"] > x["e20"]) or (x.get("hacim") or 0) < 5:
        return False
    return karar(x, None, None, RISK_MIN)["seviye"] == "tut"


def memberships(df, idx_ret20):
    c = df["Close"].astype(float)
    v = df["Volume"].astype(float)
    avg_tl = float((c * v).iloc[-20:].mean())
    m = set()
    try:
        if check_daily(df):
            m.add("al")
    except Exception:
        pass
    tv = tavan_analyze(c, near=TAVAN_NEAR)
    streak = tv["streak"] if tv else 0
    if streak >= 2:
        m.add("tavan")
    try:
        if trade_profile(df):
            m.add("trade")
    except Exception:
        pass
    kind, _ = trend_class(c, avg_tl)
    if kind == "yukselis":
        m.add("tir")
    elif kind == "yatay" and bottom_flat(c):
        m.add("yatay")
    elif kind == "dusus":
        m.add("dus")
    try:
        r = score_stock(df, idx_ret20)
        if r and r[0] >= WEEK_MIN:
            m.add("hf")
    except Exception:
        pass
    try:
        r = dip_score(df) if len(df) >= 120 else None
        if r and r[0] >= DIP_MIN:
            m.add("dip")
    except Exception:
        pass
    try:
        if risk_score(df, streak)[0] >= RISK_MIN:
            m.add("risk")
    except Exception:
        pass
    try:
        if base_breakout(c, v, avg_tl):
            m.add("kalkis")
    except Exception:
        pass
    try:
        t_ = trader_check(df, idx_ret20)
        if t_ and t_["n"] >= TRADER_MIN:
            m.add("trader")
    except Exception:
        pass
    try:
        if tut_member(df, idx_ret20):
            m.add("tut")
    except Exception:
        pass
    mom = (float(c.iloc[-22]) / float(c.iloc[-127]) - 1) * 100 if len(c) >= 127 else None
    return m, mom


def tstat(xs):
    n = len(xs)
    if n < 3:
        return None
    mu = sum(xs) / n
    sd = math.sqrt(sum((x - mu) ** 2 for x in xs) / (n - 1))
    return round(mu / (sd / math.sqrt(n)), 2) if sd else None


def main(n_weeks=52):
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "3y")
    raw = yf.download(INDEX_SYMBOL, period="3y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    last = max(df.index[-1] for df in frames.values())
    mon0 = last - pd.Timedelta(days=last.weekday())
    mondays = [mon0 - pd.Timedelta(weeks=k) for k in range(n_weeks + 4, 0, -1)]
    weeks = []
    for start in mondays:
        e1, e4 = start + pd.Timedelta(days=5), start + pd.Timedelta(days=26)
        ib = idx[idx.index < start]
        if len(ib) < 25:
            continue
        idx_ret20 = (float(ib.iloc[-1]) / float(ib.iloc[-21]) - 1) * 100
        rows = []
        for t, df in frames.items():
            pos = df.index.searchsorted(start)
            if pos < 60:
                continue
            before = df.iloc[max(0, pos - 260):pos]
            if (before["Close"] * before["Volume"]).iloc[-20:].mean() < MIN_AVG_TL_VOLUME:
                continue
            ref = float(before["Close"].iloc[-1])
            w1 = df[(df.index >= start) & (df.index < e1)]
            if w1.empty:
                continue
            r1 = (float(w1["Close"].iloc[-1]) / ref - 1) * 100
            w4 = df[(df.index >= start) & (df.index < e4)]
            r4 = (float(w4["Close"].iloc[-1]) / ref - 1) * 100 if last >= e4 - pd.Timedelta(days=1) and not w4.empty else None
            try:
                m, mom = memberships(before, idx_ret20)
            except Exception:
                continue
            rows.append((t, m, mom, r1, r4))
        if len(rows) < 50:
            continue
        moms = sorted([x[2] for x in rows if x[2] is not None])
        cut = moms[int(len(moms) * 0.9)] if len(moms) >= 20 else None
        ctrl1 = sum(x[3] for x in rows) / len(rows)
        r4s = [x[4] for x in rows if x[4] is not None]
        ctrl4 = sum(r4s) / len(r4s) if r4s else None
        wk = {"week": str(start.date()), "ctrl1": ctrl1, "ctrl4": ctrl4, "n": len(rows), "l": {}}
        for key in LISTS:
            mem = [x for x in rows if (key in x[1]) or (key == "mom" and cut is not None and x[2] is not None and x[2] >= cut)]
            if not mem:
                continue
            a1 = sum(x[3] for x in mem) / len(mem)
            m4 = [x[4] for x in mem if x[4] is not None]
            wk["l"][key] = {"n": len(mem), "r1": a1, "r4": (sum(m4) / len(m4)) if m4 else None}
        weeks.append(wk)
        print(start.date(), len(rows), {k: v["n"] for k, v in wk["l"].items()})
    weeks = weeks[-n_weeks:]
    res = {}
    for key, name in LISTS.items():
        ex1 = [w["l"][key]["r1"] - w["ctrl1"] for w in weeks if key in w["l"]]
        w4 = [w for i, w in enumerate(weeks) if i % 4 == 0 and key in w["l"] and w["l"][key]["r4"] is not None and w["ctrl4"] is not None]
        ex4 = [w["l"][key]["r4"] - w["ctrl4"] for w in w4]
        raw1 = [w["l"][key]["r1"] for w in weeks if key in w["l"]]
        nmem = [w["l"][key]["n"] for w in weeks if key in w["l"]]
        t1, t4 = tstat(ex1), tstat(ex4)
        m1 = sum(ex1) / len(ex1) if ex1 else None
        m4 = sum(ex4) / len(ex4) if ex4 else None
        T = 2.5      # 10 liste x 2 vade aynı anda sınandığı için 2 yerine 2,5 (şansla geçmeyi azaltır)
        t4ok = t4 if len(ex4) >= 10 else None
        if len(ex1) < 15:
            verdict = "az veri"
        elif (t1 is not None and t1 >= T and m1 > 0) or (t4ok is not None and t4ok >= T and m4 > 0):
            verdict = "umut verici"
        elif (t1 is not None and t1 <= -T) or (t4ok is not None and t4ok <= -T):
            verdict = "ters çalışıyor"
        else:
            verdict = "kanıt yok"
        seri = []
        for w in weeks:
            if key in w["l"]:
                l = w["l"][key]
                e4 = (l["r4"] - w["ctrl4"]) if l["r4"] is not None and w["ctrl4"] is not None else None
                seri.append([w["week"], round(l["r1"] - w["ctrl1"], 2), None if e4 is None else round(e4, 2), l["n"]])
        res[key] = {"seri": seri, "ad": name, "hafta": len(ex1), "ort_hisse": round(sum(nmem) / len(nmem), 1) if nmem else 0,
                    "r1": round(sum(raw1) / len(raw1), 2) if raw1 else None,
                    "fark1": None if m1 is None else round(m1, 2), "t1": t1,
                    "gecti1": sum(1 for x in ex1 if x > 0),
                    "fark4": None if m4 is None else round(m4, 2), "t4": t4, "hafta4": len(ex4), "karar": verdict}
    ctrl = [w["ctrl1"] for w in weeks]
    out = {"uretim": str(pd.Timestamp.now().date()), "hafta": len(weeks), "maliyet": COST,
           "kontrol_r1": round(sum(ctrl) / len(ctrl), 2) if ctrl else None, "listeler": res,
           "ilk": weeks[0]["week"] if weeks else None, "son": weeks[-1]["week"] if weeks else None}
    os.makedirs("docs", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 52)
