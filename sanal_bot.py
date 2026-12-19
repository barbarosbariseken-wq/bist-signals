"""Sanal işlem robotu: dört listeyi gerçek para olmadan, aynı kurallarla dener ve hangisinin daha tutarlı olduğunu ölçer.
Stratejiler: Al adayları, Tavan serileri (2+ gün), Yükselişe geçenler, Dipten kalkış + KONTROL (her gün rastgele 5 likit hisse).
Kurallar (hepsine aynı):
  - Giriş: hisse listeye girdiği günün ERTESİ GÜNÜ açılıştan (açılış tavandaysa alınamaz, atlanır; testte kapanıştan alım tavan listesini olduğundan iyi gösterdi). Strateji başına günde en fazla 5 yeni işlem (en likitler),
    her işlem 10.000 TL. Aynı hisseye 5 işlem günü içinde yeniden girilmez; açık pozisyon varken girilmez.
  - Stop: girişin 2×ATR altı (en az %3, en fazla %10), sonra kademeli (izleyen) stop: yalnızca yukarı. Hedef yok. Süre: 10 işlem günü.
  - Çıkış günlük kapanışlara bakılarak yapılır (stop/hedef/süre). Her işlemden %0,4 alış-satış masrafı düşülür.
Modlar:
  python sanal_bot.py            -> CANLI: docs/data.json'u okuyup bugünü işler, docs/sanal.json'a yazar
  python sanal_bot.py gecmis 125 -> GEÇMİŞ: son N işlem gününü aynı kurallarla yeniden oynatır, docs/sanal_gecmis.json
Bu bir simülasyondur; gerçek dolum fiyatları, kayma ve kuyruklar hesaba katılmaz. Yatırım tavsiyesi değildir."""
import copy
import hashlib
import json
import math
import os
import random
import sys

STRATS = {"al": "Al adayları", "tavan": "Tavan serileri", "trader": "Trader", "tir": "Yükselişe geçenler", "kalkis": "Dipten kalkış",
          "rastgele": "Kontrol: rastgele 5 hisse"}
PIYASA = os.environ.get("SB_PIYASA", "0") == "1"   # piyasa filtresi: BIST 100 50 günlük ortalamasının altındayken yeni alım yok
GIRIS = os.environ.get("SB_GIRIS", "acilis")     # "kapanis": sinyal günü kapanıştan · "acilis": ertesi gün açılıştan (açılış tavandaysa alınamaz, atlanır)
CIKIS = os.environ.get("SB_CIKIS", "gunluk")       # "gunluk" (varsayılan): açılışa göre gün stopu + kademeli stop · "iz": sadece kapanışta kademeli stop · "2R": sabit hedef
SIZE = 10_000.0
COST = 0.4
MAX_NEW = 5
HOLD_DAYS = int(os.environ.get("SB_HOLD", "10"))   # süre testi (25.06-18.12): 10 gün her listede 15 ve 20 günden iyi
COOLDOWN = 5
LIVE_FILE = os.path.join("docs", "sanal.json")
PAST_FILE = os.path.join("docs", "sanal_gecmis.json")


def new_state(day):
    return {"basla": day, "son_gun": None, "gun_sayisi": 0, "s": {k: {"open": [], "closed": [], "last_entry": {}} for k in STRATS}}


def fill_state(state):
    for k in STRATS:                                   # sonradan eklenen stratejiler (örn. Trader)
        state["s"].setdefault(k, {"open": [], "closed": [], "last_entry": {}})
    return state


RULE = os.environ.get("SB_RULE", "stop")       # "stop" (varsayılan) ya da "tut" (stop/hedef yok, 20 gün tut)


def stop_target(entry, atrp):
    if RULE == "tut":
        return 0.0, 1e12
    pct = min(10.0, max(3.0, 2 * (atrp or 3.0)))
    stop = entry * (1 - pct / 100)
    if CIKIS in ("iz", "gunluk", "gunluk0", "gunluk_k", "gunluk_t"):
        return round(stop, 4), 1e12
    return round(stop, 4), round(entry + 2 * (entry - stop), 4)


def step(state, day, day_idx, members, quotes, liquid, market_ok=True):
    """Bir işlem gününü işler. members: {strateji: [sembol,...]} (likitliğe göre sıralı), quotes: {sembol: (kapanış, atr%)},
    liquid: rastgele kontrol için likit semboller."""
    for key, st in state["s"].items():
        if GIRIS == "acilis":                          # dünkü sinyaller: bugünün açılışından al
            for pnd in st.pop("bekleyen", []):
                q = quotes.get(pnd["s"])
                if not q or len(q) < 4 or not q[2]:
                    continue
                o, prev = q[2], q[3]
                if prev and o >= prev * 1.095:          # açılış da tavanda: satıcı yok, alınamadı
                    st["kacan"] = st.get("kacan", 0) + 1
                    continue
                stop, tgt = stop_target(o, pnd["atrp"])
                st["open"].append({"s": pnd["s"], "g": day, "giris": round(o, 4), "stop": stop, "hedef": tgt, "gun": 0, "son": o, "atrp": pnd["atrp"]})
        still = []
        for pos in st["open"]:
            q = quotes.get(pos["s"])
            if not q:
                still.append(pos)
                continue
            c = q[0]
            pos["gun"] += 1
            pos["son"] = c
            if CIKIS.startswith("gunluk") and len(q) >= 6 and q[2] and q[4] and pos.get("g") != day:
                # günlük stop: her sabah açılışa göre o günün seviyesi; kârdan uzaklaştıkça daha geniş pay (gunluk),
                # ya da sabit pay (gunluk0). Kademeli stopun (dünkü kapanışlara göre) altına asla inmez.
                op, lo = q[2], q[4]
                a = pos.get("atrp") or 3.0
                kar = max(0.0, (op / pos["giris"] - 1) * 100)
                room = a + (0.5 * kar if CIKIS == "gunluk" else 0.0)
                level = max(pos["stop"], op * (1 - room / 100))
                if CIKIS == "gunluk_k":                # dökme koruması 1: fitil sayılmaz, sadece KAPANIŞ seviyenin altındaysa çık
                    px = c if c <= level else None
                elif CIKIS == "gunluk_t":              # dökme koruması 2: iki kademe. Sert çizgi (seviyenin 0,5xATR altı) gün içinde
                    hard = level * (1 - 0.5 * a / 100) # delinirse hemen çık; yumuşak çizgi (seviye) sadece kapanışta geçerli
                    px = op if op <= hard else hard if lo <= hard else c if c <= level else None
                else:
                    px = op if op <= level else level if lo <= level else None
                if px is not None:
                    net = (px / pos["giris"] - 1) * 100 - COST
                    st["closed"].append({"s": pos["s"], "g": pos["g"], "c": day, "giris": pos["giris"], "cikis": round(px, 4),
                                         "gun": pos["gun"], "net": round(net, 2), "tl": round(SIZE * net / 100, 0), "neden": "stop"})
                    continue
            if CIKIS in ("iz", "gunluk", "gunluk0"):                          # sitedeki kademeli stop: yalnızca yukarı
                pk = pos["peak"] = max(pos.get("peak", pos["giris"]), c)
                a = pos.get("atrp") or 3.0
                ns = pk * (1 - max(1.5 * a, 4.0) / 100)
                if pk >= pos["giris"] * 1.03:
                    ns = max(ns, pos["giris"] * 1.005)
                if pk >= pos["giris"] * 1.08:
                    ns = max(ns, pos["giris"] + (pk - pos["giris"]) / 2)
                pos["stop"] = round(max(pos["stop"], ns), 4)
            why = "stop" if c <= pos["stop"] else "hedef" if c >= pos["hedef"] else "süre" if pos["gun"] >= HOLD_DAYS else None
            if why:
                net = (c / pos["giris"] - 1) * 100 - COST
                st["closed"].append({"s": pos["s"], "g": pos["g"], "c": day, "giris": pos["giris"], "cikis": round(c, 4),
                                     "gun": pos["gun"], "net": round(net, 2), "tl": round(SIZE * net / 100, 0), "neden": why})
            else:
                still.append(pos)
        st["open"] = still
        if key == "rastgele":
            rnd = random.Random(int(hashlib.md5(day.encode()).hexdigest()[:8], 16))
            cands = rnd.sample(liquid, min(MAX_NEW * 3, len(liquid))) if liquid else []
        else:
            cands = members.get(key, [])
        if PIYASA and not market_ok:
            continue                                   # piyasa düşüşte: yeni alım yok
        held = {p["s"] for p in st["open"]}
        n = 0
        for sym in cands:
            if n >= MAX_NEW:
                break
            if sym in held or day_idx - st["last_entry"].get(sym, -999) < COOLDOWN or sym not in quotes:
                continue
            c, atrp = quotes[sym][0], quotes[sym][1]
            if GIRIS == "acilis":
                st.setdefault("bekleyen", []).append({"s": sym, "atrp": atrp})
            else:
                stop, tgt = stop_target(c, atrp)
                st["open"].append({"s": sym, "g": day, "giris": round(c, 4), "stop": stop, "hedef": tgt, "gun": 0, "son": c, "atrp": atrp})
            st["last_entry"][sym] = day_idx
            n += 1
    state["son_gun"] = day
    state["gun_sayisi"] = day_idx + 1


def tstat(xs):
    n = len(xs)
    if n < 3:
        return None
    m = sum(xs) / n
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (n - 1))
    return round(m / (sd / math.sqrt(n)), 2) if sd else None


def summarize(state):
    out = {}
    for key, st in state["s"].items():
        cl = st["closed"]
        nets = [x["net"] for x in cl]
        months = {}
        for x in cl:
            months.setdefault(x["c"][:7], []).append(x["net"])
        mrows = {m: {"n": len(v), "ort": round(sum(v) / len(v), 2), "tl": round(sum(v) * SIZE / 100, 0)} for m, v in sorted(months.items())}
        unreal = sum(SIZE * ((p["son"] / p["giris"] - 1) * 100 - COST) / 100 for p in st["open"])
        out[key] = {
            "ad": STRATS[key], "n": len(cl),
            "isabet": round(100 * sum(1 for x in nets if x > 0) / len(nets), 1) if nets else None,
            "ort": round(sum(nets) / len(nets), 2) if nets else None,
            "toplam_tl": round(sum(x["tl"] for x in cl), 0), "t": tstat(nets),
            "ort_gun": round(sum(x["gun"] for x in cl) / len(cl), 1) if cl else None,
            "hedef": sum(1 for x in cl if x["neden"] == "hedef"), "stop": sum(1 for x in cl if x["neden"] == "stop"),
            "sure": sum(1 for x in cl if x["neden"] == "süre"),
            "en_iyi": max(nets) if nets else None, "en_kotu": min(nets) if nets else None,
            "acik": len(st["open"]), "acik_tl": round(unreal, 0), "kacan": st.get("kacan", 0),
            "ay": mrows, "artida_ay": sum(1 for v in mrows.values() if v["ort"] > 0), "ay_sayisi": len(mrows),
            "acik_liste": [{"s": p["s"], "g": p["g"], "giris": p["giris"], "son": round(p["son"], 4), "stop": p["stop"],
                            "hedef": p["hedef"], "gun": p["gun"], "kz": round((p["son"] / p["giris"] - 1) * 100 - COST, 2)}
                           for p in st["open"]],
            "son_kapanan": cl[-15:][::-1],
        }
    return out


def write(path, state, extra):
    body = {"basla": state["basla"], "son_gun": state["son_gun"], "gun_sayisi": state["gun_sayisi"], "kurallar": {
        "boyut": SIZE, "maliyet": COST, "gunde_en_cok": MAX_NEW, "sure": HOLD_DAYS, "piyasa_filtresi": PIYASA, "cikis": CIKIS, "giris": GIRIS}, "ozet": summarize(state)}
    body.update(extra)
    os.makedirs("docs", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(body, f, ensure_ascii=False, separators=(",", ":"))


# ---------- CANLI ----------
def run_live():
    with open(os.path.join("docs", "data.json"), encoding="utf-8") as f:
        d = json.load(f)
    day = d["referans_gun"]
    stocks = d["stocks"]
    raw = None
    if os.path.exists(LIVE_FILE):
        with open(LIVE_FILE, encoding="utf-8") as f:
            raw = json.load(f)
    state = raw.get("_state") if raw else None
    if state is None:
        state = new_state(day)
    if state["son_gun"] == day:                 # aynı gün yeniden çalıştı (veri düzeltmesi): günü baştan işle
        state = raw.get("_onceki") or new_state(day)
        state["basla"] = raw["_state"]["basla"]
    elif state["son_gun"] and state["son_gun"] > day:
        print("Veri eski, işlem yok.")
        return
    fill_state(state)
    before = copy.deepcopy(state)
    liq = sorted(stocks, key=lambda s: -(s.get("hacim") or 0))
    members = {
        "al": [s["s"] for s in liq if s.get("al")],
        "tavan": [s["s"] for s in liq if (s.get("tavan") or 0) >= 2],
        "tir": [s["s"] for s in liq if s.get("tir")],
        "kalkis": [s["s"] for s in liq if s.get("kalkis")],
        "trader": [s["s"] for s in liq if s.get("trader")],
    }
    quotes = {s["s"]: (s["p"], s.get("atrp"), s.get("o"), (s.get("spark") or [None, None])[-2], s.get("dl"), s.get("dh")) for s in stocks if s.get("p")}
    liquid = sorted(s["s"] for s in stocks if (s.get("hacim") or 0) >= 3)
    market_ok = ((d.get("piyasa") or {}).get("endeks") or {}).get("piyasa_ok", True)
    step(state, day, state["gun_sayisi"], members, quotes, liquid, market_ok)
    write(LIVE_FILE, state, {"_state": state, "_onceki": before, "mod": "canlı"})
    print(f"Canlı sanal işlem: {day} işlendi ({state['gun_sayisi']}. gün)")


# ---------- GEÇMİŞ ----------
def run_past(n_days=125, start=None, out_file=PAST_FILE):
    import pandas as pd
    from fiyat import all_bist
    from sinyal import SYMBOLS, atr, check_daily
    import yfinance as yf
    from haftalik import INDEX_SYMBOL
    from site_uret import TAVAN_NEAR, TRADER_MIN, base_breakout, clean, download_frames, trader_check, trend_class
    from tavan_serisi import analyze as tavan_analyze

    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "2y")
    days = sorted({d for df in frames.values() for d in df.index})
    days = [d for d in days if d >= pd.Timestamp(start)] if start else days[-n_days:]
    raw = yf.download(INDEX_SYMBOL, period="2y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    ix = clean(raw)["Close"].astype(float)
    ix_sma = ix.rolling(50).mean()
    state = new_state(str(days[0].date()))
    pos_of = {t: {d: i for i, d in enumerate(df.index)} for t, df in frames.items()}
    for di, day in enumerate(days):
        quotes, liq, mem = {}, [], {k: [] for k in ("al", "tavan", "tir", "kalkis", "trader")}
        ib = ix[ix.index <= day]
        idx_ret20 = (float(ib.iloc[-1]) / float(ib.iloc[-21]) - 1) * 100 if len(ib) > 21 else None
        market_ok = not (len(ib) > 50 and float(ib.iloc[-1]) < float(ix_sma[ix_sma.index <= day].iloc[-1]))
        for t, df in frames.items():
            i = pos_of[t].get(day)
            if i is None or i < 60:
                continue
            dd = df.iloc[max(0, i - 259):i + 1]
            c, v = dd["Close"].astype(float), dd["Volume"].astype(float)
            last = float(c.iloc[-1])
            avg_tl = float((c * v).iloc[-20:].mean())
            try:
                atrp = float(atr(dd).iloc[-1]) / last * 100
            except Exception:
                atrp = None
            op = float(dd["Open"].iloc[-1]) if "Open" in dd else None
            prev = float(c.iloc[-2]) if len(c) > 1 else None
            lo_ = float(dd["Low"].iloc[-1]) if "Low" in dd else None
            hi_ = float(dd["High"].iloc[-1]) if "High" in dd else None
            quotes[t] = (last, atrp, op, prev, lo_, hi_)
            liq.append((avg_tl, t))
            try:
                if check_daily(dd):
                    mem["al"].append((avg_tl, t))
            except Exception:
                pass
            try:
                if avg_tl >= 10_000_000:
                    tc = trader_check(dd, idx_ret20)
                    if tc and tc["n"] >= TRADER_MIN:
                        mem["trader"].append((avg_tl, t))
            except Exception:
                pass
            tv = tavan_analyze(c, near=TAVAN_NEAR)
            if tv and tv["streak"] >= 2:
                mem["tavan"].append((avg_tl, t))
            try:
                if trend_class(c, avg_tl)[0] == "yukselis":
                    mem["tir"].append((avg_tl, t))
                if base_breakout(c, v, avg_tl):
                    mem["kalkis"].append((avg_tl, t))
            except Exception:
                pass
        members = {k: [t for _, t in sorted(v, reverse=True)] for k, v in mem.items()}
        liquid = sorted(t for a, t in liq if a >= 3_000_000)
        step(state, str(day.date()), di, members, quotes, liquid, market_ok)
        if di % 10 == 0:
            print(day.date(), {k: len(v) for k, v in members.items()}, {k: len(s["closed"]) for k, s in state["s"].items()})
    write(out_file, state, {"mod": "geçmiş", "uretim": str(pd.Timestamp.now().date())})
    print(json.dumps({k: {x: v[x] for x in ("n", "isabet", "ort", "toplam_tl", "t", "artida_ay", "ay_sayisi")}
                      for k, v in summarize(state).items()}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "gecmis":
        arg = sys.argv[2] if len(sys.argv) > 2 else "125"
        if "-" in arg:        # tarih verildiyse: o günden bugüne (örn. 2026-10-15), ayrı dosyaya
            run_past(start=arg, out_file=os.path.join("docs", "sanal_" + arg + ("_tut" if RULE == "tut" else "") + (f"_g{HOLD_DAYS}" if HOLD_DAYS != 10 else "")
                     + ("_piyasa" if PIYASA else "") + ("" if CIKIS == "gunluk" else "_" + CIKIS) + ("_kapanis" if GIRIS == "kapanis" else "") + ".json"))
        else:
            run_past(int(arg))
    else:
        run_live()
