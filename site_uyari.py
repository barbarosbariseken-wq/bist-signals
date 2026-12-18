"""Site taramasından sonra Telegram'a kişisel uyarı gönderir (sadece söylenecek bir şey varsa).
  1) Portföydeki hisseler için (PORTFOY secret'ı; herkese açık dosyalara YAZILMAZ): stop seviyesinin altına inme,
     risk puanının yükselmesi ('Uzak dur' listesine girme).
  2) 'SANFM gibi' tırmanış listesine YENİ giren hisseler (portföyde olmayanlar).
docs/data.json dosyasını okur (site_uret.py üretir). Yatırım tavsiyesi değildir."""
import json
import os

from portfoy import parse_portfolio
from sinyal import now_tr, send

DATA_FILE = os.path.join("docs", "data.json")
MAX_NEW = 8


def run():
    with open(DATA_FILE, encoding="utf-8") as f:
        data = json.load(f)
    by = {s["s"]: s for s in data["stocks"]}
    risk_min = data["ayar"]["risk_min"]
    pf = parse_portfolio(os.environ.get("PORTFOY", ""))
    held = {h["sym"] for h in pf}

    lines = []
    for h in pf:
        s = by.get(h["sym"])
        if not s:
            continue
        flags = []
        stop = h["stop"] if h["stop"] is not None else (h["cost"] * 0.95 if h["cost"] else None)
        if stop is not None and s["p"] <= stop:
            flags.append(f"🛑 kapanış {s['p']:.2f} TL, stop seviyenin ({stop:.2f}) altında")
        if s["risk"]["score"] >= risk_min:
            flags.append(f"⚠️ risk puanı {s['risk']['score']} ('Uzak dur' listesinde): " + "; ".join(s["risk"]["why"][:2]))
        if s["tir"] is None and s["d5"] is not None and s["d5"] <= -6:
            flags.append(f"🔻 son 5 günde %{s['d5']:.1f}, tırmanış deseni bozuldu")
        if flags:
            lines.append(f"💼 {h['sym']}: {s['p']:.2f} TL (gün %{s['d1']:+.1f})\n   " + "\n   ".join(flags))

    new = [s for s in data["stocks"] if s["tir"] and "tir" in (s.get("yeni") or []) and s["s"] not in held]
    new.sort(key=lambda s: -s["tir"]["score"])
    if new:
        block = ["🧗 'SANFM gibi' tırmanış listesine yeni girenler:"]
        for s in new[:MAX_NEW]:
            t = s["tir"]
            block.append(f"{s['s']}: {s['p']:.2f} TL | benzerlik {t['score']} | 10 günde %{t['r10']:+.0f}, {t['up']}/10 gün yükseliş"
                         + (" | ⚠️ bugün tavana yakın" if s["d1"] >= 9 else ""))
        if len(new) > MAX_NEW:
            block.append(f"… ve {len(new) - MAX_NEW} hisse daha (sitede)")
        lines.append("\n".join(block))

    if not lines:
        print("Uyarı yok, mesaj gönderilmedi.")
        return
    head = f"🔔 BIST uyarısı ({now_tr():%d.%m.%Y}, son işlem günü {data['referans_gun']})"
    send(head + "\n\n" + "\n\n".join(lines)
         + "\n\nDetay ve nedenler siteden. Geçmiş fiyat desenlerine dayalı puanlamadır; yatırım tavsiyesi değildir.")


if __name__ == "__main__":
    run()
