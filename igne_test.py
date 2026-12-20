"""İğne testi: gün içinde stop seviyesinin altına inen fiyat 'iğne' mi (stop avı, geri döner) yoksa 'gerçek kırılım' mı?
Uzman trader'ların kullandığı okuma kurallarını son ~60 günün 5 dakikalık verisinde sınar.

Seviye (L): bizim günlük stop mantığı = açılış × (1 - ATR%) ve klasik stop yeri = önceki günün en düşüğü.
Her hisse-günde fiyatın L'nin altına ilk indiği an bir 'olay'. Her kural için: ne zaman satardı, sonuç ne olurdu?
Sonuç = satış fiyatı / L - 1 (sattıysa) ya da ertesi gün kapanışı / L - 1 (satmadıysa, yani tutmaya devam etseydi).

Kurallar:
  A  anında: L'ye değer değmez sat (klasik stop emri)
  B  10 dk: L'nin altında 10 dk kesintisiz kalırsa sat (şu an canlıda kullanılan)
  C  5 dk mum kapanışı L'nin altında
  D  üst üste iki 5 dk kapanış L'nin altında
  E  kapanış altında + hacim ortalamanın ≥1,5 katı, ya da iki kapanış altında
  F  iğne okuma: L'yi delip uzun alt fitille geri kapanırsa (stop avı) yeni sınır iğnenin dibi; yoksa E
  G  15 dk mum kapanışı L'nin altında
  H  F + endeks filtresi: BIST 100 de günün açılışının altındaysa kırılımı daha erken kabul et (C), değilse F
Hepsinde 'sert kırılma' (L'nin %2 altı) beklemeden satar; B-H açılışın ilk 30 dakikasında sert kırılma dışında satmaz."""
import json
import sys

import numpy as np
import pandas as pd
import yfinance as yf

N = int(sys.argv[1]) if len(sys.argv) > 1 else 120
SEV = 0.02
MUTE_BARS = 6   # 10:00-10:30


def load():
    d = json.load(open("docs/data.json"))
    st = sorted([x for x in d["stocks"] if x.get("hacim")], key=lambda x: -x["hacim"])[:N]
    return [x["s"] for x in st]


def dl(syms, **kw):
    out = {}
    for i in range(0, len(syms), 25):
        ch = syms[i:i + 25]
        df = yf.download([s + ".IS" for s in ch], group_by="ticker", auto_adjust=False, progress=False, threads=True, **kw)
        for s in ch:
            try:
                x = df[s + ".IS"].dropna(subset=["Close"])
                if len(x):
                    out[s] = x
            except Exception:
                pass
    return out


def atr_pct(d):
    h, l, c = d["High"], d["Low"], d["Close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return (tr.rolling(14).mean() / c * 100).shift(1)   # dünkü bilgiyle


def rules(bars, L, idx_below_open):
    """bars: o,h,l,c,v dizileri (gün). Dönen: {kural: (bar_index, fiyat) ya da None}"""
    o, h, l, c, v = bars
    n = len(c)
    res = {}
    first = next((i for i in range(n) if l[i] < L), None)
    if first is None:
        return None, res
    sev = L * (1 - SEV)

    def severe(i):
        return l[i] < sev

    # A
    res["A"] = (first, min(o[first], L))
    # yardımcı: sert kırılma kontrolü i anında
    def walk(trigger):
        pend = {}
        for i in range(first, n):
            if severe(i):
                return (i, min(o[i], sev))
            if i < MUTE_BARS:
                continue
            r = trigger(i, pend)
            if r:
                return r
        return None

    # B: 10 dk kesintisiz altında: pierce sonrası iki mumun tepesi L altında
    def tB(i, p):
        if i >= 2 and l[i - 2] < L and h[i - 1] < L and h[i] < L:
            return (i, c[i])
        return None
    res["B"] = walk(tB)

    res["C"] = walk(lambda i, p: (i, c[i]) if c[i] < L else None)
    res["D"] = walk(lambda i, p: (i, c[i]) if i > 0 and c[i] < L and c[i - 1] < L else None)

    def vavg(i):
        a = v[max(0, i - 12):i]
        a = a[a > 0]
        return a.mean() if len(a) >= 3 else None

    def tE(i, p):
        if c[i] < L:
            va = vavg(i)
            if (va and v[i] >= 1.5 * va) or (i > 0 and c[i - 1] < L):
                return (i, c[i])
        return None
    res["E"] = walk(tE)

    def tF(i, p):
        rng = h[i] - l[i]
        if l[i] < L and c[i] >= L and rng > 0 and (min(o[i], c[i]) - l[i]) / rng >= 0.5:
            p["sweep"] = min(p.get("sweep", 1e18), l[i])      # stop avı: iğnenin dibi yeni sınır
        if "sweep" in p:
            if c[i] < p["sweep"]:
                return (i, c[i])
            return None
        return tE(i, p)
    res["F"] = walk(tF)

    def tG(i, p):
        if (i + 1) % 3 == 0 and c[i] < L:
            return (i, c[i])
        return None
    res["G"] = walk(tG)

    def tH(i, p):
        if idx_below_open is not None and idx_below_open[i]:
            return (i, c[i]) if c[i] < L else None
        return tF(i, p)
    res["H"] = walk(tH)

    # I: veriye göre birleşik okuma (açılış susturması yok):
    #    hisse tek başına düşüyorsa (endeks yukarıdayken L'yi deldi) → anında; yoksa 5 dk kapanışını bekle:
    #    altında kapanırsa sat; uzun alt fitille üstte kapanırsa iğne → yeni sınır iğnenin dibi
    def walk0(trigger):
        p = {}
        for i in range(first, n):
            if severe(i):
                return (i, min(o[i], sev))
            r = trigger(i, p)
            if r:
                return r
        return None

    def tI(i, p):
        if i == first and idx_below_open is not None and not idx_below_open[i]:
            return (i, min(o[i], L))
        rng = h[i] - l[i]
        if l[i] < L and c[i] >= L and rng > 0 and (min(o[i], c[i]) - l[i]) / rng >= 0.5:
            p["sweep"] = min(p.get("sweep", 1e18), l[i])
        if "sweep" in p:
            return (i, c[i]) if c[i] < p["sweep"] else None
        return (i, c[i]) if c[i] < L else None
    res["I"] = walk0(tI)
    res["J"] = walk0(lambda i, p: (i, c[i]) if c[i] < L else None)     # C, susturmasız

    def tK(i, p):   # I'nın iğnesiz hali: endeks yukarıdaysa anında, değilse kapanış
        if i == first and idx_below_open is not None and not idx_below_open[i]:
            return (i, min(o[i], L))
        return (i, c[i]) if c[i] < L else None
    res["K"] = walk0(tK)
    return first, res


def main():
    syms = load()
    intra = dl(syms, period="60d", interval="5m")
    daily = dl(syms, period="6mo", interval="1d")
    xu = yf.download("XU100.IS", period="60d", interval="5m", progress=False, auto_adjust=False)
    if isinstance(xu.columns, pd.MultiIndex):
        xu.columns = xu.columns.get_level_values(0)
    xu_open = {}
    for day, g in xu.groupby(xu.index.date):
        xu_open[day] = (g.index, (g["Close"] < g["Open"].iloc[0]).values)
    rows = []
    for s, d5 in intra.items():
        dd = daily.get(s)
        if dd is None or len(dd) < 20:
            continue
        ap = atr_pct(dd)
        ap.index = ap.index.date
        prev_low = dd["Low"].shift(1)
        prev_low.index = prev_low.index.date
        dclose = dd["Close"].copy()
        dclose.index = dclose.index.date
        days = sorted(set(d5.index.date))
        for di, day in enumerate(days[:-1]):
            g = d5[d5.index.date == day]
            if len(g) < 40 or day not in ap.index or pd.isna(ap.get(day)):
                continue
            nxt = days[di + 1]
            c_next = dclose.get(nxt)
            if c_next is None or pd.isna(c_next):
                continue
            bars = tuple(g[k].values.astype(float) for k in ("Open", "High", "Low", "Close", "Volume"))
            ib = None
            if day in xu_open:
                ti, bo = xu_open[day]
                m = dict(zip(ti, bo))
                ib = np.array([m.get(t, False) for t in g.index])
            for tip, L in (("gunluk", bars[0][0] * (1 - ap[day] / 100)), ("dunku_dip", prev_low.get(day))):
                if L is None or pd.isna(L) or bars[0][0] <= L:     # açılış zaten altındaysa (boşluklu açılış) ayrı konu
                    continue
                first, res = rules(bars, L, ib)
                if first is None:
                    continue
                o, h, l, c, v = bars
                rng = h[first] - l[first]
                wick = (min(o[first], c[first]) - l[first]) / rng if rng > 0 else 0
                va = v[max(0, first - 12):first]
                va = va[va > 0]
                vr = v[first] / va.mean() if len(va) >= 3 else None
                row = {"s": s, "gun": str(day), "tip": tip, "L": L, "bar": first, "kapanis_ustte": bool(c[first] >= L), "fitil": round(wick, 2),
                       "hacim_kat": None if vr is None else round(float(vr), 2), "endeks_dusuk": None if ib is None else bool(ib[first]),
                       "gun_sonu": float(c[-1] / L - 1) * 100, "ertesi": float(c_next / L - 1) * 100, "gun_dip": float(l.min() / L - 1) * 100}
                for k, r in res.items():
                    row[k] = None if r is None else round(float(r[1] / L - 1) * 100, 3)
                rows.append(row)
    df = pd.DataFrame(rows)
    out = {"olay": len(df), "hisse": int(df["s"].nunique()) if len(df) else 0, "kurallar": {}, "okuma": {}}
    for tip in ("gunluk", "dunku_dip"):
        x = df[df.tip == tip]
        if not len(x):
            continue
        tut = x["ertesi"]
        kr = {"hic_satma": {"ort": round(tut.mean(), 3), "medyan": round(tut.median(), 3), "satis": 0}}
        for k in "ABCDEFGHIJK":
            sold = x[k].notna()
            r = np.where(sold, x[k], tut)
            whip = (sold & (tut > 0)).sum()
            kr[k] = {"ort": round(float(np.mean(r)), 3), "medyan": round(float(np.median(r)), 3), "satis": round(100 * sold.mean(), 1),
                     "bosuna_satis": round(100 * whip / max(1, sold.sum()), 1),
                     "kotu_kuyruk": round(float(np.percentile(r, 10)), 3)}
        out["kurallar"][tip] = {"n": int(len(x)), **kr}
        # okuma: hangi işaret gerçek kırılımı / iğneyi haber veriyor?
        def oran(m):
            y = x[m]
            return {"n": int(len(y)), "ertesi_ustte_%": round(100 * (y["ertesi"] > 0).mean(), 1) if len(y) else None,
                    "ertesi_ort": round(y["ertesi"].mean(), 2) if len(y) else None, "gun_sonu_ort": round(y["gun_sonu"].mean(), 2) if len(y) else None}
        out["okuma"][tip] = {
            "hepsi": oran(x.index == x.index),
            "iğne (uzun alt fitil + üstte kapanış)": oran((x.fitil >= 0.5) & x.kapanis_ustte),
            "altında kapanış": oran(~x.kapanis_ustte),
            "altında kapanış + hacim ≥1,5x": oran(~x.kapanis_ustte & (x.hacim_kat >= 1.5)),
            "altında kapanış + düşük hacim": oran(~x.kapanis_ustte & (x.hacim_kat < 1)),
            "endeks de düşüyor": oran(x.endeks_dusuk == True),
            "endeks yukarıda": oran(x.endeks_dusuk == False),
            "ilk 30 dk": oran(x.bar < MUTE_BARS),
            "öğleden sonra": oran(x.bar >= 48),
        }
    json.dump(out, open("docs/igne_test.json", "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
