"""Site taramasından sonra Telegram'a kişisel uyarı gönderir.
ÖNCELİK SIRASI:
  1) Portföydeki hisseler (PORTFOY secret'ı; herkese açık dosyalara YAZILMAZ): stop altına inme, risk puanının
     yükselmesi ('Uzak dur'), sert günlük düşüş, 5 günde sert kayıp. Sorun varsa mesajın en başında 🚨 ile gelir.
  2) 'Yükselişe geçenler' listesine YENİ giren hisseler (portföyde olmayanlar). Portföyde sorun varsa bunlar
     "alternatif" olarak sunulur, her biri için PORTFOY satırı hazır yazılır.
Cuma günleri sorun olmasa da portföy özeti gönderilir. Sorun ve yeni aday yoksa mesaj atılmaz.
Portföy değişikliğini (çıkış/giriş) teyit eden akış: PORTFOY secret'ını güncelle -> portfoy_kayit.py akşam
değişikliği defterde kaydeder ve Telegram'dan teyit eder. docs/data.json'u site_uret.py üretir.
Yatırım tavsiyesi değildir."""
import json
import os

from portfoy import parse_portfolio
from sinyal import now_tr, send

DATA_FILE = os.path.join("docs", "data.json")
MAX_NEW = 8
MAX_ALT_LINES = 3
DROP_DAY = -5.0
DROP_5D = -6.0


def held_report(h, s, risk_min):
    """(sorunlar listesi, durum satırı)."""
    flags = []
    stop = h["stop"] if h["stop"] is not None else (h["cost"] * 0.95 if h["cost"] else None)
    if stop is not None and s["p"] <= stop:
        flags.append(f"🛑 kapanış {s['p']:.2f} TL, stop seviyenin ({stop:.2f}) altında")
    if s["risk"]["score"] >= risk_min:
        flags.append(f"⚠️ risk puanı {s['risk']['score']} ('Uzak dur' listesinde): " + "; ".join(s["risk"]["why"][:2]))
    if s["d1"] is not None and s["d1"] <= DROP_DAY:
        flags.append(f"🔻 bugün sert düştü (%{s['d1']:.1f})")
    if s["dus"]:
        flags.append(f"📉 son 1,5 haftadır (8 işlem günü) düşüş trendi sürüyor (%{s['dus']['r8']:+.0f})")
    elif s["d5"] is not None and s["d5"] <= DROP_5D:
        flags.append(f"🔻 son 5 günde %{s['d5']:.1f}")
    pnl = ""
    if h["cost"]:
        pnl = f" | maliyete göre %{(s['p'] / h['cost'] - 1) * 100:+.1f}"
    trend = "yükselişte" if s["tir"] else "yatay" if s["yatay"] else "düşüşte" if s["dus"] else "belirsiz"
    status = f"{h['sym']} [{trend}]: {s['p']:.2f} TL (gün %{s['d1']:+.1f}){pnl} | risk {s['risk']['score']}"
    return flags, status


def tl(x):
    return f"{x:.2f}".replace(".", ",")


def run():
    with open(DATA_FILE, encoding="utf-8") as f:
        data = json.load(f)
    by = {s["s"]: s for s in data["stocks"]}
    risk_min = data["ayar"]["risk_min"]
    pf = parse_portfolio(os.environ.get("PORTFOY", ""))
    held = {h["sym"] for h in pf}
    friday = now_tr().weekday() == 4

    problems, statuses, missing = [], [], []
    for h in pf:
        s = by.get(h["sym"])
        if not s:
            missing.append(h["sym"])
            continue
        flags, status = held_report(h, s, risk_min)
        statuses.append(status + ("" if not flags else " ❗"))
        if flags:
            problems.append(f"💼 {h['sym']}: {s['p']:.2f} TL (gün %{s['d1']:+.1f})\n   " + "\n   ".join(flags))

    new = [s for s in data["stocks"] if s["tir"] and "tir" in (s.get("yeni") or []) and s["s"] not in held]
    new.sort(key=lambda s: -s["tir"]["score"])

    parts = []
    if problems:
        parts.append("🚨 PORTFÖYÜNDE DİKKAT\n" + "\n".join(problems))
    elif friday and statuses:
        parts.append("💼 Hafta sonu portföy özeti (sorun işareti yok)\n" + "\n".join(statuses))
    if new:
        title = ("🔁 Alternatif: 'Yükselişe geçenler' listesine yeni girenler" if problems
                 else "🧗 'Yükselişe geçenler' listesine yeni girenler")
        block = [title]
        for s in new[:MAX_NEW]:
            t = s["tir"]
            block.append(f"{s['s']}: {s['p']:.2f} TL | yükseliş puanı {t['score']} | 8 günde %{t['r8']:+.0f}, "
                         f"{t['up']}/8 gün yükseliş" + (" | ⚠️ bugün tavana yakın" if s["d1"] >= 9 else ""))
        if len(new) > MAX_NEW:
            block.append(f"… ve {len(new) - MAX_NEW} hisse daha (sitede)")
        parts.append("\n".join(block))
        howto = ["📝 Bir hisseye girdiysen (ve eskisinden çıktıysan) GitHub → Settings → Secrets → PORTFOY'u "
                 "güncelle: eski satırı sil, yenisini yaz (gerçek maliyet ve adedinle):"]
        for s in new[:MAX_ALT_LINES]:
            howto.append(f"   {s['s']} {tl(s['p'])} ADET - -")
        howto.append("Akşam 18:20'de portföy defteri değişikliği Telegram'dan teyit eder; bundan sonra o hisseyi "
                     "öncelikli izlerim.")
        parts.append("\n".join(howto))
    if missing:
        parts.append("ℹ️ Portföyde olup tarama listesinde bulunamayan: " + ", ".join(missing))
    if not parts or (missing and len(parts) == 1):
        print("Uyarı yok, mesaj gönderilmedi.")
        return
    head = f"🔔 BIST uyarısı ({now_tr():%d.%m.%Y}, son işlem günü {data['referans_gun']})"
    send(head + "\n\n" + "\n\n".join(parts)
         + "\n\nDetay ve nedenler siteden. Geçmiş fiyat desenlerine dayalı puanlamadır; yatırım tavsiyesi değildir.")


if __name__ == "__main__":
    run()
