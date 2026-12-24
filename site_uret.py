"""Web sitesi için veri üretici: tüm BIST'i tarar, docs/data.json dosyasını yazar.
Sitedeki listeler Telegram'daki mesajlarla AYNI kuralları kullanır:
  - Al adayları  : sinyal.py günlük sinyali (EMA 9/21 kesişimi + RSI + hacim)
  - Haftalık     : haftalik.py puanı (>= 60)
  - Dipler       : dipler.py puanı (>= 40)
  - Uzak dur     : YENİ risk puanı (düşüş trendi, düşen bıçak, aşırı uzamış, tavan serisi, sığ hacim...)
  - Trend sınıfı : YENİ, son 8 işlem günü (~1,5 hafta): yükselişe geçenler / yatay seyredenler / düşüşe devam edenler
  - Tavan serisi : tavan_serisi.py mantığı
Hisse listesi TradingView tarayıcısından (tüm BIST); alınamazsa 200'lük takip listesi kullanılır.
Portföy bilgisi burada YOK (repo herkese açık). Kullanım: python site_uret.py
Bu bir tahmin değil, geçmiş fiyatlara bakan puanlamadır. Yatırım tavsiyesi değildir."""
import csv
import json
import math
import os
import time

import numpy as np
import pandas as pd
import requests
import yfinance as yf

from puan import ayar_oku, neden, parcalar, puan
from dipler import MIN_SCORE as DIP_MIN
from dipler import score as dip_score
from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from haftalik import MIN_SCORE as WEEK_MIN
from haftalik import score_stock
from sinyal import SYMBOLS, atr, check_daily, now_tr, rsi
from tavan_serisi import TAVAN_YUZDE
from tavan_serisi import analyze as tavan_analyze

OUT_FILE = os.path.join("docs", "data.json")
BATCH = 100
SPARK_DAYS = 40
RISK_MIN = 40          # 'uzak dur' listesine girmek için risk puanı
MIN_ORAN = 0.8         # hisse sayısı öncekinin bu oranının altına düşerse data.json yazılmaz
TAVAN_NEAR = 7.0       # tavana yakın sayılan günlük %


def num(x, nd=2):
    """JSON için güvenli sayı (NaN/inf -> None)."""
    try:
        x = float(x)
    except (TypeError, ValueError):
        return None
    return round(x, nd) if math.isfinite(x) else None


def clean(df):
    df = df.dropna(subset=["Close"]).copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    return df


# ---------- son gün düzeltmesi: Yahoo bazen son seansın kapanışını boş (NaN) veriyor ----------
TV_COLS = ["name", "close", "change", "open", "high", "low", "volume"]
_TV = None
LAST_SESSION = None      # download_frames'in gördüğü son seans günü


def tv_quotes(extra=()):
    """TradingView tarayıcısından son seans: {sembol: {c, chg, o, h, l, v}}. Hata olursa boş."""
    global _TV
    if _TV is not None and not extra:
        return _TV
    body = {"filter": [{"left": "type", "operation": "equal", "right": "stock"}], "options": {"lang": "en"},
            "markets": ["turkey"], "columns": TV_COLS, "sort": {"sortBy": "name", "sortOrder": "asc"}, "range": [0, 1500]}
    if extra:
        body = {"symbols": {"tickers": ["BIST:" + x for x in extra]}, "columns": TV_COLS}
    out = {}
    try:
        r = requests.post("https://scanner.tradingview.com/turkey/scan", json=body, timeout=30)
        r.raise_for_status()
        for it in r.json().get("data", []):
            d = it.get("d") or []
            if len(d) >= 7 and d[0] and d[1]:
                out[str(d[0])] = {"c": float(d[1]), "chg": None if d[2] is None else float(d[2]),
                                  "o": d[3], "h": d[4], "l": d[5], "v": d[6]}
    except Exception as e:
        print("TradingView fiyatları alınamadı:", repr(e))
    if not extra:
        _TV = out
    return out


def patch_last(df, q, session_day):
    """Yahoo'da son seans eksik/boşsa TradingView kapanışıyla tamamla. (df, düzeltildi mi)"""
    if q is None or q.get("chg") is None or df.empty:
        return df, False
    last = float(df["Close"].iloc[-1])
    if abs(last / q["c"] - 1) < 0.002 and df.index[-1] >= session_day:
        return df, False                                   # zaten güncel
    prev = q["c"] / (1 + q["chg"] / 100)
    if df.index[-1] < session_day and abs(prev / last - 1) < 0.015:
        row = {"Open": q["o"] or last, "High": q["h"] or max(last, q["c"]), "Low": q["l"] or min(last, q["c"]),
               "Close": q["c"], "Volume": q["v"] or float(df["Volume"].iloc[-1])}
        add = pd.DataFrame([row], index=pd.DatetimeIndex([session_day]))
        return pd.concat([df, add[df.columns.intersection(add.columns)]]), True
    return df, False


def fix_last_session(df, sym, raw_index):
    """Tek hisse tablosunu (temiz, tarih indeksli) Yahoo'nun ham verisindeki son seans gününe göre tamamlar."""
    try:
        sd = pd.to_datetime(raw_index).max()
        sd = (sd.tz_localize(None) if sd.tzinfo else sd).normalize()
        idx = pd.to_datetime(df.index)
        df = df.set_axis((idx.tz_localize(None) if idx.tz is not None else idx).normalize())
        return patch_last(df, tv_quotes().get(sym), sd)[0]
    except Exception as e:
        print("son seans düzeltmesi hatası", sym, repr(e))
        return df


def download_frames(tickers, period="1y"):
    """{sembol: günlük OHLCV tablosu}. Parça parça indirir, başarısız parçaları atlar."""
    out = {}
    session_day = None
    for i in range(0, len(tickers), BATCH):
        part = tickers[i:i + BATCH]
        data = None
        for attempt in range(2):
            try:
                data = yf.download([t + ".IS" for t in part], period=period, interval="1d", group_by="ticker",
                                   auto_adjust=True, progress=False, threads=True)
                if data is not None and not data.empty:
                    break
            except Exception as e:
                print("indirme hatası:", repr(e))
            time.sleep(3 * (attempt + 1))
        if data is None or data.empty:
            continue
        try:
            raw_last = pd.to_datetime(data.index).max()
            raw_last = (raw_last.tz_localize(None) if raw_last.tzinfo else raw_last).normalize()
            session_day = raw_last if session_day is None else max(session_day, raw_last)
        except Exception:
            pass
        for t in part:
            try:
                try:
                    df = data[t + ".IS"]
                except Exception:
                    df = data
                df = clean(df)
                if len(df) >= 25 and {"Open", "High", "Low", "Close", "Volume"} <= set(df.columns):
                    out[t] = df
            except Exception:
                continue
    global LAST_SESSION
    if session_day is not None:
        LAST_SESSION = session_day if LAST_SESSION is None else max(LAST_SESSION, session_day)
    if out and session_day is not None and period != "60d":
        q = tv_quotes()
        fixed = 0
        for t in list(out):
            out[t], ok = patch_last(out[t], q.get(t), session_day)
            fixed += ok
        print(f"son seans ({session_day.date()}) TradingView ile tamamlanan hisse: {fixed}")
    return out


# ---------- yeni: risk ("uzak dur") puanı ----------
def sr_of(df):
    """🧱 en yakın destek/direnç (destek_direnc.py) — sitede, Telegram'da ve TUT kararında kullanılır."""
    try:
        from destek_direnc import ozet
        x = df.iloc[:-1]      # seviyeler dünkü kapanışa kadar (testteki gibi): bugünün mumu bunlara göre değerlendirilir
        z = ozet(x["High"].values.astype(float), x["Low"].values.astype(float), x["Close"].values.astype(float))
        f = lambda x: None if not x else {"f": round(float(x["fiyat"]), 4), "g": int(x["guc"]), "t": x["tur"]}
        S = f(z["S"])
        if S:   # taze kırılım: bu destek son 3 günün birinde henüz direnç iken (kapanış altındaydı) → kırılan direnç yeni destek oldu
            S["taze"] = bool((x["Close"].iloc[-4:-1] < S["f"]).any())
        try:
            from destek_direnc import kisa_seviyeler
            ks = kisa_seviyeler(df["High"].values.astype(float), df["Low"].values.astype(float), df["Close"].values.astype(float))
        except Exception:
            ks = []
        return {"kisa": ks, "R": f(z["R"]), "S": S, "R2": f(z["direnc"][1] if len(z["direnc"]) > 1 else None),
                "S2": f(z["destek"][1] if len(z["destek"]) > 1 else None)}
    except Exception:
        return None


def risk_score(df, streak):
    """(puan 0-100, nedenler). Yüksek puan = daha riskli. Alım/satım önerisi değildir."""
    c, v = df["Close"].astype(float), df["Volume"].astype(float)
    last = float(c.iloc[-1])
    e20 = float(c.ewm(span=20, adjust=False).mean().iloc[-1])
    e50 = float(c.ewm(span=50, adjust=False).mean().iloc[-1])
    n = len(c)
    d1 = (last / float(c.iloc[-2]) - 1) * 100
    d20 = (last / float(c.iloc[-21]) - 1) * 100 if n > 21 else 0.0
    atr_pct = float(atr(df).iloc[-1]) / last * 100
    avg_tl = float((c * v).iloc[-20:].mean())
    sc, why = 0, []
    if last < e20 < e50:
        sc += 25
        why.append("düşüş trendi: fiyat 20 günlük ortalamanın, o da 50 günlüğün altında")
    if last <= float(c.iloc[-20:].min()) * 1.005:
        sc += 25
        why.append("20 günün en düşük seviyesinde, yeni dip yapıyor (düşen bıçak)")
    if d20 <= -15:
        sc += 15
        why.append(f"son 20 günde %{d20:.0f} kaybetmiş")
    if d1 <= -6:
        sc += 15
        why.append(f"son gün sert düşmüş (%{d1:.1f})")
    if atr_pct > 7:
        sc += 10
        why.append(f"çok oynak (günlük ortalama hareket %{atr_pct:.1f})")
    if avg_tl < 1_000_000:
        sc += 15
        why.append(f"işlem hacmi çok düşük (günlük ort. {avg_tl / 1e6:.2f} milyon TL), istediğin fiyattan çıkamayabilirsin")
    if streak >= 3:
        sc += 20
        why.append(f"{streak} gündür üst üste tavan/tavana yakın: tedbir ve ani düşüş riski")
    if e20 > 0 and last > e20 * 1.25:
        sc += 15
        why.append(f"20 günlük ortalamanın %{(last / e20 - 1) * 100:.0f} üstünde (aşırı uzamış)")
    return min(sc, 100), why



# ---------- yeni: 1,5 haftalık (8 işlem günü) trend sınıfı ----------
TREND_DAYS = 8


def trend_class(c, avg_tl):
    """Son ~1,5 haftaya (8 işlem günü) bakıp hisseyi sınıflar: ("yukselis" | "yatay" | "dusus" | None, bilgi).
    Günlük oynamalara değil, 8 günlük gidişe bakar. Kapanışlarla çalışır."""
    W = TREND_DAYS
    if len(c) < 30:
        return None, None
    c = c.astype(float)
    last = float(c.iloc[-1])
    r = (last / float(c.iloc[-W - 1]) - 1) * 100
    r20 = (last / float(c.iloc[-21]) - 1) * 100
    d = (c.pct_change().dropna() * 100).iloc[-W:]
    up, dn = int((d > 0).sum()), int((d < 0).sum())
    w = c.iloc[-W:]
    rng = float((w.max() - w.min()) / w.mean() * 100)            # 8 günlük dalgalanma aralığı (%)
    gain = float(d.clip(lower=0).sum())
    share = float(d.max()) / gain if gain > 0 else 1.0           # en büyük günün toplam yükselişteki payı
    e10 = c.ewm(span=10, adjust=False).mean()
    e20 = c.ewm(span=20, adjust=False).mean()
    low_recent, low_before = float(c.iloc[-4:].min()), float(c.iloc[-12:-4].min())
    r2 = float(np.corrcoef(np.arange(W), w.values)[0, 1] ** 2)
    ext = last / float(e20.iloc[-1])
    base = {"r8": num(r, 1), "up": up, "dn": dn, "rng": num(rng, 1), "r20": num(r20, 1)}
    if (avg_tl >= 2_000_000 and 6 <= r <= 40 and low_recent > low_before and last > float(e10.iloc[-1]) > float(e20.iloc[-1])
            and float(e10.iloc[-1]) > float(e10.iloc[-4]) and up >= 4 and share <= 0.6 and r2 >= 0.5 and ext <= 1.35):
        score = int(round(40 * r2 + 30 * (1 - share) + 30 * min(r, 25) / 25))
        why = [f"son 8 işlem gününde %{r:+.0f}, {up}/8 gün yükselişle kapandı",
               "dipler yükseliyor (son 4 günün dibi, öncesindeki 8 günün dibinden yüksek)",
               "fiyat 10 günlük ortalamanın, o da 20 günlüğün üstünde ve yükseliyor",
               f"yükseliş düzgün (doğrusallık %{r2 * 100:.0f}); en büyük tek gün toplamın %{share * 100:.0f}'i"]
        return "yukselis", dict(base, score=score, r2=num(r2 * 100, 0), share=num(share * 100, 0), why=why)
    if avg_tl >= 2_000_000 and abs(r) <= 3 and rng <= 8:
        score = int(round(max(0, 100 - rng * 10)))
        why = [f"8 günde net %{r:+.1f}, tüm dalgalanma aralığı sadece %{rng:.1f}",
               "fiyat dar bir bantta sıkışmış; yönü henüz belli değil (yukarı da aşağı da kırabilir)"]
        return "yatay", dict(base, score=score, why=why)
    if (avg_tl >= 1_000_000 and r <= -6 and dn >= 5 and last < float(e10.iloc[-1]) < float(e20.iloc[-1])
            and low_recent < low_before and r20 < 0):
        score = int(min(100, round(abs(r) * 4 + dn * 5)))
        why = [f"son 8 işlem gününde %{r:+.0f}, {dn}/8 gün düşüşle kapandı",
               "yeni dipler yapıyor (son 4 günün dibi, öncesindeki 8 günün dibinden düşük)",
               "fiyat 10 günlük ortalamanın, o da 20 günlüğün altında",
               f"son 20 günde de %{r20:+.0f}: düşüş yeni değil, devam ediyor"]
        return "dusus", dict(base, score=score, why=why)
    return None, None


# ---------- yeni: Trade (aynı gün al-sat) uygunluğu ----------
TRADE_MIN_TL = 50_000_000     # son 10 günün ortalama günlük işlem hacmi (TL)
TRADE_MIN_TL_5 = 15_000_000    # son 5 günün en düşük günlük hacmi (hacim kurumuyor mu?)
TRADE_MIN_RANGE = 5.0         # günlük ortalama yüksek-düşük farkı (%)
TRADE_MIN_DAYS = 8            # 10 günün en az kaçında aralık >= %3


def trade_profile(df):
    """Aynı gün alıp satmaya uygun mu: yeterince hacimli (giriş-çıkış kolay) ve gün içinde yeterince hareketli.
    YÖN TAHMİNİ YAPMAZ. Günlük veriye bakar; gün içi (dakikalık) hareketi bilmez."""
    if len(df) < 25:
        return None
    d = df.iloc[-10:]
    pc = df["Close"].shift().iloc[-10:]
    rng = (d["High"] - d["Low"]) / pc * 100
    gap = (d["Open"] - pc).abs() / pc * 100
    chg = (d["Close"] / pc - 1) * 100
    inday = (d["High"] - d["Low"]) / d["Close"] * 100
    lock = int(((chg.abs() >= 9.0) & (inday < 1.0)).sum())         # gün boyu tavan/tabanda kilitli gün
    limit_days = int((chg.abs() >= 9.4).sum())
    tl = d["Close"] * d["Volume"]
    avg_rng, d3 = float(rng.mean()), int((rng >= 3).sum())
    tl10, tl5min = float(tl.mean()), float(tl.iloc[-5:].min())
    if not (tl10 >= TRADE_MIN_TL and tl5min >= TRADE_MIN_TL_5 and avg_rng >= TRADE_MIN_RANGE
            and d3 >= TRADE_MIN_DAYS and lock == 0):
        return None
    score = 0.6 * min(100, avg_rng * 7) + 0.25 * min(100, tl10 / 300_000_000 * 100) + 0.15 * (d3 / 10 * 100)
    if limit_days:
        score -= 10
    c = df["Close"].astype(float)
    d5 = (float(c.iloc[-1]) / float(c.iloc[-6]) - 1) * 100
    d1 = float(chg.iloc[-1])
    warn = []
    if d5 <= -15:
        score -= 30
        warn.append(f"DİKKAT: son 5 günde %{d5:.0f} çökmüş; oynaklığın kaynağı sert düşüş")
    elif d5 <= -8:
        score -= 15
        warn.append(f"DİKKAT: son 5 günde %{d5:.0f} düşmüş")
    if d1 <= -9.4:
        score -= 20
        warn.append("DİKKAT: son gün taban kapandı")
    why = [f"son 10 günde günlük ortalama yüksek-düşük farkı %{avg_rng:.1f} (10 günün {d3}'ünde ≥ %3)",
           f"günlük ortalama işlem hacmi {tl10 / 1e6:.0f} milyon TL; en düşük günü bile {tl5min / 1e6:.0f} milyon TL "
           "(alıp aynı gün çıkması görece kolay)",
           f"ortalama açılış boşluğu %{float(gap.mean()):.1f}; gün içi hareketin maliyeti (~%0,4) karşılaması gerekir"]
    if limit_days:
        why.append(f"DİKKAT: son 10 günde {limit_days} tavan/taban günü var; tavanda kilitlenirse satış zorlaşır")
    why += warn
    return {"score": int(round(max(score, 0))), "rng": num(avg_rng, 1), "d3": d3, "tl": num(tl10 / 1e6, 0),
            "gap": num(float(gap.mean()), 1), "warn": bool(warn), "why": why}


def bottom_flat(c):
    """Dibe inip yatayda bekliyor mu: son 40 günde önce en az %20 düşmüş, son 8 günde yeni dip yapmamış, dibe yakın.
    (puan, nedenler) ya da None."""
    c = c.astype(float).iloc[-40:]
    if len(c) < 30:
        return None
    last, lo = float(c.iloc[-1]), float(c.min())
    peak = float(c.iloc[:-8].max())
    fall = (peak / last - 1) * 100
    w = c.iloc[-8:]
    if not (fall >= 20 and float(w.min()) >= lo * 0.97 and last <= lo * 1.08):
        return None
    rng = float((w.max() - w.min()) / w.mean() * 100)
    score = int(round(min(100, 0.5 * min(100, fall * 2) + 0.5 * max(0, 100 - rng * 10))))
    why = [f"son 40 günün zirvesinden %{fall:.0f} düşmüş",
           f"son 8 günde yeni dip yapmadan dar bantta (%{rng:.1f}) bekliyor; dibe %{(last / lo - 1) * 100:.0f} uzaklıkta",
           "kalkış için bekleme bölgesi olabilir; yukarı kırılım teyidi (hacimli yükseliş) gelmeden yön belli değil"]
    return score, why


# ---------- yeni: Trader kontrol listesi ----------
TRADER_MIN = 8      # 10 maddeden en az kaçı geçerse listeye girer


def trader_check(df, idx_ret20):
    """Kısa-orta vadeli işlemcilerin alımdan önce baktığı klasik 10 madde. Her madde (ad, geçti mi, açıklama).
    Giriş = son kapanış; stop = son 10 günün dibinin %1 altı ya da 2×ATR (hangisi yakınsa, en fazla %10);
    hedef = giriş + 2 × risk (2R). Satış: kapanış stopun ya da 20 günlük ortalamanın altına inerse, hedefte yarısı."""
    if len(df) < 210:
        return None
    c, v = df["Close"].astype(float), df["Volume"].astype(float)
    h, l = df["High"].astype(float), df["Low"].astype(float)
    last = float(c.iloc[-1])
    e20, e50 = c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    s200 = float(c.rolling(200).mean().iloc[-1])
    r = float(rsi(c).iloc[-1])
    m = c.ewm(span=12, adjust=False).mean() - c.ewm(span=26, adjust=False).mean()
    sig = m.ewm(span=9, adjust=False).mean()
    hist = m - sig
    a = float(atr(df).iloc[-1])
    v20 = float(v.iloc[-21:-1].mean())
    tl20 = float((c * v).iloc[-20:].mean())
    hi20 = float(h.iloc[-21:-1].max())
    hi52 = float(h.iloc[-250:].max())
    r20 = (last / float(c.iloc[-21]) - 1) * 100
    low10 = float(l.iloc[-10:].min())
    stop = max(low10 * 0.99, last - 2 * a, last * 0.90)
    risk = last - stop
    target = last + 2 * risk
    room = (hi52 / last - 1) * 100
    up_vol = float(v.iloc[-5:][c.diff().iloc[-5:] > 0].sum())
    dn_vol = float(v.iloc[-5:][c.diff().iloc[-5:] <= 0].sum())
    checks = [
        ("Trend", last > float(e20.iloc[-1]) > float(e50.iloc[-1]) and float(e50.iloc[-1]) > float(e50.iloc[-6]),
         "fiyat > 20 günlük > 50 günlük ortalama ve 50 günlük yükseliyor"),
        ("Uzun vade", last > s200, f"fiyat 200 günlük ortalamanın ({s200:.2f}) üstünde"),
        ("RSI", 50 <= r <= 70, f"RSI {r:.0f} (50–70 arası: güçlü ama aşırı değil)"),
        ("MACD", float(m.iloc[-1]) > float(sig.iloc[-1]) and float(hist.iloc[-1]) > float(hist.iloc[-2]),
         "MACD sinyal çizgisinin üstünde ve histogram büyüyor"),
        ("Hacim", float(v.iloc[-1]) >= 1.3 * v20 or up_vol > 1.5 * dn_vol,
         "son gün hacmi ortalamanın 1,3 katı ya da son 5 günde alıcı hacmi satıcıdan belirgin fazla"),
        ("Endekse göre güç", idx_ret20 is not None and r20 > idx_ret20 + 2,
         f"20 günde %{r20:+.1f}" + (f", BIST 100 %{idx_ret20:+.1f}" if idx_ret20 is not None else "")),
        ("Kırılım", last >= hi20 * 0.98, f"20 günlük zirvenin ({hi20:.2f}) %2 yakınında ya da üstünde"),
        ("Aşırı uzamamış", last <= float(e20.iloc[-1]) * 1.10,
         f"20 günlük ortalamanın %{(last / float(e20.iloc[-1]) - 1) * 100:.0f} üstünde (en fazla %10)"),
        ("Likidite", tl20 >= 10_000_000, f"günlük ortalama işlem {tl20 / 1e6:.0f} milyon TL (en az 10)"),
        ("Risk/getiri", risk > 0 and risk / last <= 0.08 and (room >= 2 * risk / last * 100 or last >= hi52 * 0.98),
         f"stop mesafesi %{risk / last * 100:.1f} (en fazla %8); 2R hedef önünde 52 haftalık zirve engeli yok"),
    ]
    n = sum(1 for _, ok, _ in checks if ok)
    return {"n": n, "checks": [[name, bool(ok), why] for name, ok, why in checks],
            "giris": num(last), "stop": num(stop), "hedef": num(target), "risk": num(risk / last * 100, 1)}


def base_breakout(c, v, avg_tl):
    """Dipten kalkış: son 10 gün içinde 'dipte yatay' bekleyen hisse, bandının tepesini hacimle yukarı kırdı mı?
    Kırılım: kapanış bant tepesinin %2+ üstünde, fiyat 10 günlük ortalamanın üstünde, son 3 günden birinde hacim
    20 günlük ortalamanın 1,5 katı. Bant tepesinden %20'den fazla uzaklaşmışsa artık 'erken' sayılmaz."""
    c, v = c.astype(float), v.astype(float)
    if len(c) < 60:
        return None
    last = float(c.iloc[-1])
    for k in range(1, 11):
        cc = c.iloc[:-k]
        kind, _ = trend_class(cc, avg_tl)
        if kind != "yatay" or not bottom_flat(cc):
            continue
        base = cc.iloc[-8:]
        top, bot = float(base.max()), float(base.min())
        after = c.iloc[-k:]
        first = next((i for i, x in enumerate(after) if float(x) > top * 1.02), None)
        if first is None:
            return None
        e10 = float(c.ewm(span=10, adjust=False).mean().iloc[-1])
        v20 = float(v.iloc[-23:-3].mean())
        vmax = float(v.iloc[-3:].max())
        if not (last > top * 1.02 and last > e10 and v20 > 0 and vmax >= 1.5 * v20 and last <= top * 1.20):
            return None
        days = k - first - 1                     # kırılımdan bu yana geçen gün (0 = bugün)
        up = (last / top - 1) * 100
        score = int(round(min(100, 40 + min(30, vmax / v20 * 10) + max(0, 30 - up * 2) - days * 3)))
        why = [f"son günlerde dipte {bot:.2f}–{top:.2f} TL bandında yatay bekliyordu",
               f"bandın tepesini {'bugün' if days == 0 else f'{days} gün önce'} kırdı; şu an tepenin %{up:.1f} üstünde",
               f"kırılımda hacim 20 günlük ortalamanın {vmax / v20:.1f} katı (alıcı geldi)",
               f"geri dönüş sınırı: kapanış bant tepesinin ({top:.2f}) altına inerse kırılım başarısız sayılır"]
        return {"score": score, "top": num(top), "bot": num(bot), "gun": days, "up": num(up, 1), "why": why}
    return None


def build(sym, df, idx_ret20):
    c, v = df["Close"].astype(float), df["Volume"].astype(float)
    n = len(c)
    last = float(c.iloc[-1])
    d1 = (last / float(c.iloc[-2]) - 1) * 100
    d5 = (last / float(c.iloc[-6]) - 1) * 100 if n > 6 else None
    d20 = (last / float(c.iloc[-21]) - 1) * 100 if n > 21 else None
    avg_tl = float((c * v).iloc[-20:].mean())
    v5, v20 = float(v.iloc[-5:].mean()), float(v.iloc[-20:].mean())
    lo52, hi52 = float(df["Low"].iloc[-250:].min()), float(df["High"].iloc[-250:].max())
    pos = (last - lo52) / (hi52 - lo52) * 100 if hi52 > lo52 else None
    r14 = float(rsi(c).iloc[-1])

    rs = rsi(c)
    e10s = c.ewm(span=10, adjust=False).mean()
    e20s = c.ewm(span=20, adjust=False).mean()
    tech = {"rsi5": num(rs.iloc[-6], 0) if n > 6 else None, "e10": num(e10s.iloc[-1]), "e20": num(e20s.iloc[-1]),
            "atrp": num(float(atr(df).iloc[-1]) / last * 100, 1), "hi10": num(c.iloc[-10:].max())}
    tv = tavan_analyze(c, near=TAVAN_NEAR)
    streak = tv["streak"] if tv else 0
    rec = {
        "s": sym, "p": num(last), "d1": num(d1), "d5": num(d5), "d20": num(d20),
        "rsi": num(r14, 0), "hacim": num(avg_tl / 1e6), "hr": num(v5 / v20 if v20 else None),
        "pos": num(pos, 0), "dd": num((1 - last / hi52) * 100, 0) if hi52 else None,
        "lo52": num(lo52), "hi52": num(hi52),
        "tavan": streak, "tavanN": tv["tavans"] if tv else 0, "tavanPct": num(tv["total_pct"], 0) if tv else None,
        "spark": [num(x) for x in c.iloc[-SPARK_DAYS:].tolist()],
        "o": num(float(df["Open"].iloc[-1])) if "Open" in df else None,
        "dl": num(float(df["Low"].iloc[-1])) if "Low" in df else None,      # son günün en düşüğü (robotun günlük stopu için)
        "dh": num(float(df["High"].iloc[-1])) if "High" in df else None,      # son günün açılışı (robotun ertesi gün açılıştan alımı için)
        **tech,
        "sr": sr_of(df),
        "al": None, "hf": None, "hf_pick": None, "dip": None, "tir": None, "yatay": None, "dus": None, "trade": None, "mom": None, "trader": None, "kalkis": None,
    }
    try:
        res = check_daily(df)
        if res:
            price, r, stop = res
            rec["al"] = {"stop": num(stop), "stopPct": num((1 - stop / price) * 100, 1)}
    except Exception as e:
        print("günlük sinyal hatası", sym, repr(e))
    try:
        res = score_stock(df, idx_ret20)
        if res:
            s, why, info = res
            rec["hf"] = {"score": int(s), "why": why, "stop": num(info["stop"]), "target": num(info["target"])}
    except Exception as e:
        print("haftalık puan hatası", sym, repr(e))
    try:
        res = dip_score(df) if n >= 120 else None
        if res and res[0] >= DIP_MIN:
            total, info, why = res
            rec["dip"] = {"score": int(round(total)), "why": why, "knife": bool(info["knife"]),
                          "cheap": int(info["cheap"]), "rev": int(info["rev"])}
    except Exception as e:
        print("dip puanı hatası", sym, repr(e))
    try:
        kind, info = trend_class(c, avg_tl)
        if kind == "yukselis":
            rec["tir"] = info
        elif kind == "yatay":
            bf = bottom_flat(c)
            if bf:
                rec["yatay"] = dict(info, score=bf[0], why=bf[1] + info["why"][:1])
        elif kind == "dusus":
            rec["dus"] = info
    except Exception as e:
        print("tırmanış hatası", sym, repr(e))
    if n >= 127 and avg_tl >= 3_000_000:
        rec["momv"] = num((float(c.iloc[-22]) / float(c.iloc[-127]) - 1) * 100, 1)
    try:
        rec["kalkis"] = base_breakout(c, v, avg_tl)
    except Exception as e:
        print("kalkış hatası", sym, repr(e))
    try:
        t_ = trader_check(df, idx_ret20)
        if t_ and t_["n"] >= TRADER_MIN:
            rec["trader"] = t_
    except Exception as e:
        print("trader hatası", sym, repr(e))
    try:
        rec["trade"] = trade_profile(df)
    except Exception as e:
        print("trade profili hatası", sym, repr(e))
    try:
        rs, rwhy = risk_score(df, streak)
        rec["risk"] = {"score": int(rs), "why": rwhy}
    except Exception as e:
        print("risk puanı hatası", sym, repr(e))
        rec["risk"] = {"score": 0, "why": []}
    return rec


def market_summary(stocks, idx_info):
    n = len(stocks)
    up = sum(1 for s in stocks if (s["d1"] or 0) > 0)
    down = sum(1 for s in stocks if (s["d1"] or 0) < 0)
    return {
        "yukselen": up, "dusen": down, "sabit": n - up - down,
        "tavan": sum(1 for s in stocks if (s["d1"] or 0) >= TAVAN_YUZDE),
        "taban": sum(1 for s in stocks if (s["d1"] or 0) <= -TAVAN_YUZDE),
        "endeks": idx_info,
    }


def index_info():
    try:
        raw = yf.download(INDEX_SYMBOL, period="6mo", interval="1d", auto_adjust=True, progress=False)
        if raw is None or raw.empty:
            return None, None
        if isinstance(raw.columns, pd.MultiIndex):
            raw.columns = raw.columns.get_level_values(0)
        idf = clean(raw)
        rl = pd.to_datetime(raw.index).max()
        rl = (rl.tz_localize(None) if rl.tzinfo else rl).normalize()
        q = tv_quotes(("XU100",)).get("XU100")
        sd = max(rl, LAST_SESSION) if LAST_SESSION is not None else rl
        idf, ok = patch_last(idf, q, sd)
        if ok:
            print("BIST 100 son seans TradingView ile tamamlandı")
        ic = idf["Close"].astype(float)
        if len(ic) < 25:
            return None, None
        ret20 = (float(ic.iloc[-1]) / float(ic.iloc[-21]) - 1) * 100
        above = float(ic.iloc[-1]) > float(ic.ewm(span=20, adjust=False).mean().iloc[-1])
        sma50 = float(ic.rolling(50).mean().iloc[-1]) if len(ic) >= 50 else None
        info = {"deger": num(ic.iloc[-1]), "d1": num((float(ic.iloc[-1]) / float(ic.iloc[-2]) - 1) * 100),
                "d20": num(ret20), "trend": "yükseliş" if above else "zayıf",
                # piyasa filtresi: BIST 100 50 günlük ortalamasının altındaysa yeni alım önerilmez
                "sma50": num(sma50) if sma50 else None, "piyasa_ok": sma50 is None or float(ic.iloc[-1]) >= sma50}
        return ret20, info
    except Exception as e:
        print("endeks alınamadı:", repr(e))
        return None, None



# ---------- haftalık liste ve karne (haftalik.py kayıtları) ----------
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def fnum(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def build_karne(by_sym):
    """weekly.csv (Pazar listeleri), weekly_results.csv (Cuma karneleri), weekly_control.csv'den karne. Son listedeki hisselere
    'hf_pick' (haftanın seçimi + şu anki getirisi) bilgisini by_sym içine yazar."""
    lists, results = read_csv("weekly.csv"), read_csv("weekly_results.csv")
    ctrl = {r["week"]: r for r in read_csv("weekly_control.csv")}
    weeks = sorted({r["week"] for r in lists if r.get("sym")})
    out = []
    for wi, wk in enumerate(weeks):
        latest = wi == len(weeks) - 1
        res = {r["sym"]: r for r in results if r["week"] == wk}
        rows = []
        for p in [r for r in lists if r["week"] == wk and r.get("sym")]:
            ref = fnum(p["ref_close"])
            r = res.get(p["sym"])
            if r:
                ret, outcome = fnum(r["ret_ref"]), r["outcome"]
            elif p["sym"] in by_sym and ref:
                ret, outcome = (by_sym[p["sym"]]["p"] / ref - 1) * 100, "açık"
            else:
                ret, outcome = None, "sonuç yok"
            rows.append({"sym": p["sym"], "ref": num(ref), "ret": num(ret, 1), "outcome": outcome,
                         "score": int(float(p["score"])), "stop": num(fnum(p["stop"])), "target": num(fnum(p["target"])),
                         "why": [x.strip() for x in (p.get("reasons") or "").split(";") if x.strip()]})
        vals = [x["ret"] for x in rows if x["ret"] is not None]
        rows.sort(key=lambda x: -x["score"])
        top = [x["ret"] for x in rows[:10] if x["ret"] is not None]
        n_all = len(rows)
        c = ctrl.get(wk, {})
        out.append({"week": wk, "final": bool(res), "picks": rows if latest else rows[:10], "n": len(vals), "n_all": n_all,
                    "avg10": num(sum(top) / len(top), 2) if top else None,
                    "avg": num(sum(vals) / len(vals), 2) if vals else None,
                    "pos": sum(1 for v in vals if v > 0), "idx": num(fnum(c.get("idx_ret")), 2),
                    "ctrl": num(fnum(c.get("ctrl_avg")), 2)})
    if out:
        for x in out[-1]["picks"]:
            if x["sym"] in by_sym:
                by_sym[x["sym"]]["hf_pick"] = {
                    "week": out[-1]["week"], "ref": x["ref"], "ret": x["ret"], "score": x["score"], "stop": x["stop"],
                    "target": x["target"], "final": out[-1]["final"],
                    "why": ([f"Seçildiği fiyat {x['ref']:.2f} TL; şu an hafta başına göre %{x['ret']:+.1f}"] if x["ret"] is not None else [])
                    + x["why"]}
    done = [w for w in out if w["final"] and w["avg"] is not None]
    ozet = None
    if done:
        ozet = {"hafta": len(done), "avg": num(sum(w["avg"] for w in done) / len(done), 2),
                "ctrl": num(sum(w["ctrl"] for w in done if w["ctrl"] is not None) / max(1, sum(1 for w in done if w["ctrl"] is not None)), 2),
                "artida": sum(1 for w in done if w["avg"] > 0),
                "kontrolu_gecen": sum(1 for w in done if w["ctrl"] is not None and w["avg"] > w["ctrl"]),
                "kontrollu": sum(1 for w in done if w["ctrl"] is not None)}
    return {"weeks": out, "ozet": ozet}


def candidates(stocks, n=8, gecis=None):
    """'Şuna geçebilirsin' adayları: öğrenen katmanın (ogren.py) şu an güvendiği listelerden (yoksa 4 haftalık sepetten),
    riskli/düşen/aşırı uzamış/tavanda olanlar çıkarılmış, puana göre sıralı."""
    trusted = []
    try:
        with open(os.path.join("docs", "ogren.json"), encoding="utf-8") as f:
            trusted = json.load(f).get("guvenilen") or []
    except Exception:
        pass
    member = {"al": lambda x: bool(x.get("al")), "tavan": lambda x: (x.get("tavan") or 0) >= 2,
              "trade": lambda x: bool(x.get("trade")), "tir": lambda x: bool(x.get("tir")),
              "yatay": lambda x: bool(x.get("yatay")), "kalkis": lambda x: bool(x.get("kalkis")),
              "hf": lambda x: bool(x.get("hf") and x["hf"]["score"] >= WEEK_MIN), "trader": lambda x: bool(x.get("trader")),
              "mom": lambda x: bool(x.get("mom")), "dip": lambda x: bool(x.get("dip")),
              "tut": lambda x: bool(x.get("tut"))}
    sources = [t for t in trusted if t in member] or ["hf"]      # öğrenen katman bir şey seçmediyse 4 haftalık sepet
    esik = 100 * gecis["esik"] if gecis and gecis.get("kullan") else None

    def check(x, in_list):
        if esik is not None and x.get("cik_risk") is not None and x["cik_risk"] >= esik:
            return None                                # aldıktan hemen sonra ÇIK'a dönme riski yüksek (en riskli %20)
        hf = x.get("hf")
        if not hf:
            ap = (x.get("atrp") or 4) / 100
            st_ = x["p"] * (1 - min(0.10, max(0.03, 2 * ap)))
            hf = {"score": 50, "why": [], "stop": num(st_), "target": num(x["p"] + 2 * (x["p"] - st_))}
        if x["risk"]["score"] >= RISK_MIN or x.get("dus") or (x["d1"] or 0) >= TAVAN_YUZDE or (x["d1"] or 0) <= -5:
            return None
        if any("çok uzaklaşmış" in w or "çok sert yükselmiş" in w for w in hf["why"]):
            return None
        if (x.get("trade") or {}).get("warn"):
            return None
        atrp = x.get("atrp") or 0
        if atrp > 7:                                   # çok oynak olanlar "sakin" değil
            return None
        if not in_list and ((x.get("hacim") or 0) < 20 or (x.get("buy") or {}).get("sc", 0) < 50):
            return None                                # yedek adaylar: hacimli ve ⭐ en az 50
        bonus = (5 if x.get("tir") else 0) + min(5, (x["hacim"] or 0) / 100)      # trend ve hacim (giriş-çıkış kolaylığı)
        calm = max(0.0, atrp - 3) * 3                                           # oynaklık arttıkça puan düşer
        old_sc = hf["score"] + bonus - calm - x["risk"]["score"] / 5
        return ((x.get("buy") or {}).get("sc", 0) - (0 if in_list else 1000), old_sc, x, hf)   # liste dışı yedekler sona

    out = []
    for x in stocks:                               # 1. tur: güvenilen listeler
        if any(member[k](x) for k in sources):
            r = check(x, True)
            if r:
                out.append(r)
    if len(out) < n:                               # 2. tur: yetmezse tüm hacimli hisselerden ⭐ sırasıyla (her zaman alınacak bir kağıt)
        have = {z[2]["s"] for z in out}
        extra = [r for r in (check(x, False) for x in stocks if x["s"] not in have) if r]
        extra.sort(key=lambda z: (-z[0], -z[1]))
        out += extra[:n - len(out)]
    # sıralama: önce alınabilirlik (sitedeki ⭐ ile aynı puan), eşitlikte sakinlik/4 haftalık puan
    out.sort(key=lambda z: (-z[0], -z[1], -(z[2]["hacim"] or 0)))
    out = [(a, x, hf) for a, _, x, hf in out]
    res = []
    for sc, x, hf in out[:n]:
        why = [w for w in hf["why"] if not w.startswith("DİKKAT")][:4]
        if x.get("tir"):
            why.append("son 1,5 haftadır yükselişe geçmiş")
        why.append(f"sakinlik: günlük ortalama hareket %{x.get('atrp') or 0:.1f}, risk puanı {x['risk']['score']}, "
                   f"günlük hacim {x['hacim']:.0f} milyon TL")
        src = [k for k in sources if member[k](x)] or ["genel"]
        res.append({"s": x["s"], "p": x["p"], "puan": hf["score"], "alinabilirlik": (x.get("buy") or {}).get("sc"), "cik_risk": x.get("cik_risk"), "stop": hf["stop"], "hedef": hf["target"],
                    "atrp": x.get("atrp"), "kaynak": src, "why": why})
    return res


def load_previous():
    try:
        with open(OUT_FILE, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def koru(prev, adet, ref):
    """Eksik ya da eski veri, sitedeki sağlam data.json'un üstüne yazılmasın: RuntimeError. Kaçış: SITE_ZORLA=1."""
    if not prev or os.environ.get("SITE_ZORLA") == "1":
        return
    eski_adet = prev.get("hisse_sayisi") or len(prev.get("stocks") or [])
    eski_ref = prev.get("referans_gun") or ""
    if adet < eski_adet * MIN_ORAN:
        raise RuntimeError(f"Veri eksik: {adet} hisse geldi, sitede {eski_adet} var. {OUT_FILE} yazılmadı (zorlamak için SITE_ZORLA=1)")
    if ref < eski_ref:
        raise RuntimeError(f"Veri eski: son gün {ref}, sitede {eski_ref} var. {OUT_FILE} yazılmadı (zorlamak için SITE_ZORLA=1)")


def mark_new(stocks, prev):
    """Önceki çalıştırmada bu listede olmayanlara 'yeni' işareti koyar."""
    if not prev:
        return
    old = {s["s"]: s for s in prev.get("stocks", [])}
    for s in stocks:
        o = old.get(s["s"])
        new = []
        checks = (("al", lambda x: bool(x.get("al"))),
                  ("hf", lambda x: bool(x.get("hf") and x["hf"]["score"] >= WEEK_MIN)),
                  ("dip", lambda x: bool(x.get("dip"))),
                  ("tir", lambda x: bool(x.get("tir"))),
                  ("kalkis", lambda x: bool(x.get("kalkis"))),
                  ("risk", lambda x: bool(x.get("risk") and x["risk"]["score"] >= RISK_MIN)))
        for key, fn in checks:
            if fn(s) and not (o and fn(o)):
                new.append(key)
        if new:
            s["yeni"] = new


def run():
    now = now_tr()
    uni = all_bist()
    scope = "Tüm BIST"
    if uni:
        tickers = sorted(uni)
    else:
        tickers = [t[:-3] for t in SYMBOLS]
        scope = "200 hisselik takip listesi (tüm BIST listesi alınamadı)"
    frames = download_frames(tickers)
    if not frames:
        raise RuntimeError("Hiç hisse verisi indirilemedi")

    session_open = now.weekday() < 5 and (10 * 60 <= now.hour * 60 + now.minute < 18 * 60 + 15)
    idx_ret20, idx_info = index_info()
    stocks, skipped = [], 0
    for t, df in frames.items():
        if session_open and df.index[-1].date() == now.date():
            df = df.iloc[:-1]          # bugünün eksik barını kullanma
        if len(df) < 25:
            skipped += 1
            continue
        try:
            stocks.append(build(t, df, idx_ret20))
        except Exception as e:
            skipped += 1
            print("hesap hatası", t, repr(e))
    if not stocks:
        raise RuntimeError("Hesaplanabilen hisse yok")
    stocks.sort(key=lambda s: s["s"])
    mv = sorted(x["momv"] for x in stocks if x.get("momv") is not None)
    if len(mv) >= 20:
        cut = mv[int(len(mv) * 0.9)]
        for x in stocks:
            if x.get("momv") is not None and x["momv"] >= cut:
                x["mom"] = {"score": int(round(x["momv"])), "why": [
                    f"son 6 ayda (son 1 ay hariç) %{x['momv']:+.0f}: tüm likit hisselerin en güçlü %10'u içinde",
                    "momentum: geçmişte güçlü gidenlerin bir süre daha güçlü gitme eğilimi (akademide en çok sınanmış basit kural)",
                    "son 1 ay bilerek dışarıda: çok kısa vadede tersine dönme eğilimi var"]}
    # alınabilirlik puanı (⭐) - site, geçiş adayları ve öğrenme testi aynı hesabı kullanır (puan.py)
    try:
        with open(os.path.join("docs", "ogren.json"), encoding="utf-8") as f:
            guv = json.load(f).get("guvenilen") or []
    except Exception:
        guv = []
    # ÇIK riski: geçmişte "bugün alınabilir, TUT" görünüp 3 gün içinde ÇIK'a dönen hisselerin ortak özelliklerinden
    # öğrenilen model (gecis_ogren.py, her cumartesi). Her hisseye 3 gün içinde ÇIK olasılığı (%) yazılır.
    GECIS = None
    try:
        with open(os.path.join("docs", "gecis.json"), encoding="utf-8") as f:
            GECIS = json.load(f)
        from gecis_ogren import risk_of
        for x in stocks:
            try:
                x["cik_risk"] = round(100 * risk_of(x, GECIS))
            except Exception:
                x["cik_risk"] = None
    except Exception:
        GECIS = None
    # TUT listesi: elinde olsa "Benim hissem" paneli TUT derdi (ÇIK / KÂR AL / DİKKAT sinyali yok) ve trend sağlam
    from tut_karar import karar
    for x in stocks:
        x["tut"] = None
        try:
            if not (x.get("e10") and x.get("e20") and x["p"] > x["e10"] > x["e20"]) or (x.get("hacim") or 0) < 5:
                continue
            k = karar(x, None, None, RISK_MIN)
            if k["seviye"] == "tut":
                x["tut"] = {"score": 0, "stop": k["stop"], "stop_neden": k["stop_neden"],
                            "why": k["iyi"] + [f"RSI {x.get('rsi') or 0:.0f}", f"kademeli stop {k['stop']:.2f} ({k['stop_neden']})"]
                                   + ([f"3 gün içinde ÇIK'a dönme riski %{x['cik_risk']} (geçmişteki benzer hisselere göre)"] if x.get("cik_risk") is not None else [])}
        except Exception as e:
            print("tut hesap hatası", x["s"], repr(e))
    W = ayar_oku()
    for x in stocks:
        pc = parcalar(x, guv)
        x["buy"] = {"sc": puan(pc, W), "why": neden(pc, W)}
    for x in stocks:
        if x.get("tut"):
            x["tut"]["score"] = x["buy"]["sc"]
    ref_date = max(df.index[-1] for df in frames.values())
    prev = load_previous()
    koru(prev, len(stocks), str(ref_date.date()))
    mark_new(stocks, prev)
    by_sym = {x["s"]: x for x in stocks}
    karne = build_karne(by_sym)

    out = {
        "guncelleme": now.isoformat(timespec="minutes"),
        "referans_gun": str(ref_date.date()),
        "kapsam": scope,
        "hisse_sayisi": len(stocks),
        "evren_sayisi": len(tickers),
        "ayar": {"haftalik_min": WEEK_MIN, "dip_min": DIP_MIN, "risk_min": RISK_MIN, "tavan_yuzde": TAVAN_YUZDE,
                 "tavana_yakin": TAVAN_NEAR},
        "piyasa": market_summary(stocks, idx_info),
        "karne": karne,
        "adaylar": candidates(stocks, gecis=GECIS),
        "stocks": stocks,
    }
    os.makedirs("docs", exist_ok=True)
    tmp = OUT_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    os.replace(tmp, OUT_FILE)
    nal = sum(1 for s in stocks if s["al"])
    nhf = sum(1 for s in stocks if s["hf"] and s["hf"]["score"] >= WEEK_MIN)
    ndip = sum(1 for s in stocks if s["dip"])
    nrisk = sum(1 for s in stocks if s["risk"]["score"] >= RISK_MIN)
    ntav = sum(1 for s in stocks if s["tavan"] >= 2)
    ntir = sum(1 for s in stocks if s["tir"])
    nyatay = sum(1 for s in stocks if s["yatay"])
    ndus = sum(1 for s in stocks if s["dus"])
    ntrade = sum(1 for s in stocks if s["trade"])
    print(f"{OUT_FILE} yazıldı: {len(stocks)}/{len(tickers)} hisse | al {nal} | haftalık {nhf} | dip {ndip} | "
          f"uzak dur {nrisk} | yükselişe geçen {ntir} | yatay {nyatay} | düşüşe devam {ndus} | trade {ntrade} | tavan serisi(2+) {ntav} | atlanan {skipped}")


if __name__ == "__main__":
    run()
