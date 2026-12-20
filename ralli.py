"""🚀 BIST ralli dedektörü: "piyasa genelinde güçlü yükseliş başladı mı, sürüyor mu?" — sitede köşede rozet, başlayınca/bitince Telegram.

Ralli BAŞLAR (üçü birden, kapanışa göre):
  1) BIST 100, 50 günlük ortalamasının üstünde ve bu ortalama yükseliyor (10 gün önceki değerinden yüksek)
  2) BIST 100 son 20 günün en yüksek kapanışında (yeni kısa vadeli zirve)
  3) Genişlik: likit hisselerin en az %55'i kendi 50 günlük ortalamasının üstünde (yükseliş tek birkaç hisseye dayanmıyor)
Ralli BİTER (biri yeterli): BIST 100 iki gün üst üste 50g ortalamanın altında kapanır ya da genişlik %40'ın altına iner.
"Ralli yaklaşıyor": koşullardan ikisi tamam (hangisinin eksik olduğu yazılır).

Test (geçmiş 3 yıl, her gün): ralli günlerinde ve dışında BIST 100'ün ve likit hisselerin sonraki 20 gün getirisi karşılaştırılır.
Çıktı: docs/ralli.json. Bist-site iş akışında her akşam çalışır. Telegram'a sadece durum değişince (başladı / bitti) yazar."""
import json
import os
from datetime import date

import numpy as np
import pandas as pd
import requests
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import clean, download_frames

DOSYA = os.path.join("docs", "ralli.json")
GEN_BAS, GEN_BIT = 55.0, 40.0


def tg(text):
    tok, chat = os.environ.get("TELEGRAM_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if not tok or not chat:
        print("telegram yok:", text[:100])
        return
    try:
        requests.post(f"https://api.telegram.org/bot{tok}/sendMessage", data={"chat_id": chat, "text": text}, timeout=30)
    except Exception as e:
        print("telegram hatası:", repr(e))


def hesapla(idx, frames):
    gunler = idx.index
    ust, lik = {}, {}
    for t, df in frames.items():
        df = df.reindex(gunler)
        c = df["Close"].astype(float)
        if c.notna().sum() < 120:
            continue
        ust[t] = (c > c.ewm(span=50, adjust=False).mean()).where(c.notna())
        lik[t] = (c * df["Volume"].astype(float)).rolling(20, min_periods=15).mean() >= MIN_AVG_TL_VOLUME
    U, Lk = pd.DataFrame(ust), pd.DataFrame(lik)
    genislik = (U.where(Lk).sum(axis=1) / U.where(Lk).notna().sum(axis=1).replace(0, np.nan) * 100)
    sma50 = idx.rolling(50).mean()
    k1 = (idx > sma50) & (sma50 > sma50.shift(10))
    k2 = idx >= idx.rolling(20).max()
    k3 = genislik >= GEN_BAS
    durum, aktif, alti = [], False, 0
    for i in range(len(gunler)):
        if pd.isna(sma50.iloc[i]) or pd.isna(genislik.iloc[i]):
            durum.append(False)
            continue
        alti = alti + 1 if idx.iloc[i] < sma50.iloc[i] else 0
        if not aktif and k1.iloc[i] and k2.iloc[i] and k3.iloc[i]:
            aktif = True
        elif aktif and (alti >= 2 or genislik.iloc[i] < GEN_BIT):
            aktif = False
        durum.append(aktif)
    return pd.Series(durum, index=gunler), genislik, sma50, k1, k2, k3


def test(idx, frames, durum):
    """Ralli günlerinde ve dışında sonraki 20 gün: BIST 100 ve likit hisselerin ortalaması."""
    f20 = (idx.shift(-20) / idx - 1) * 100
    C = pd.DataFrame({t: df["Close"].astype(float).reindex(idx.index) for t, df in frames.items()})
    hs = ((C.shift(-20) / C - 1) * 100).clip(-60, 150).mean(axis=1)
    ok = f20.notna()
    r, d = durum[ok], f20[ok]
    out = {"gun_ralli": int(r.sum()), "gun_diger": int((~r).sum())}
    for ad, s in (("bist100", d), ("hisseler", hs[ok])):
        a, b = s[r], s[~r]
        out[ad] = {"ralli_20g_%": round(float(a.mean()), 2) if len(a) else None, "diger_20g_%": round(float(b.mean()), 2) if len(b) else None,
                   "ralli_pozitif_%": round(100 * float((a > 0).mean()), 0) if len(a) else None}
    # ralli dönemleri
    donem, bas = [], None
    for g, v in durum.items():
        if v and bas is None:
            bas = g
        if not v and bas is not None:
            donem.append({"bas": str(bas.date()), "bit": str(g.date()), "gun": int(len(durum[bas:g]) - 1),
                          "bist100_%": round((float(idx[g] / idx[bas]) - 1) * 100, 1)})
            bas = None
    if bas is not None:
        donem.append({"bas": str(bas.date()), "bit": None, "gun": int(len(durum[bas:]) ), "bist100_%": round((float(idx.iloc[-1] / idx[bas]) - 1) * 100, 1)})
    out["donemler"] = donem[-12:]
    return out


def main():
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "3y")
    raw = yf.download(INDEX_SYMBOL, period="3y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    durum, gen, sma50, k1, k2, k3 = hesapla(idx, frames)
    try:
        eski = json.load(open(DOSYA, encoding="utf-8"))
    except Exception:
        eski = {}
    son = idx.index[-1]
    aktif = bool(durum.iloc[-1])
    bas = None
    if aktif:
        g = durum[::-1]
        bas = g.index[(~g).argmax() - 1] if (~g).any() else g.index[-1]
    eksik = [ad for ad, k in (("BIST 100 yükselen 50g ortalamanın üstünde", k1), ("BIST 100 20 günlük zirvede", k2),
                              (f"hisselerin %{GEN_BAS:.0f}'i 50g ortalamanın üstünde", k3)) if not bool(k.iloc[-1])]
    out = {"guncel": str(date.today()), "gun": str(son.date()), "aktif": aktif, "yakin": (not aktif and len(eksik) == 1),
           "basladi": str(bas.date()) if bas is not None else None,
           "gun_sayisi": int(durum[bas:].sum()) if bas is not None else 0,
           "bist100_bas_%": round((float(idx.iloc[-1] / idx[bas]) - 1) * 100, 1) if bas is not None else None,
           "genislik_%": round(float(gen.iloc[-1]), 1), "bist100": round(float(idx.iloc[-1]), 2), "sma50": round(float(sma50.iloc[-1]), 2),
           "eksik": eksik, "test": test(idx, frames, durum),
           "kural": "Başlar: BIST100 yükselen 50g ort. üstünde + 20 günlük zirve + hisselerin %55'i 50g ort. üstünde. "
                    "Biter: BIST100 2 gün 50g ort. altında ya da genişlik %40 altı."}
    if eski.get("gun") and eski.get("aktif") != aktif:
        t = out["test"]["bist100"]
        if aktif:
            tg(f"🚀 BIST RALLİSİ BAŞLADI ({son.strftime('%d.%m.%Y')})\nBIST 100 {out['bist100']:.0f} · hisselerin %{out['genislik_%']:.0f}'i 50g ortalamanın üstünde.\n"
               f"Geçmiş 3 yılda ralli günlerinden sonraki 20 günde BIST 100 ort. %{t['ralli_20g_%']:+.1f} (diğer günler %{t['diger_20g_%']:+.1f}).\n"
               "Bitene kadar sitede köşede yazacak. Yatırım tavsiyesi değildir.")
        else:
            tg(f"🔚 BIST rallisi BİTTİ ({son.strftime('%d.%m.%Y')}): {eski.get('gun_sayisi', '?')} gün sürdü. "
               f"BIST 100 50g ortalamaya göre {'altında' if idx.iloc[-1] < sma50.iloc[-1] else 'üstünde'}, genişlik %{out['genislik_%']:.0f}. Stoplar daha önemli.")
    json.dump(out, open(DOSYA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(json.dumps({k: v for k, v in out.items() if k != "test"}, ensure_ascii=False))
    print(json.dumps(out["test"], ensure_ascii=False))


if __name__ == "__main__":
    main()
