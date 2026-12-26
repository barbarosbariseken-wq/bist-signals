"""⚖️ BIST mi ABD mi? Aynı 5 robot + endeks al-tut, aynı kurallar, aynı dönem (son ~2 yıl), iki piyasada.
Sonuçlar hem TL hem dolar cinsinden (USD/TRY ile çevrilir): Türk yatırımcı için asıl soru "TL olarak hangisi daha çok kazandırdı".
Masraf: BIST işlem başı %0,2 (al-sat ~%0,4), ABD işlem başı %0,1 (Türk aracı kurumu komisyonu + kur makası yaklaşık).
Çıktı: docs/abd/karsilastir.json. Yatırım tavsiyesi değildir."""
import json

import pandas as pd
import yfinance as yf

import abd


def kur():
    d = yf.download("TRY=X", period="3y", interval="1d", progress=False, auto_adjust=True)
    c = d["Close"]
    c = c.iloc[:, 0] if hasattr(c, "columns") else c
    c.index = pd.to_datetime(c.index).tz_localize(None)
    return c.dropna()


def calis(X, gunler):
    A = {k: a for k, a in abd.yeni_ajanlar().items() if k in ROBOTLAR or k == "spy"}      # öğrenen ajanlar ABD verisiyle eğitilir, burada çalışmaz
    abd.calistir(A, X, gunler)
    return A


ROBOTLAR = ("bizim", "momentum", "trend", "minervini", "canslim", "ema21")      # iki piyasada da kuralı birebir aynı olanlar


def haftalik(sonuc, fx, n=104):
    """Aynı 6 robotun ortalaması ve endeks, hafta hafta (%): haftalık raporun BIST–ABD karşılaştırması buradan beslenir.
    Sadece iki piyasada da kapanmış ortak haftalar; TL ve dolar ayrı. Robotlar her hafta başında eşit ağırlıklı sayılır."""
    H = {}
    for pz, R in sonuc.items():
        def seri(k):
            e = pd.Series({pd.Timestamp(t): v for t, v in R["A"][k].egri}).sort_index()
            return e.groupby(e.index.to_period("W-SUN")).last()
        S = {k: seri(k).pct_change() for k in (*ROBOTLAR, "spy") if k in R["A"] and len(R["A"][k].egri) > 10}
        H[pz] = {"robot": pd.DataFrame({k: v for k, v in S.items() if k != "spy"}).mean(axis=1), "endeks": S["spy"]}
    f = fx.groupby(fx.index.to_period("W-SUN")).last().pct_change()
    ort = [h for h in H["abd"]["robot"].index if h in H["bist"]["robot"].index and h in f.index]
    out = []
    for h in ort:
        k = f[h]
        a, ae, b, be = H["abd"]["robot"][h], H["abd"]["endeks"].get(h), H["bist"]["robot"][h], H["bist"]["endeks"].get(h)
        if any(v is None or pd.isna(v) for v in (a, ae, b, be, k)):
            continue
        y = lambda v: round(float(v) * 100, 2)
        out.append({"h": str(h.start_time.date()), "abd_tl": y((1 + a) * (1 + k) - 1), "abd_usd": y(a), "abd_end_tl": y((1 + ae) * (1 + k) - 1), "abd_end_usd": y(ae),
                    "bist_tl": y(b), "bist_usd": y((1 + b) / (1 + k) - 1), "bist_end_tl": y(be), "bist_end_usd": y((1 + be) / (1 + k) - 1)})
    return out[-n:]


def main():
    fx = kur()
    sonuc = {}
    # 🇺🇸 ABD
    abd.MASRAF, abd.LIKIT_MIN = 0.001, 5e7
    syms = abd.evren()
    D = abd.indir(syms + ["SPY", "^VIX"])
    X = {s: abd.gostergeler(d, D["SPY"]["Close"]) for s, d in D.items()}
    abd.rs_sirasi(X)
    g = list(X["SPY"].index)[252:]
    sonuc["abd"] = {"bas": str(g[0].date()), "son": str(g[-1].date()), "A": calis(X, g)}
    # 🇹🇷 BIST (aynı motor; "SPY" yerine BIST 100)
    abd.MASRAF, abd.LIKIT_MIN = 0.002, 2e7
    bist = [x["s"] for x in json.load(open("docs/data.json", encoding="utf-8"))["stocks"]]
    Db = abd.indir([s + ".IS" for s in bist] + ["XU100.IS"])
    Db = {k.replace(".IS", "") if k != "XU100.IS" else "SPY": v for k, v in Db.items()}
    Db = {k: v for k, v in Db.items() if (v["Close"].pct_change().abs().fillna(0) < 0.25).all() or k == "SPY"}   # bölünme/bedelsiz bozuk seriler
    Xb = {s: abd.gostergeler(d, Db["SPY"]["Close"]) for s, d in Db.items()}
    abd.rs_sirasi(Xb)
    gb = list(Xb["SPY"].index)[252:]
    sonuc["bist"] = {"bas": str(gb[0].date()), "son": str(gb[-1].date()), "A": calis(Xb, gb)}

    out = {"aciklama": __doc__.split("\n")[1], "kur_bas": None, "kur_son": None, "piyasalar": {}}
    for pz, R in sonuc.items():
        f0 = float(fx.asof(pd.Timestamp(R["bas"]))); f1 = float(fx.asof(pd.Timestamp(R["son"])))
        out["kur_bas"], out["kur_son"] = round(f0, 2), round(f1, 2)
        sat = {}
        for k, a in R["A"].items():
            o = a.ozet()
            r = o["getiri_%"] / 100
            if pz == "abd":
                usd, tl = r, (1 + r) * f1 / f0 - 1
            else:
                tl, usd = r, (1 + r) * f0 / f1 - 1
            sat[k] = {"ad": abd.AJANLAR[k][3].replace("S&P 500 (kontrol)", "S&P 500 al-tut" if pz == "abd" else "BIST 100 al-tut"),
                      "getiri_tl_%": round(tl * 100, 1), "getiri_usd_%": round(usd * 100, 1), "en_kotu_dusus_%": o["en_kotu_dusus_%"],
                      "islem": o["islem"], "kazanan_%": o["kazanan_%"]}
        out["piyasalar"][pz] = {"bas": R["bas"], "son": R["son"], "ajanlar": sat}
        for k, v in sat.items():
            print(pz.upper(), k, v)
    out["haftalar"] = haftalik(sonuc, fx)
    print("ortak hafta:", len(out["haftalar"]), out["haftalar"][-1:] )
    print("USD/TRY", out["kur_bas"], "→", out["kur_son"])
    json.dump(out, open("docs/abd/karsilastir.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
