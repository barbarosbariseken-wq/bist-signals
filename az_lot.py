"""🪙 Az lotlu ucuz hisseler: fiili dolaşımdaki pay sayısı az ve fiyatı düşük BIST hisseleri (TradingView tarayıcısı).
  • ucuz: fiyat ≤ FIYAT_MAX TL
  • az lot: fiili dolaşımdaki pay ≤ LOT_MAX adet (veri yoksa toplam pay)
  • işlem yapılabilir: son 30 günün ortalama günlük hacmi ≥ HACIM_MIN TL (yoksa ajan alıp satamaz)
Sıralama: fiili dolaşım değeri (pay × fiyat) en küçükten büyüğe. Bu hisseler en oynak ve manipülasyona en açık gruptur;
liste ajanların (🪙 az lot sepeti) ve kazanç laboratuvarının denemesi içindir, yatırım tavsiyesi değildir.
Çıktı: docs/az_lot.json. Bist-site iş akışında her akşam çalışır."""
import json
import os
from datetime import date

import requests

DOSYA = os.path.join("docs", "az_lot.json")
FIYAT_MAX = 20.0
LOT_MAX = 50_000_000
HACIM_MIN = 1_000_000
COLS = ["name", "close", "change", "float_shares_outstanding", "total_shares_outstanding", "market_cap_basic", "average_volume_30d_calc", "description"]


def main():
    body = {"filter": [{"left": "type", "operation": "equal", "right": "stock"}], "options": {"lang": "tr"}, "markets": ["turkey"],
            "columns": COLS, "sort": {"sortBy": "name", "sortOrder": "asc"}, "range": [0, 1500]}
    r = requests.post("https://scanner.tradingview.com/turkey/scan", json=body, timeout=30,
                      headers={"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"})
    r.raise_for_status()
    rows = r.json().get("data", [])
    tum, out = 0, []
    for it in rows:
        d = dict(zip(COLS, it.get("d") or []))
        p = d.get("close")
        if not p:
            continue
        tum += 1
        lot = d.get("float_shares_outstanding") or d.get("total_shares_outstanding")
        hacim = (d.get("average_volume_30d_calc") or 0) * p
        if lot is None or p > FIYAT_MAX or lot > LOT_MAX or hacim < HACIM_MIN:
            continue
        out.append({"s": d["name"], "ad": d.get("description"), "p": round(p, 4), "lot_mn": round(lot / 1e6, 2),
                    "fiili_deger_mn": round(lot * p / 1e6, 1), "hacim_mn": round(hacim / 1e6, 2),
                    "piyasa_degeri_mn": round((d.get("market_cap_basic") or 0) / 1e6, 0) or None,
                    "kaynak": "fiili dolaşım" if d.get("float_shares_outstanding") else "toplam pay"})
    out.sort(key=lambda x: x["fiili_deger_mn"])
    res = {"guncel": str(date.today()), "kural": {"fiyat_max": FIYAT_MAX, "lot_max_mn": LOT_MAX / 1e6, "hacim_min_mn": HACIM_MIN / 1e6},
           "taranan": tum, "n": len(out), "liste": out}
    json.dump(res, open(DOSYA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print(f"taranan {tum}, az lotlu ucuz {len(out)}")
    for x in out[:15]:
        print(x)


if __name__ == "__main__":
    main()
