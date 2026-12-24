"""🎓 Akşam okulu: usta yöntemleri (ustalar.py) her akşam arşivdeki (veri dalı) 5 dakikalık bütün günlerde yeniden sınanır.
Dürüstlük: ayar dönemin İLK yarısında seçilir, hiç görmediği İKİNCİ yarıda ölçülür; yanına aynı saatte, aynı planla RASTGELE hisse alımı konur.
Masraf: alışta 1 adım yukarı, satışta 1 adım aşağı. Mum içinde önce stop varsayılır. Sınıfı geçen: iki yarıda da kârlı, ikinci yarıda rastgeleden iyi (gün bazında t ≥ 2), en az 40 işlem.
Geçen yöntem Vur-Kaç'ta gerçek (sanal) para alabilir; geçemeyen gölgede kalır. Ayrıca sıradan seviye kontrolü: Fibonacci oranları yerine 0,30 / 0,44 / 0,56 ile aynı test.
  python okul.py ARSIV_KLASORU → docs/okul.json"""
import json
import math
import os
import sys
from datetime import datetime

import numpy as np
import ustalar as U
from ustalar import njit

SON_GUN, MIN_TL, BAR, KAPAT = 120, 50e6, 96, 94


@njit
def adim(p):
    return .01 if p < 20 else .02 if p < 50 else .05 if p < 100 else .1 if p < 250 else .25 if p < 500 else .5 if p < 1000 else 1.0 if p < 2500 else 2.5


@njit
def sonuc(o, h, l, c, b, st, R, iz, sure):
    """b mumundan sonraki mumun açılışında alış → net %, çıkış mumu"""
    e = o[b + 1]
    if not (e > 0):
        return np.nan
    g = e + adim(e); st = min(st, g * 0.997); hd = g + R * (g - st) if R > 0 else 1e18; mx = g; n = sure // 5
    for i in range(b + 1, KAPAT + 1):
        if i >= KAPAT or i - b - 1 >= n:
            return ((o[i] - adim(o[i])) / g - 1) * 100
        if l[i] <= st:
            f = min(o[i], st) if i > b + 1 else st
            return ((f - adim(f)) / g - 1) * 100
        if h[i] >= hd:
            return ((hd - adim(hd)) / g - 1) * 100
        mx = max(mx, h[i])
        if iz > 0:
            st = max(st, mx * (1 - iz / 100))
    return np.nan


@njit
def tara(y, a1, a2, o, h, l, c, v, onc, ph, ort, pay, ev):
    """Gün/hisse başına ilk sinyal: [gün, hisse, mum, stop]"""
    D, N, B = c.shape; out = []
    for d in range(D):
        for s in range(N):
            if not ev[d, s]:
                continue
            for b in range(3, 89):
                st = U.sinyal(y, a1, a2, o[d, s], h[d, s], l[d, s], c[d, s], v[d, s], b, onc[d, s], ph[d, s], ort[d, s] * pay[b])
                if st > 0:
                    out.append((float(d), float(s), float(b), st)); break
    return out


@njit
def kosu(X, cift, o, h, l, c, R, iz, sure):
    """X sinyalleri ve eş rastgele hisseler (cift: [n, k]) aynı çıkışla."""
    n, k = cift.shape; r = np.full(n, np.nan); q = np.full(n, np.nan)
    for i in range(n):
        d, s, b, st = int(X[i, 0]), int(X[i, 1]), int(X[i, 2]), X[i, 3]
        r[i] = sonuc(o[d, s], h[d, s], l[d, s], c[d, s], b, st, R, iz, sure)
        t = 0.0; m = 0
        for j in range(k):
            s2 = cift[i, j]; z = sonuc(o[d, s2], h[d, s2], l[d, s2], c[d, s2], b, st / c[d, s, b] * c[d, s2, b], R, iz, sure)
            if not np.isnan(z):
                t += z; m += 1
        if m:
            q[i] = t / m
    return r, q


@njit
def doldur(o, h, l, c, v):
    D, N, B = c.shape
    for d in range(D):
        for s in range(N):
            p = np.nan
            for b in range(B):
                if np.isnan(c[d, s, b]):
                    if not np.isnan(p):
                        o[d, s, b] = h[d, s, b] = l[d, s, b] = c[d, s, b] = p
                    v[d, s, b] = 0
                else:
                    p = c[d, s, b]


def yukle(kls):
    F = sorted(f for f in os.listdir(os.path.join(kls, "gun")) if f.endswith(".npz"))[-SON_GUN:]
    Z = [np.load(os.path.join(kls, "gun", f), allow_pickle=False) for f in F]
    S = sorted({str(s) for z in Z for s in z["s"]} - {"XU100"}); ix = {s: i for i, s in enumerate(S)}
    A = np.full((5, len(F), len(S), BAR), np.nan)
    for d, z in enumerate(Z):
        m = [(j, ix[str(s)]) for j, s in enumerate(z["s"]) if str(s) in ix]; a, b = [q[0] for q in m], [q[1] for q in m]
        f, v = z["f"], z["v"]
        for i in range(4):
            A[i, d, b] = f[a, :, i]
        A[4, d, b] = v[a]
    return [f[:-4] for f in F], S, A


def hazirla(A):
    o, h, l, c, v = A; doldur(o, h, l, c, v); D, N, B = c.shape
    onc, ph, ort = (np.full((D, N), np.nan) for _ in range(3))
    with np.errstate(all="ignore"):
        import warnings; warnings.simplefilter("ignore")
        onc[1:] = c[:-1, :, -1]; ph[1:] = np.nanmax(h, 2)[:-1]; gv = v.sum(2); ct = np.nansum(c * v, 2); tl = np.full((D, N), np.nan)
        for d in range(5, D):
            ort[d], tl[d] = np.nanmean(gv[max(0, d - 10):d], 0), np.nanmean(ct[max(0, d - 10):d], 0)
        lik = np.nanmean(ct, 0) >= MIN_TL
        kum = np.cumsum(v[:, lik].sum(1), 1); pay = np.nanmean(kum / kum[:, -1:], 0)              # günün b. mumuna kadar olağan hacim payı
        kaba = np.array([[adim(x) / x if x > 0 else 1 for x in r] for r in np.nan_to_num(c[:, :, 0])])
        ev = (tl >= MIN_TL) & (np.abs(o[:, :, 0] / onc - 1) < .12) & (kaba <= .003) & (c[:, :, 0] > 0)
    return o, h, l, c, v, onc, ph, ort, pay, ev


def ozet(d, r, q, m):
    m = m & ~np.isnan(r) & ~np.isnan(q)
    if m.sum() < 15:
        return None
    G = np.array([np.mean(r[m & (d == x)] - q[m & (d == x)]) for x in np.unique(d[m])])
    return {"n": int(m.sum()), "net": round(float(r[m].mean()), 3), "rast": round(float(q[m].mean()), 3), "t": round(float(G.mean() / (G.std() / math.sqrt(len(G)) + 1e-9)), 1), "kazanan": round(float((r[m] > 0).mean() * 100))}


def calis(A, gunler, S, tohum=7):
    H = hazirla(A); o, h, l, c, v, onc, ph, ort, pay, ev = H; D = len(gunler); orta = 5 + (D - 5) // 2; zar = np.random.default_rng(tohum); lik = [np.nonzero(e)[0] for e in ev]
    def dene(y, a1, a2):
        X = tara(y, float(a1), float(a2), o, h, l, c, v, onc, ph, ort, pay, ev)
        if len(X) < 30:
            return []
        X = np.array(X); cift = np.stack([zar.choice(lik[int(d)], 4) for d in X[:, 0]]); out = []
        for ad, K in U.CIKIS.items():
            r, q = kosu(X, cift, o, h, l, c, K["r"], K["iz"], K["sure"]); a, b = ozet(X[:, 0], r, q, X[:, 0] < orta), ozet(X[:, 0], r, q, X[:, 0] >= orta)
            if a and b:
                out.append({"p": [a1, a2], "cik": ad, "ilk": a, "son": b})
        return out
    R, tum = [], []
    for k in U.AD:
        T = [z for p in U.IZGARA[k] for z in dene(U.NO[k], *p)]; tum += T
        if not T:
            R.append({"k": k, "ad": U.AD[k], "anlat": U.ANLAT[k], "yok": True, "izin": False}); continue
        z = max(T, key=lambda z: z["ilk"]["net"])
        gec = z["ilk"]["net"] > 0 and z["son"]["net"] > 0 and z["son"]["net"] > z["son"]["rast"] and z["son"]["t"] >= 2 and z["son"]["n"] >= 40
        R.append({"k": k, "ad": U.AD[k], "anlat": U.ANLAT[k], "ayar": len(T), "izin": bool(gec), **z})
    siradan = [z for a in (.30, .44, .56) for m in (.025, .04) for z in dene(U.NO["fib"], a, m)]; fb = [z for z in tum if z["p"] in [list(p) for p in U.IZGARA["fib"]]]
    ort_ = lambda L, y: round(sum(z[y]["net"] for z in L) / len(L), 3) if L else None
    return {"zaman": datetime.now().isoformat(timespec="minutes"), "ilk": gunler[0], "son": gunler[-1], "gun": D, "orta": gunler[orta], "hisse": int(ev[-1].sum()), "ayar": len(tum), "iki_yari": sum(z["ilk"]["net"] > 0 and z["son"]["net"] > 0 for z in tum),
            "yontem": R, "fib": {"fib": ort_(fb, "son"), "siradan": ort_(siradan, "son")}, "pay": [round(float(x), 5) for x in pay],
            "bilgi": {S[i]: [round(float(np.nanmean(v[-10:, i].sum(1)))), round(float(np.nanmax(h[-1, i])), 4)] for i in np.nonzero(ev[-1])[0]}}


def main():
    g, S, A = yukle(sys.argv[1]); r = calis(A, g, S)
    json.dump(r, open(os.path.join("docs", "okul.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(r["gun"], "gün", r["hisse"], "hisse", r["ayar"], "ayar, iki yarıda da kârlı:", r["iki_yari"], r["fib"])
    for z in r["yontem"]:
        print(z["ad"], "GEÇTİ" if z["izin"] else "kaldı", z.get("p"), z.get("cik"), z.get("ilk"), z.get("son"))


if __name__ == "__main__":
    main()
