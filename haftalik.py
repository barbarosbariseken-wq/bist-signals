"""Haftalık takip listesi.
Pazar akşamı (20:00): günlük verilere bakıp "bu hafta iyi gidebilir" diyebileceği hisseleri puanlar,
en iyi birkaçını Telegram'a gönderir ve weekly.csv'ye kaydeder.
Cuma akşamı: o listenin hafta boyunca ne yaptığını (karne) gönderir ve weekly_results.csv'ye ekler.
Kullanım: python haftalik.py [otomatik|liste|karne]"""
import csv
import os
import sys

import pandas as pd
import yfinance as yf

from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS, atr, download, now_tr, rsi, send

LIST_FILE = "weekly.csv"
RESULT_FILE = "weekly_results.csv"
CONTROL_FILE = "weekly_control.csv"
CONTROL_FIELDS = ["week", "ctrl_avg", "ctrl_n", "idx_ret"]
LIST_FIELDS = ["week", "sym", "ref_close", "stop", "target", "score", "reasons"]
RESULT_FIELDS = ["week", "sym", "ret_ref", "ret_open", "max_up", "max_down", "outcome"]
MAX_PICKS = 5
MIN_SCORE = 60
STOP_ATR = 2.0
TARGET_ATR = 3.0
INDEX_SYMBOL = "XU100.IS"


# ---------- veri ----------
def clean(df):
    df = df.dropna(subset=["Close"]).copy()
    idx = pd.to_datetime(df.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    df.index = idx.normalize()
    return df


def load(period):
    """(hisse tabloları, endeks tablosu veya None)."""
    data = download(period, "1d")
    if data is None:
        raise RuntimeError("Günlük veri indirilemedi")
    frames = {}
    for s in SYMBOLS:
        try:
            df = clean(data[s])
            if len(df):
                from site_uret import fix_last_session      # Yahoo son seansı boş verirse TradingView ile tamamla
                frames[s[:-3]] = fix_last_session(df, s[:-3], data.index)
        except Exception:
            continue
    idx = None
    try:
        raw = yf.download(INDEX_SYMBOL, period=period, interval="1d", auto_adjust=True, progress=False)
        if raw is not None and not raw.empty:
            if isinstance(raw.columns, pd.MultiIndex):
                raw.columns = raw.columns.get_level_values(0)
            idx = clean(raw)
    except Exception as e:
        print("endeks indirilemedi:", repr(e))
    return frames, idx


def week_start(today):
    """Listenin ait olduğu haftanın pazartesisi. Cumartesi/pazar günü üretilen liste GELECEK haftanındır."""
    wd = today.weekday()
    if wd >= 5:
        return today + pd.Timedelta(days=7 - wd)
    return today - pd.Timedelta(days=wd)


def control_avg(frames, start, min_tl):
    """Kontrol grubu: aynı haftada, takip listesindeki tüm likit hisselerin ortalama getirisi (%)."""
    rets = []
    for t, df in frames.items():
        try:
            before, w = df[df.index < start], df[df.index >= start]
            if before.empty or w.empty:
                continue
            if (before["Close"] * before["Volume"]).iloc[-20:].mean() < min_tl:
                continue
            rets.append((float(w["Close"].iloc[-1]) / float(before["Close"].iloc[-1]) - 1) * 100)
        except Exception:
            continue
    return (sum(rets) / len(rets), len(rets)) if rets else (None, 0)


# ---------- puanlama ----------
def score_stock(df, idx_ret20):
    """(puan, nedenler, bilgi) döner; likit değilse veya veri azsa None."""
    if len(df) < 60:
        return None
    close, vol = df["Close"], df["Volume"]
    if (close * vol).iloc[-20:].mean() < MIN_AVG_TL_VOLUME:
        return None
    last = float(close.iloc[-1])
    e20 = close.ewm(span=20, adjust=False).mean()
    e50 = close.ewm(span=50, adjust=False).mean()
    r14 = float(rsi(close).iloc[-1])
    r5 = (last / float(close.iloc[-6]) - 1) * 100
    r20 = (last / float(close.iloc[-21]) - 1) * 100
    v5, v20 = float(vol.iloc[-5:].mean()), float(vol.iloc[-20:].mean())
    vr = v5 / v20 if v20 else 0
    hi20 = float(df["High"].iloc[-20:].max())
    a = float(atr(df).iloc[-1])
    day1 = (last / float(close.iloc[-2]) - 1) * 100

    score, why = 0, []
    if last > e20.iloc[-1]:
        score += 10
        why.append("fiyat 20 günlük ortalamanın üstünde")
    if e20.iloc[-1] > e50.iloc[-1]:
        score += 10
        why.append("kısa vadeli ortalama uzun vadelinin üstünde (yükseliş trendi)")
    if e50.iloc[-1] > e50.iloc[-6]:
        score += 5
    if r20 >= 3:
        score += 10
        why.append(f"son 20 günde %{r20:+.1f}")
    elif r20 > 0:
        score += 5
    if 0.5 <= r5 <= 12:
        score += 10
        why.append(f"son 5 günde %{r5:+.1f} (ivme var, aşırı değil)")
    if 50 <= r14 <= 68:
        score += 15
        why.append(f"RSI {r14:.0f} (güçlü ama şişmemiş)")
    elif 45 <= r14 < 50 or 68 < r14 <= 75:
        score += 7
    if vr >= 1.3:
        score += 15
        why.append(f"son 5 gün hacmi normalin {vr:.1f} katı")
    elif vr >= 1.1:
        score += 8
    if last >= 0.97 * hi20:
        score += 15
        why.append("20 günlük zirveye çok yakın")
    elif last >= 0.93 * hi20:
        score += 7
    if idx_ret20 is None:
        score += 5
    elif r20 - idx_ret20 > 0:
        score += 10
        why.append(f"endeksten güçlü (endeks son 20 gün %{idx_ret20:+.1f})")
    # cezalar
    if last > e20.iloc[-1] * 1.12:
        score -= 15
        why.append("DİKKAT: 20 günlük ortalamadan çok uzaklaşmış")
    if a / last * 100 > 7:
        score -= 10
        why.append("DİKKAT: çok oynak")
    if day1 > 8:
        score -= 10
        why.append("DİKKAT: son gün çok sert yükselmiş, kovalamak riskli")

    stop = last - STOP_ATR * a
    target = last + TARGET_ATR * a
    return max(score, 0), why, {"close": last, "stop": stop, "target": target}


# ---------- kayıt ----------
def read_csv(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_replace_week(path, fields, week, new_rows):
    rows = [r for r in read_csv(path) if r.get("week") != week]
    rows.extend(new_rows)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        w.writerows(rows)


# ---------- pazar: liste (4 haftalık sepet) ----------
HOLD_WEEKS = 4      # geriye dönük test: puanı >= 60 olan TÜM hisseler 4 hafta tutulunca ortalamayı geçmiş (zayıf kanıt)
SHOW = 10


def run_list():
    frames, idx = load("1y")
    today = pd.Timestamp(now_tr().date())
    idx_ret20, regime = None, "Endeks verisi alınamadı."
    if idx is not None:
        ic = idx[idx.index < today]["Close"]
        if len(ic) > 25:
            idx_ret20 = (float(ic.iloc[-1]) / float(ic.iloc[-21]) - 1) * 100
            if ic.iloc[-1] > ic.ewm(span=20, adjust=False).mean().iloc[-1]:
                regime = "BIST 100 genel olarak yükseliş eğiliminde."
            else:
                regime = "⚠️ BIST 100 20 günlük ortalamasının altında, piyasa zayıf."
    scored = []
    for t, df in frames.items():
        df = df[df.index < today]
        try:
            res = score_stock(df, idx_ret20)
        except Exception as e:
            print("puanlama hatası", t, repr(e))
            continue
        if res and res[0] >= MIN_SCORE:
            scored.append((res[0], t, res[1], res[2]))
    scored.sort(key=lambda x: -x[0])
    wk = str(week_start(today).date())
    rows = [{"week": wk, "sym": t, "ref_close": f"{info['close']:.4f}", "stop": f"{info['stop']:.4f}",
             "target": f"{info['target']:.4f}", "score": sc, "reasons": "; ".join(why)} for sc, t, why, info in scored]
    write_replace_week(LIST_FILE, LIST_FIELDS, wk, rows)
    head = f"📅 4 haftalık sepet ({wk} haftası)\n{regime}\n"
    if not scored:
        send(head + "\nBu hafta puanı 60'ı geçen hisse yok. Yatırım tavsiyesi değildir.")
        return
    lines = [f"{i}) {t} - puan {sc} | {info['close']:.2f} TL" for i, (sc, t, _, info) in enumerate(scored[:SHOW], 1)]
    send(head + f"\nPuanı 60 ve üstü {len(scored)} hisse var. En yüksek {min(SHOW, len(scored))}:\n" + "\n".join(lines)
         + f"\n\nNasıl kullanılır: geçmiş testte işe yarayan tek şey, bu listedeki hisseleri 4 HAFTA tutmaktı "
           "(ortalamayı ayda ~%1,4 geçti; zayıf kanıt). Tam liste ve karne sitede. Sonuç 4 hafta sonra cuma karnesinde."
           "\nYatırım tavsiyesi değildir.")


# ---------- cuma: karne ----------
def basket_return(frames, syms_ref, start, end):
    rets = {}
    for t, ref in syms_ref:
        df = frames.get(t)
        if df is None:
            continue
        w = df[(df.index >= start) & (df.index < end)]
        if w.empty:
            continue
        rets[t] = (float(w["Close"].iloc[-1]) / ref - 1) * 100
    return rets


def control_return(frames, start, end):
    rets = []
    for df in frames.values():
        before, w = df[df.index < start], df[(df.index >= start) & (df.index < end)]
        if before.empty or w.empty or (before["Close"] * before["Volume"]).iloc[-20:].mean() < MIN_AVG_TL_VOLUME:
            continue
        rets.append((float(w["Close"].iloc[-1]) / float(before["Close"].iloc[-1]) - 1) * 100)
    return (sum(rets) / len(rets), len(rets)) if rets else (None, 0)


def index_return(idx, start, end):
    if idx is None:
        return None
    b, c = idx[idx.index < start]["Close"], idx[(idx.index >= start) & (idx.index < end)]["Close"]
    return (float(c.iloc[-1]) / float(b.iloc[-1]) - 1) * 100 if len(b) and len(c) else None


def run_report():
    lists = read_csv(LIST_FILE)
    weeks = sorted({r["week"] for r in lists if r.get("sym")})
    if not weeks:
        send("📊 Henüz kayıtlı sepet yok. İlk sepet pazar 20:00'de oluşur.")
        return
    frames, idx = load("6mo")
    today = pd.Timestamp(now_tr().date())
    this_week = week_start(today) if today.weekday() < 5 else week_start(today) - pd.Timedelta(days=7)
    msg = ["📊 Sepet karnesi (" + f"{today:%d.%m.%Y})", ""]
    done_wk = str((this_week - pd.Timedelta(weeks=HOLD_WEEKS - 1)).date())
    # 1) 4 haftası dolan sepet: kesin sonuç
    picks = [r for r in lists if r["week"] == done_wk and r.get("sym")]
    if picks:
        start, end = pd.Timestamp(done_wk), today + pd.Timedelta(days=1)
        rets = basket_return(frames, [(p["sym"], float(p["ref_close"])) for p in picks], start, end)
        ctrl, ctrl_n = control_return(frames, start, end)
        ir = index_return(idx, start, end)
        if rets:
            avg = sum(rets.values()) / len(rets)
            top = [p["sym"] for p in sorted(picks, key=lambda p: -float(p["score"]))[:SHOW] if p["sym"] in rets]
            avg10 = sum(rets[t] for t in top) / len(top) if top else None
            write_replace_week(RESULT_FILE, RESULT_FIELDS, done_wk, [
                {"week": done_wk, "sym": t, "ret_ref": f"{r:.2f}", "ret_open": "", "max_up": "", "max_down": "",
                 "outcome": "4 hafta"} for t, r in rets.items()])
            write_replace_week(CONTROL_FILE, CONTROL_FIELDS, done_wk, [{
                "week": done_wk, "ctrl_avg": "" if ctrl is None else f"{ctrl:.2f}", "ctrl_n": ctrl_n,
                "idx_ret": "" if ir is None else f"{ir:.2f}"}])
            msg += [f"✅ {done_wk} sepeti 4 haftayı doldurdu ({len(rets)} hisse):",
                    f"Sepet ortalaması %{avg:+.1f}" + (f" | en yüksek puanlı {len(top)}: %{avg10:+.1f}" if avg10 is not None else ""),
                    (f"Tüm likit hisseler (kontrol): %{ctrl:+.1f}" if ctrl is not None else "")
                    + (f" | BIST 100: %{ir:+.1f}" if ir is not None else ""),
                    ("👉 Sepet kontrolü GEÇTİ." if ctrl is not None and avg > ctrl else "👉 Sepet kontrolü geçemedi."), ""]
    # 2) devam eden sepetler: ara durum
    for wk in [w for w in weeks if done_wk < w <= str(this_week.date())]:
        picks = [r for r in lists if r["week"] == wk and r.get("sym")]
        start = pd.Timestamp(wk)
        rets = basket_return(frames, [(p["sym"], float(p["ref_close"])) for p in picks], start, today + pd.Timedelta(days=1))
        ctrl, _ = control_return(frames, start, today + pd.Timedelta(days=1))
        if rets:
            n_w = (this_week - start).days // 7 + 1
            msg.append(f"⏳ {wk} sepeti ({n_w}/{HOLD_WEEKS}. hafta, {len(rets)} hisse): %{sum(rets.values()) / len(rets):+.1f}"
                       + (f" | kontrol %{ctrl:+.1f}" if ctrl is not None else ""))
    allr = read_csv(RESULT_FILE)
    ctrls = {r["week"]: r for r in read_csv(CONTROL_FILE)}
    per = {}
    for r in allr:
        if r.get("outcome") == "4 hafta":
            per.setdefault(r["week"], []).append(float(r["ret_ref"]))
    if per:
        beat = sum(1 for w, v in per.items() if ctrls.get(w, {}).get("ctrl_avg") and sum(v) / len(v) > float(ctrls[w]["ctrl_avg"]))
        msg += ["", f"Şimdiye kadar {len(per)} sepet tamamlandı; kontrolü geçen: {beat}/{len(per)}."]
        if len(per) < 8:
            msg.append("Not: 8 sepetten az veriyle sonuç rastlantı olabilir.")
    msg.append("\nYatırım tavsiyesi değildir.")
    send("\n".join(m for m in msg if m is not None))


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "otomatik"
    if mode == "otomatik":
        mode = "liste" if now_tr().weekday() >= 5 else "karne"      # cumartesi/pazar: yeni liste, diğer günler: karne
    try:
        run_list() if mode == "liste" else run_report()
    except Exception as e:
        print("HATA:", repr(e))
        try:
            send(f"⚠️ Haftalık takip hata verdi: {type(e).__name__}: {e}")
        except Exception:
            pass
        raise


if __name__ == "__main__":
    main()
