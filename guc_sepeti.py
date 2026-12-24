"""💪 Güç sepeti ajanı + 🔨 Bozucu ajan + 🚦 piyasa ışığı.
  python guc_sepeti.py aksam            → her akşam: ışık, bu haftanın 10 hissesi, sanal 100.000 TL'lik sepet (docs/guc_sepeti.json)
  python guc_sepeti.py boz [veri.npz]   → cumartesi: ~5 yıllık veride yöntemi BOZMAYA çalışır (30 değişik ayar + rastgele seçim). Dayanmazsa sepet askıya alınır.
Yatırım tavsiyesi değildir. Hisse listesi bugünün listesidir: borsadan çıkanlar yok, geçmiş sonuç olduğundan biraz iyi görünür."""
import json
import os
import sys
from datetime import date, datetime, timedelta

import numpy as np
import guc_motor as G

OUT, BAS, SEC_BIT, FAIZ = os.path.join("docs", "guc_sepeti.json"), "2026-12-24", "2025-01-01", 0.20      # FAIZ: boştaki paranın varsayılan yıllık NET getirisi (temkinli; politika faizi 10.12.2026'da %36)


def oku():
    try:
        return json.load(open(OUT, encoding="utf-8"))
    except Exception:
        return {}


def yaz(j):
    json.dump(j, open(OUT, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))


def tatil():
    try:
        return {s[:10] for s in open("tatil.txt", encoding="utf-8") if s[:1].isdigit()}
    except OSError:
        return set()


def hafta_sonu_mu(g):
    """g günü haftanın son işlem günü mü (tatiller dahil)?"""
    d, t = date.fromisoformat(g), tatil(); n = d + timedelta(days=1)
    while n.weekday() >= 5 or str(n) in t:
        n += timedelta(days=1)
    return n.isocalendar()[:2] != d.isocalendar()[:2]


def indir(period):
    import pandas as pd
    import site_uret as U
    S = [x["s"] for x in json.load(open(os.path.join("docs", "data.json"), encoding="utf-8"))["stocks"]]
    F = U.download_frames(S + ["XU100"], period=period)
    xu = F.pop("XU100")["Close"]; gun = xu.index; K = sorted(F)
    al = lambda k: pd.DataFrame({s: F[s][k] for s in K}).reindex(gun).to_numpy(float)
    return [al(k) for k in ("Open", "High", "Low", "Close", "Volume")] + [xu.to_numpy(float), [str(g.date()) for g in gun]], K


def aksam(veri=None):
    j = oku(); (O, H, L, C, V, xu, gun), S = veri or indir("2y")
    D = G.hazirla(O, H, L, C, V, xu, gun, hafta_sonu_mu(gun[-1])); sc = G.puan(D); gen = D["gen"]; ex = (gen > G.ESIK) & (not (j.get("boz") or {}).get("askida"))
    t0 = min(gun.index(next((g for g in gun if g >= BAS), gun[-1])), len(gun) - 1)
    E, net, lot, gir, st, hed, dege, nak = G.oyna(D, sc, ex, t0, faiz=FAIZ)
    tepe = np.nanmax(E); frende = bool(E[-1] < tepe * (1 - G.FREN))
    ham = np.full(C.shape[1], np.nan); w = G.PENCERE; ham[:] = ((D["Cf"][-1] / D["Cf"][-1 - w] - 1) - (D["xu"][-1] / D["xu"][-1 - w] - 1)) / D["vol"][-1]; ham[~(D["u"][-1] & D["temiz"](w)[-1])] = np.nan
    ok = np.nonzero(np.isfinite(ham))[0]; yer = {S[i]: int(round(k / max(1, len(ok) - 1) * 100)) for k, i in enumerate(ok[np.argsort(ham[ok])])}
    q = np.argsort(-np.where(np.isnan(sc[-1]), -1e9, sc[-1])); q = [i for i in q[:G.K] if sc[-1, i] == sc[-1, i]]
    y = lambda x, n=2: None if x != x else round(float(x), n)
    e = {g: v for g, v in (j.get("sepet") or {}).get("egri", [])}                                       # yazılan gün değişmez
    for t in range(t0, len(gun)):
        e.setdefault(gun[t], round(float(E[t]) * 100000))
    isik = "yesil" if gen[-1] > G.ESIK else "sari" if gen[-1] > .4 else "kirmizi"
    j.update(guncel=gun[-1], isik={"renk": isik, "genislik": y(gen[-1] * 100, 1), "esik": G.ESIK * 100, "seri": [[gun[t], y(gen[t] * 100, 1)] for t in range(max(0, len(gun) - 125), len(gun)) if gen[t] == gen[t]]},
             aday=[{"s": S[i], "p": y(C[-1, i]), "guc": y((D["Cf"][-1, i] / D["Cf"][-1 - G.PENCERE, i] - xu[-1] / xu[-1 - G.PENCERE]) * 100, 1), "stop": y(D["Cf"][-1, i] * (1 - min(.12, max(.03, G.STOP * D["ATR"][-1, i])))), "atr": y(D["ATR"][-1, i] * 100, 1)} for i in q],
             sira=yer, faiz=FAIZ * 100, sepet={"bas": BAS, "frende": frende, "tepe": round(float(tepe) * 100000), "deger": round(float(E[-1]) * 100000), "nakit": round(float(nak) * 100000), "islem": len(net), "kazanan": int((net > 0).sum()), "ort": y(net.mean() * 100) if len(net) else None, "egri": sorted(e.items())[-260:],
                    "xu": y((D["xu"][-1] / D["xu"][t0] - 1) * 100), "acik": [{"s": S[i], "maliyet": y(gir[i]), "p": y(D["Cf"][-1, i]), "stop": y(st[i]), "kz": y((D["Cf"][-1, i] / gir[i] - 1) * 100, 1)} for i in np.nonzero(lot > 0)[0]],
                    "yarin": [S[i] for i in np.nonzero(hed)[0]] if dege and ex[-1] else [], "secim": bool(dege)})
    yaz(j); print("ışık", isik, j["isik"]["genislik"], "sepet", j["sepet"]["deger"], [a["s"] for a in j["aday"]])


def boz(veri=None):
    """Kural değiştirilince hâlâ çalışıyor mu? Karar SON iki yıla bakar (kuralın seçildiği dönemden sonra) ve bütün döneme."""
    j = oku(); (O, H, L, C, V, xu, gun), S = veri or indir("5y")
    D = G.hazirla(O, H, L, C, V, xu, gun); gen = D["gen"]; sc = G.puan(D); T = len(gun); a, b = 140, next(i for i, g in enumerate(gun) if g >= max(SEC_BIT, str(date.fromisoformat(gun[-1]) - timedelta(days=730))))
    ex = lambda e: gen > e
    def cal(s, x, **k):
        E = G.oyna(D, s, x, a, **k); return E[0], E[1]
    E, net = cal(sc, ex(G.ESIK)); X = D["xu"]; hep = np.ones(T, bool)
    yil = []
    for g0, g1, ad in [("2000", SEC_BIT, f"{gun[a][:7]}–2024 (kural burada seçildi)"), (SEC_BIT, "9999", "2025'ten beri (kural seçilirken kullanılmadı)")]:
        i0, i1 = max(a, next((i for i, g in enumerate(gun) if g >= g0), T)), next((i for i, g in enumerate(gun) if g >= g1), T)
        if i1 - i0 > 60:
            yil.append({"ad": ad, "sepet": G.ozet(E, i0, i1), "xu": G.ozet(X, i0, i1), "filtresiz": G.ozet(cal(sc, hep)[0], i0, i1)})
    V_ = [(f"genişlik eşiği %{int(e * 100)}", sc, ex(e), {}) for e in (.4, .45, .55, .6)] + [(f"{k} hisse", sc, ex(G.ESIK), {"K": k}) for k in (5, 8, 15)] + [(n, sc, ex(G.ESIK), {"stop": s}) for n, s in (("stopsuz", 0), ("stop 3 ATR", 3), ("stop 4 ATR", 4))]
    V_ += [(f"masraf her yön %{m * 100:.1f}".replace(".", ","), sc, ex(G.ESIK), {"mal": m}) for m in (.002, .005, .008)] + [(f"{w} günlük güç", G.puan(D, w), ex(G.ESIK), {}) for w in (60, 90, 150)]
    V_ += [(f"seçim {n} gün geç", sc, ex(G.ESIK), {"son": np.r_[np.zeros(n, bool), D["son"][:-n]]}) for n in (1, 2, 3)]
    V_ += [("frensiz", sc, ex(G.ESIK), {"fren": 0}), ("fren %8", sc, ex(G.ESIK), {"fren": .08}), ("fren %12", sc, ex(G.ESIK), {"fren": .12})]
    R = []
    for ad, s, x, k in V_:
        e, _ = cal(s, x, **k); R.append({"ad": ad, "tum": G.ozet(e, a, T)["getiri"], "son": G.ozet(e, b, T)["getiri"], "dusus": G.ozet(e, a, T)["dusus"]})
    zar, U = np.random.default_rng(7), np.isfinite(sc)
    Z = [cal(np.where(U, zar.random(sc.shape), np.nan), ex(G.ESIK))[0] for _ in range(40)]; zt, zs = [G.ozet(e, a, T)["getiri"] for e in Z], [G.ozet(e, b, T)["getiri"] for e in Z]
    t_, s_ = G.ozet(E, a, T), G.ozet(E, b, T); gec = {"degisik_son_arti": sum(r["son"] > 0 for r in R), "degisik": len(R), "rast_gecilen_tum": sum(z < t_["getiri"] for z in zt), "rast_gecilen_son": sum(z < s_["getiri"] for z in zs), "rast": len(Z)}
    dayandi = gec["degisik_son_arti"] >= .8 * len(R) and gec["rast_gecilen_tum"] >= .9 * len(Z) and gec["rast_gecilen_son"] >= .8 * len(Z) and s_["getiri"] > 0
    ay = {}
    for t in range(a + 1, T):
        ay.setdefault(gun[t][:7], [E[t - 1], 0])[1] = E[t]
    A = np.array([v / u - 1 for u, v in ay.values()]) * 100
    j["boz"] = {"zaman": datetime.now().isoformat(timespec="minutes"), "bas": gun[a], "son": gun[-1], "hisse": len(S), "askida": not dayandi, "tum": t_, "son2": s_, "xu": G.ozet(X, a, T), "xu2": G.ozet(X, b, T), "donem": yil, "degisik": R, "gec": gec,
                "rast_ort": [round(float(np.median(zt)), 1), round(float(np.median(zs)), 1)], "rast_en": [max(zt), max(zs)], "islem": len(net), "kazanan": round(float((net > 0).mean() * 100)), "ort": round(float(net.mean() * 100), 2),
                "faizli": {"oran": FAIZ * 100, "tum": G.ozet(cal(sc, ex(G.ESIK), faiz=FAIZ)[0], a, T), "son": G.ozet(cal(sc, ex(G.ESIK), faiz=FAIZ)[0], b, T)}, "ay": {"n": len(A), "arti": round(float((A > 0).mean() * 100)), "ort": round(float(A.mean()), 1), "kotu": round(float(A.min()), 1), "iyi": round(float(A.max()), 1)}, "nakit": round(float((~ex(G.ESIK)[a:]).mean() * 100)),
                "egri": [[gun[t], round(float(E[t]) * 100, 1), round(float(X[t] / X[a]) * 100, 1)] for t in list(range(a, T, 6)) + [T - 1]]}
    yaz(j); print("dayandı" if dayandi else "ASKIDA", t_, s_, gec)


if __name__ == "__main__":
    v = None
    if len(sys.argv) > 2:
        Z = np.load(sys.argv[2]); M, K = Z["M"].astype(float), [str(s) for s in Z["s"]]; x = K.index("XU100"); k = [i for i in range(len(K)) if i != x]; v = ([m[:, k] for m in M] + [M[3][:, x], [str(g) for g in Z["g"]]], [K[i] for i in k])
    (boz if sys.argv[1:2] == ["boz"] else aksam)(v)
