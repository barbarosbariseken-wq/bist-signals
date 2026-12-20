"""📅 Haftalık yükselebilecekler: geçmiş haftalarda en çok kazandıran hisselerin, yükselişten ÖNCEKİ cuma kapanışındaki ortak özelliklerini bulur,
bunlardan bir puan öğrenir ve puanı daha önce görmediği haftalarda sınar. Sekme sadece bu testten geçerse "güvenilir" olur.

Kurgu (ileriye bakma yok):
  • Özellikler cuma kapanışıyla ölçülür, alış pazartesi AÇILIŞI, satış cuma kapanışı (tavan testindeki dersten), masraf %0,4.
  • Kazananlar = o hafta getirisi en yüksek %10.
  • Öğrenme ilk %60 hafta, sınama son %40 hafta (model bu haftaları hiç görmedi).
  • Ölçü: her hafta puanı en yüksek 10 hisse alınsaydı ortalama haftalık getiri vs tüm hisselerin ortalaması; kazananlar listesine isabet.
Ayrıca her hafta seçilen 10 hissenin GERÇEK sonucu (ileriye dönük karne) docs/haftalik.json'da birikir.
Kullanım: python haftalik_ogren.py [hafta_sayısı=104]"""
import json
import os
import sys
from datetime import date, timedelta

import numpy as np
import pandas as pd
import yfinance as yf

HAFTA = int(sys.argv[1]) if len(sys.argv) > 1 else 104
N_SEC = 10
MASRAF = 0.4
OUT = "docs/haftalik.json"

OZ = {  # özellik: açıklama
    "d5": "son 1 hafta getirisi %",
    "d20": "son 1 ay getirisi %",
    "d60": "son 3 ay getirisi %",
    "rsi": "RSI (14)",
    "e20_uzak": "fiyatın 20 günlük ortalamaya uzaklığı %",
    "e50_uzak": "fiyatın 50 günlük ortalamaya uzaklığı %",
    "hacim_or": "son 5 gün hacmi / 20 gün hacmi",
    "atrp": "günlük ortalama hareket % (ATR)",
    "poz52": "52 haftalık aralıktaki yeri (0=dip, 1=zirve)",
    "zirve20_uzak": "20 günlük zirveye uzaklık %",
    "sikisma": "Bollinger genişliği / 6 aylık ortalaması (düşük = sıkışma)",
    "kapanis_gucu": "cuma kapanışının haftalık aralıktaki yeri (1 = haftanın tepesinde)",
    "yukari_gun": "son 10 günde yükselen gün sayısı",
    "endeks_rel": "son 1 ayda BIST 100'e göre fark %",
}


def rsi(c, n=14):
    d = c.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def ozellikler(d, xu):
    c, h, l, o, v = d["Close"], d["High"], d["Low"], d["Open"], d["Volume"]
    f = pd.DataFrame(index=d.index)
    f["d5"] = c.pct_change(5) * 100
    f["d20"] = c.pct_change(20) * 100
    f["d60"] = c.pct_change(60) * 100
    f["rsi"] = rsi(c)
    f["e20_uzak"] = (c / c.ewm(span=20, adjust=False).mean() - 1) * 100
    f["e50_uzak"] = (c / c.ewm(span=50, adjust=False).mean() - 1) * 100
    f["hacim_or"] = v.rolling(5).mean() / v.rolling(20).mean()
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    f["atrp"] = tr.rolling(14).mean() / c * 100
    lo, hi = l.rolling(250, min_periods=120).min(), h.rolling(250, min_periods=120).max()
    f["poz52"] = (c - lo) / (hi - lo)
    f["zirve20_uzak"] = (c / h.rolling(20).max() - 1) * 100
    bw = c.rolling(20).std() / c.rolling(20).mean()
    f["sikisma"] = bw / bw.rolling(120, min_periods=60).mean()
    wh, wl = h.rolling(5).max(), l.rolling(5).min()
    f["kapanis_gucu"] = (c - wl) / (wh - wl)
    f["yukari_gun"] = (c.diff() > 0).rolling(10).sum()
    if xu is not None:
        f["endeks_rel"] = f["d20"] - (xu.pct_change(20) * 100).reindex(f.index)
    return f


def indir(syms, **kw):
    out = {}
    for i in range(0, len(syms), 40):
        ch = syms[i:i + 40]
        df = yf.download([s + ".IS" for s in ch], group_by="ticker", auto_adjust=True, progress=False, threads=True, **kw)
        for s in ch:
            try:
                x = df[s + ".IS"].dropna(subset=["Close"])
                if len(x) > 150:
                    out[s] = x
            except Exception:
                pass
    return out


def sira_uyum(tahmin_sira, getiri):
    """Spearman: tahmin edilen sıra ile gerçek getiri sırası ne kadar uyuşuyor (1 = birebir, 0 = rastgele). scipy gerektirmez."""
    a = pd.Series(tahmin_sira, dtype=float).rank().values
    b = (-pd.Series(getiri, dtype=float)).rank().values
    if len(a) < 3 or np.std(a) == 0 or np.std(b) == 0:
        return np.nan
    return float(np.corrcoef(a, b)[0, 1])


def lojistik(X, y, l2=1.0, it=400, lr=0.1):
    w = np.zeros(X.shape[1]); b = 0.0
    for _ in range(it):
        p = 1 / (1 + np.exp(-(X @ w + b)))
        g = p - y
        w -= lr * (X.T @ g / len(y) + l2 * w / len(y))
        b -= lr * g.mean()
    return w, b


def main():
    data = json.load(open("docs/data.json"))
    syms = [x["s"] for x in sorted([x for x in data["stocks"] if (x.get("hacim") or 0) >= 10], key=lambda x: -x["hacim"])][:320]
    gun = indir(syms, period=f"{int(HAFTA / 52 * 365) + 400}d", interval="1d")
    xu = yf.download("XU100.IS", period=f"{int(HAFTA / 52 * 365) + 400}d", interval="1d", auto_adjust=True, progress=False)
    if isinstance(xu.columns, pd.MultiIndex):
        xu.columns = xu.columns.get_level_values(0)
    xuc = xu["Close"] if len(xu) else None
    print("hisse:", len(gun))
    satirlar = []
    for s, d in gun.items():
        f = ozellikler(d, xuc)
        wk = d.index.to_period("W-FRI")
        for per, g in d.groupby(wk):
            if len(g) < 3:
                continue
            ilk, son = g.index[0], g.index[-1]
            onceki = d.index[d.index < ilk]
            if len(onceki) < 130:
                continue
            fi = onceki[-1]                                   # önceki cuma (son işlem günü) kapanışı
            row = f.loc[fi].to_dict()
            row.update({"s": s, "hafta": str(per.end_time.date()), "getiri": (g["Close"].iloc[-1] / g["Open"].iloc[0] - 1) * 100 - MASRAF,
                        "acilis_bosluk": (g["Open"].iloc[0] / d.loc[fi, "Close"] - 1) * 100})
            satirlar.append(row)
    df = pd.DataFrame(satirlar).replace([np.inf, -np.inf], np.nan)
    df = df[df["hafta"] >= str(date.today() - timedelta(days=HAFTA * 7 + 7))]
    oz = [k for k in OZ if k in df.columns]
    df = df.dropna(subset=oz + ["getiri"])
    df["kazanan"] = df.groupby("hafta")["getiri"].transform(lambda x: x >= x.quantile(0.9)).astype(int)
    haftalar = sorted(df["hafta"].unique())
    print("hafta:", len(haftalar), "örnek:", len(df))

    # 🔎 her hafta en çok kazandıranlar (sadece günlük kayıtta; sitede gösterilmiyor)
    for hf in haftalar[-8:]:
        top = df[df.hafta == hf].nlargest(5, "getiri")
        print("Hafta", hf, "en çok kazandıranlar:", ", ".join(f"{r.s} %{r.getiri:+.1f}" for r in top.itertuples()))

    # ortak özellikler: kazananların ön-hafta medyanı vs diğerleri (+ dilimlere göre kazanma oranı)
    ortak = []
    base = df["kazanan"].mean()
    for k in oz:
        q = pd.qcut(df[k], 5, labels=False, duplicates="drop")
        oran = df.groupby(q)["kazanan"].mean()
        if len(oran) < 3:
            continue
        en = int(oran.idxmax())
        lo, hi = df[k][q == en].min(), df[k][q == en].max()
        ortak.append({"oz": k, "ad": OZ[k], "kazanan_medyan": round(float(df[df.kazanan == 1][k].median()), 2),
                      "diger_medyan": round(float(df[df.kazanan == 0][k].median()), 2), "en_iyi_dilim": [round(float(lo), 2), round(float(hi), 2)],
                      "dilim_kazanma_%": round(100 * float(oran.max()), 1), "kaldirac": round(float(oran.max() / base), 2)})
    ortak.sort(key=lambda x: -x["kaldirac"])

    # öğren (ilk %60) → sına (son %40)
    kes = haftalar[int(len(haftalar) * 0.6)]
    tr, te = df[df.hafta < kes], df[df.hafta >= kes]
    # dilim özellikleri: her özelliğin 5'li dilimi (doğrusal olmayan ilişkiyi yakalar), sınırlar öğrenme verisinden
    sinir = {k: np.unique(np.nanquantile(tr[k], [0.2, 0.4, 0.6, 0.8])) for k in oz}

    def X_of(x):
        cols = []
        for k in oz:
            b = np.digitize(x[k].values, sinir[k])
            for j in range(len(sinir[k]) + 1):
                cols.append((b == j).astype(float))
        return np.vstack(cols).T
    w, b0 = lojistik(X_of(tr), tr["kazanan"].values, l2=5.0)
    te = te.copy()
    te["puan"] = X_of(te) @ w + b0

    def sepet(x, n=N_SEC):
        r = []
        for hf, g in x.groupby("hafta"):
            sec = g.nlargest(n, "puan")
            rc = sira_uyum(range(1, len(sec) + 1), sec["getiri"].values)
            r.append({"hafta": hf, "sec": sec["getiri"].mean(), "hepsi": g["getiri"].mean(), "isabet": sec["kazanan"].mean(),
                      "ilk3": sec["getiri"].iloc[:3].mean(), "son7": sec["getiri"].iloc[3:].mean(), "sira_kor": rc})
        return pd.DataFrame(r)
    sp = sepet(te)
    fark = sp["sec"] - sp["hepsi"]
    t = float(fark.mean() / (fark.std(ddof=1) / np.sqrt(len(fark)))) if len(fark) > 2 and fark.std() > 0 else 0.0
    test = {"ogrenme_hafta": len([h for h in haftalar if h < kes]), "sinama_hafta": int(len(sp)),
            "secim_ort_%": round(float(sp["sec"].mean()), 2), "hepsi_ort_%": round(float(sp["hepsi"].mean()), 2),
            "fark_%": round(float(fark.mean()), 2), "t": round(t, 2), "isabet_%": round(100 * float(sp["isabet"].mean()), 1),
            "taban_isabet_%": round(100 * float(te["kazanan"].mean()), 1), "yenen_hafta_%": round(100 * float((fark > 0).mean()), 1),
            "secim_medyan_%": round(float(sp["sec"].median()), 2),
            "ilk3_ort_%": round(float(sp["ilk3"].mean()), 2), "son7_ort_%": round(float(sp["son7"].mean()), 2),
            "ilk3_onde_%": round(100 * float((sp["ilk3"] > sp["son7"]).mean()), 1), "sira_kor": round(float(sp["sira_kor"].mean()), 3)}
    guvenilir = test["fark_%"] > 0.3 and t >= 2.0 and test["yenen_hafta_%"] >= 55
    durum = "güvenilir" if guvenilir else ("umut verici" if test["fark_%"] > 0 and t >= 1.0 else "belirsiz")

    # tüm veriyle yeniden öğren, son cuma kapanışına göre bu haftanın seçimi
    sinir = {k: np.unique(np.nanquantile(df[k], [0.2, 0.4, 0.6, 0.8])) for k in oz}
    w, b0 = lojistik(X_of(df), df["kazanan"].values, l2=5.0)
    son = []
    for s, d in gun.items():
        f = ozellikler(d, xuc).iloc[-1]
        if f[oz].isna().any() or not np.isfinite(f[oz].astype(float)).all():
            continue
        son.append({"s": s, **{k: float(f[k]) for k in oz}, "gun": str(d.index[-1].date())})
    sd = pd.DataFrame(son)
    sd["puan"] = X_of(sd) @ w + b0
    sd["olasilik"] = 1 / (1 + np.exp(-sd["puan"]))
    top = sd.nlargest(N_SEC, "puan")
    eslesme = lambda r: [o["ad"] for o in ortak[:6] if o["en_iyi_dilim"][0] <= r[o["oz"]] <= o["en_iyi_dilim"][1]][:3]
    secim = [{"sira": i + 1, "s": r["s"], "olasilik_%": round(100 * r["olasilik"], 1), "nedenler": eslesme(r)} for i, (_, r) in enumerate(top.iterrows())]

    # ileriye dönük karne: geçen haftanın seçimi bu hafta ne yaptı?
    eski = json.load(open(OUT)) if os.path.exists(OUT) else {}
    gecmis = eski.get("gecmis", [])
    if eski.get("secim") and eski.get("secim_tarihi"):
        bas = pd.Timestamp(eski["secim_tarihi"])
        r, hep, tek = [], [], []
        for i, x in enumerate(eski["secim"]):
            d = gun.get(x["s"])
            if d is None:
                continue
            g = d[d.index > bas]
            if len(g) >= 3:
                v = (g["Close"].iloc[min(4, len(g) - 1)] / g["Open"].iloc[0] - 1) * 100 - MASRAF
                r.append(v)
                tek.append({"sira": x.get("sira", i + 1), "s": x["s"], "getiri_%": round(float(v), 2)})
        for s, d in gun.items():
            g = d[d.index > bas]
            if len(g) >= 3:
                hep.append((g["Close"].iloc[min(4, len(g) - 1)] / g["Open"].iloc[0] - 1) * 100 - MASRAF)
        if r and not any(x["secim_tarihi"] == eski["secim_tarihi"] for x in gecmis):
            ts = pd.DataFrame(tek)
            kor = sira_uyum(ts["sira"].values, ts["getiri_%"].values) if len(ts) > 3 else None
            gecmis.append({"secim_tarihi": eski["secim_tarihi"], "secim_ort_%": round(float(np.mean(r)), 2), "hepsi_ort_%": round(float(np.mean(hep)), 2), "n": len(r),
                           "ilk3_ort_%": round(float(ts[ts.sira <= 3]["getiri_%"].mean()), 2), "son7_ort_%": round(float(ts[ts.sira > 3]["getiri_%"].mean()), 2),
                           "sira_kor": None if kor is None or kor != kor else round(kor, 2), "hisseler": tek})
    son_gun = max(x["gun"] for x in son) if son else str(date.today())
    out = {"guncel": str(date.today()), "secim_tarihi": son_gun, "durum": durum, "test": test, "ortak": ortak[:8], "secim": secim,
           "gecmis": gecmis[-52:], "kurgu": "cuma kapanışı özellikleri → pazartesi açılış alış, cuma kapanış satış, %0,4 masraf; öğrenme ilk %60 hafta, sınama son %40"}
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("durum", "test", "secim")}, ensure_ascii=False, indent=1))
    print("ortak özellikler:")
    for o in ortak[:8]:
        print(f"  {o['ad']}: kazananlar {o['kazanan_medyan']} vs diğerleri {o['diger_medyan']} · en iyi dilim {o['en_iyi_dilim']} → kazanma %{o['dilim_kazanma_%']} (x{o['kaldirac']})")


if __name__ == "__main__":
    main()
