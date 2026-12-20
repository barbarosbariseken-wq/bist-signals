"""Uyarı testi: ÇIK gelmeden önceki uyarılarda (🟠 ÇIK'a yaklaşıyor, ⚠️ DİKKAT, 🧱 dirençten döndü, ↩️ sahte kırılım, 💰 KÂR AL)
hemen çıkmak mı, sisteme güvenip kalmak mı daha iyi?

Kurgu (gecis_ogren ile aynı makine, sitedeki build + tut_karar):
  • Likit her hissede, son N işlem gününün her günü: "bugün kapanıştan alsaydım" kararı TUT ise pozisyon açılır
    (başlangıç stopu = 2× günlük hareket, %3–10; hedef 2R).
  • Pozisyon her gün karar() ile izlenir; sistemin çıkışı = ilk ÇIK (o günün kapanışı) ya da 10 işlem günü.
  • Pozisyon sırasında bir uyarı İLK kez geldiğinde iki yol karşılaştırılır (uyarı gününün kapanışından itibaren):
      çık  : uyarı günü kapanışta sat
      kal  : sisteme devam et (ÇIK ya da 10. gün)
    fark = kal - çık (pozitif = kalmak daha iyi). KÂR AL için ayrıca "yarısını sat".
Çıktı: docs/uyari_test.json. Kullanım: python uyari_test.py [GUN=200]"""
import json
import os
import sys

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import RISK_MIN, build, clean, download_frames
os.environ["UYARI_OLC"] = "1"     # kuralları ölçüm kipinde yükle (bkz. tut_karar)
from tut_karar import karar

OUT = os.path.join("docs", "uyari_test.json")
SURE = 10

TUR = [  # (anahtar, ad, eşleşme: (liste, metin parçası))
    ("kar", "💰 KÂR AL (kâr bölgesi + kötüleşme)", ("kar", "")),
    ("kar_temiz", "💰 kâr bölgesi, trend sağlam (KÂR AL denmiyor)", ("iyi", "trend sağlam")),
    ("direnc", "🧱 dirence değdi, geçemedi", ("dikkat", "direnç")),
    ("sahte", "↩️ sahte kırılım", ("dikkat", "sahte kırılım")),
    ("e10", "⚠️ 10 günlük ortalamanın altına indi", ("dikkat", "10 günlük ortalamanın altına")),
    ("ivme", "⚠️ RSI hızla düşüyor (ivme kayboluyor)", ("dikkat", "ivme")),
    ("gun_sert", "⚠️ bugün %5+ düşüş", ("dikkat", "bugün %")),
    ("hafta_sert", "⚠️ 5 günde %4+ düşüş", ("dikkat", "son 5 günde")),
    ("y_stop", "🟠 stopa yaklaştı", ("yakin_kod", "stop")),
    ("y_grafik", "🟠 20g ortalamaya yaklaştı", ("yakin_kod", "grafik")),
    ("y_rsi", "🟠 RSI 40'a yaklaştı", ("yakin_kod", "rsi")),
    ("y_d5", "🟠 5 günde -%6..-8", ("yakin_kod", "d5")),
    ("y_risk", "🟠 risk puanı yükseliyor", ("yakin_kod", "risk")),
    ("y_destek", "🟠 desteğe yaklaştı", ("yakin_kod", "destek")),
    ("sure", "⏱ 10 günde hedef gelmedi (süre doldu)", ("_yok", "")),
]


def plan_stop(p, atrp):
    pct = min(10.0, max(3.0, 2 * (atrp or 3.0)))
    return p * (1 - pct / 100)


def uyarilar(k):
    out = []
    for key, _, (alan, parca) in TUR:
        v = k.get(alan) or []
        if alan == "yakin_kod":
            if parca in v:
                out.append(key)
        elif any(parca in t for t in v) if parca else bool(v):
            out.append(key)
    return out


def main(n_days=200):
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "2y")
    raw = yf.download(INDEX_SYMBOL, period="2y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    days = sorted(set(d for df in frames.values() for d in df.index[-(n_days + SURE):]))[-(n_days + SURE):]
    ev = []
    npoz = 0
    for t, df in frames.items():
        if len(df) < 280:
            continue
        pos0 = df.index.searchsorted(days[0])
        cache = {}

        def rec(i):
            if i not in cache:
                dd = df.iloc[max(0, i - 259):i + 1]
                ib = idx[idx.index <= df.index[i]]
                r20 = (float(ib.iloc[-1]) / float(ib.iloc[-21]) - 1) * 100 if len(ib) > 21 else 0.0
                try:
                    cache[i] = build(t, dd, r20)
                except Exception:
                    cache[i] = None
            return cache[i]
        i = max(pos0, 60)
        while i < len(df) - SURE - 1:                       # (süre ölçümü için 2×SURE gün varsa)
            dd = df.iloc[max(0, i - 19):i + 1]
            if float((dd["Close"] * dd["Volume"]).mean()) < MIN_AVG_TL_VOLUME:
                i += 1; continue
            x = rec(i)
            if not x or (x.get("risk") or {}).get("score", 0) >= RISK_MIN or x.get("dus"):
                i += 1; continue
            p = x["p"]
            stop0 = plan_stop(p, x.get("atrp"))
            tgt = p + 2 * (p - stop0)
            try:
                k0 = karar(x, p, stop0, RISK_MIN, days_held=0, target=tgt, peak=p)
            except Exception:
                i += 1; continue
            if k0["seviye"] != "tut":
                i += 1; continue
            npoz += 1
            # pozisyonu izle
            peak, yol, cikis_j = p, [], SURE
            gorulen = {}
            for j in range(1, SURE + 1):
                xj = rec(i + j)
                if not xj:
                    cikis_j = j - 1; break
                op = float(df["Open"].iloc[i + j])
                try:
                    kj = karar(xj, p, stop0, RISK_MIN, days_held=j, target=tgt, peak=peak, acilis=op)
                except Exception:
                    cikis_j = j - 1; break
                peak = max(peak, xj["p"])
                yol.append(xj["p"])
                if kj["seviye"] == "cik":
                    cikis_j = j; break
                for u in uyarilar(kj):
                    gorulen.setdefault(u, j)
            if not yol:
                i += 1; continue
            p_son = yol[min(cikis_j, len(yol)) - 1]
            # ⏱ süre kuralı: 10 günde ÇIK gelmediyse ve hedefe ulaşılmadıysa "süre doldu, sat" mı doğru, yoksa 10 gün daha sistemle devam mı?
            if cikis_j == SURE and len(yol) == SURE and p_son < tgt and i + 2 * SURE < len(df):
                p10, son2 = p_son, p_son
                for j in range(SURE + 1, 2 * SURE + 1):
                    xj = rec(i + j)
                    if not xj:
                        break
                    try:
                        kj = karar(xj, p, stop0, RISK_MIN, days_held=j, target=tgt, peak=peak, acilis=float(df["Open"].iloc[i + j]))
                    except Exception:
                        break
                    peak = max(peak, xj["p"]); son2 = xj["p"]
                    if kj["seviye"] == "cik":
                        break
                ev.append({"tur": "sure", "t": t, "gun": str(df.index[i + SURE].date()), "kal": (son2 / p10 - 1) * 100,
                           "kalan_gun": j - SURE, "kar_simdi": (p10 / p - 1) * 100})
            for u, j in gorulen.items():
                if j >= cikis_j:
                    continue
                pu = yol[j - 1]
                kal = (p_son / pu - 1) * 100
                ev.append({"tur": u, "t": t, "gun": str(df.index[i + j].date()), "kal": kal, "kalan_gun": cikis_j - j,
                           "kar_simdi": (pu / p - 1) * 100})
            i += 2                                            # aynı hisseye üst üste giriş sayısını azalt
    df = pd.DataFrame(ev)
    out = {"pozisyon": npoz, "olay": len(df), "kurgu": "uyarı günü kapanışta çık vs sisteme devam (ilk ÇIK ya da 10 gün); masraf hariç", "turler": []}
    for key, ad, _ in TUR:
        x = df[df.tur == key] if len(df) else df
        if len(x) < 40:
            out["turler"].append({"key": key, "ad": ad, "n": int(len(x)), "karar": "az veri"})
            continue
        m = float(x.kal.mean()); sd = float(x.kal.std(ddof=1)); tt = m / (sd / np.sqrt(len(x))) if sd > 0 else 0
        karar_ = "KAL" if m > 0.3 and tt >= 2 else "ÇIK" if m < -0.3 and tt <= -2 else "fark yok (kal: işlem masrafı yok)"
        r = {"key": key, "ad": ad, "n": int(len(x)), "kal_ort_%": round(m, 2), "t": round(tt, 2), "kal_medyan_%": round(float(x.kal.median()), 2),
             "kal_kotu10_%": round(float(np.percentile(x.kal, 10)), 2), "kal_iyi_%": round(100 * float((x.kal > 0).mean()), 1),
             "kalan_gun_ort": round(float(x.kalan_gun.mean()), 1), "karar": karar_}
        if key == "kar":
            r["yarisini_sat_ort_%"] = round(m / 2, 2)
        out["turler"].append(r)
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200)
