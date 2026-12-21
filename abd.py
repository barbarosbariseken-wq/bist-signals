"""🇺🇸 ABD robotları: S&P 500 hisselerinde SANAL para ile al-sat yapan ajanlar (gerçek emir yok).
Her ajan 100.000 $ ile başlar. Karar ABD kapanışından sonra verilir, emir ertesi gün AÇILIŞTA gerçekleşmiş sayılır
(stoplar gün içinde: gün en düşüğü stopa değerse stoptan — açılış zaten altındaysa açılıştan — satılır). Masraf: işlem başına %0,05.

Ajanlar:
  • bizim   — BIST'teki kurallarımız: piyasadan (SPY) güçlü gidenler, 2×ATR başlangıç stopu, izleyen stop (en yüksek kapanıştan),
              grafik bozulunca (20 günlük ortalama altı + RSI<40) ÇIK, 10 günde %1 kazandırmayan ÇIK
  • momentum — 12-1 ay momentum, ayda bir en güçlü 10 hisse; hisselerde KALIR (sadece %15 felaket stopu)
  • trend    — 55 günlük zirve kırılımı + SMA50>SMA200; 3×ATR izleyen stop BEKLER (kâr koşsun)
  • rsi2     — Connors: SMA200 üstünde RSI(2)<10 dipten al, kapanış SMA5 üstüne çıkınca sat (ABD'de bilinen kısa vade dönüş)
  • gece     — günü tepede ve hacimle kapatanları kapanışta al, ertesi AÇILIŞTA sat (ABD gece etkisi)
  • spy      — kontrol: S&P 500'ü (SPY) al-tut
Çıktı: docs/abd/data.json (hisse tablosu), docs/abd/backtest.json (son ~2 yıl sınama), docs/abd/ajanlar.json (canlı sanal hesaplar).
Yatırım tavsiyesi değildir."""
import json
import math
import os
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import yfinance as yf

KLASOR = "docs/abd"
MASRAF = 0.0005
BASLANGIC = 100000.0


# ---------------------------------------------------------------- veri
def evren():
    yol = os.path.join(KLASOR, "evren.json")
    try:
        import io, requests
        r = requests.get("https://en.wikipedia.org/wiki/List_of_S%26P_500_companies", timeout=30,
                         headers={"User-Agent": "Mozilla/5.0 (bist-signals; github actions)"})
        r.raise_for_status()
        t = pd.read_html(io.StringIO(r.text))[0]
        L = sorted({str(s).replace(".", "-") for s in t["Symbol"]})
        if len(L) > 400:
            json.dump(L, open(yol, "w"))
            return L
    except Exception as e:
        print("evren alınamadı:", repr(e)[:120])
    if os.path.exists(yol):
        return json.load(open(yol))
    try:                                             # yedek: açık veri deposu
        import io, requests
        r = requests.get("https://raw.githubusercontent.com/datasets/s-and-p-500-companies/main/data/constituents.csv", timeout=30)
        return sorted({s.replace(".", "-") for s in pd.read_csv(io.StringIO(r.text))["Symbol"]})
    except Exception as e:
        print("yedek evren alınamadı:", repr(e)[:120])
        return []


def indir(syms, period="3y"):
    out = {}
    for i in range(0, len(syms), 100):
        part = syms[i:i + 100]
        try:
            df = yf.download(part, period=period, interval="1d", group_by="ticker", auto_adjust=True, progress=False, threads=True)
        except Exception as e:
            print("indirme:", repr(e)[:100]); continue
        for s in part:
            try:
                d = df[s][["Open", "High", "Low", "Close", "Volume"]].dropna()
                if len(d) > 260:
                    d.index = pd.to_datetime(d.index).tz_localize(None)
                    out[s] = d
            except Exception:
                pass
        print(f"indirildi {min(i + 100, len(syms))}/{len(syms)}")
    return out


def rsi(c, n):
    d = c.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def gostergeler(d, spy_c):
    c, h, l, v = d["Close"], d["High"], d["Low"], d["Volume"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    x = pd.DataFrame(index=d.index)
    x["o"], x["h"], x["l"], x["c"] = d["Open"], h, l, c
    x["atr"] = tr.rolling(14).mean()
    x["e20"], x["sma5"], x["sma50"], x["sma200"] = c.ewm(span=20).mean(), c.rolling(5).mean(), c.rolling(50).mean(), c.rolling(200).mean()
    x["rsi14"], x["rsi2"] = rsi(c, 14), rsi(c, 2)
    s = spy_c.reindex(d.index).ffill()
    x["rs20"] = (c / c.shift(20) - s / s.shift(20)) * 100
    x["mom"] = (c.shift(21) / c.shift(252) - 1) * 100
    x["hi55"] = c.rolling(55).max().shift(1)
    x["d1"] = c.pct_change() * 100
    x["kc"] = (c - l) / (h - l).replace(0, np.nan)
    x["hac"] = v / v.rolling(20).mean().shift(1)
    x["dolar"] = (c * v).rolling(20).mean()
    # ABD swing trader göstergeleri (Minervini / O'Neil / Qullamaggie)
    x["ema10"], x["ema21"] = c.ewm(span=10).mean(), c.ewm(span=21).mean()
    x["sma150"] = c.rolling(150).mean()
    x["sma200_1ay"] = x["sma200"].shift(21)
    x["hi52"], x["lo52"] = h.rolling(252).max(), l.rolling(252).min()
    x["r252"], x["r63"] = (c / c.shift(252) - 1) * 100, (c / c.shift(63) - 1) * 100
    x["v50"] = v.rolling(50).mean().shift(1)
    x["hac50"] = v / x["v50"]
    x["hi20"] = h.rolling(20).max().shift(1)
    x["rng10"] = (h.rolling(10).max() / l.rolling(10).min() - 1) * 100      # sıkışma (VCP): son 10 günün aralığı
    x["rsr"] = np.nan                                                    # RS sıralaması (0-100), evren genelinde sonra doldurulur
    return x


def rs_sirasi(X):
    """IBD tarzı göreli güç: 12 aylık getirinin (son çeyrek 2 kat ağırlıklı) tüm evren içindeki yüzdelik sırası."""
    skor = pd.DataFrame({s: 2 * x["r63"] + x["r252"] for s, x in X.items() if s not in ("SPY", "^VIX")})
    rk = skor.rank(axis=1, pct=True) * 100
    for s in rk.columns:
        X[s]["rsr"] = rk[s].reindex(X[s].index)


def piyasa(X, gun):
    """Piyasa rejimi (O'Neil 'M'): SPY 50 ve 200 günlük ortalamanın üstünde mi? VIX yüksek mi? → 'tam' / 'yarim' / 'kapali'."""
    r = X["SPY"].loc[gun] if gun in X["SPY"].index else None
    if r is None or r["sma200"] != r["sma200"]:
        return "tam"
    vix = X.get("^VIX")
    vx = vix.at[gun, "c"] if vix is not None and gun in vix.index else 20
    if r["c"] < r["sma200"] or vx > 30:
        return "kapali"
    if r["c"] < r["sma50"] or vx > 22:
        return "yarim"
    return "tam"


# ---------------------------------------------------------------- ajan motoru
class Ajan:
    def __init__(self, ad, max_poz, agirlik):
        self.ad, self.max_poz, self.agirlik = ad, max_poz, agirlik
        self.nakit, self.poz, self.bekleyen, self.islem, self.egri = BASLANGIC, {}, [], [], []

    def deger(self, X, gun):
        return self.nakit + sum(p["lot"] * X[s].at[gun, "c"] for s, p in self.poz.items() if gun in X[s].index)

    def sat(self, s, fiyat, gun, neden):
        p = self.poz.pop(s)
        self.nakit += p["lot"] * fiyat * (1 - MASRAF)
        self.islem.append({"sym": s, "giris": round(p["giris"], 2), "giris_t": p["t"], "cikis": round(fiyat, 2), "cikis_t": str(gun.date()),
                           "net": round((fiyat * (1 - MASRAF) / (p["giris"] * (1 + MASRAF)) - 1) * 100, 2), "neden": neden})

    RISK = 0.01            # ABD standardı: işlem başına sermayenin %1'i stopta kaybedilir (stoplu ajanlarda)

    def al(self, s, fiyat, gun, toplam, stop):
        para = min(self.nakit, toplam * self.agirlik)
        if stop and stop < fiyat and getattr(self, "risk_bazli", False):
            para = min(para, toplam * self.RISK / ((fiyat - stop) / fiyat))
        if getattr(self, "rejim", "tam") == "yarim":
            para *= 0.5
        lot = math.floor(para / (fiyat * (1 + MASRAF)))
        if lot <= 0:
            return
        self.nakit -= lot * fiyat * (1 + MASRAF)
        self.poz[s] = {"lot": lot, "giris": fiyat, "t": str(gun.date()), "stop": stop, "tepe": fiyat, "gun": 0}

    # alt sınıflar: cikis_kurali(s, x, p) -> neden|None ; stop_guncelle(x, p) ; adaylar(X, gun) -> [(sym, stop)]
    def cikis_kurali(self, s, x, p):
        return None

    def stop_guncelle(self, x, p):
        pass

    def adaylar(self, X, gun):
        return []

    def adim(self, X, gun, onceki):
        toplam = self.deger(X, onceki) if onceki is not None else BASLANGIC
        self.rejim = piyasa(X, onceki) if (onceki is not None and getattr(self, "piyasa_filtresi", False)) else "tam"
        # 1) açılışta: bekleyen satışlar ve alışlar
        for s in [s for s, p in self.poz.items() if p.get("sat")]:
            if gun in X[s].index:
                self.sat(s, X[s].at[gun, "o"], gun, self.poz[s]["sat"])
        for s, stop in self.bekleyen:
            if s not in self.poz and len(self.poz) < self.max_poz and gun in X[s].index:
                o = X[s].at[gun, "o"]
                self.al(s, o, gun, toplam, stop if stop and stop < o else None)
        self.bekleyen = []
        # 2) gün içi stop
        for s in list(self.poz):
            if gun not in X[s].index:
                continue
            p, r = self.poz[s], X[s].loc[gun]
            if p.get("stop") and r["l"] <= p["stop"]:
                self.sat(s, min(r["o"], p["stop"]), gun, "stop")
        # 3) kapanışta: stop güncelle, çıkış kuralları (ertesi açılışta sat)
        for s, p in self.poz.items():
            if gun not in X[s].index:
                continue
            r = X[s].loc[gun]
            p["gun"] += 1
            p["tepe"] = max(p["tepe"], r["c"])
            self.stop_guncelle(r, p)
            n = self.cikis_kurali(s, r, p)
            if n:
                p["sat"] = n
        # 4) yeni adaylar (ertesi açılışta al)
        ad = self.adaylar(X, gun)                   # her gün çağrılır (aylık yenileme gibi kurallar satış işaretleyebilir)
        if getattr(self, "piyasa_filtresi", False) and piyasa(X, gun) == "kapali":
            ad = []                                 # piyasa düşüş trendinde: yeni alım yok (O'Neil: 4 hisseden 3'ü piyasayla gider)
        bos = self.max_poz - len([p for p in self.poz.values() if not p.get("sat")])
        self.bekleyen = [(s, st) for s, st in ad if s not in self.poz][:max(0, bos)]
        self.egri.append([str(gun.date()), round(self.deger(X, gun), 2)])

    def ozet(self):
        e = [v for _, v in self.egri] or [BASLANGIC]
        tepe, dd = e[0], 0
        for v in e:
            tepe = max(tepe, v); dd = min(dd, v / tepe - 1)
        T = [t["net"] for t in self.islem]
        return {"deger": round(e[-1], 2), "getiri_%": round((e[-1] / BASLANGIC - 1) * 100, 2), "en_kotu_dusus_%": round(dd * 100, 1),
                "islem": len(T), "kazanan_%": round(sum(t > 0 for t in T) / len(T) * 100, 1) if T else None,
                "ort_islem_%": round(float(np.mean(T)), 2) if T else None}


LIKIT_MIN = 5e7          # 20 günlük ortalama işlem hacmi alt sınırı (yerel para); BIST karşılaştırmasında TL olarak değişir


def likit(X, gun, min_dolar=None):
    min_dolar = LIKIT_MIN if min_dolar is None else min_dolar
    return [s for s in X if s not in ("SPY", "^VIX") and gun in X[s].index and (X[s].at[gun, "dolar"] or 0) >= min_dolar]


class Bizim(Ajan):
    def adaylar(self, X, gun):
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            if r["rs20"] >= 5 and r["c"] > r["e20"] and 50 <= r["rsi14"] <= 75 and r["atr"] > 0:
                L.append((r["rs20"], s, r["c"] - 2 * r["atr"]))
        return [(s, st) for _, s, st in sorted(L, reverse=True)]

    def stop_guncelle(self, r, p):
        pay = max(0.05, 2.5 * r["atr"] / r["c"]) if r["c"] else 0.09
        p["stop"] = max(p.get("stop") or 0, p["tepe"] * (1 - pay))

    def cikis_kurali(self, s, r, p):
        if r["c"] < r["e20"] and r["rsi14"] < 40:
            return "grafik bozuldu (20g ort. altı, RSI<40)"
        if p["gun"] >= 10 and r["c"] < p["giris"] * 1.01:
            return "10 günde kazandırmadı"
        return None


class Momentum(Ajan):
    def adaylar(self, X, gun):
        ilk_gun = self.son_ay != gun.month
        self.son_ay = gun.month
        if not ilk_gun:
            return []
        L = sorted([(X[s].at[gun, "mom"], s) for s in likit(X, gun) if X[s].at[gun, "c"] > X[s].at[gun, "sma200"] and X[s].at[gun, "mom"] == X[s].at[gun, "mom"]], reverse=True)[:10]
        hedef = {s for _, s in L}
        for s, p in self.poz.items():
            if s not in hedef:
                p["sat"] = "aylık yenileme: artık ilk 10'da değil"
        return [(s, None) for _, s in L]

    def adim(self, X, gun, onceki):
        if not hasattr(self, "son_ay"):
            self.son_ay = None
        super().adim(X, gun, onceki)

    def stop_guncelle(self, r, p):
        p["stop"] = p["giris"] * 0.85


class Trend(Ajan):
    def adaylar(self, X, gun):
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            if r["c"] > r["hi55"] and r["sma50"] > r["sma200"] and r["atr"] > 0:
                L.append((r["rs20"], s, r["c"] - 3 * r["atr"]))
        return [(s, st) for _, s, st in sorted(L, reverse=True)]

    def stop_guncelle(self, r, p):
        p["stop"] = max(p.get("stop") or 0, p["tepe"] - 3 * r["atr"])


class Rsi2(Ajan):
    def adaylar(self, X, gun):
        L = [(X[s].at[gun, "rsi2"], s) for s in likit(X, gun) if X[s].at[gun, "c"] > X[s].at[gun, "sma200"] and X[s].at[gun, "rsi2"] < 10]
        return [(s, None) for _, s in sorted(L)]

    def stop_guncelle(self, r, p):
        p["stop"] = p["giris"] * 0.90

    def cikis_kurali(self, s, r, p):
        if r["c"] > r["sma5"]:
            return "kapanış 5 günlük ortalamanın üstünde (dönüş tamam)"
        if p["gun"] >= 10:
            return "10 gün doldu"
        return None


class Gece(Ajan):
    """Kapanışta al, ertesi açılışta sat: alış o günün kapanışından yapılır."""
    def adim(self, X, gun, onceki):
        for s in list(self.poz):
            if gun in X[s].index:
                self.sat(s, X[s].at[gun, "o"], gun, "gece: açılışta sat")
        toplam = self.nakit
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            if r["kc"] >= 0.9 and 1 <= r["d1"] <= 5 and r["hac"] >= 1.5:
                L.append((r["hac"], s, r["c"]))
        for _, s, c in sorted(L, reverse=True)[:self.max_poz]:
            self.al(s, c, gun, toplam, None)
        self.egri.append([str(gun.date()), round(self.deger(X, gun), 2)])


class Spy(Ajan):
    def adim(self, X, gun, onceki):
        if "SPY" not in self.poz and gun in X["SPY"].index:
            self.al("SPY", X["SPY"].at[gun, "c"], gun, BASLANGIC, None)
        self.egri.append([str(gun.date()), round(self.deger(X, gun), 2)])


def trend_sablonu(r):
    """Minervini Trend Şablonu (8 kural)."""
    return (r["c"] > r["sma150"] > r["sma200"] and r["sma200"] > r["sma200_1ay"] and r["sma50"] > r["sma150"] and r["c"] > r["sma50"]
            and r["c"] >= r["lo52"] * 1.30 and r["c"] >= r["hi52"] * 0.75 and (r["rsr"] or 0) >= 70)


class Minervini(Ajan):
    """SEPA: trend şablonundaki, sıkışmış (VCP) hissede 20 günlük pivot kırılımı + hacim ≥ %40 fazla. Stop: girişin en fazla %8 altı
    (pivot altı). Satış: 50 günlük ortalamanın altında kapanış, ya da +%25'te kârın alınması (stop başa başa)."""
    risk_bazli, piyasa_filtresi = True, True

    def adaylar(self, X, gun):
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            if trend_sablonu(r) and r["c"] > r["hi20"] and r["hac50"] >= 1.4 and r["rng10"] <= 15:
                L.append((r["rsr"], s, max(r["c"] * 0.92, r["ema21"] * 0.99)))
        return [(s, st) for _, s, st in sorted(L, reverse=True)]

    def stop_guncelle(self, r, p):
        if p["tepe"] >= p["giris"] * 1.10:
            p["stop"] = max(p.get("stop") or 0, p["giris"] * 1.001)          # +%10 sonrası stop başa baş
        if p["tepe"] >= p["giris"] * 1.20:
            p["stop"] = max(p["stop"], r["ema21"] * 0.99)                    # +%20 sonrası 21 EMA'yı izle

    def cikis_kurali(self, s, r, p):
        if r["c"] < r["sma50"]:
            return "50 günlük ortalamanın altında kapanış"
        if r["c"] >= p["giris"] * 1.25:
            return "+%25 hedef: kârı al"
        return None


class Canslim(Ajan):
    """O'Neil CAN SLIM: RS ≥ 80, 52 haftalık zirveye %15'ten yakın, zirve kırılımında hacim ≥ %50 fazla, piyasa yükselişte.
    Kurallar: %7-8 zarar stopu (asla daha fazlası), %20-25 kârda sat; 3 haftada %20+ koşanı 8 hafta tut."""
    risk_bazli, piyasa_filtresi = True, True

    def adaylar(self, X, gun):
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            if (r["rsr"] or 0) >= 80 and r["c"] >= r["hi52"] * 0.85 and r["c"] > r["hi20"] and r["hac50"] >= 1.5 and r["c"] > r["sma50"]:
                L.append((r["rsr"], s, r["c"] * 0.925))
        return [(s, st) for _, s, st in sorted(L, reverse=True)]

    def cikis_kurali(self, s, r, p):
        kz = r["c"] / p["giris"] - 1
        if p["gun"] <= 15 and kz >= 0.20:
            p["tut8"] = True                                                 # 3 haftada %20: 8 hafta tut kuralı
        if p.get("tut8"):
            return "8 hafta doldu" if p["gun"] >= 40 else None
        if kz >= 0.20:
            return "+%20 kâr: sat (O'Neil)"
        return None


class Ema21(Ajan):
    """Lider hisse geri çekilmesi (Qullamaggie/swing): son 3 ayda ≥ %30 yükselmiş, trend şablonunda, fiyat 10-21 EMA'ya geri çekilip
    tekrar yukarı dönmüş (dünkü en düşük 21 EMA'nın %2 yakını, bugün yeşil ve 10 EMA üstü). Stop: 21 EMA'nın %3 altı; çıkış: 10 EMA altında kapanış."""
    risk_bazli, piyasa_filtresi = True, True

    def adaylar(self, X, gun):
        L = []
        for s in likit(X, gun):
            x = X[s]
            i = x.index.get_loc(gun)
            if i < 2:
                continue
            r, d = x.iloc[i], x.iloc[i - 1]
            if (r["r63"] >= 30 and trend_sablonu(r) and d["l"] <= d["ema21"] * 1.02 and r["c"] > r["o"] and r["c"] > r["ema10"]
                    and r["c"] > d["h"]):
                L.append((r["rsr"], s, r["ema21"] * 0.97))
        return [(s, st) for _, s, st in sorted(L, reverse=True)]

    def cikis_kurali(self, s, r, p):
        if p["gun"] >= 2 and r["c"] < r["ema10"]:
            return "10 EMA altında kapanış (trend kırıldı)"
        return None


AJANLAR = {
    "bizim": (Bizim, 5, 0.2, "🇹🇷 Bizim kurallar", "Piyasadan güçlü gidenler + 2×ATR stop + izleyen stop + grafik bozulunca/10 günde kazandırmayınca çık"),
    "momentum": (Momentum, 10, 0.1, "🚀 Momentum", "12-1 ay en güçlü 10 hisse, ayda bir yenile; hisselerde kalır (%15 felaket stopu)"),
    "trend": (Trend, 8, 0.125, "📈 Trend takip", "55 günlük zirve kırılımı; 3×ATR izleyen stopu bekler, kârı koşturur"),
    "minervini": (Minervini, 8, 0.25, "🏆 Minervini (SEPA)", "Trend şablonu + sıkışma + hacimli pivot kırılımı; %8 stop, 50g ortalama altında sat, +%25 kâr al; piyasa filtresi"),
    "canslim": (Canslim, 8, 0.25, "📰 O'Neil CAN SLIM", "RS≥80, 52h zirveye yakın, hacimli kırılım; %7,5 stop, %20 kâr al (3 haftada %20 koşanı 8 hafta tut); piyasa filtresi"),
    "ema21": (Ema21, 8, 0.25, "🌊 Lider geri çekilme (21 EMA)", "Son 3 ayın liderleri 10-21 EMA'ya çekilip dönünce al; 10 EMA altında kapanışta sat; piyasa filtresi"),
    "spy": (Spy, 1, 1.0, "📊 S&P 500 (kontrol)", "Endeksi al-tut: robotlar bunu geçmeli"),
}


def yeni_ajanlar():
    return {k: v[0](k, v[1], v[2]) for k, v in AJANLAR.items()}


def calistir(A, X, gunler):
    onceki = None
    for g in gunler:
        for a in A.values():
            a.adim(X, g, onceki)
        onceki = g


def serilestir(a):
    return {"nakit": a.nakit, "poz": a.poz, "bekleyen": a.bekleyen, "islem": a.islem[-300:], "egri": a.egri[-800:],
            "son_ay": getattr(a, "son_ay", None)}


def yukle(a, j):
    a.nakit, a.poz, a.bekleyen, a.islem, a.egri = j["nakit"], j["poz"], [tuple(b) for b in j["bekleyen"]], j["islem"], j["egri"]
    if j.get("son_ay") is not None:
        a.son_ay = j["son_ay"]


def main():
    os.makedirs(KLASOR, exist_ok=True)
    syms = evren()
    print("evren:", len(syms))
    if len(syms) < 300:
        raise SystemExit("evren alınamadı: çalışma durduruldu (canlı hesaplar bozulmasın)")
    D = indir(syms + ["SPY", "^VIX"])
    spy = D["SPY"]["Close"]
    X = {s: gostergeler(d, spy) for s, d in D.items()}
    rs_sirasi(X)
    gunler = list(X["SPY"].index)
    son = gunler[-1]

    # 1) sınama: son ~2 yıl (ilk 252 gün göstergeler için)
    B = yeni_ajanlar()
    calistir(B, X, gunler[252:])
    bt = {k: dict(a.ozet(), ad=AJANLAR[k][3], aciklama=AJANLAR[k][4], egri=a.egri[::5] + [a.egri[-1]], son_islem=a.islem[-15:]) for k, a in B.items()}
    json.dump({"guncel": str(son.date()), "bas": str(gunler[252].date()), "ajanlar": bt}, open(os.path.join(KLASOR, "backtest.json"), "w"), ensure_ascii=False)
    for k, a in B.items():
        print("SINAMA", k, a.ozet())

    # 2) canlı sanal hesaplar: ilk çalışmada bugünden başlar, sonra her gün yeni günleri işler
    #    (sadece ABD kapanışından sonraki zamanlanmış çalışmada: seans içinde yarım günlük veriyle karar verilmesin)
    yol = os.path.join(KLASOR, "ajanlar.json")
    if os.environ.get("CANLI") != "1":
        print("canlı hesaplar atlandı (zamanlanmış gece çalışması değil)")
        A = {}
    else:
        A = None
    if A is None:
        eski = json.load(open(yol)) if os.path.exists(yol) else None
        A = yeni_ajanlar()
        if eski:
            for k, a in A.items():
                if k in eski["ajanlar"]:
                    yukle(a, eski["ajanlar"][k]["durum"])
            yeni = [g for g in gunler if str(g.date()) > eski["son_gun"]]
        else:
            yeni = [son]
            for a in A.values():                     # başlangıç: bugünkü kapanış kararlarıyla bekleyen emirler (yarın açılışta)
                a.egri = []
        once_islem = {k: len(a.islem) for k, a in A.items()}
        once_poz = {k: set(a.poz) for k, a in A.items()}
        onceki = gunler[gunler.index(yeni[0]) - 1] if yeni else None
        for g in yeni:
            for a in A.values():
                a.adim(X, g, onceki)
            onceki = g
        fiyat = {s: round(float(X[s]["c"].iloc[-1]), 2) for a in A.values() for s in a.poz}
        out = {"guncel": datetime.now(timezone.utc).isoformat(timespec="minutes"), "son_gun": str(son.date()), "baslangic": (eski or {}).get("baslangic", str(son.date())),
               "ajanlar": {k: {"ad": AJANLAR[k][3], "aciklama": AJANLAR[k][4], "ozet": a.ozet(),
                               "pozlar": [{"sym": s, "lot": p["lot"], "giris": round(p["giris"], 2), "t": p["t"], "stop": round(p["stop"], 2) if p.get("stop") else None,
                                           "fiyat": fiyat.get(s), "kz_%": round((fiyat.get(s, p["giris"]) / p["giris"] - 1) * 100, 2), "sat": p.get("sat")} for s, p in a.poz.items()],
                               "bekleyen": [s for s, _ in a.bekleyen], "islemler": a.islem[-40:], "egri": a.egri[-400:], "durum": serilestir(a)} for k, a in A.items()}}
        json.dump(out, open(yol, "w"), ensure_ascii=False)

    # 3) hisse tablosu (site)
    tab = []
    for s in likit(X, son, 2e7):
        r = X[s].iloc[-1]
        tab.append({"s": s, "p": round(float(r["c"]), 2), "d1": round(float(r["d1"]), 2), "rs20": round(float(r["rs20"]), 1), "rsi": round(float(r["rsi14"]), 0),
                    "rsr": round(float(r["rsr"]), 0) if r["rsr"] == r["rsr"] else None, "sablon": bool(trend_sablonu(r)), "zirve_uzak": round(float((r["c"] / r["hi52"] - 1) * 100), 1),
                    "sikisma": round(float(r["rng10"]), 1), "kirilim": bool(r["c"] > r["hi20"] and r["hac50"] >= 1.4),
                    "mom": round(float(r["mom"]), 1) if r["mom"] == r["mom"] else None, "trend": bool(r["sma50"] > r["sma200"]), "ust200": bool(r["c"] > r["sma200"])})
    sp = X["SPY"].iloc[-1]
    json.dump({"guncel": str(son.date()), "spy": {"p": round(float(sp["c"]), 2), "d1": round(float(sp["d1"]), 2), "ust200": bool(sp["c"] > sp["sma200"])},
               "rejim": piyasa(X, son), "vix": round(float(X["^VIX"]["c"].iloc[-1]), 1) if "^VIX" in X else None,
               "hisseler": sorted(tab, key=lambda z: (-(z["sablon"]), -(z["rsr"] or 0)))}, open(os.path.join(KLASOR, "data.json"), "w"), ensure_ascii=False)

    # 4) Telegram: bugünkü robot işlemleri (kısa)
    sat = []
    for k, a in (A or {}).items():
        yeni_is = a.islem[once_islem[k]:]
        yeni_al = set(a.poz) - once_poz[k]
        if yeni_is or yeni_al or a.bekleyen:
            sat.append(f"{AJANLAR[k][3]} ({a.ozet()['getiri_%']:+.1f}%): "
                       + ", ".join([f"SAT {t['sym']} %{t['net']:+.1f}" for t in yeni_is] + [f"AL {s}" for s in sorted(yeni_al)]
                                   + ([f"yarın al: {', '.join(s for s, _ in a.bekleyen[:5])}"] if a.bekleyen else [])))
    if sat and os.environ.get("TELEGRAM_TOKEN"):
        try:
            from sinyal import send
            send("🇺🇸 ABD ROBOTLARI (sanal, " + str(son.date()) + ")\n" + "\n".join(sat))
        except Exception as e:
            print("telegram:", repr(e)[:100])


if __name__ == "__main__":
    main()
