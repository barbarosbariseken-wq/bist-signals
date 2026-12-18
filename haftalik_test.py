"""Geriye dönük test: 'Bu hafta iyi gider' kuralı (haftalik.py puanı) geçmiş haftalarda ne kadar işe yaramış?
Her pazartesi için: o güne kadarki verilerle en yüksek puanlı (>= 60, en çok 5) hisseleri seçer, hafta boyunca ne yaptıklarına
bakar ve AYNI haftada tüm likit hisselerin ortalamasıyla (kontrol) ve BIST 100 ile karşılaştırır. Çıktı: docs/backtest.json.
UYARILAR: hisse listesi bugünün listesidir (bugün borsada olmayanlar yok: hayatta kalma yanlılığı); kurallar bu veriye
göre ayarlanmadı ama ileriye dönük bir kanıt da değildir; komisyon/fark için yuvarlak 0,4% (alış+satış) düşülmüş net getiri
ayrıca verilir. Kullanım: python haftalik_test.py [HAFTA_SAYISI=52]"""
import json
import math
import os
import sys

import pandas as pd
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL, MAX_PICKS, MIN_SCORE, score_stock
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import clean, download_frames

COST = 0.4          # alış + satış tahmini toplam maliyet (%)
WARMUP = 70         # puanlama için gereken en az geçmiş gün
OUT = os.path.join("docs", "backtest.json")


def main(n_weeks=52):
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    scope = "Tüm BIST (bugünkü liste)" if uni else "200 hisselik takip listesi"
    frames = download_frames(tickers, "3y")
    if not frames:
        raise RuntimeError("Veri indirilemedi")
    raw = yf.download(INDEX_SYMBOL, period="3y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)

    last_day = max(df.index[-1] for df in frames.values())
    first_monday = (last_day - pd.Timedelta(days=last_day.weekday())) - pd.Timedelta(weeks=n_weeks - 1)
    mondays = [first_monday + pd.Timedelta(weeks=i) for i in range(n_weeks)]
    weeks = []
    for start in mondays:
        end = start + pd.Timedelta(days=5)
        if start + pd.Timedelta(days=4) > last_day:            # hafta henüz bitmedi: teste katma
            continue
        ib = idx[idx.index < start]
        iw = idx[(idx.index >= start) & (idx.index < end)]
        if len(ib) < 25 or iw.empty:
            continue
        idx_ret20 = (float(ib.iloc[-1]) / float(ib.iloc[-21]) - 1) * 100
        idx_ret = (float(iw.iloc[-1]) / float(ib.iloc[-1]) - 1) * 100
        scored, ctrl, allsc = [], [], []
        for t, df in frames.items():
            pos = df.index.searchsorted(start)
            endp = df.index.searchsorted(end)
            if pos < WARMUP or endp <= pos:
                continue
            before, w = df.iloc[max(0, pos - 260):pos], df.iloc[pos:endp]
            ref = float(before["Close"].iloc[-1])
            if (before["Close"] * before["Volume"]).iloc[-20:].mean() < MIN_AVG_TL_VOLUME:
                continue
            ctrl.append((float(w["Close"].iloc[-1]) / ref - 1) * 100)
            try:
                res = score_stock(before, idx_ret20)
            except Exception:
                continue
            if res:
                allsc.append((res[0], (float(w["Close"].iloc[-1]) / ref - 1) * 100))
            if res and res[0] >= MIN_SCORE:
                scored.append((res[0], t, ref, res[2], w))
        if len(ctrl) < 30:
            continue
        scored.sort(key=lambda x: -x[0])
        picks = []
        for sc, t, ref, info, w in scored[:MAX_PICKS]:
            ret_hold = (float(w["Close"].iloc[-1]) / ref - 1) * 100
            ret_rule, outcome = ret_hold, "açık"
            for _, d in w.iterrows():
                if d["Low"] <= info["stop"]:
                    ret_rule, outcome = (info["stop"] / ref - 1) * 100, "stop"
                    break
                if d["High"] >= info["target"]:
                    ret_rule, outcome = (info["target"] / ref - 1) * 100, "hedef"
                    break
            picks.append({"sym": t, "score": int(sc), "ret": round(ret_hold, 2), "ret_rule": round(ret_rule, 2),
                          "outcome": outcome})
        ic = None
        if len(allsc) >= 30:
            # Spearman = sıralar arasındaki Pearson korelasyonu (scipy gerektirmez)
            v = pd.Series([a for a, _ in allsc]).rank().corr(pd.Series([b for _, b in allsc]).rank())
            ic = round(float(v), 4) if v == v else None
        weeks.append({"week": str(start.date()), "ic": ic, "n_pick": len(picks), "picks": picks,
                      "pick_avg": round(sum(p["ret"] for p in picks) / len(picks), 2) if picks else None,
                      "pick_avg_rule": round(sum(p["ret_rule"] for p in picks) / len(picks), 2) if picks else None,
                      "ctrl_avg": round(sum(ctrl) / len(ctrl), 2), "ctrl_n": len(ctrl), "idx": round(idx_ret, 2)})
    done = [w for w in weeks if w["pick_avg"] is not None]
    summ = {"hafta": len(weeks), "listeli_hafta": len(done), "kapsam": scope, "maliyet": COST}
    if done:
        ex = [w["pick_avg"] - w["ctrl_avg"] for w in done]
        mean_ex = sum(ex) / len(ex)
        sd = math.sqrt(sum((x - mean_ex) ** 2 for x in ex) / (len(ex) - 1)) if len(ex) > 1 else 0
        allp = [p for w in done for p in w["picks"]]
        summ.update({
            "pick_avg": round(sum(w["pick_avg"] for w in done) / len(done), 2),
            "pick_avg_rule": round(sum(w["pick_avg_rule"] for w in done) / len(done), 2),
            "ctrl_avg": round(sum(w["ctrl_avg"] for w in done) / len(done), 2),
            "idx_avg": round(sum(w["idx"] for w in done) / len(done), 2),
            "fazla_getiri": round(mean_ex, 2),
            "t_degeri": round(mean_ex / (sd / math.sqrt(len(ex))), 2) if sd else None,
            "kontrolu_gecen_hafta": sum(1 for x in ex if x > 0),
            "artida_hafta": sum(1 for w in done if w["pick_avg"] > 0),
            "secim_sayisi": len(allp),
            "artida_secim": round(100 * sum(1 for p in allp if p["ret"] > 0) / len(allp)),
            "stop_orani": round(100 * sum(1 for p in allp if p["outcome"] == "stop") / len(allp)),
            "hedef_orani": round(100 * sum(1 for p in allp if p["outcome"] == "hedef") / len(allp)),
            "net_pick_avg": round(sum(w["pick_avg"] for w in done) / len(done) - COST, 2),
        })
    ics = [w["ic"] for w in weeks if w.get("ic") is not None]
    if len(ics) >= 5:
        m = sum(ics) / len(ics)
        sdv = math.sqrt(sum((x - m) ** 2 for x in ics) / (len(ics) - 1))
        summ.update({"ic_avg": round(m, 4), "ic_t": round(m / (sdv / math.sqrt(len(ics))), 2) if sdv else None,
                     "ic_pozitif_hafta": sum(1 for x in ics if x > 0), "ic_hafta": len(ics)})
    out = {"uretim": str(pd.Timestamp.now().date()), "ozet": summ, "weeks": weeks}
    os.makedirs("docs", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    print(json.dumps(summ, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else 52)
