"""Tavan serisi taraması: tüm BIST'te son günlerde üst üste tavan ya da tavana yakın kapanan hisseleri listeler.
Kullanım: python tavan_serisi.py [EN_AZ_GUN] [YAKIN_YUZDE]    örn: python tavan_serisi.py 5 7
 - EN_AZ_GUN: seri en az kaç işlem günü sürmüş olsun (varsayılan 5)
 - YAKIN_YUZDE: bir gün 'tavana yakın' sayılması için en az günlük yükseliş % (varsayılan 7)
Tavan günü: günlük kapanış değişimi >= TAVAN_YUZDE (varsayılan 9,4: fiyat adımı yüzünden tavan %9,5-9,99 görünebilir).
Seri, en son TAMAMLANAN işlem gününden geriye doğru sayılır. Seans açıksa bugünkü (eksik) gün ayrıca gösterilir.
Fiyatlar Yahoo günlük kapanışlarıdır (bedelsiz/bölünme düzeltmeli); küçük sapma olabilir. Yatırım tavsiyesi değildir."""
import sys

import pandas as pd
import yfinance as yf

from fiyat import all_bist
from sinyal import now_tr, send

TAVAN_YUZDE = 9.4
BATCH = 120


def download_closes(tickers, period="2mo"):
    """{sembol: kapanış serisi}. Toplu indirir; başarısız parçaları atlar."""
    out = {}
    for i in range(0, len(tickers), BATCH):
        part = tickers[i:i + BATCH]
        try:
            data = yf.download([t + ".IS" for t in part], period=period, interval="1d", group_by="ticker",
                               auto_adjust=True, progress=False, threads=True)
        except Exception as e:
            print("indirme hatası:", repr(e))
            continue
        for t in part:
            try:
                try:
                    df = data[t + ".IS"]
                except Exception:
                    df = data
                c = df["Close"].dropna().astype(float)
                idx = pd.to_datetime(c.index)
                if idx.tz is not None:
                    idx = idx.tz_localize(None)
                c.index = idx.normalize()
                if len(c) >= 6:
                    out[t] = c
            except Exception:
                continue
    return out


def analyze(series, near=7.0, tavan=TAVAN_YUZDE, drop_last=False):
    """Tek hisse için: en son günden geriye kesintisiz 'yakın/tavan' seri.
    Dönüş: dict(streak, tavans, total_pct, last, changes) ya da None. drop_last=True ise son bar (eksik gün) sayılmaz."""
    c = series.copy()
    if drop_last:
        c = c.iloc[:-1]
    if len(c) < 3:
        return None
    ch = (c / c.shift(1) - 1) * 100
    ch = ch.dropna()
    streak = 0
    for v in reversed(ch.tolist()):
        if v >= near:
            streak += 1
        else:
            break
    if streak == 0:
        return None
    last_changes = ch.tolist()[-streak:]
    base = float(c.iloc[-streak - 1])
    return {"streak": streak, "tavans": sum(1 for v in last_changes if v >= tavan),
            "total_pct": (float(c.iloc[-1]) / base - 1) * 100, "last": float(c.iloc[-1]),
            "changes": last_changes, "last_date": c.index[-1]}


def run(min_days=5, near=7.0):
    now = now_tr()
    uni = all_bist()
    if not uni:
        send("⚠️ Tavan serisi taraması: BIST hisse listesi alınamadı.")
        return
    tickers = sorted(uni)
    closes = download_closes(tickers)
    # seans açık mı? bugünün barı eksik olabilir
    session_open = now.weekday() < 5 and (10 * 60 <= now.hour * 60 + now.minute < 18 * 60 + 15)
    rows, today_part = [], {}
    for t, c in closes.items():
        last_is_today = c.index[-1].date() == now.date()
        drop = last_is_today and session_open
        r = analyze(c, near=near, drop_last=drop)
        if drop:
            today_part[t] = (float(c.iloc[-1]) / float(c.iloc[-2]) - 1) * 100 if len(c) > 1 else None
        if r:
            r["sym"] = t
            rows.append(r)
    rows.sort(key=lambda r: (-r["streak"], -r["tavans"], -r["total_pct"]))
    sel = [r for r in rows if r["streak"] >= min_days]
    shown_min = min_days
    if not sel:
        for m in range(min_days - 1, 1, -1):
            sel = [r for r in rows if r["streak"] >= m]
            if sel:
                shown_min = m
                break
    ref_date = max((r["last_date"] for r in rows), default=None)
    head = (f"🔥 Tavan serisi taraması ({now:%d.%m.%Y %H:%M})\n"
            f"Tarandı: {len(closes)} / {len(tickers)} hisse | tavan ≥ %{TAVAN_YUZDE:g}, tavana yakın ≥ %{near:g}\n"
            + (f"Son tamamlanan gün: {ref_date:%d.%m.%Y}\n" if ref_date is not None else ""))
    if not sel:
        send(head + "\nİstenen koşulu sağlayan hisse bulunamadı.")
        return
    if shown_min < min_days:
        head += f"\n{min_days}+ gün sürmüş seri yok; {shown_min}+ gün olanlar gösteriliyor.\n"
    L = [head]
    for r in sel[:60]:
        tp = today_part.get(r["sym"])
        today = f" | bugün (gün içi): %{tp:+.1f}" if tp is not None else ""
        L.append(f"{r['sym']}: {r['streak']} gün üst üste (tavan: {r['tavans']}) | toplam %{r['total_pct']:+.0f} | "
                 f"son kapanış {r['last']:.2f} TL{today}")
    if len(sel) > 60:
        L.append(f"… ve {len(sel) - 60} hisse daha")
    L.append("\nBu liste geçmiş kapanışlardır; seri uzadıkça tedbir (kredili/açığa satış yasağı, tek fiyat) ve "
             "ani düşüş riski artar. Yatırım tavsiyesi değildir.")
    text = "\n".join(L)
    print(text)
    while text:
        if len(text) <= 3900:
            send(text)
            break
        cut = text.rfind("\n", 0, 3900)
        send(text[:cut if cut > 500 else 3900])
        text = text[cut if cut > 500 else 3900:].lstrip()


if __name__ == "__main__":
    def num(i, d):
        try:
            return float(sys.argv[i].replace(",", ".")) if len(sys.argv) > i and sys.argv[i] else d
        except ValueError:
            return d
    try:
        run(int(num(1, 5)), num(2, 7.0))
    except Exception as e:
        print("HATA:", repr(e))
        try:
            send(f"⚠️ Tavan serisi taraması hata verdi: {type(e).__name__}: {e}")
        except Exception:
            pass
        raise
