"""⭐ Alınabilirlik puanının karnesi + kendi kendini ayarlaması. Her cumartesi çalışır.
1) Son N haftanın her pazartesisi için, O GÜNE KADARKİ verilerle her likit hissenin alınabilirlik puanını hesaplar
   (sitedeki build + puan.py, geleceği görmez), sonra ertesi 1 haftanın getirisine bakar:
   - o haftanın ⭐'ları (puanı 65+ olan en yüksek 3) piyasayı geçti mi?
   - yüksek puan yüksek getiri demek mi? (sıralama korelasyonu, IC)
2) Puanın her parçası (liste, RSI, uzama, risk, hacim...) için ayrı ayrı: bu parça getiriyi doğru tahmin ediyor mu?
   Tahmin eden parçanın ağırlığı artar (en çok 2×), ters çalışanınki azalır (en az 0 = kapanır). Yön asla tersine dönmez.
3) Yeni ağırlıkları SADECE ileriye dönük (walk-forward) testte eski ağırlıklardan kötü değilse kullanır:
   her hafta için ağırlıklar yalnızca o haftadan ÖNCEKİ verilerle öğrenilir, sonra o hafta denenir.
Çıktı: docs/puan_ayar.json. Kullanım: python puan_ogren.py [HAFTA=52]
Uyarılar: güvenilen listeler bugünkü seçimdir; hisse listesi bugünün listesidir; maliyet düşülmemiştir (karşılaştırma görelidir)."""
import json
import math
import os
import sys

import pandas as pd
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from puan import AYAR, PARCA_AD, parcalar, puan
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import build, clean, download_frames

STAR_MIN, STAR_N = 65, 3
MIN_HIST = 8          # ağırlık öğrenmek için en az bu kadar geçmiş hafta
SHRINK = 8
IC_FULL = 0.05        # ortalama IC +0,05 → ağırlık 2×, -0,05 → 0


def spearman(a, b):
    sa, sb = pd.Series(a).rank(), pd.Series(b).rank()
    if sa.std() == 0 or sb.std() == 0:
        return None
    return float(sa.corr(sb))


def mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def tstat(xs):
    xs = [x for x in xs if x is not None]
    if len(xs) < 3:
        return None
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))
    return m / (sd / math.sqrt(len(xs))) if sd > 0 else None


def weights_from(weeks):
    w = {}
    n = len(weeks)
    for k in PARCA_AD:
        ics = [wk["ic"].get(k) for wk in weeks]
        m = mean(ics)
        if m is None:
            w[k] = 1.0
            continue
        sh = n / (n + SHRINK)
        w[k] = round(max(0.0, min(2.0, 1 + m * sh / IC_FULL)), 2)
    return w


def stars(rows, w):
    sc = sorted(((puan(r["c"], w), r) for r in rows), key=lambda z: -z[0])
    return [(s, r) for s, r in sc if s >= STAR_MIN][:STAR_N], sc


def main(n_weeks=52):
    guv = []
    try:
        with open(os.path.join("docs", "ogren.json"), encoding="utf-8") as f:
            guv = json.load(f).get("guvenilen") or []
    except Exception:
        pass
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "2y")
    raw = yf.download(INDEX_SYMBOL, period="2y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    last = max(df.index[-1] for df in frames.values())
    mon0 = last - pd.Timedelta(days=last.weekday())
    mondays = [mon0 - pd.Timedelta(weeks=k) for k in range(n_weeks, 0, -1)]
    weeks = []
    for start in mondays:
        e1 = start + pd.Timedelta(days=5)
        if e1 > last + pd.Timedelta(days=1):
            continue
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
            w1 = df[(df.index >= start) & (df.index < e1)]
            if w1.empty:
                continue
            ref = float(before["Close"].iloc[-1])
            try:
                x = build(t, before, idx_ret20)
            except Exception:
                continue
            rows.append({"s": t, "x": x, "r1": (float(w1["Close"].iloc[-1]) / ref - 1) * 100})
        if len(rows) < 50:
            continue
        mv = sorted(r["x"]["momv"] for r in rows if r["x"].get("momv") is not None)
        cut = mv[int(len(mv) * 0.9)] if len(mv) >= 20 else None
        for r in rows:
            if cut is not None and r["x"].get("momv") is not None and r["x"]["momv"] >= cut:
                r["x"]["mom"] = {"score": 1}
            r["c"] = parcalar(r["x"], guv)
        ctrl = sum(r["r1"] for r in rows) / len(rows)
        for r in rows:
            r["ex"] = r["r1"] - ctrl
        ex = [r["ex"] for r in rows]
        ic = {k: spearman([r["c"][k] for r in rows], ex) for k in PARCA_AD}
        weeks.append({"week": str(start.date()), "rows": rows, "ctrl": ctrl, "ic": ic})
        print(start.date(), len(rows), "ctrl %+.2f" % ctrl)

    def evaluate(wk, w):
        st, sc = stars(wk["rows"], w)
        top10 = [r["ex"] for _, r in sc[:10]]
        return {"stars": [{"s": r["s"], "puan": s, "r1": round(r["r1"], 2), "ex": round(r["ex"], 2)} for s, r in st],
                "star_ex": mean([r["ex"] for _, r in st]), "top10_ex": mean(top10),
                "ic": spearman([s for s, _ in sc], [r["ex"] for _, r in sc])}

    default = {}
    rapor, wf_def, wf_new = [], [], []
    for i, wk in enumerate(weeks):
        d = evaluate(wk, default)
        rec = {"week": wk["week"], "piyasa": round(wk["ctrl"], 2), "yildizlar": d["stars"],
               "yildiz_fark": None if d["star_ex"] is None else round(d["star_ex"], 2),
               "ilk10_fark": None if d["top10_ex"] is None else round(d["top10_ex"], 2),
               "ic": None if d["ic"] is None else round(d["ic"], 3)}
        if i >= MIN_HIST:
            wl = weights_from(weeks[:i])
            n = evaluate(wk, wl)
            rec["ogrenilmis"] = {"yildiz_fark": None if n["star_ex"] is None else round(n["star_ex"], 2),
                                 "ilk10_fark": None if n["top10_ex"] is None else round(n["top10_ex"], 2),
                                 "ic": None if n["ic"] is None else round(n["ic"], 3)}
            wf_def.append(d)
            wf_new.append(n)
        rapor.append(rec)

    def summ(ws):
        if not ws:
            return {}
        se = [w["star_ex"] for w in ws]
        return {"hafta": len(ws), "yildiz_fark": round(mean(se), 2) if mean(se) is not None else None,
                "yildiz_t": round(tstat(se), 2) if tstat(se) is not None else None,
                "yildiz_isabet": round(100 * sum(1 for x in se if x is not None and x > 0) / max(1, sum(1 for x in se if x is not None))),
                "ilk10_fark": round(mean([w["top10_ex"] for w in ws]), 2),
                "ic": round(mean([w["ic"] for w in ws]), 3)}

    cur_def = [evaluate(wk, default) for wk in weeks]
    son12, tum = summ(cur_def[-12:]), summ(cur_def)
    wf = {"eski": summ(wf_def), "yeni": summ(wf_new)}
    w_final = weights_from(weeks)
    use = bool(wf["eski"] and wf["yeni"] and (wf["yeni"]["ic"] or 0) >= (wf["eski"]["ic"] or 0)
               and (wf["yeni"]["ilk10_fark"] or 0) >= (wf["eski"]["ilk10_fark"] or 0))
    ic12 = son12.get("ic") or 0
    st12 = son12.get("yildiz_fark") or 0
    t_all = tum.get("yildiz_t") or 0
    if ic12 < 0 and st12 < 0:
        durum = "tutarsız"
    elif t_all >= 2 and (tum.get("ic") or 0) > 0.02:
        durum = "tutarlı"
    elif (tum.get("ic") or 0) > 0 and st12 > 0:
        durum = "zayıf ama olumlu"
    else:
        durum = "belirsiz"
    parca = [{"key": k, "ad": PARCA_AD[k], "ic": round(mean([wk["ic"].get(k) for wk in weeks]) or 0, 3),
              "ic12": round(mean([wk["ic"].get(k) for wk in weeks[-12:]]) or 0, 3), "agirlik": w_final[k]} for k in PARCA_AD]
    out = {"tarih": str(last.date()), "durum": durum, "son12": son12, "tum": tum, "ileri_test": wf,
           "kullan": use, "agirlik": w_final, "parcalar": parca, "guvenilen": guv,
           "haftalar": rapor[-26:]}
    os.makedirs("docs", exist_ok=True)
    with open(AYAR, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("durum", "son12", "tum", "ileri_test", "kullan", "agirlik")}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 52)
