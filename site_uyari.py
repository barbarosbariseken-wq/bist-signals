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
from tut_karar import karar
from sinyal import now_tr, send

DATA_FILE = os.path.join("docs", "data.json")
MAX_NEW = 8
MAX_ALT_LINES = 3
DROP_DAY = -5.0
DROP_5D = -6.0


def held_report(h, s, risk_min):
    """(çıkış/dikkat satırları, durum satırı, seviye). Kurallar tut_karar.py'de (sitedeki panel ile aynı)."""
    k = karar(s, h["cost"], h["stop"], risk_min, target=h.get("target"))
    flags = [f"🔴 {x}" for x in k["cik"]] + [f"💰 {x}" for x in k["kar"]] + [f"🟡 {x}" for x in k["dikkat"]]
    pnl = f" | maliyete göre %{(s['p'] / h['cost'] - 1) * 100:+.1f}" if h["cost"] else ""
    lvl = {"cik": "ÇIK", "kar": "KÂR AL", "dikkat": "DİKKAT", "tut": "TUT"}[k["seviye"]]
    status = f"{h['sym']} [{lvl}]: {s['p']:.2f} TL (gün %{s['d1']:+.1f}){pnl}" + (
        f" | izleyen stop {k['izleyen_stop']:.2f}" if k["izleyen_stop"] else "")
    return flags, status, k["seviye"]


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

    problems, statuses, missing, exits = [], [], [], []
    for h in pf:
        s = by.get(h["sym"])
        if not s:
            missing.append(h["sym"])
            continue
        flags, status, lvl = held_report(h, s, risk_min)
        statuses.append(status)
        if lvl == "cik":
            exits.append(h["sym"])
            problems.append(f"🚨 {h['sym']}: ÇIKMAYI DÜŞÜN ({s['p']:.2f} TL)\n   " + "\n   ".join(flags))
        elif lvl == "kar":
            exits.append(h["sym"])
            problems.append(f"💰 {h['sym']}: KÂRI AL, DÜZELTME BEKLENİYOR ({s['p']:.2f} TL)\n   " + "\n   ".join(flags))
        elif lvl == "dikkat":
            problems.append(f"⚠️ {h['sym']}: DİKKAT ({s['p']:.2f} TL)\n   " + "\n   ".join(flags))

    cands = [a for a in data.get("adaylar", []) if a["s"] not in held][:5]
    new = cands if exits else []
    parts = []
    if problems:
        parts.append("\n\n".join(problems))
    elif friday and statuses:
        parts.append("💼 Hafta sonu portföy özeti (sorun işareti yok)\n" + "\n".join(statuses))
    if new:
        block = [f"🔁 {', '.join(exits)} yerine devam edebileceğimiz daha sakin 5 hisse (4 haftalık sepetten; riskli, çok oynak ve uzamış olanlar elendi):"]
        for i, a in enumerate(new, 1):
            block.append(f"{i}) {a['s']}: {a['p']:.2f} TL | puan {a['puan']} | örnek stop {a['stop']:.2f} · hedef {a['hedef']:.2f}"
                         + (f"\n   {a['why'][0]}" if a["why"] else ""))
        block.append("Geçtiysen: sitede 'Benim hissem' panelinde 'Buna geçtim'e bas ve GitHub → PORTFOY secret'ını güncelle "
                     f"(örn. {new[0]['s']} {tl(new[0]['p'])} ADET - -).")
        parts.append("\n".join(block))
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
