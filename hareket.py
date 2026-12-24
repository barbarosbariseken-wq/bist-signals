"""🔬 Hareket kaydı: bütün hisselerin 5 dakikalık hareketi her akşam arşivlenir; sert yükseliş ve çakılmaların ÖNCESİ sıradan anlarla karşılaştırılır.

arşiv  : 'veri' dalında gun/GUN.npz (o,h,l,c,v · tüm hisseler · Yahoo, herkese açık). İlk çalışmada son ~60 gün doldurulur, sonra her gün eklenir.
olay   : 5 dk mum kapanışından sonraki 30 dk içinde ≥ %3 yükseliş (yük) ya da ≥ %3 düşüş (düş). Özellikler SADECE o ana kadar bilinenlerle hesaplanır.
ölçüm  : özellik başına AUC (0,5 = hiç ayırmıyor), dönemin iki yarısı ayrı, günlerin kaçında aynı yönde; ikili birleşimler ilk yarıda seçilir, ikinci yarıda sınanır.
model  : iki lojistik model (yük, düş); ileri yürüyen sınama (geçmişte eğit, sonraki günlerde ölç). Vur-Kaç robotu bu modeli canlıda kullanır ve kendi karnesini tutar.

  python hareket.py ARSIV_KLASORU   → docs/hareket.json"""
import json
import math
import os
import sys
from datetime import datetime
from zoneinfo import ZoneInfo

import warnings

import numpy as np

warnings.filterwarnings("ignore", category=RuntimeWarning)      # gün başındaki eksik mumlar bilerek NaN

TZ, BAR, UFUK, ESIK, MASRAF, W = ZoneInfo("Europe/Istanbul"), 96, 6, 0.03, 0.4, 13
MIN_TL = 10e6                      # ölçüme girenler: son 10 günün ortalama cirosu ≥ 10 mn TL (arşive hepsi girer)
AD = {"r5": ("Son 5 dk değişim", "%"), "r15": ("Son 15 dk değişim", "%"), "r60": ("Son 1 saat değişim", "%"), "gun": ("Gün değişimi", "%"), "acl": ("Açılıştan beri", "%"),
      "bosluk": ("Açılış boşluğu", "%"), "tepe": ("Gün tepesine uzaklık", "%"), "dip": ("Gün dibinden yükseklik", "%"), "bant": ("Son 30 dk oynaklık", "%"),
      "sik": ("Oynaklık öncekine göre", "kat"), "hac": ("Günlük hacim hızı", "kat"), "hac15": ("Son 15 dk hacmi öncekine göre", "kat"), "alici": ("Yükselen mumların hacim payı", "%"),
      "fitil": ("Üst fitil payı (yukarıda satış)", "%"), "end15": ("Endeks son 15 dk", "%"), "endg": ("Endeks gün", "%"), "gen": ("Yükselen hisse oranı (15 dk)", "%"),
      "r5g": ("Son 5 gün getirisi", "%"), "saat": ("Günün saati", "sa")}
KEYS = list(AD)
LOGK = {"sik", "hac", "hac15"}     # kat olanlar logaritmayla hesaplanır


def ozellikler(o, h, l, c, v, G):
    """o..v: (hisse, 13) son 13 mum, sonuncusu biten mum; gün başında eksik olanlar NaN. G: ac, tepe, dip, kum, onc, ort, r5g (hisse başına), pay, x15, xg, saat (tek sayı).
    Döner (hisse, özellik). Arşivde ve canlıda AYNI fonksiyon çalışır."""
    with np.errstate(all="ignore"):
        p = c[:, -1]
        ilk = np.where(np.isnan(c[:, 0]), G["ac"], c[:, 0])
        geri = lambda n: np.where(np.isnan(c[:, -1 - n]), G["ac"], c[:, -1 - n])
        yz = lambda a, b: (a / b - 1) * 100
        top = lambda a: np.nansum(a, 1)
        r15 = yz(p, geri(3))
        b1 = (np.nanmax(h[:, -6:], 1) - np.nanmin(l[:, -6:], 1)) / p * 100
        eski = ~np.isnan(c[:, -9])
        b0 = np.where(eski, (np.nanmax(np.where(np.isnan(h[:, :-6]), -1, h[:, :-6]), 1) - np.nanmin(np.where(np.isnan(l[:, :-6]), 1e12, l[:, :-6]), 1)) / p * 100, np.nan)
        n0 = np.sum(~np.isnan(v[:, :-3]), 1)
        v15, v0 = top(v[:, -3:]) / 3, top(v[:, :-3]) / np.maximum(n0, 1)
        yuk = np.where(c[:, -6:] > o[:, -6:], 1.0, np.where(c[:, -6:] < o[:, -6:], 0.0, 0.5))
        vt = top(v[:, -6:])
        boy = top(h[:, -6:] - l[:, -6:])
        ft = top(h[:, -6:] - np.maximum(o[:, -6:], c[:, -6:]))
        sabit = lambda x: np.full(len(p), np.nan if x is None else float(x))
        F = {"r5": yz(p, geri(1)), "r15": r15, "r60": yz(p, ilk), "gun": yz(p, G["onc"]), "acl": yz(p, G["ac"]), "bosluk": yz(G["ac"], G["onc"]), "tepe": yz(p, G["tepe"]), "dip": yz(p, G["dip"]),
             "bant": b1, "sik": np.log((b1 + .05) / (b0 + .05)), "hac": np.log(np.maximum(G["kum"], 1) / np.maximum(G["ort"] * G["pay"], 1)), "hac15": np.log((v15 + 1) / (v0 + 1)),
             "alici": np.where(vt > 0, top(yuk * v[:, -6:]) / np.maximum(vt, 1) * 100, 50.0), "fitil": np.where(boy > 0, ft / np.maximum(boy, 1e-9) * 100, 0.0),
             "end15": sabit(G["x15"]), "endg": sabit(G["xg"]), "gen": sabit(np.nanmean(r15 > 0.05) * 100 if len(p) else None), "r5g": G["r5g"], "saat": sabit(G["saat"])}
    return np.stack([F[k] for k in KEYS], 1)


def girdi(M, X):
    """Model girdisi: eksik → ortanca, uçlar kırpılır, z ve z² (iki uçta da risk artabilir)."""
    X = np.where(np.isfinite(X), X, M["med"])
    z = (np.clip(X, M["lo"], M["hi"]) - M["mu"]) / M["sd"]
    return np.concatenate([np.ones((len(X), 1)), z, z * z - 1], 1)


def olasilik(M, X):
    A = girdi({k: np.asarray(M[k]) for k in ("med", "lo", "hi", "mu", "sd")}, np.asarray(X, float))
    s = lambda w: 1 / (1 + np.exp(-np.clip(A @ np.asarray(w), -30, 30)))
    return s(M["yuk"]), s(M["dus"])


def egit(X, yu, yd, ag):
    lo, hi = np.nanpercentile(X, [1, 99], axis=0)
    M = {"med": np.nanmedian(X, 0), "lo": lo, "hi": hi}
    Z = np.clip(np.where(np.isfinite(X), X, M["med"]), lo, hi)
    M["mu"], M["sd"] = Z.mean(0), Z.std(0) + 1e-9
    A = girdi(M, X)
    for ad, y in (("yuk", yu), ("dus", yd)):
        w = np.zeros(A.shape[1]); w[0] = math.log((y.mean() + 1e-4) / (1 - y.mean() + 1e-4))
        R = np.eye(len(w)) * 1e-3 * ag.sum(); R[0, 0] = 1e-6 * ag.sum()
        def kayip(w_):
            e = A @ w_
            return float((ag * (np.logaddexp(0, e) - y * e)).sum() + 0.5 * w_ @ R @ w_)
        L = kayip(w)
        for _ in range(40):
            q = 1 / (1 + np.exp(-np.clip(A @ w, -30, 30)))
            H = (A * (ag * q * (1 - q))[:, None]).T @ A + R
            d = np.linalg.solve(H, A.T @ (ag * (y - q)) - R @ w)
            k = 1.0
            while k > 1e-4 and kayip(w + k * d) > L:                             # nadir olayda tam adım ıraksayabilir: adımı küçült
                k /= 2
            if k <= 1e-4:
                break
            w = w + k * d; Y = kayip(w)
            if L - Y < 1e-6 * abs(L):
                break
            L = Y
        M[ad] = w
    return M


def auc(x, y):
    """Sıra temelli AUC (eşitlikler yarım sayılır)."""
    g = np.isfinite(x); x, y = x[g], y[g].astype(bool); n1 = int(y.sum()); n0 = len(y) - n1
    if n1 < 5 or n0 < 5:
        return None
    u, ters, say = np.unique(x, return_inverse=True, return_counts=True)
    r = (np.cumsum(say) - (say - 1) / 2)[ters]
    return float((r[y].sum() - n1 * (n1 + 1) / 2) / (n1 * n0))


# ---------- veri ----------
def indir(syms, period):
    """{gun: {sym: (96,5)}}: 10:00–17:55 arası 5 dk mumlar; işlem olmayan mumda fiyat son fiyat, hacim 0."""
    import yfinance as yf
    out = {}
    for i in range(0, len(syms), 40):
        ch = syms[i:i + 40]
        try:
            df = yf.download([s if s.startswith("^") else s + ".IS" for s in ch], period=period, interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirilemedi:", repr(e)[:100]); continue
        for s in ch:
            try:
                x = df[s + ".IS"].dropna(subset=["Close"])
            except KeyError:
                continue
            if not len(x):
                continue
            ix = x.index.tz_convert("Europe/Istanbul"); dk = (ix.hour * 60 + ix.minute - 600) // 5; A = x[["Open", "High", "Low", "Close", "Volume"]].to_numpy(float); gun = ix.strftime("%Y-%m-%d").to_numpy()
            for g in np.unique(gun):
                m = (gun == g) & (dk >= 0) & (dk < BAR)
                if m.sum() < 3:
                    continue
                B = np.full((BAR, 5), np.nan); B[np.asarray(dk)[m]] = A[m]; out.setdefault(str(g), {})[s] = B
    return out


def doldur(B):
    son = np.nan
    for i in range(len(B)):
        if np.isnan(B[i, 3]):
            if not np.isnan(son):
                B[i, :4], B[i, 4] = son, 0
        else:
            son = B[i, 3]
    return B


def arsivle(kls):
    os.makedirs(os.path.join(kls, "gun"), exist_ok=True)
    d = json.load(open(os.path.join("docs", "data.json"), encoding="utf-8"))
    syms = [x["s"] for x in d["stocks"]] + ["XU100"]
    var = {f[:-4] for f in os.listdir(os.path.join(kls, "gun")) if f.endswith(".npz")}
    an = datetime.now(TZ); bugun = str(an.date())
    yeni = indir(syms, "60d" if len(var) < 20 else "5d")
    for g, H in sorted(yeni.items()):
        if g == bugun and an.hour * 60 + an.minute < 18 * 60 + 20:
            continue                                                    # seans bitmeden bugünü yazma (Yahoo ~15 dk gecikmeli)
        yol = os.path.join(kls, "gun", g + ".npz")
        if g in var and len(np.load(yol)["s"]) >= len(H):
            continue
        s = sorted(H); A = np.stack([H[k] for k in s])
        np.savez_compressed(yol, s=np.array(s), f=np.round(A[:, :, :4] * 100).astype(np.float32), v=A[:, :, 4].astype(np.float32))
    print("arşiv:", len(os.listdir(os.path.join(kls, "gun"))), "gün")


def oku(kls, son=120):
    D = {}
    for f in sorted(os.listdir(os.path.join(kls, "gun")))[-son:]:
        z = np.load(os.path.join(kls, "gun", f)); A = np.concatenate([z["f"].astype(float) / 100, z["v"][:, :, None].astype(float)], 2)
        D[f[:-4]] = {s: doldur(A[i]) for i, s in enumerate(z["s"].tolist())}
    return D


# ---------- örnekler ----------
def ornekle(D):
    """Bütün günler için özellikler ve sonraki 30 dk. Döner: X, yük, düş, net30, gün no, (hisse, mum) + günlük hisse bilgisi (canlı için)."""
    gunler, hv, kap = sorted(D), {}, {}
    pay = np.zeros(BAR); parca = []
    for g in gunler:
        for s, B in D[g].items():
            if s != "XU100":
                pay += np.nan_to_num(B[:, 4]) * np.nan_to_num(B[:, 3]) / 1e6
    pay = np.cumsum(pay) / max(pay.sum(), 1e-9)
    for gi, g in enumerate(gunler):
        H, x = D[g], D[g].get("XU100")
        s = [k for k in H if k != "XU100" and len(hv.get(k, [])) >= 3 and np.mean([q[1] for q in hv[k]]) >= MIN_TL and kap.get(k)]
        if s:
            A = np.stack([H[k] for k in s]); o, h, l, c, v = (A[:, :, j] for j in range(5))
            ac = np.array([B[~np.isnan(B)][0] if (~np.isnan(B)).any() else np.nan for B in o])
            onc = np.array([kap[k][-1] for k in s]); onc = np.where(np.abs(ac / onc - 1) > .25, np.nan, onc)      # bölünme / hak kullanımı
            r5g = np.array([(kap[k][-1] / kap[k][-6] - 1) * 100 if len(kap[k]) > 5 else np.nan for k in s]); r5g = np.where(np.abs(r5g) > 62, np.nan, r5g)
            ort = np.array([np.mean([q[0] for q in hv[k]]) for k in s])
            tp, dp, km = np.fmax.accumulate(h, 1), np.fmin.accumulate(l, 1), np.nancumsum(v, 1)
            xo = next((z for z in x[:, 0] if not np.isnan(z)), None) if x is not None else None
            xk = kap.get("XU100", [None])[-1]
            for i in range(6, BAR - UFUK):
                a = max(0, i - W + 1); dol = lambda M: np.concatenate([np.full((len(s), W - (i + 1 - a)), np.nan), M[:, a:i + 1]], 1)
                x15 = (x[i, 3] / x[i - 3, 3] - 1) * 100 if x is not None else None
                F = ozellikler(dol(o), dol(h), dol(l), dol(c), dol(v), {"ac": ac, "tepe": tp[:, i], "dip": dp[:, i], "kum": km[:, i], "onc": onc, "ort": ort, "r5g": r5g, "pay": pay[i],
                                                                         "x15": x15, "xg": (x[i, 3] / (xk or xo) - 1) * 100 if x is not None and (xk or xo) else None, "saat": 10 + (i + 1) / 12})
                p = c[:, i]
                with np.errstate(all="ignore"):
                    ust, alt, son = np.nanmax(h[:, i + 1:i + 1 + UFUK], 1) / p - 1, np.nanmin(l[:, i + 1:i + 1 + UFUK], 1) / p - 1, c[:, i + UFUK] / p - 1
                    iyi = np.isfinite(p) & np.isfinite(son) & (np.abs(np.nan_to_num(F[:, KEYS.index("gun")])) < 9) & (np.nansum(v[:, max(0, i - 5):i + 1], 1) > 0)
                parca.append((F[iyi].astype(np.float32), ust[iyi] >= ESIK, alt[iyi] <= -ESIK, (son[iyi] * 100).astype(np.float32), np.full(iyi.sum(), gi, np.int32), np.array([(j, i) for j in np.where(iyi)[0]], np.int32).reshape(-1, 2)))
        for k, B in H.items():
            son = B[~np.isnan(B[:, 3]), 3]
            if len(son):
                kap[k] = (kap.get(k, []) + [float(son[-1])])[-7:]
                hv[k] = (hv.get(k, []) + [(float(np.nansum(B[:, 4])), float(np.nansum(B[:, 4] * B[:, 3])))])[-10:]
    bilgi = {k: [round(np.mean([q[0] for q in hv[k]])), round((kap[k][-1] / kap[k][-6] - 1) * 100, 2) if len(kap[k]) > 5 else None] for k in hv if k != "XU100" and len(hv[k]) >= 3 and np.mean([q[1] for q in hv[k]]) >= MIN_TL}
    X, u, d, n, gn, yer = (np.concatenate([p[j] for p in parca]) for j in range(6))
    return X, u, d, n, gn, yer, pay, bilgi, gunler


goster = lambda k, x: round(float(math.exp(x) if k in LOGK else x), 2)


def tekil(X, u, d, gn):
    """Her özellik tek başına: yükselişi, düşüşü ve ikisinin yönünü ne kadar ayırıyor?"""
    yari, R = np.median(np.unique(gn)), []
    ilk = gn < yari
    gs = np.unique(gn)
    for j, k in enumerate(KEYS):
        x = X[:, j]; z = {"k": k, "ad": AD[k][0], "birim": AD[k][1]}
        E = np.unique(np.nanpercentile(x, [5, 20, 40, 60, 80, 95]))
        b = np.searchsorted(E, x, side="right"); gec = np.isfinite(x)
        for ad, y in (("yuk", u), ("dus", d)):
            A = auc(x, y)
            gA = [a for g in gs if (a := auc(x[gn == g], y[gn == g])) is not None] if k not in ("end15", "endg", "gen", "saat") else []
            o = [[int((gec & (b == q)).sum()), round(float(y[gec & (b == q)].mean() * 100), 2) if (gec & (b == q)).any() else None] for q in range(len(E) + 1)]
            z[ad] = {"auc": round(A, 3) if A else None, "ilk": round(auc(x[ilk], y[ilk]) or .5, 3), "son": round(auc(x[~ilk], y[~ilk]) or .5, 3),
                     "gun_ayni": round(100 * float(np.mean([(a > .5) == (A > .5) for a in gA]))) if gA and A else None, "dilim": o}
        ol = u ^ d                                                          # sadece bir yönde sert giden anlar: yönü ayırıyor mu?
        z["yon"], z["yon_ilk"], z["yon_son"] = (round(auc(x[m], u[m]) or .5, 3) for m in (ol, ol & ilk, ol & ~ilk))
        z["kenar"] = [goster(k, e) for e in E]
        z["orta"] = [goster(k, np.nanmedian(x[m])) if m.any() else None for m in (u & ~d, d & ~u, ~u & ~d)]
        R.append(z)
    return R


def ikili(X, u, d, gn):
    """İki özelliğin uç %20'leri birlikte: en iyiler İLK yarıda seçilir, ikinci yarıdaki oranı yazılır."""
    ilk = gn < np.median(np.unique(gn)); B = []
    for j, k in enumerate(KEYS):
        lo, hi = np.nanpercentile(X[ilk, j], [20, 80]); B += [(k, "az", X[:, j] <= lo, goster(k, lo)), (k, "çok", X[:, j] >= hi, goster(k, hi))]
    out = {}
    for ad, y, ters in (("yuk", u, d), ("dus", d, u)):
        L = []
        for a in range(len(B)):
            for b in range(a + 1, len(B)):
                if B[a][0] == B[b][0]:
                    continue
                m = B[a][2] & B[b][2] & ilk; n = int(m.sum())
                if n >= 400 and y[m].sum() >= 25:
                    L.append((y[m].mean() - ters[m].mean(), a, b))              # sadece oynak olanı değil, YÖNÜ belli olanı seç
        out[ad] = []; gor = set()
        for _, a, b in sorted(L, reverse=True):
            if len(out[ad]) == 5:
                break
            if (B[a][0], B[b][0]) in gor or sum(B[a][0] in g or B[b][0] in g for g in gor) >= 3:
                continue
            gor.add((B[a][0], B[b][0])); m = B[a][2] & B[b][2] & ~ilk
            if m.sum() < 50:
                continue
            out[ad].append({"a": [B[a][0], B[a][1], B[a][3]], "b": [B[b][0], B[b][1], B[b][3]], "n": int(m.sum()), "oran": round(float(y[m].mean() * 100), 2), "ters": round(float(ters[m].mean() * 100), 2),
                            "kat": round(float(y[m].mean() / max(y[~ilk].mean(), 1e-6)), 1)})
    return out


def sina(X, u, d, n30, gn):
    """İleri yürüyen sınama + son model. 'al' eşiği: (yük − düş olasılığı) eğitim döneminin en üst %0,5'i."""
    gs = np.unique(gn); T = max(5, len(gs) // 3); adim = max(1, (len(gs) - T) // 6); P = []
    ag = lambda m: 0.5 ** ((gn[m].max() - gn[m]) / 30.0)                          # 30 gün önceki örnek yarı ağırlık
    sec = np.arange(len(gn)) % 2 == 0
    for a in range(T, len(gs), adim):
        e, t = (gn < gs[a]) & sec, (gn >= gs[a]) & (gn <= gs[min(a + adim, len(gs)) - 1])
        if not t.any() or u[e].sum() < 30 or d[e].sum() < 30:
            continue
        M = egit(X[e].astype(float), u[e].astype(float), d[e].astype(float), ag(e))
        pe, pt = olasilik(M, X[e]), olasilik(M, X[t])
        P.append((pt[0], pt[1], u[t], d[t], n30[t], pt[0] - pt[1] >= np.quantile(pe[0] - pe[1], .995), pt[1] >= np.quantile(pe[1], .9), gn[t]))
    S = {}
    if P:
        pu, pd, tu, td, tn, al, risk, tg = (np.concatenate([p[j] for p in P]) for j in range(8))
        gl = np.array([tn[al & (tg == g)].mean() - MASRAF for g in np.unique(tg[al])]) if al.any() else np.array([])
        ol = tu ^ td
        S = {"gun": int(len(np.unique(tg))), "auc_yuk": round(auc(pu, tu) or .5, 3), "auc_dus": round(auc(pd, td) or .5, 3), "auc_yon": round(auc((pu - pd)[ol], tu[ol]) or .5, 3),
             "taban": [round(float(tu.mean() * 100), 2), round(float(td.mean() * 100), 2)],
             "al": {"n": int(al.sum()), "yuk": round(float(tu[al].mean() * 100), 1), "dus": round(float(td[al].mean() * 100), 1), "net": round(float(tn[al].mean() - MASRAF), 3),
                    "t": round(float(gl.mean() / (gl.std(ddof=1) / math.sqrt(len(gl)))), 1) if len(gl) > 3 and gl.std() > 0 else None, "hepsi": round(float(tn.mean() - MASRAF), 3)} if al.any() else None,
             "risk": {"n": int(risk.sum()), "dus": round(float(td[risk].mean() * 100), 1), "yakalanan": round(float(td[risk].sum() / max(1, td.sum()) * 100))} if risk.any() else None}
    M = egit(X[sec].astype(float), u[sec].astype(float), d[sec].astype(float), ag(sec)); pu, pd = olasilik(M, X[sec])
    M = {k: [round(float(z), 6) for z in v] for k, v in M.items()}
    M.update({"al": round(float(np.quantile(pu - pd, .995)), 6), "risk": round(float(np.quantile(pd, .9)), 6), "umut": round(float(np.quantile(pu, .9)), 6)})
    return S, M


def gunluk(X, u, d, gn, yer, D, gunler, T):
    """Son günün sert hareketleri ve hemen öncesinde sıra dışı olanlar."""
    g = gn.max(); H, out = D[gunler[g]], []
    kn = {z["k"]: z["kenar"] for z in T}
    s = SIRA[g]
    for ad, y in (("yuk", u), ("dus", d)):
        gor = {}
        for q in np.where((gn == g) & y)[0]:
            j, i = yer[q]
            if j in gor:
                continue
            c = H[s[j]]; p = c[i, 3]; uc = (np.nanmax(c[i + 1:i + 1 + UFUK, 1]) if ad == "yuk" else np.nanmin(c[i + 1:i + 1 + UFUK, 2])) / p - 1
            gor[j] = [s[j], f"{10 + (i + 1) // 12:02d}:{(i + 1) % 12 * 5:02d}", round(float(uc * 100), 1), q]
        for z in sorted(gor.values(), key=lambda z: -abs(z[2]))[:10]:
            on = []
            for j, k in enumerate(KEYS):
                x, E = X[z[3], j], kn[k]
                if not np.isfinite(x) or k == "saat" or len(E) < 6:
                    continue
                gx = goster(k, x); uz = 2 if gx >= E[-1] or gx <= E[0] else 1 if gx >= E[-2] or gx <= E[1] else 0
                if uz == 2:
                    on.append([k, gx, "çok" if gx >= E[-1] else "az"])
            out.append({"s": z[0], "saat": z[1], "yuzde": z[2], "once": on[:4]})
    return out


SIRA = {}


def analiz(D):
    X, u, d, n30, gn, yer, pay, bilgi, gunler = ornekle(D)
    hv, kap = {}, {}                                                          # gunluk() için hisse sırası (ornekle ile aynı süzgeç)
    for gi, g in enumerate(gunler):
        SIRA[gi] = [k for k in D[g] if k != "XU100" and len(hv.get(k, [])) >= 3 and np.mean(hv[k]) >= MIN_TL and kap.get(k)]
        for k, B in D[g].items():
            if (~np.isnan(B[:, 3])).any():
                kap[k] = 1; hv[k] = (hv.get(k, []) + [float(np.nansum(B[:, 4] * B[:, 3]))])[-10:]
    T = tekil(X, u, d, gn); S, M = sina(X, u, d, n30, gn)
    return {"zaman": datetime.now(TZ).isoformat(timespec="minutes"), "ilk": gunler[0], "son": gunler[-1], "gun": len(gunler), "hisse": max(len(H) for H in D.values()) - 1, "olculen": len(bilgi),
            "ornek": int(len(u)), "olay": [int(u.sum()), int(d.sum())], "oran": [round(float(u.mean() * 100), 2), round(float(d.mean() * 100), 2)], "tekil": T, "ikili": ikili(X, u, d, gn), "sinama": S,
            "bugun": gunluk(X, u, d, gn, yer, D, gunler, T), "model": M, "pay": [round(float(z), 5) for z in pay], "bilgi": bilgi}


if __name__ == "__main__":
    kls = sys.argv[1]
    arsivle(kls)
    r = analiz(oku(kls))
    json.dump(r, open(os.path.join("docs", "hareket.json"), "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print({k: r[k] for k in ("gun", "hisse", "olculen", "ornek", "olay", "oran", "sinama")})
