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


# ---------------------------------------------------------------- 🔬 olay ajanı: sinyaller ve sonrasında ne oldu
SINYAL = {   # kod: (yön, ad, açıklama)
    "up_k20": ("up", "20 gün zirve kırılımı + hacim", "kapanış 20 günlük zirvenin üstünde, hacim 50g ortalamanın ≥1,5 katı"),
    "up_k52": ("up", "52 hafta zirvesi + hacim", "yeni 52 haftalık kapanış zirvesi, hacim ≥1,5×"),
    "up_vcp": ("up", "VCP kırılımı (Minervini)", "trend şablonunda, son 10 gün aralığı ≤%10 sıkışma, 20g zirve kırılımı, hacim ≥1,4×"),
    "up_ema21": ("up", "Lider 21 EMA dönüşü", "3 ayda ≥%30 koşmuş lider 21 EMA'ya çekilip yukarı döndü"),
    "up_gap": ("up", "Yukarı boşluk (gap-up)", "açılış dünkü en yüksekten ≥%3 yukarıda, gün üst yarıda kapandı, hacim ≥1,5× (çoğu bilanço sonrası)"),
    "up_pp": ("up", "Pocket pivot (Kacher-Morales)", "yükseliş günü hacmi son 10 günün en büyük düşüş günü hacminden fazla, fiyat 10 EMA ve 50g ortalama üstünde"),
    "up_rs90": ("up", "RS ilk %10'a girdi", "göreli güç sırası 90'ı ilk kez geçti, fiyat 21 EMA üstünde"),
    "dn_50": ("dn", "50 günlük ortalama hacimle kırıldı", "kapanış 50g ortalamanın altına indi, hacim ≥1,5× (kurumsal satış)"),
    "dn_dc": ("dn", "Ölüm kesişimi", "50g ortalama 200g ortalamanın altına indi"),
    "dn_dag": ("dn", "Zirvede dağıtım günü", "zirveye %15 yakınken ≥%2 düşüş, hacim ≥1,5×"),
    "dn_gap": ("dn", "Aşağı boşluk (gap-down)", "açılış dünkü en düşükten ≥%3 aşağıda"),
    "dn_ema21": ("dn", "Lider 21 EMA'yı kaybetti", "3 ayda ≥%30 koşmuş hisse 21 EMA altında kapattı"),
    "dn_lo52": ("dn", "52 hafta dibi", "yeni 52 haftalık dip"),
}


def sinyaller(X):
    """Her hisseye sinyal sütunları (bool) ve sonraki getiriler (ertesi açılıştan alınır: f5/f10/f20, SPY'a göre fazlası x5/x10/x20)."""
    sp = X["SPY"]
    spf = {n: sp["c"].shift(-n) / sp["o"].shift(-1) - 1 for n in (5, 10, 20)}
    for s, x in X.items():
        if s in ("SPY", "^VIX"):
            continue
        c, o, h, l, v = x["c"], x["o"], x["h"], x["l"], x["hac50"]
        tmpl = ((c > x["sma150"]) & (x["sma150"] > x["sma200"]) & (x["sma200"] > x["sma200_1ay"]) & (x["sma50"] > x["sma150"]) & (c > x["sma50"])
                & (c >= x["lo52"] * 1.3) & (c >= x["hi52"] * 0.75) & (x["rsr"].fillna(0) >= 70))
        dvol = (x["hac50"] * x["v50"]).where(c < c.shift(1)).rolling(10, min_periods=1).max().shift(1)
        x["up_k20"] = (c > x["hi20"]) & (v >= 1.5)
        x["up_k52"] = (c > c.rolling(252).max().shift(1)) & (v >= 1.5)
        x["up_vcp"] = tmpl & (x["rng10"].shift(1) <= 10) & (c > x["hi20"]) & (v >= 1.4)
        x["up_ema21"] = (x["r63"] >= 30) & tmpl & (l.shift(1) <= x["ema21"].shift(1) * 1.02) & (c > o) & (c > x["ema10"]) & (c > h.shift(1))
        x["up_gap"] = (o >= h.shift(1) * 1.03) & (x["kc"] >= 0.5) & (v >= 1.5)
        x["up_pp"] = (c > c.shift(1)) & (x["hac50"] * x["v50"] > dvol.fillna(1e30)) & (c > x["ema10"]) & (c > x["sma50"])
        x["up_rs90"] = (x["rsr"] >= 90) & (x["rsr"].shift(1) < 90) & (c > x["ema21"])
        x["dn_50"] = (c < x["sma50"]) & (c.shift(1) >= x["sma50"].shift(1)) & (v >= 1.5)
        x["dn_dc"] = (x["sma50"] < x["sma200"]) & (x["sma50"].shift(1) >= x["sma200"].shift(1))
        x["dn_dag"] = (x["d1"] <= -2) & (v >= 1.5) & (c >= x["hi52"] * 0.85)
        x["dn_gap"] = o <= l.shift(1) * 0.97
        x["dn_ema21"] = (c < x["ema21"]) & (c.shift(1) >= x["ema21"].shift(1)) & (x["r63"] >= 30)
        x["dn_lo52"] = c < l.rolling(252).min().shift(1)
        for n in (5, 10, 20):
            f = c.shift(-n) / o.shift(-1) - 1
            x[f"f{n}"] = f * 100
            x[f"x{n}"] = (f - spf[n].reindex(x.index)) * 100


def rejim_serisi(X):
    sp = X["SPY"]
    vix = X["^VIX"]["c"].reindex(sp.index).ffill() if "^VIX" in X else pd.Series(20, index=sp.index)
    r = pd.Series("tam", index=sp.index)
    r[(sp["c"] < sp["sma50"]) | (vix > 22)] = "yarim"
    r[(sp["c"] < sp["sma200"]) | (vix > 30)] = "kapali"
    return r


def olaylar(X, likit_min=5e7):
    """Tüm sinyal olayları (tarih, hisse, sinyal, rejim, sonraki getiriler) tek tabloda."""
    rj = rejim_serisi(X)
    parca = []
    for s, x in X.items():
        if s in ("SPY", "^VIX") or "up_k20" not in x:
            continue
        lik = x["dolar"] >= likit_min
        for k in SINYAL:
            m = x[k].fillna(False).astype(bool) & lik
            if m.any():
                d = x.loc[m, ["c", "atr", "f5", "f10", "f20", "x5", "x10", "x20"]].copy()
                d["sym"], d["sinyal"] = s, k
                parca.append(d)
    if not parca:
        return pd.DataFrame()
    E = pd.concat(parca)
    E["tarih"] = E.index
    E["rejim"] = rj.reindex(E.index).fillna("tam").values
    return E.reset_index(drop=True)


def istatistik(E, k, ort=None):
    """Bir sinyalin karnesi: 10 gün sonra isabet (up: artı, dn: eksi), ortalama, SPY'a göre fazla, t, iki yarıda tutarlılık."""
    d = E[(E["sinyal"] == k) & E["x10"].notna()]
    if ort is not None:
        d = d[d["rejim"] == ort]
    if len(d) < 10:
        return None
    yon = SINYAL[k][0]
    isabet = float(((d["f10"] > 0) if yon == "up" else (d["f10"] < 0)).mean() * 100)
    x = d["x10"]
    t = float(x.mean() / (x.std(ddof=1) / math.sqrt(len(x)))) if x.std() > 0 else 0
    orta = d["tarih"].sort_values().iloc[len(d) // 2]
    y1, y2 = d[d["tarih"] < orta]["x10"].mean(), d[d["tarih"] >= orta]["x10"].mean()
    return {"n": int(len(d)), "isabet10": round(isabet, 1), "f10": round(float(d["f10"].mean()), 2), "x10": round(float(x.mean()), 2),
            "f5": round(float(d["f5"].mean()), 2), "f20": round(float(d["f20"].dropna().mean()), 2) if d["f20"].notna().any() else None,
            "t": round(t, 2), "tutarli": bool(y1 == y1 and y2 == y2 and (y1 > 0) == (y2 > 0) and (y1 > 0) == (yon == "up"))}


def secim(stats):
    """Öğrenen ajanın kullandığı sinyaller: yükseliş — 10g isabet ≥ %52, SPY'ı geçiyor (x10 ≥ +0,4), t ≥ 2, iki yarıda tutarlı;
    uyarı — isabet ≥ %52, x10 ≤ −0,4, t ≤ −2. Canlıda 20+ kayıtta isabet sınamadakinden 15 puan düşerse sinyal elenir."""
    up, dn = [], []
    for k, st in stats.items():
        g = st.get("genel")
        if not g:
            continue
        canli = st.get("canli")
        if canli and canli["n"] >= 20 and canli["isabet10"] < g["isabet10"] - 15:
            continue
        if SINYAL[k][0] == "up" and g["isabet10"] >= 52 and g["x10"] >= 0.4 and g["t"] >= 2 and g["tutarli"]:
            up.append(k)
        if SINYAL[k][0] == "dn" and g["isabet10"] >= 52 and g["x10"] <= -0.4 and g["t"] <= -2 and g["tutarli"]:
            dn.append(k)
    return up, dn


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


class Ogrenen(Ajan):
    """🧠 Öğrenen ajan: SADECE geçmişte tutarlı çıkmış yükseliş sinyalleriyle alır (o rejimdeki beklenen SPY-üstü getiriye göre sıralar),
    elindeki hissede tutarlı bir aşağı uyarısı çıkarsa satar; 10 işlem günü sonra (ölçüm ufku) çıkar; 2×ATR stop.
    Sınamada her ay başı sadece O ANA KADARKİ olaylardan ders çıkarır (geleceği görmez)."""
    risk_bazli, piyasa_filtresi = True, True
    E = None            # tüm olaylar (dışarıdan verilir)
    sabit = None        # canlıda: olaylar.json'dan gelen istatistik + seçim

    def ders(self, gun):
        if self.sabit is not None:
            return self.sabit
        ay = (gun.year, gun.month)
        if getattr(self, "_ay", None) != ay:
            self._ay = ay
            gecmis = self.E[self.E["tarih"] <= gun - pd.Timedelta(days=20)]
            st = {k: {"genel": istatistik(gecmis, k), **{r: istatistik(gecmis, k, r) for r in ("tam", "yarim", "kapali")}} for k in SINYAL}
            self._ders = (st, *secim(st))
        return self._ders

    def adaylar(self, X, gun):
        st, up, dn = self.ders(gun)
        rj = piyasa(X, gun)
        for s, p in self.poz.items():
            if gun in X[s].index and any(bool(X[s].at[gun, k]) for k in dn):
                p["sat"] = "tutarlı aşağı uyarısı: " + ", ".join(SINYAL[k][1] for k in dn if bool(X[s].at[gun, k]))
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            for k in up:
                if bool(r[k]):
                    b = (st[k].get(rj) if st[k].get(rj) and st[k][rj]["n"] >= 30 else st[k]["genel"])
                    if b and b["x10"] > 0:
                        L.append((b["x10"], s, r["c"] - 2 * r["atr"], k))
                    break
        L.sort(reverse=True)
        self.son_neden = {s: k for _, s, _, k in L}
        return [(s, st_) for _, s, st_, _ in L]

    def cikis_kurali(self, s, r, p):
        if p["gun"] >= 10:
            return "10 gün doldu (sinyalin ölçüm ufku)"
        return None


# ---------------------------------------------------------------- 🏅 kazanan seçici: 1 ay tutulacak hisseyi neye göre seçeceğini öğrenir
OZELLIK = {   # kod: (ad, hesap)
    "rsr": ("RS sırası (12 ay, IBD)", lambda r: r["rsr"]),
    "r63": ("son 3 ay getirisi %", lambda r: r["r63"]),
    "mom": ("12-1 ay momentum %", lambda r: r["mom"]),
    "zirve": ("52 hafta zirvesine uzaklık %", lambda r: (r["c"] / r["hi52"] - 1) * 100),
    "dip": ("52 hafta dibinden uzaklık %", lambda r: (r["c"] / r["lo52"] - 1) * 100),
    "sikisma": ("son 10 gün aralığı % (sıkışma)", lambda r: r["rng10"]),
    "rsi": ("RSI 14", lambda r: r["rsi14"]),
    "atrp": ("günlük oynaklık % (ATR)", lambda r: r["atr"] / r["c"] * 100),
    "egim": ("200g ortalama eğimi % (1 ay)", lambda r: (r["sma200"] / r["sma200_1ay"] - 1) * 100),
    "uzak50": ("50g ortalamaya uzaklık %", lambda r: (r["c"] / r["sma50"] - 1) * 100),
    "hacim": ("hacim / 50g ortalama", lambda r: r["hac50"]),
    "rs20": ("son 20 gün SPY'a göre %", lambda r: r["rs20"]),
}


def kazanan_panel(X, likit_min=5e7):
    """Her ayın ilk işlem gününde her likit hisse için özellikler + sonraki 20 işlem günü SPY'a göre getiri (x20)."""
    gunler = X["SPY"].index
    ay_bas = [g for i, g in enumerate(gunler) if i == 0 or g.month != gunler[i - 1].month]
    satir = []
    for s, x in X.items():
        if s in ("SPY", "^VIX") or "x20" not in x:
            continue
        d = x.loc[x.index.intersection(ay_bas)]
        d = d[d["dolar"] >= likit_min]
        for g, r in d.iterrows():
            try:
                o = {k: float(f(r)) for k, (_, f) in OZELLIK.items()}
            except Exception:
                continue
            if any(v != v for v in o.values()):
                continue
            o.update({"tarih": g, "sym": s, "x20": r["x20"]})
            satir.append(o)
    return pd.DataFrame(satir)


def kazanan_ogren(P):
    """Her özelliği 5 dilime böl; her dilimde sonraki ay SPY'a göre ortalama getiri. Az örnekli dilimler sıfıra çekilir (aşırı öğrenmeyi önler)."""
    P = P[P["x20"].notna()]
    if len(P) < 500:
        return None
    ort = float(P["x20"].mean())
    M = {}
    for k in OZELLIK:
        try:
            sinir = list(np.unique(np.quantile(P[k], [0.2, 0.4, 0.6, 0.8])))
        except Exception:
            continue
        b = np.searchsorted(sinir, P[k].values, side="right")
        dil = []
        for i in range(len(sinir) + 1):
            v = P["x20"].values[b == i]
            n = len(v)
            etki = (float(v.mean()) - ort) * n / (n + 300) if n else 0.0
            dil.append({"n": n, "ort": round(float(v.mean()), 2) if n else None, "etki": round(etki, 3)})
        ayr = max(d["etki"] for d in dil) - min(d["etki"] for d in dil)
        M[k] = {"sinir": [round(float(z), 3) for z in sinir], "dilim": dil, "ayrim": round(ayr, 3)}
    return {"ort": round(ort, 3), "n": int(len(P)), "ozellik": M}


def kazanan_puan(M, o):
    """Puan = özelliklerin dilim etkilerinin toplamı; gerekçe = en çok katkı veren / en çok düşüren özellikler."""
    tot, kat = 0.0, []
    for k, m in M["ozellik"].items():
        i = int(np.searchsorted(m["sinir"], o[k], side="right"))
        e = m["dilim"][i]["etki"]
        tot += e
        kat.append((e, k, i))
    kat.sort()
    return tot, kat


def dilim_metin(m, i, k):
    s = m["sinir"]
    alt = f"{s[i - 1]:g}" if i > 0 else "−∞"
    ust = f"{s[i]:g}" if i < len(s) else "+∞"
    return f"{OZELLIK[k][0]} {alt}…{ust}"


FARK_KURAL = {   # "artık kazandırmıyor" adayları: elde tutarken ilk tetiklendiği an kaydedilir, ay sonuna kadar ne olduğu ölçülür
    "ema21": ("21 EMA altında kapanış", lambda r, p: r["c"] < r["ema21"]),
    "ema21_hacim": ("21 EMA altında hacimli kapanış", lambda r, p: r["c"] < r["ema21"] and r["hac50"] >= 1.5),
    "sma50": ("50g ortalama altında kapanış", lambda r, p: r["c"] < r["sma50"]),
    "tepe8": ("alıştan sonraki tepeden −%8", lambda r, p: r["c"] < p["tepe"] * 0.92),
    "zarar5": ("alış fiyatının %5 altı", lambda r, p: r["c"] < p["giris"] * 0.95),
    "rs_dus": ("son 20 günde SPY'ın %5+ gerisinde", lambda r, p: r["rs20"] < -5),
    "rsi_dus": ("RSI 40 altı", lambda r, p: r["rsi14"] < 40),
}


class Kazanan(Ajan):
    """🏅 Kazanan seçici: ayın ilk günü, o güne kadarki aylardan öğrendiği tabloyla (hangi özellikteki hisse sonraki ay SPY'ı geçti)
    tüm likit hisseleri puanlar, en iyi 10'u alır ve ay boyunca TUTAR; ay sonunda listeden düşeni satar. Sadece %15 felaket stopu."""
    P = None
    sabit = None

    def _aylik(self, X, gun):
        self.son_ay = gun.month
        M = self.sabit if self.sabit is not None else kazanan_ogren(self.P[self.P["tarih"] <= gun - pd.Timedelta(days=31)])
        if not M:
            return []
        L = []
        for s in likit(X, gun):
            r = X[s].loc[gun]
            try:
                o = {k: float(f(r)) for k, (_, f) in OZELLIK.items()}
            except Exception:
                continue
            if any(v != v for v in o.values()):
                continue
            p, _ = kazanan_puan(M, o)
            L.append((p, s))
        L.sort(reverse=True)
        hedef = {s for p, s in L[:10] if p > 0}
        self.yedek = [s for p, s in L[10:25] if p > 0]
        for s, p in self.poz.items():
            if s not in hedef:
                p["sat"] = "ay sonu: artık ilk 10'da değil"
        return [(s, None) for p, s in L[:10] if p > 0]

    def stop_guncelle(self, r, p):
        p["stop"] = p["giris"] * 0.85

    # 👁 fark etme: elde tutulan hissede kural ilk tetiklenince gözlem açılır; ay sonunda "tetikten sonra tutmak SPY'a göre ne getirdi" ölçülür.
    #   Bir kural 20+ gözlemde ortalama −%1'den kötüyse (tutmak zarar ettiriyorsa) ETKİN olur: tetiklenince sat, yerine yedek listeden yenisini dene.
    def kural_durum(self):
        D = {}
        for k in FARK_KURAL:
            v = self.kural_sonuc.get(k, [])
            ort = float(np.mean(v)) if v else None
            D[k] = {"ad": FARK_KURAL[k][0], "n": len(v), "ort": round(ort, 2) if ort is not None else None,
                    "etkin": bool(len(v) >= 20 and ort is not None and ort < -1.0)}
        return D

    def adim(self, X, gun, onceki):
        if not hasattr(self, "kural_sonuc"):
            self.kural_sonuc, self.gozlem, self.yedek, self.ay_satilan = {}, [], [], set()
        sp = X["SPY"]
        # ay değişince açık gözlemleri kapat (tetikten bu yana hisse − SPY)
        if getattr(self, "son_ay", None) is not None and self.son_ay != gun.month and gun in sp.index:
            for g in self.gozlem:
                x = X.get(g["sym"])
                if x is not None and gun in x.index:
                    self.kural_sonuc.setdefault(g["k"], []).append(round((x.at[gun, "o"] / g["p"] - sp.at[gun, "o"] / g["sp"]) * 100, 2))
            self.gozlem, self.ay_satilan = [], set()
        super().adim(X, gun, onceki)
        # kapanışta: elde tutulanlarda kural tetikleri
        etkin = {k for k, d in self.kural_durum().items() if d["etkin"]}
        for s_, p in self.poz.items():
            if gun not in X[s_].index or p.get("sat"):
                continue
            r = X[s_].loc[gun]
            acik = p.setdefault("tetik", [])
            for k, (ad, f) in FARK_KURAL.items():
                try:
                    t = bool(f(r, p))
                except Exception:
                    t = False
                if t and k not in acik:
                    acik.append(k)
                    self.gozlem.append({"k": k, "sym": s_, "p": float(r["c"]), "sp": float(sp.at[gun, "c"])})
                    if k in etkin and not p.get("sat"):
                        p["sat"] = f"👁 fark etti: {ad} (geçmişte bundan sonra tutmak SPY'a göre %{np.mean(self.kural_sonuc[k]):+.1f})"
                        self.ay_satilan.add(s_)

    def adaylar(self, X, gun):
        ilk = getattr(self, "son_ay", None) != gun.month
        if not ilk:                                   # ay içinde: fark edilip satılanın yerine yedek listeden sıradaki
            return [(s_, None) for s_ in self.yedek if s_ not in self.poz and s_ not in self.ay_satilan]
        return self._aylik(X, gun)


AJANLAR = {
    "bizim": (Bizim, 5, 0.2, "🇹🇷 Bizim kurallar", "Piyasadan güçlü gidenler + 2×ATR stop + izleyen stop + grafik bozulunca/10 günde kazandırmayınca çık"),
    "momentum": (Momentum, 10, 0.1, "🚀 Momentum", "12-1 ay en güçlü 10 hisse, ayda bir yenile; hisselerde kalır (%15 felaket stopu)"),
    "trend": (Trend, 8, 0.125, "📈 Trend takip", "55 günlük zirve kırılımı; 3×ATR izleyen stopu bekler, kârı koşturur"),
    "minervini": (Minervini, 8, 0.25, "🏆 Minervini (SEPA)", "Trend şablonu + sıkışma + hacimli pivot kırılımı; %8 stop, 50g ortalama altında sat, +%25 kâr al; piyasa filtresi"),
    "canslim": (Canslim, 8, 0.25, "📰 O'Neil CAN SLIM", "RS≥80, 52h zirveye yakın, hacimli kırılım; %7,5 stop, %20 kâr al (3 haftada %20 koşanı 8 hafta tut); piyasa filtresi"),
    "ema21": (Ema21, 8, 0.25, "🌊 Lider geri çekilme (21 EMA)", "Son 3 ayın liderleri 10-21 EMA'ya çekilip dönünce al; 10 EMA altında kapanışta sat; piyasa filtresi"),
    "kazanan": (Kazanan, 10, 0.1, "🏅 Kazanan seçici (1 ay tutar)", "Her ay başı öğrendiği tabloyla en iyi 10 hisseyi seçer, ay boyunca tutar; neden seçtiğini/seçmediğini yazar"),
    "ogrenen": (Ogrenen, 8, 0.25, "🧠 Öğrenen (olay ajanı)", "Sadece geçmişte ve canlıda tutarlı çıkan yükseliş sinyalleriyle al; tutarlı aşağı uyarısında sat; 10 gün; her ay ders çıkarır"),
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
            "son_ay": getattr(a, "son_ay", None), "kural_sonuc": getattr(a, "kural_sonuc", None), "gozlem": getattr(a, "gozlem", None),
            "yedek": getattr(a, "yedek", None), "ay_satilan": sorted(getattr(a, "ay_satilan", []) or [])}


def yukle(a, j):
    a.nakit, a.poz, a.bekleyen, a.islem, a.egri = j["nakit"], j["poz"], [tuple(b) for b in j["bekleyen"]], j["islem"], j["egri"]
    if j.get("son_ay") is not None:
        a.son_ay = j["son_ay"]
    if j.get("kural_sonuc") is not None:
        a.kural_sonuc, a.gozlem, a.yedek, a.ay_satilan = j["kural_sonuc"], j.get("gozlem") or [], j.get("yedek") or [], set(j.get("ay_satilan") or [])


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
    sinyaller(X)
    gunler = list(X["SPY"].index)
    son = gunler[-1]
    E = olaylar(X)
    Ogrenen.E = E
    P = kazanan_panel(X)
    Kazanan.P = P
    print("kazanan paneli:", len(P))
    print("olay sayısı:", len(E))

    # 🔬 olay ajanı karnesi (tüm geçmiş) + canlı kayıt
    stats = {k: {"genel": istatistik(E, k), **{r: istatistik(E, k, r) for r in ("tam", "yarim", "kapali")}} for k in SINYAL}
    lyol = os.path.join(KLASOR, "olay_log.json")
    LOG = json.load(open(lyol)) if os.path.exists(lyol) else []
    if os.environ.get("CANLI") == "1":
        bugun = [{"t": str(son.date()), "sym": r["sym"], "sinyal": r["sinyal"]} for _, r in E[E["tarih"] == son].iterrows()]
        anah = {(z["t"], z["sym"], z["sinyal"]) for z in LOG}
        LOG += [z for z in bugun if (z["t"], z["sym"], z["sinyal"]) not in anah]
    for z in LOG:                                   # gerçekleşen sonuç (10 işlem günü dolunca)
        if "f10" in z or z["sym"] not in X:
            continue
        x = X[z["sym"]]
        try:
            i = x.index.get_loc(pd.Timestamp(z["t"]))
        except KeyError:
            continue
        if i + 10 < len(x):
            f = x["c"].iloc[i + 10] / x["o"].iloc[i + 1] - 1
            sp_ = X["SPY"]; j = sp_.index.get_loc(x.index[i])
            fs = sp_["c"].iloc[j + 10] / sp_["o"].iloc[j + 1] - 1 if j + 10 < len(sp_) else 0
            z["f10"], z["x10"] = round(f * 100, 2), round((f - fs) * 100, 2)
    json.dump(LOG[-20000:], open(lyol, "w"))
    for k in SINYAL:
        d = [z for z in LOG if z["sinyal"] == k and "f10" in z]
        if d:
            yon = SINYAL[k][0]
            stats[k]["canli"] = {"n": len(d), "isabet10": round(sum((z["f10"] > 0) if yon == "up" else (z["f10"] < 0) for z in d) / len(d) * 100, 1),
                                 "x10": round(sum(z["x10"] for z in d) / len(d), 2)}
    UP, DN = secim(stats)
    rj_son = piyasa(X, son)
    bugunku = []
    for _, r in E[E["tarih"] == son].iterrows():
        g = stats[r["sinyal"]].get(rj_son) or stats[r["sinyal"]]["genel"]
        bugunku.append({"sym": r["sym"], "sinyal": r["sinyal"], "p": round(float(r["c"]), 2), "kullan": r["sinyal"] in UP or r["sinyal"] in DN,
                        "isabet10": g and g["isabet10"], "x10": g and g["x10"], "n": g and g["n"]})
    json.dump({"guncel": str(son.date()), "rejim": rj_son, "sinyaller": {k: {"yon": v[0], "ad": v[1], "aciklama": v[2], **stats[k]} for k, v in SINYAL.items()},
               "kullanilan_up": UP, "kullanilan_dn": DN, "bugun": sorted(bugunku, key=lambda z: (not z["kullan"], -(z["x10"] or -99)))[:80]},
              open(os.path.join(KLASOR, "olaylar.json"), "w"), ensure_ascii=False)
    print("öğrenen kullanıyor ↑", UP, "↓", DN)

    # 🏅 kazanan seçici: bugünkü öğrenilmiş tablo, seçilenler ve seçilmeyenlerin gerekçesi
    MK = kazanan_ogren(P[P["tarih"] <= son - pd.Timedelta(days=31)])
    if MK:
        L = []
        for s_ in likit(X, son):
            r = X[s_].iloc[-1]
            try:
                o = {k: float(f(r)) for k, (_, f) in OZELLIK.items()}
            except Exception:
                continue
            if any(v != v for v in o.values()):
                continue
            p_, kat = kazanan_puan(MK, o)
            L.append({"sym": s_, "puan": round(p_, 2), "p": round(float(r["c"]), 2), "rsr": round(float(r["rsr"]), 0) if r["rsr"] == r["rsr"] else None,
                      "arti": [f"{dilim_metin(MK['ozellik'][k], i, k)} (geçmişte %{MK['ozellik'][k]['dilim'][i]['ort']:+.1f}/ay)" for e, k, i in reversed(kat[-3:]) if e > 0],
                      "eksi": [f"{dilim_metin(MK['ozellik'][k], i, k)} (geçmişte %{MK['ozellik'][k]['dilim'][i]['ort']:+.1f}/ay)" for e, k, i in kat[:3] if e < 0]})
        L.sort(key=lambda z: -z["puan"])
        sec = L[:10]
        populer = sorted([z for z in L[10:] if (z["rsr"] or 0) >= 85], key=lambda z: -(z["rsr"] or 0))[:12]
        json.dump({"guncel": str(son.date()), "ogrenilen_ay": int(MK["n"]), "ort_x20": MK["ort"],
                   "tablo": {k: dict(m, ad=OZELLIK[k][0]) for k, m in sorted(MK["ozellik"].items(), key=lambda z: -z[1]["ayrim"])},
                   "secilen": sec, "secilmeyen_guclu": populer}, open(os.path.join(KLASOR, "kazanan.json"), "w"), ensure_ascii=False)

    # 1) sınama: son ~2 yıl (ilk 252 gün göstergeler için)
    B = yeni_ajanlar()
    calistir(B, X, gunler[252:])
    bt = {k: dict(a.ozet(), ad=AJANLAR[k][3], aciklama=AJANLAR[k][4], egri=a.egri[::5] + [a.egri[-1]], son_islem=a.islem[-15:]) for k, a in B.items()}
    json.dump({"guncel": str(son.date()), "bas": str(gunler[252].date()), "ajanlar": bt}, open(os.path.join(KLASOR, "backtest.json"), "w"), ensure_ascii=False)
    for k, a in B.items():
        print("SINAMA", k, a.ozet())
    kyol = os.path.join(KLASOR, "kazanan.json")
    if os.path.exists(kyol):
        KJ = json.load(open(kyol))
        KJ["fark"] = B["kazanan"].kural_durum()
        KJ["fark_cikis"] = sum(1 for t in B["kazanan"].islem if "fark etti" in t["neden"])
        json.dump(KJ, open(kyol, "w"), ensure_ascii=False)
        print("FARK", KJ["fark"])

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
        A["ogrenen"].sabit = (stats, UP, DN)
        A["kazanan"].kural_sonuc, A["kazanan"].gozlem, A["kazanan"].yedek, A["kazanan"].ay_satilan = dict(getattr(B["kazanan"], "kural_sonuc", {})), [], [], set()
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
