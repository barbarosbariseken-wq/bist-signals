"""⚙️ Güç sepeti motoru: günlük veriden piyasa genişliği, 'düzgün güç' puanı ve gerçekçi portföy benzetimi.
Kural (2022–2024'te seçildi, 2025–2026'da sınandı): son 120 günde BIST 100'ü geçen, 50 günlük ortalamasının üstünde, yükselişi en DÜZGÜN (güç / oynaklık) 10 hisse;
haftada bir yenilenir; yalnız likit hisselerin en az yarısı 50 günlük ortalamasının üstündeyken alınır, yoksa nakitte beklenir; stop 2×ATR (%3–12), kârı izler.
Düşüş freni: sepet tepesinden %10 düştüyse yeni haftaya yarım parayla girilir (5 yıllık denemede en büyük düşüşü iki dönemde de azalttı; bedeli bir miktar getiri)."""
import numpy as np

try:
    from numba import njit
except ImportError:
    def njit(f):
        return f

K, TUT, STOP, MASRAF, ESIK, PENCERE = 10, 2.0, 2.0, 0.003, 0.5, 120
FREN, YARIM = 0.10, 0.5      # masraf: her yön %0,3 (komisyon + makas)


def yuvarlan(f, x, w):
    y = np.full_like(x, np.nan)
    for t in range(w - 1, len(x)):
        y[t] = f(x[t - w + 1:t + 1], 0)
    return y


def hazirla(O, H, L, C, V, xu, gun, bugun_haftanin_sonu=True):
    """O..V: (gün, hisse), xu: BIST 100 kapanış. Bölünme / hatalı gün (±%11,2'yi aşan) işaretlenir: o güne değen pencere puanlanmaz, taşınan hisse nötr çıkar."""
    import warnings
    warnings.filterwarnings("ignore", category=RuntimeWarning)
    T, N = C.shape
    var, Cf, xu = np.isfinite(C) & np.isfinite(O), C.copy(), xu.copy()
    for t in range(1, T):
        m = ~np.isfinite(C[t]); Cf[t, m] = Cf[t - 1, m]
        if not np.isfinite(xu[t]):
            xu[t] = xu[t - 1]
    onc = np.vstack([np.full((1, N), np.nan), Cf[:-1]])
    r = Cf / onc - 1
    bad = (np.abs(r) > .112) | (np.abs(O / onc - 1) > .112)
    TL = yuvarlan(np.nanmean, C * V, 20)
    tr = np.nanmax(np.stack([H - L, np.abs(H - onc), np.abs(L - onc)]), 0) / Cf; tr[bad] = np.nan
    ATR = yuvarlan(np.nanmean, tr, 14)
    E50, e = np.full((T, N), np.nan), None
    for t in range(T):
        e = Cf[t] if e is None else np.where(np.isfinite(e), e + (Cf[t] - e) * 2 / 51, Cf[t]); E50[t] = e
    cs = np.cumsum(bad, 0)
    def temiz(w):
        z = np.zeros((T, N), bool); z[w:] = ((cs[w:] - cs[:-w]) == 0) & np.isfinite(Cf[:-w]); return z
    lik = TL >= np.maximum(20e6, np.nanpercentile(np.where(TL > 0, TL, np.nan), 35, axis=1))[:, None]       # o günün cirosunda üst %65
    u = lik & np.isfinite(ATR) & temiz(25)
    gen = np.nanmean(np.where(u, Cf > E50, np.nan), 1)
    vol = yuvarlan(np.nanstd, np.where(bad, np.nan, r), 60)
    hf = np.array([(np.datetime64(str(g)) - np.datetime64("1970-01-05")).astype(int) // 7 for g in gun])
    son = np.r_[hf[1:] != hf[:-1], bugun_haftanin_sonu]
    return {"O": O, "H": H, "L": L, "Cf": Cf, "var": var, "bad": bad, "ATR": ATR, "E50": E50, "u": u, "gen": gen, "vol": vol, "son": son, "xu": xu, "temiz": temiz, "gun": [str(g) for g in gun]}


def puan(D, w=PENCERE):
    Cf, xu = D["Cf"], D["xu"]; x = np.full(Cf.shape, np.nan)
    x[w:] = (Cf[w:] / Cf[:-w] - 1) - (xu[w:] / xu[:-w] - 1)[:, None]
    return np.where(D["u"] & D["temiz"](w) & (Cf > D["E50"]), x / D["vol"], np.nan)


@njit
def sim(sc, ex, O, H, L, C, var, bad, ATR, son, K, tut, stopk, mal, t0, t1, fren=0.0, yarim=0.5, faiz=0.0):
    """Haftanın son günü kapanışta seçim, ertesi gün açılışta işlem. Tavanda açılan alınamaz, tabanda açılan satılamaz.
    Döner: değer eğrisi, işlemlerin net getirisi, açık lot/maliyet/stop, sıradaki açılış için seçilenler."""
    T, N = C.shape; nak = 1.0; lot = np.zeros(N); st = np.zeros(N); pk = np.zeros(N); gir = np.zeros(N); E = np.full(T, np.nan); hed = np.zeros(N, np.bool_); dege = False; net = [0.0]; tepe = 1.0; son_d = 1.0
    for t in range(t0, t1):
        if t > t0:
            nak *= 1 + faiz / 250
        for s in range(N):
            if lot[s] > 0 and bad[t, s]:
                nak += lot[s] * C[t - 1, s]; net.append(C[t - 1, s] / gir[s] - 1); lot[s] = 0
        if dege:
            for s in range(N):
                if lot[s] > 0 and not hed[s] and var[t, s] and O[t, s] > C[t - 1, s] * .905:
                    nak += lot[s] * O[t, s] * (1 - mal); net.append(O[t, s] * (1 - mal) / gir[s] - 1); lot[s] = 0
            d = nak
            for s in range(N):
                if lot[s] > 0:
                    d += lot[s] * C[t - 1, s]
            w = ex[t - 1] / K * (yarim if fren > 0 and son_d < tepe * (1 - fren) else 1.0)
            for s in range(N):
                if lot[s] > 0 and var[t, s] and lot[s] * C[t - 1, s] > d * w * 1.35 and O[t, s] > C[t - 1, s] * .905:
                    f = 1 - d * w / (lot[s] * C[t - 1, s]); nak += lot[s] * f * O[t, s] * (1 - mal); lot[s] *= 1 - f
                    if lot[s] < 1e-12:
                        net.append(O[t, s] * (1 - mal) / gir[s] - 1); lot[s] = 0
            for s in range(N):
                if hed[s] and lot[s] == 0 and var[t, s] and O[t, s] > 0 and O[t, s] < C[t - 1, s] * 1.09 and w > 0.01 and not bad[t, s]:
                    para = min(nak, d * w)
                    if para > d * .01:
                        lot[s] = para / (O[t, s] * (1 + mal)); nak -= para; gir[s] = O[t, s] * (1 + mal); pk[s] = O[t, s]
                        st[s] = O[t, s] * (1 - min(.12, max(.03, stopk * ATR[t - 1, s]))) if stopk > 0 else 0.0
            dege = False
        if stopk > 0:
            for s in range(N):
                if lot[s] > 0 and var[t, s] and L[t, s] <= st[s] and not (H[t, s] == L[t, s] and C[t, s] < C[t - 1, s]):
                    p = min(st[s], O[t, s]); nak += lot[s] * p * (1 - mal); net.append(p * (1 - mal) / gir[s] - 1); lot[s] = 0
                elif lot[s] > 0 and C[t, s] > pk[s]:
                    pk[s] = C[t, s]; st[s] = max(st[s], pk[s] * (1 - min(.12, max(.03, stopk * ATR[t, s]))))
        d = nak
        for s in range(N):
            if lot[s] > 0:
                d += lot[s] * C[t, s]
        E[t] = d; son_d = d; tepe = max(tepe, d)
        if son[t]:
            x = np.where(np.isnan(sc[t]), -1e9, sc[t]); q = np.argsort(-x); hed[:] = False; n = 0
            for j in range(min(N, int(K * tut))):
                if x[q[j]] > -1e8 and lot[q[j]] > 0 and n < K:
                    hed[q[j]] = True; n += 1
            for j in range(N):
                if n >= K or x[q[j]] < -1e8:
                    break
                if not hed[q[j]]:
                    hed[q[j]] = True; n += 1
            dege = True
    return E, np.array(net[1:]), lot, gir, st, hed, dege, nak


def oyna(D, sc, ex, t0, t1=None, K=K, tut=TUT, stop=STOP, mal=MASRAF, son=None, fren=FREN, faiz=0.0):
    return sim(sc, ex.astype(float), D["O"], D["H"], D["L"], D["Cf"], D["var"], D["bad"], D["ATR"], D["son"] if son is None else son, K, float(tut), float(stop), float(mal), t0, t1 or len(D["gun"]), float(fren), YARIM, float(faiz))


def ozet(E, a, b):
    e = E[a:b]; e = e[np.isfinite(e)]; e = e / e[0]
    return {"getiri": round(float((e[-1] - 1) * 100), 1), "dusus": round(float((e / np.maximum.accumulate(e) - 1).min() * 100), 1)}
