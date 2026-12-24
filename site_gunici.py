"""Seans içi Trade verisi: Trade listesine giren hisselerin BUGÜN ne kadar hareket ettiğini ölçer, docs/gunici.json yazar.
Tahmin YAPMAZ; o ana kadar olanı ölçer: bugünkü aralık (en yüksek - en düşük), günlük değişim, hacim temposu,
fiyatın gün içi aralıkta nerede olduğu. Veri Yahoo 5 dakikalık mumları, ~15-20 dk gecikmeli.
"Marj var" = bugünkü aralık, gidiş-dönüş maliyetin (COST) en az 8 katı + hacim normal temposunda + tavan/tabanda kilitli değil."""
import json
import os
from datetime import datetime

import pandas as pd
import yfinance as yf

from sinyal import TZ, now_tr

DATA = os.path.join("docs", "data.json")
OUT = os.path.join("docs", "gunici.json")
COST = 0.4                # alış + satış tahmini toplam maliyet (%)
MIN_RANGE = COST * 8      # %3,2: "marj var" için bugünkü en az aralık
MIN_PACE = 1.0            # o saate kadarki hacim / normalde o saate kadar beklenen hacim
SESSION = (10 * 60, 18 * 60)


def session_frac(now):
    m = now.hour * 60 + now.minute - 15          # veri gecikmesi
    return min(max((m - SESSION[0]) / (SESSION[1] - SESSION[0]), 0.05), 1.0)


def run():
    with open(DATA, encoding="utf-8") as f:
        dj = json.load(f)
    base = {s["s"]: s for s in dj["stocks"]}      # tüm hisseler (panel her hisseyi izleyebilsin)
    ref_today = dj.get("referans_gun") == str(now_tr().date())   # data.json bugünün kapanışını içeriyorsa önceki kapanış spark[-2]
    syms = sorted(base)
    now = now_tr()
    out = {"zaman": now.isoformat(timespec="minutes"), "gun": str(now.date()), "maliyet": COST,
           "esik_aralik": MIN_RANGE, "hisseler": {}}
    if not syms:
        print("Trade listesi boş")
    else:
        data = {}
        for i in range(0, len(syms), 100):
            part = syms[i:i + 100]
            try:
                d = yf.download([x + ".IS" for x in part], period="1d", interval="5m", group_by="ticker",
                                auto_adjust=False, progress=False, threads=True)
            except Exception as e:
                print("indirme hatası:", repr(e))
                continue
            for x in part:
                try:
                    data[x] = d[x + ".IS"] if len(part) > 1 else d
                except Exception:
                    pass
        frac = session_frac(now)
        for s in syms:
            try:
                if s not in data:
                    continue
                df = data[s].dropna(subset=["Close"])
                if df.empty:
                    continue
                idx = pd.to_datetime(df.index)
                idx = idx.tz_convert(TZ) if idx.tz is not None else idx.tz_localize("UTC").tz_convert(TZ)
                df = df.set_axis(idx)
                df = df[idx.date == now.date()]
                if df.empty:
                    continue
                o, h, l, c = float(df["Open"].iloc[0]), float(df["High"].max()), float(df["Low"].min()), float(df["Close"].iloc[-1])
                sp = [v for v in base[s].get("spark") or [] if v]
                prev = sp[-2] if ref_today and len(sp) >= 2 else base[s]["p"]
                rng = (h - l) / l * 100
                chg = (c / prev - 1) * 100
                tl = float((df["Close"] * df["Volume"]).sum())
                normal = (base[s]["trade"]["tl"] if base[s].get("trade") else (base[s].get("hacim") or 0)) * 1e6
                pace = tl / (normal * frac) if normal else None
                pos = (c - l) / (h - l) * 100 if h > l else 50
                locked = abs(chg) >= 9.4 and (h - l) / c * 100 < 1.0
                ok = bool(base[s].get("trade")) and rng >= MIN_RANGE and (pace or 0) >= MIN_PACE and not locked and abs(chg) < 9.4
                why = [f"bugün en düşük {l:.2f} – en yüksek {h:.2f} TL: aralık %{rng:.1f} "
                       f"(maliyetin {rng / COST:.0f} katı)",
                       f"hacim normal temposunun {pace:.1f} katı" if pace is not None else "hacim bilinmiyor",
                       f"fiyat bugünkü aralığın %{pos:.0f}'inde ({'dibe yakın' if pos < 25 else 'tepeye yakın' if pos > 75 else 'ortada'})"]
                if abs(chg) >= 9.4:
                    why.append("DİKKAT: tavan/taban seviyesinde; kuyrukta kalırsan çıkamayabilirsin")
                out["hisseler"][s] = {"o": round(o, 2), "h": round(h, 2), "l": round(l, 2), "c": round(c, 2),
                                      "rng": round(rng, 1), "chg": round(chg, 1), "pace": None if pace is None else round(pace, 1),
                                      "pos": round(pos), "marj": bool(ok), "why": why,
                                      "son": df.index[-1].strftime("%H:%M") if hasattr(df.index[-1], "strftime") else ""}
            except Exception as e:
                print("gün içi hata", s, repr(e))
    if len(out["hisseler"]) * 2 < len(syms) or not syms:      # tatil, seans öncesi ya da Yahoo kesintisi: eldeki dosya kalsın
        print(f"{OUT} yazılmadı: {len(out['hisseler'])}/{len(syms)} hisse geldi (en az yarısı gerekli)")
        return
    try:      # BIST 100 endeksi (gün içi)
        e = dj.get("piyasa", {}).get("endeks") or {}
        ix = yf.download("XU100.IS", period="1d", interval="5m", auto_adjust=False, progress=False)
        if isinstance(ix.columns, pd.MultiIndex):
            ix.columns = ix.columns.get_level_values(0)
        ix = ix.dropna(subset=["Close"])
        ii = pd.to_datetime(ix.index)
        ii = ii.tz_convert(TZ) if ii.tz is not None else ii.tz_localize("UTC").tz_convert(TZ)
        ix = ix.set_axis(ii)
        ix = ix[ii.date == now.date()]
        if not ix.empty and e.get("deger"):
            prev_ix = e["deger"] / (1 + (e.get("d1") or 0) / 100) if ref_today else e["deger"]
            c = float(ix["Close"].iloc[-1])
            out["endeks"] = {"c": round(c, 2), "chg": round((c / prev_ix - 1) * 100, 2), "son": ix.index[-1].strftime("%H:%M")}
    except Exception as ex:
        print("endeks gün içi hatası:", repr(ex))
    os.makedirs("docs", exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, separators=(",", ":"))
    n = sum(1 for v in out["hisseler"].values() if v["marj"])
    print(f"{OUT}: {len(out['hisseler'])} hisse, marj var: {n}")


if __name__ == "__main__":
    run()
