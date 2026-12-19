"""Telegram'a SADECE elindeki hisse (PORTFOY secret'ı) için, olay anında uyarı gönderir:
  🚨 ÇIK tetiklendi (geçilebilecek 5 hisseyle) · 💰 KÂR AL tetiklendi · ⚡ ani düşüş (gün içi -%5, -%8, gün tepesinden -%5).
Kararlar tut_karar.py'de (site paneliyle aynı kurallar). Aynı uyarı tekrar gönderilmez: durum değişince bir kez gelir.
Durum dosyası (uyari_durum.json) hisse adını açık yazmaz; SNAPSHOT_KEY ile anahtarlanmış özet tutar.
Kullanım: python tut_uyari.py aksam   (kapanış verisiyle)   |   python tut_uyari.py anlik  (seans içi gün içi fiyatla)"""
import copy
import hashlib
import hmac
import json
import os
import sys

from portfoy import parse_portfolio
from sinyal import now_tr, send
from tut_karar import karar

STATE = "uyari_durum.json"
KEY = (os.environ.get("SNAPSHOT_KEY") or "bist").encode()


def hk(*parts):
    return hmac.new(KEY, "|".join(parts).encode(), hashlib.sha256).hexdigest()[:20]


def load(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def tl(x):
    return f"{x:.2f}".replace(".", ",")


def main(mode):
    data = load(os.path.join("docs", "data.json"), None)
    if not data:
        print("data.json yok")
        return
    gi = load(os.path.join("docs", "gunici.json"), {}) if mode == "anlik" else {}
    live = bool(gi) and data.get("referans_gun", "") < gi.get("gun", "")
    by = {s["s"]: s for s in data["stocks"]}
    pf = parse_portfolio(os.environ.get("PORTFOY", ""))
    state = load(STATE, {})
    today = str(now_tr().date())
    msgs = []
    for h in pf:
        sym = h["sym"]
        base = by.get(sym)
        if not base:
            continue
        s = copy.deepcopy(base)
        g = (gi.get("hisseler") or {}).get(sym) if live else None
        if g:
            s["p"], s["d1"] = g["c"], g["chg"]
        k = karar(s, h["cost"], h["stop"], data["ayar"]["risk_min"], target=h.get("target"))
        key = hk(sym)
        prev = state.get(key, {})
        when = f"seans içi {g['son']}" if g else f"kapanış {data['referans_gun']}"
        pnl = f" | maliyete göre %{(s['p'] / h['cost'] - 1) * 100:+.1f}" if h["cost"] else ""
        head = f"{sym}: {s['p']:.2f} TL (gün %{s['d1']:+.1f}){pnl} · {when}"
        # 1) seviye değişimi: ÇIK / KÂR AL
        lvl = k["seviye"]
        if lvl in ("cik", "kar") and prev.get("lvl") != lvl:
            if lvl == "cik":
                body = [f"🚨 ÇIK: {head}"] + [f"• {x}" for x in k["cik"]]
            else:
                body = [f"💰 KÂR AL: {head}"] + [f"• {x}" for x in k["kar"]]
            body.append(f"Stop: {k['stop']:.2f} ({k['stop_neden']})")
            cands = [a for a in data.get("adaylar", []) if a["s"] != sym][:5]
            if cands:
                body.append("\n🔁 Geçebileceğin hisseler:")
                body += [f"{i}) {a['s']} {a['p']:.2f} TL · stop {a['stop']:.2f} · hedef {a['hedef']:.2f}" for i, a in enumerate(cands, 1)]
                body.append(f"Geçersen GitHub → PORTFOY'u güncelle (örn. {cands[0]['s']} {tl(cands[0]['p'])} ADET - -) ve sitede 'Buna geçtim'e bas.")
            if g:
                body.append("(Seans içi, ~15-20 dk gecikmeli fiyat; karar kapanışta kesinleşir.)")
            msgs.append("\n".join(body))
        prev["lvl"] = lvl if (g is None or lvl in ("cik", "kar")) else prev.get("lvl", lvl)
        # 2) ani düşüş (sadece seans içi)
        if g:
            day = prev.get("day")
            if day != today:
                prev["day"], prev["dus"] = today, []
            fired = prev.setdefault("dus", [])
            checks = []
            if g["chg"] <= -8:
                checks.append(("d8", f"⚡ {sym} sert düşüyor: gün içi %{g['chg']:.1f} ({g['c']:.2f} TL)"))
            elif g["chg"] <= -5:
                checks.append(("d5", f"⚡ {sym} bir anda düştü: gün içi %{g['chg']:.1f} ({g['c']:.2f} TL)"))
            if g.get("h") and (g["h"] - g["c"]) / g["h"] * 100 >= 5:
                checks.append(("t5", f"⚡ {sym} gün içi tepeden geri çekildi: {g['h']:.2f} → {g['c']:.2f} (%{(g['c'] / g['h'] - 1) * 100:.1f})"))
            for code, text in checks:
                if code not in fired:
                    fired.append(code)
                    msgs.append(text + f"\nStop: {k['stop']:.2f} · Durum: {({'cik': 'ÇIK', 'kar': 'KÂR AL', 'dikkat': 'DİKKAT', 'tut': 'TUT'})[lvl]}"
                                + "\n(~15-20 dk gecikmeli fiyat; aracı kurumundan kontrol et.)")
        state[key] = prev
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, separators=(",", ":"))
    if msgs:                                   # aynı anda oluşan uyarılar tek mesajda
        send("\n\n".join(msgs) + "\n\nYatırım tavsiyesi değildir.")
    print(f"{mode}: {len(pf)} hisse izlendi, {len(msgs)} uyarı gönderildi")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "aksam")
