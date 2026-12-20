"""🧪 Strateji laboratuvarı: hangi alım stratejisi gerçekten kazandırıyor?
Her strateji için son N işlem gününde:
  • Sinyal günün kapanışında bilinir → ertesi gün AÇILIŞTA alınır (tavan testindeki dersten), masraf %0,4.
  • Çıkış: sitenin kendi kuralları (karar(): kademeli stop, günlük stop, ÇIK kuralları) ya da 10 işlem günü.
  • Kontrol grubu: aynı günlerde rastgele likit hisseye aynı kurallarla giriş.
  • Ölçü: işlem başına ortalama net getiri, kontrolden farkı (t), dönemin iki yarısında da tutuyor mu.
"Canlıya al" şartı: kontrolden en az +%0,3 iyi, t ≥ 2, iki yarıda da pozitif fark. Sonuç docs/strateji_lab.json;
ajan_canli.py sadece testi geçen stratejileri sanal portföyle canlıda çalıştırır. Her cumartesi yeniden çalışır:
tutmayan strateji kendiliğinden kapanır, yeni tutan açılır."""
import json
import os
import random
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import RISK_MIN, build, clean, download_frames
from strateji import ACIKLAMA, AD, gostergeler, kirilim_mi
from tut_karar import karar

OUT = os.path.join("docs", "strateji_lab.json")
SURE = 10
MASRAF = 0.4
KONTROL_ORAN = 0.04


def plan_stop(p, atrp):
    pct = min(10.0, max(3.0, 2 * (atrp or 3.0)))
    return p * (1 - pct / 100)


def main(n_days=250):
    random.seed(7)
    global AJ
    try:
        AJ = json.load(open(os.path.join("docs", "ajanlar.json"), encoding="utf-8"))
    except Exception:
        AJ = {}
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "2y")
    raw = yf.download(INDEX_SYMBOL, period="2y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    days = sorted(set(d for df in frames.values() for d in df.index[-(n_days + SURE + 1):]))[-(n_days + SURE + 1):]
    gun0 = days[0]
    # göreli güç: her cuma en iyi 10 (likit)
    gostr = {}
    for t, df in frames.items():
        if len(df) >= 280:
            gostr[t] = gostergeler(df, idx)
    cumalar = sorted(set(d for d in days if d.weekday() == 4))
    guc_sec = {}
    for d in cumalar:
        sc = []
        for t, g in gostr.items():
            if d in g.index and pd.notna(g.loc[d, "guc_puan"]):
                df = frames[t]
                i = df.index.get_loc(d)
                dd = df.iloc[max(0, i - 19):i + 1]
                if float((dd["Close"] * dd["Volume"]).mean()) >= MIN_AVG_TL_VOLUME:
                    sc.append((g.loc[d, "guc_puan"], t))
        guc_sec[d] = {t for _, t in sorted(sc, reverse=True)[:10]}
    islemler = []
    for t, df in frames.items():
        if t not in gostr:
            continue
        g = gostr[t]
        h, l, c = df["High"].values.astype(float), df["Low"].values.astype(float), df["Close"].values.astype(float)
        pos0 = df.index.searchsorted(gun0)
        cache = {}

        def rec(i):
            if i not in cache:
                dd = df.iloc[max(0, i - 259):i + 1]
                ib = idx[idx.index <= df.index[i]]
                r20 = (float(ib.iloc[-1]) / float(ib.iloc[-21]) - 1) * 100 if len(ib) > 21 else 0.0
                try:
                    cache[i] = build(t, dd, r20)
                except Exception:
                    cache[i] = None
            return cache[i]

        mesgul = {}                                      # strateji -> pozisyon bitiş indeksi (aynı hissede üst üste girme)
        for i in range(max(pos0, 260), len(df) - SURE - 1):
            dd = df.iloc[max(0, i - 19):i + 1]
            if float((dd["Close"] * dd["Volume"]).mean()) < MIN_AVG_TL_VOLUME:
                continue
            d = df.index[i]
            sinyal = []
            if g["trend"].iloc[i] and kirilim_mi(h, l, c, i):
                sinyal.append("kirilim")
            for k in ("zirve", "sikisma", "geri", "bosluk"):
                if bool(g[k].iloc[i]):
                    sinyal.append(k)
            if d in guc_sec and t in guc_sec[d]:
                sinyal.append("guc")
            if random.random() < KONTROL_ORAN:
                sinyal.append("kontrol")
            sinyal = [s_ for s_ in sinyal if mesgul.get(s_, -1) < i]
            if not sinyal:
                continue
            x = rec(i)
            if not x:
                continue
            giris = float(df["Open"].iloc[i + 1])
            if not giris or giris <= 0 or giris >= c[i] * 1.095:      # tavanda açılış: alınamaz
                continue
            stop_ = plan_stop(giris, x.get("atrp"))
            tgt = giris + 2 * (giris - stop_)
            peak, cikis, j_son = giris, None, None
            for j in range(1, SURE + 1):
                xj = rec(i + j)
                if not xj:
                    break
                try:
                    kj = karar(xj, giris, stop_, RISK_MIN, days_held=j - 1, target=tgt, peak=peak, acilis=float(df["Open"].iloc[i + j]))
                except Exception:
                    break
                peak = max(peak, xj["p"])
                j_son = j
                if kj["seviye"] == "cik":
                    cikis = xj["p"]
                    break
            if j_son is None:
                continue
            if cikis is None:
                cikis = float(c[i + j_son])
            net = (cikis / giris - 1) * 100 - MASRAF
            for s_ in sinyal:
                islemler.append({"s": s_, "t": t, "gun": str(d.date()), "net": net, "gun_say": j_son})
                mesgul[s_] = i + j_son
    df_ = pd.DataFrame(islemler)
    kontrol = df_[df_.s == "kontrol"]
    orta = sorted(df_.gun.unique())[len(df_.gun.unique()) // 2]
    out = {"gun": n_days, "kurgu": "sinyal kapanışta → ertesi gün açılışta alış; çıkış sitenin kuralları (ÇIK) ya da 10 gün; masraf %0,4; kontrol = aynı günlerde rastgele likit hisse",
           "kontrol": {"n": int(len(kontrol)), "ort": round(float(kontrol.net.mean()), 3), "kazanan_%": round(100 * float((kontrol.net > 0).mean()), 1)},
           "stratejiler": []}
    for k in AD:
        x = df_[df_.s == k]
        if len(x) < 30:
            out["stratejiler"].append({"key": k, "ad": AD[k], "aciklama": ACIKLAMA[k], "n": int(len(x)), "canli": False, "durum": "az veri"})
            continue
        m, mk = float(x.net.mean()), float(kontrol.net.mean())
        se = np.sqrt(x.net.var(ddof=1) / len(x) + kontrol.net.var(ddof=1) / len(kontrol))
        tt = (m - mk) / se if se > 0 else 0
        y1, y2 = x[x.gun < orta], x[x.gun >= orta]
        k1, k2 = kontrol[kontrol.gun < orta], kontrol[kontrol.gun >= orta]
        f1 = float(y1.net.mean() - k1.net.mean()) if len(y1) > 10 else None
        f2 = float(y2.net.mean() - k2.net.mean()) if len(y2) > 10 else None
        canli = (m - mk) >= 0.3 and tt >= 2 and (f1 or 0) > 0 and (f2 or 0) > 0
        durum = "✅ testten geçti" if canli else ("🟡 umut verici" if (m - mk) > 0 and tt >= 1 else "❌ kontrolden iyi değil")
        # 🔁 gerçek (canlı sanal) işlemler testi yalanlıyorsa ajan durur: en az 20 kapanmış işlem ve ortalama net getiri,
        # testteki kontrol grubunun altında ve anlamlı (t ≤ -2) → canlı kapanır. Yeterli işlem yoksa test kararı geçerli.
        gercek = None
        try:
            isl = ((AJ.get("ajanlar") or {}).get(k) or {}).get("islemler") or []
            g_ = np.array([t_["net"] for t_ in isl if t_.get("net") is not None])
            if len(g_) >= 5:
                gt = (g_.mean() - mk) / (g_.std(ddof=1) / np.sqrt(len(g_))) if len(g_) > 1 and g_.std(ddof=1) > 0 else 0
                gercek = {"n": int(len(g_)), "ort": round(float(g_.mean()), 2), "t_kontrol": round(float(gt), 2)}
                if len(g_) >= 20 and g_.mean() < mk and gt <= -2:
                    canli, durum = False, "⛔ canlıda tutmadı (gerçek işlemler kontrolün altında)"
        except Exception as e:
            print("gerçek işlemler okunamadı:", repr(e))
        out["stratejiler"].append({"key": k, "ad": AD[k], "aciklama": ACIKLAMA[k], "n": int(len(x)), "ort": round(m, 3), "medyan": round(float(x.net.median()), 3),
                                   "kazanan_%": round(100 * float((x.net > 0).mean()), 1), "fark": round(m - mk, 3), "t": round(float(tt), 2),
                                   "ilk_yari_fark": None if f1 is None else round(f1, 3), "ikinci_yari_fark": None if f2 is None else round(f2, 3),
                                   "ort_gun": round(float(x.gun_say.mean()), 1), "kotu10": round(float(np.percentile(x.net, 10)), 2),
                                   "canli": bool(canli), "durum": durum, "gercek": gercek})
    out["stratejiler"].sort(key=lambda r: -(r.get("fark") or -99))
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 250)
