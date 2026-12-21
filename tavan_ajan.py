"""🔭 TAVAN AJANI — hangi değişkenler tetiklenince hisse (özellikle yatayda takılı olan) tavana gidiyor?

test  : 2 yıl, tüm BIST, günlük (Yahoo). Her hisse-gün için ÖNCEKİ GÜNE kadar bilinen değişkenler hesaplanır; ertesi gün TAVAN kapanış mı?
        Her değişken için: dilimlere göre tavan oranı / genel oran = "kaldıraç" (lift). Ayrıca YATAY (20 günlük bant ≤ %12) hisselerde ayrı.
        İki yılda ayrı ayrı hesaplanır (tutarlılık). En iyi birleşik kurallar (2–3 koşul) de taranır. → docs/tavan_ajan_test.json
gunluk: her akşam (bist-site): bugün tavan olan her hisse için (1) dünkü site değişkenleri (değişken karnesinin dünkü kaydı),
        (2) gün içi tetik: açılış boşluğu, tavana ilk değdiği saat, tavandan önceki 30 dk hacim patlaması (sitenin 5 dk grafiği)
        → docs/tavan_ajan/kayit.json'a eklenir. Sonra biriken günlerden: tavan olanların dünkü değişkenleri vs tüm hisseler → kaldıraç.
        → docs/tavan_ajan.json (site paneli) + cuma akşamı Telegram özeti. 1 ay sonunda hangi değişkenlerin gerçekten tetiklediği netleşir.
Sadece herkese açık günlük/5 dk kapanış verisi (canlı lisanslı veri değil). Yatırım tavsiyesi değildir."""
import glob
import itertools
import json
import os
import sys
from datetime import datetime, timezone, timedelta

import numpy as np

TV = 9.4
TZ = timezone(timedelta(hours=3))


# ───────────────────────── 2 yıllık temel test ─────────────────────────
def ozellikler(o, h, l, c, v, t):
    """t gününün KAPANIŞINDA bilinenler (ertesi gün t+1 tahmin edilir)."""
    p = c[t]
    v20 = np.nanmean(v[t - 20:t]) or np.nan
    hi20, lo20 = np.nanmax(h[t - 19:t + 1]), np.nanmin(l[t - 19:t + 1])
    bant20 = (hi20 / lo20 - 1) * 100 if lo20 > 0 else np.nan
    hi10, lo10 = np.nanmax(h[t - 9:t + 1]), np.nanmin(l[t - 9:t + 1])
    d = np.diff(c[t - 14:t + 1]); up = d[d > 0].sum(); dn = -d[d < 0].sum()
    rsi = 100 - 100 / (1 + up / dn) if dn > 0 else 100
    hi250 = np.nanmax(h[max(0, t - 249):t + 1]); lo250 = np.nanmin(l[max(0, t - 249):t + 1])
    yatay_gun = 0
    for k in range(t, max(t - 60, 21), -1):
        b = np.nanmax(h[k - 19:k + 1]) / np.nanmin(l[k - 19:k + 1]) - 1
        if b <= 0.12:
            yatay_gun += 1
        else:
            break
    tavan60 = int(np.sum((c[t - 59:t + 1] / c[t - 60:t] - 1) * 100 >= TV))
    return {
        "d1": (p / c[t - 1] - 1) * 100,
        "d5": (p / c[t - 5] - 1) * 100,
        "d20": (p / c[t - 20] - 1) * 100,
        "bant20": bant20,                                      # 20 günlük fiyat bandı genişliği (sıkışma)
        "bant10": (hi10 / lo10 - 1) * 100 if lo10 > 0 else np.nan,
        "yatay_gun": yatay_gun,                                # kaç gündür ≤%12 bantta
        "hacim_oran": v[t] / v20 if v20 and v20 > 0 else np.nan,   # bugünkü hacim / 20 gün ort.
        "hacim_5_20": np.nanmean(v[t - 4:t + 1]) / v20 if v20 and v20 > 0 else np.nan,   # son 5 gün hacim artışı
        "rsi": rsi,
        "zirve20_uzak": (hi20 / p - 1) * 100,                  # 20 gün zirvesine uzaklık
        "yil_konum": (p - lo250) / (hi250 - lo250) * 100 if hi250 > lo250 else np.nan,   # 52 hafta bandında konum
        "kapanis_konum": (p - l[t]) / (h[t] - l[t]) * 100 if h[t] > l[t] else 50,       # kapanış gün içinde nerede
        "tavan60": tavan60,                                     # son 60 günde kaç tavan
        "fiyat": p,
        "hacim_tl": np.nanmean((v * c)[t - 19:t + 1]) / 1e6,   # günlük ort. işlem (mn TL)
    }


def test():
    import pandas as pd
    import yfinance as yf
    data = json.load(open("docs/data.json", encoding="utf-8"))
    syms = [x["s"] for x in data["stocks"]]
    rows = []
    for i in range(0, len(syms), 80):
        part = syms[i:i + 80]
        try:
            df = yf.download([s + ".IS" for s in part], period="2y", interval="1d", group_by="ticker", auto_adjust=False, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:100]); continue
        for s in part:
            try:
                d = df[s + ".IS"][["Open", "High", "Low", "Close", "Volume"]].dropna()
            except Exception:
                continue
            if len(d) < 150:
                continue
            o, h, l, c, v = [d[k].values.astype(float) for k in ("Open", "High", "Low", "Close", "Volume")]
            ch = np.r_[np.nan, c[1:] / c[:-1] * 100 - 100]
            ort = len(d) // 2
            for t in range(61, len(d) - 1):
                if not np.isfinite(ch[t + 1]) or abs(ch[t + 1]) > 10.6 or abs(ch[t]) > 10.6:
                    continue
                f = ozellikler(o, h, l, c, v, t)
                f["y"] = int(ch[t + 1] >= TV)
                f["yari"] = 1 if t < ort else 2
                f["s"] = s
                rows.append(f)
        print(i, len(rows))
    D = pd.DataFrame(rows)
    D = D.replace([np.inf, -np.inf], np.nan)
    taban = D["y"].mean() * 100
    yat = D[(D["bant20"] <= 12)]
    out = {"ornek": int(len(D)), "tavan_orani_%": round(taban, 2), "yatay_ornek": int(len(yat)), "yatay_tavan_orani_%": round(yat["y"].mean() * 100, 2),
           "degiskenler": {}, "yatay_degiskenler": {}, "kurallar": [], "yatay_kurallar": []}
    DEG = ["d1", "d5", "d20", "bant20", "bant10", "yatay_gun", "hacim_oran", "hacim_5_20", "rsi", "zirve20_uzak", "yil_konum", "kapanis_konum", "tavan60", "fiyat", "hacim_tl"]

    def dilimle(X, hedef):
        tb = X["y"].mean() * 100
        for k in DEG:
            x = X[[k, "y", "yari"]].dropna()
            if len(x) < 500:
                continue
            try:
                q = pd.qcut(x[k], 5, duplicates="drop")
            except Exception:
                continue
            satir = []
            for iv, g in x.groupby(q, observed=True):
                r = g["y"].mean() * 100
                r1 = g[g.yari == 1]["y"].mean() * 100; r2 = g[g.yari == 2]["y"].mean() * 100
                satir.append({"aralik": [round(float(iv.left), 2), round(float(iv.right), 2)], "n": int(len(g)), "tavan_%": round(r, 2),
                              "kaldirac": round(r / tb, 2) if tb else None, "y1": round(r1 / (X[X.yari == 1]["y"].mean() * 100), 2), "y2": round(r2 / (X[X.yari == 2]["y"].mean() * 100), 2)})
            hedef[k] = satir
    dilimle(D, out["degiskenler"])
    dilimle(yat, out["yatay_degiskenler"])

    # birleşik kurallar: her değişkenin "en yüksek kaldıraçlı" uç dilimi → 2'li / 3'lü kesişimler
    def kural_tara(X, deg_tablo, hedef, en_az=150):
        tb = X["y"].mean() * 100
        uc = []
        for k, sat in deg_tablo.items():
            en = max(sat, key=lambda z: z["kaldirac"] or 0)
            if (en["kaldirac"] or 0) >= 1.3 and min(en["y1"] or 0, en["y2"] or 0) >= 1.15:
                uc.append((k, en["aralik"]))
        for r_ in (2, 3):
            for kom in itertools.combinations(uc, r_):
                m = np.ones(len(X), bool)
                for k, (a, b) in kom:
                    m &= (X[k] > a).values & (X[k] <= b).values
                g = X[m]
                if len(g) < en_az:
                    continue
                r = g["y"].mean() * 100
                r1 = g[g.yari == 1]["y"].mean() * 100 if (g.yari == 1).sum() >= 30 else None
                r2 = g[g.yari == 2]["y"].mean() * 100 if (g.yari == 2).sum() >= 30 else None
                hedef.append({"kosul": [[k, a, b] for k, (a, b) in kom], "n": int(len(g)), "tavan_%": round(r, 2), "kaldirac": round(r / tb, 2),
                              "y1_%": round(r1, 2) if r1 is not None else None, "y2_%": round(r2, 2) if r2 is not None else None,
                              "ert_ort_%": None})
        hedef.sort(key=lambda z: -(min(z["y1_%"] or 0, z["y2_%"] or 0)))
        del hedef[15:]
    kural_tara(D, out["degiskenler"], out["kurallar"])
    kural_tara(yat, out["yatay_degiskenler"], out["yatay_kurallar"], en_az=80)
    out["zaman"] = datetime.now(TZ).isoformat(timespec="minutes")
    json.dump(out, open("docs/tavan_ajan_test.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("genel tavan %", round(taban, 2), "yatay", out["yatay_tavan_orani_%"], "örnek", len(D), len(yat))
    for k, sat in out["degiskenler"].items():
        print(k, [(z["aralik"], z["tavan_%"], z["kaldirac"], z["y1"], z["y2"]) for z in sat])
    print("--- YATAY")
    for k, sat in out["yatay_degiskenler"].items():
        print(k, [(z["aralik"], z["tavan_%"], z["kaldirac"]) for z in sat])
    print("--- KURALLAR")
    for r in out["kurallar"][:10]:
        print(r)
    print("--- YATAY KURALLAR")
    for r in out["yatay_kurallar"][:10]:
        print(r)


# ───────────────────────── 1 ay canlı defter ─────────────────────────
KL = "docs/tavan_ajan"


def gun_ici(sym, gun):
    """Sitenin 5 dk grafiğinden: açılış boşluğu, tavana ilk değme saati, tavandan önceki 30 dk hacim / gün ortalaması."""
    try:
        G = json.load(open(f"docs/grafik/{sym}.json", encoding="utf-8"))
    except Exception:
        return {}
    d = [b for b in (G.get("d") or []) if datetime.fromtimestamp(b[0], TZ).strftime("%Y-%m-%d") == gun]
    g = G.get("g") or []
    onceki = next((r[4] for r in reversed(g) if r[0] < gun), None)
    if not d or not onceki:
        return {}
    tavan = onceki * 1.0935
    ilk = next((i for i, b in enumerate(d) if b[2] >= tavan), None)
    vort = np.mean([b[5] for b in d]) or 1
    out = {"bosluk_%": round((d[0][1] / onceki - 1) * 100, 2)}
    if ilk is not None:
        out["ilk_tavan_saat"] = datetime.fromtimestamp(d[ilk][0], TZ).strftime("%H:%M")
        on = d[max(0, ilk - 6):ilk + 1]
        out["tavan_oncesi_hacim_x"] = round(np.mean([b[5] for b in on]) / vort, 2)
        out["tavan_oncesi_yukselis_%"] = round((d[ilk][4] / d[max(0, ilk - 6)][1] - 1) * 100, 2)
        out["acik_kalma"] = bool(any(b[3] < tavan * 0.99 for b in d[ilk + 1:]))     # tavan sonrası bozuldu mu
    return out


def adaylar(data):
    """Bu akşam: 2 yıllık testin en tutarlı kurallarına (genel + yatay) uyan hisseler → yarın tavan adayı. Ertesi akşam isabet ölçülür."""
    try:
        T = json.load(open("docs/tavan_ajan_test.json", encoding="utf-8"))
    except Exception:
        return []
    kur = [("genel", r) for r in T.get("kurallar", [])[:5]] + [("yatay", r) for r in T.get("yatay_kurallar", [])[:5]]
    out = []
    for x in data["stocks"]:
        try:
            g = json.load(open(f"docs/grafik/{x['s']}.json", encoding="utf-8")).get("g") or []
        except Exception:
            continue
        if len(g) < 70:
            continue
        o, h, l, c, v = [np.array([float(r[k] or 0) for r in g]) for k in (1, 2, 3, 4, 5)]
        t = len(g) - 1
        if (c[t] / c[t - 1] - 1) * 100 >= TV:          # bugün zaten tavan: seri tavan ayrı izleniyor
            continue
        f = ozellikler(o, h, l, c, v, t)
        yatay = bool((f.get("bant20") or 99) <= 12)
        for tur, r in kur:
            if tur == "yatay" and not yatay:
                continue
            if all(f.get(k) is not None and a < f[k] <= b for k, a, b in r["kosul"]):
                out.append({"s": x["s"], "p": round(float(c[t]), 2), "tur": tur, "kural": r["kosul"], "test_tavan_%": min(r.get("y1_%") or 0, r.get("y2_%") or 0),
                            "tavan60": int(f["tavan60"]), "d1": round(float(f["d1"]), 2), "yatay": yatay})
                break
    out.sort(key=lambda z: -z["test_tavan_%"])
    return out[:15]


def gunluk():
    os.makedirs(KL, exist_ok=True)
    data = json.load(open("docs/data.json", encoding="utf-8"))
    gun = data["referans_gun"]
    F = sorted(glob.glob("docs/degisken/gun/*.json"))
    dun = [f for f in F if os.path.basename(f)[:10] < gun]
    yol = os.path.join(KL, "kayit.json")
    K = json.load(open(yol, encoding="utf-8")) if os.path.exists(yol) else {"gunler": {}}
    tav = [x for x in data["stocks"] if (x.get("d1") or 0) >= TV]
    if dun:
        D0 = {r["s"]: r for r in json.load(open(dun[-1]))["rows"]}
        K["gunler"][gun] = {"dun": os.path.basename(dun[-1])[:10], "n_tum": len(D0),
                            "tavan": [{"s": x["s"], "d1": x["d1"], "dun": D0.get(x["s"]), "gunici": gun_ici(x["s"], gun)} for x in tav]}
    else:
        K["gunler"][gun] = {"dun": None, "tavan": [{"s": x["s"], "d1": x["d1"], "gunici": gun_ici(x["s"], gun)} for x in tav]}
    # dünkü adayların isabeti + bu akşamın adayları
    A = K.setdefault("adaylar", {})
    onceki = sorted(g_ for g_ in A if g_ < gun)
    if onceki:
        tset = {x["s"] for x in tav}; by = {x["s"]: x for x in data["stocks"]}
        for z in A[onceki[-1]]:
            z["sonuc_tavan"] = z["s"] in tset
            z["sonuc_d1"] = (by.get(z["s"]) or {}).get("d1")
    A[gun] = adaylar(data)
    json.dump(K, open(yol, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("tavan ajanı kayıt:", gun, len(tav), "tavan ·", len(A[gun]), "aday")
    if A[gun] and os.environ.get("TELEGRAM_TOKEN"):
        try:
            from sinyal import send
            ad = {"d1": "dün %", "d5": "5 gün %", "d20": "20 gün %", "bant20": "20 gün bant %", "bant10": "10 gün bant %", "hacim_oran": "hacim/ort", "hacim_5_20": "5 gün hacim artışı",
                  "rsi": "RSI", "zirve20_uzak": "20 gün zirveye uzaklık %", "yil_konum": "yıllık konum %", "kapanis_konum": "kapanış gün içinde %", "tavan60": "60 günde tavan", "hacim_tl": "işlem mn TL"}
            send("🔭 TAVAN AJANI · yarın tavan adayları (" + gun + " kapanışına göre)\n"
                 + "\n".join(f"• {z['s']} {z['p']:.2f}{' (yatayda)' if z['yatay'] else ''}: benzerlerinin %{z['test_tavan_%']:.0f}'i ertesi gün tavan oldu · "
                              + ", ".join(f"{ad.get(k, k)} {a:g}–{b:g}" if b < 500 else f"{ad.get(k, k)} >{a:g}" for k, a, b in z["kural"]) for z in A[gun][:6])
                 + "\n(genel oran %2,9; yatayda %0,7) · Sabah açılışa bak; tavanı kovalama. İsabeti her akşam ölçüyorum. Yatırım tavsiyesi değil.")
        except Exception as e:
            print("telegram:", repr(e)[:100])
    analiz(K)


def analiz(K):
    """Biriken günler: tavan olanların DÜNKÜ değişkenleri, o günün tüm hisselerine göre hangi dilimde? (dilim kaldıraçları)."""
    SAY = ["d1", "d5", "d20", "rsi", "rsi5", "atrp", "hacim", "hr", "pos", "mom", "momv", "dd", "tavanN", "puan", "risk_puan", "direnc_uzak", "destek_uzak"]
    LIS = [k for k in ["L_buy", "L_al", "L_trader", "L_tut", "L_tir", "L_kalkis", "L_yatay", "L_dus", "L_dip", "L_hf_pick", "L_trade", "L_liste"]]
    dil = {k: [0] * 5 for k in SAY}; say_t = 0
    lis = {k: [0, 0, 0, 0] for k in LIS}         # tavan&listede, tavan, tüm&listede, tüm
    gi = {"bosluk": [], "saat": [], "hacim_x": [], "yuk": [], "bozuldu": 0, "n": 0}
    gunler = 0
    for gun, G in sorted(K["gunler"].items()):
        for t in G["tavan"]:
            g_ = t.get("gunici") or {}
            if g_:
                gi["n"] += 1; gi["bosluk"].append(g_.get("bosluk_%"))
                if g_.get("ilk_tavan_saat"):
                    gi["saat"].append(g_["ilk_tavan_saat"]); gi["hacim_x"].append(g_.get("tavan_oncesi_hacim_x")); gi["yuk"].append(g_.get("tavan_oncesi_yukselis_%"))
                    gi["bozuldu"] += 1 if g_.get("acik_kalma") else 0
        if not G.get("dun"):
            continue
        f = f"docs/degisken/gun/{G['dun']}.json"
        if not os.path.exists(f):
            continue
        rows = json.load(open(f))["rows"]
        T = {t["s"] for t in G["tavan"]}
        gunler += 1
        for k in SAY:
            v = sorted((r[k], r["s"]) for r in rows if r.get(k) is not None)
            if len(v) < 50:
                continue
            n5 = len(v) // 5
            for j in range(5):
                for _, s_ in v[j * n5:(j + 1) * n5 if j < 4 else len(v)]:
                    if s_ in T:
                        dil[k][j] += 1
        for r in rows:
            for k in LIS:
                if r.get(k):
                    lis[k][2] += 1
                    if r["s"] in T:
                        lis[k][0] += 1
            say_t += 1
        for k in LIS:
            lis[k][1] += len(T & {r["s"] for r in rows})
            lis[k][3] = say_t
    toplam_tavan = sum(len(G["tavan"]) for G in K["gunler"].values())
    out = {"gun": len(K["gunler"]), "analiz_gun": gunler, "toplam_tavan": toplam_tavan, "sayisal": {}, "liste": {}, "gunici": {}}
    for k, c in dil.items():
        tt = sum(c)
        if tt >= 10:
            out["sayisal"][k] = {"dilim_tavan": c, "pay_%": [round(x / tt * 100, 1) for x in c]}     # eşit dağılım = her dilim %20
    for k, (a, b, c_, d_) in lis.items():
        if b and c_ and d_:
            out["liste"][k] = {"tavanlarin_%": round(a / b * 100, 1), "tumunun_%": round(c_ / d_ * 100, 1), "kaldirac": round((a / b) / (c_ / d_), 2) if c_ else None, "n": a}
    if gi["n"]:
        sa = sorted(gi["saat"])
        out["gunici"] = {"n": gi["n"], "bosluk_ort_%": round(float(np.mean([x for x in gi["bosluk"] if x is not None])), 2),
                         "ilk_tavan_saat_ortanca": sa[len(sa) // 2] if sa else None,
                         "sabah_10_11_%": round(sum(1 for s in sa if s < "11:00") / len(sa) * 100) if sa else None,
                         "tavan_oncesi_hacim_x_ort": round(float(np.mean([x for x in gi["hacim_x"] if x])), 2) if gi["hacim_x"] else None,
                         "tavan_oncesi_30dk_yukselis_ort_%": round(float(np.mean([x for x in gi["yuk"] if x is not None])), 2) if gi["yuk"] else None,
                         "tavani_bozup_donen_%": round(gi["bozuldu"] / len(sa) * 100) if sa else None}
    AD = [z for g_ in (K.get("adaylar") or {}).values() for z in g_ if "sonuc_tavan" in z]
    out["aday_isabet"] = {"n": len(AD), "tavan_%": round(sum(z["sonuc_tavan"] for z in AD) / len(AD) * 100, 1) if AD else None,
                          "ort_d1_%": round(float(np.mean([z["sonuc_d1"] for z in AD if z.get("sonuc_d1") is not None])), 2) if AD else None}
    out["adaylar"] = (K.get("adaylar") or {}).get(sorted(K["adaylar"])[-1]) if K.get("adaylar") else []
    son = sorted(K["gunler"])[-1] if K["gunler"] else None
    out["son_gun"] = {"gun": son, "tavan": [{"s": t["s"], **(t.get("gunici") or {}), "dun_liste": [k[2:] for k in LIS if (t.get("dun") or {}).get(k)],
                                              "dun_yatay": bool((t.get("dun") or {}).get("L_yatay"))} for t in K["gunler"][son]["tavan"]]} if son else None
    try:
        out["test"] = {k: v for k, v in json.load(open("docs/tavan_ajan_test.json", encoding="utf-8")).items() if k in ("tavan_orani_%", "yatay_tavan_orani_%", "kurallar", "yatay_kurallar", "ornek")}
    except Exception:
        out["test"] = None
    out["zaman"] = datetime.now(TZ).isoformat(timespec="minutes")
    json.dump(out, open("docs/tavan_ajan.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: out[k] for k in ("gun", "analiz_gun", "toplam_tavan", "gunici")}, ensure_ascii=False))
    if datetime.now(TZ).weekday() == 4 and os.environ.get("TELEGRAM_TOKEN"):
        try:
            from sinyal import send
            L = sorted(out["liste"].items(), key=lambda z: -(z[1]["kaldirac"] or 0))[:4]
            S = sorted(((k, max(v["pay_%"]), v["pay_%"].index(max(v["pay_%"]))) for k, v in out["sayisal"].items()), key=lambda z: -z[1])[:4]
            dn = ["en düşük", "düşük", "orta", "yüksek", "en yüksek"]
            send("🔭 TAVAN AJANI haftalık\n" + f"{out['gun']} gün · {toplam_tavan} tavan kaydı\n"
                 + ("Tavan olmadan önceki gün en çok görülen listeler:\n" + "\n".join(f"• {k[2:]}: tavanların %{v['tavanlarin_%']}'i (tüm hisselerde %{v['tumunun_%']}, {v['kaldirac']}×)" for k, v in L) + "\n" if L else "")
                 + ("Değişkenler (tavanların yoğunlaştığı dilim; eşit dağılım %20):\n" + "\n".join(f"• {k}: {dn[j]} dilim %{p}" for k, p, j in S) + "\n" if S else "")
                 + (f"Gün içi: tavana ilk değme ortanca {out['gunici'].get('ilk_tavan_saat_ortanca')}, tavandan önceki 30 dk hacim {out['gunici'].get('tavan_oncesi_hacim_x_ort')}× ortalama, açılış boşluğu ort. %{out['gunici'].get('bosluk_ort_%')}" if out["gunici"] else "")
                 + "\n1 ay dolunca kesin sonuç. Yatırım tavsiyesi değil.")
        except Exception as e:
            print("telegram:", repr(e)[:100])


if __name__ == "__main__":
    {"test": test, "gunluk": gunluk}[sys.argv[1] if len(sys.argv) > 1 else "gunluk"]()
