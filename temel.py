"""💎 Temel / değer karnesi (Buffett–Graham videosundan): her hisse için bilanço ve gelir tablosundan
  - NCAV (net cari varlık değeri, Graham "net-net"): dönen varlıklar − TÜM yükümlülükler; hisse başına NCAV
  - net-net oranı = fiyat / hisse başı NCAV  (≤ 0,67 → %33 güvenlik marjıyla tasfiye değerinin altında)
  - PD/DD, F/K, özsermaye (+/−), borç/özsermaye
  - nakit akışı: son 4 çeyrek faaliyet nakit akışı toplamı (+) ve kaç çeyrekte pozitif (tutarlılık)
  - kâr ve satış büyümesi (son 4 çeyrek, önceki 4 çeyreğe göre)
  - değer puanı (0–100) ve kısa gerekçe
Kaynak: Yahoo (yfinance) çeyreklik tablolar; eksik olan hisse atlanır. Haftalık (cumartesi) çalışır → docs/temel.json.
Kısa vadeli işlemde işe yarayıp yaramadığı değişken karnesinde 1 ay ölçülür. Yatırım tavsiyesi değildir."""
import json
import math
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta

import yfinance as yf

TZ = timezone(timedelta(hours=3))


def al(df, *adlar):
    """Çeyreklik tablodan satır değerleri (en yeni önce)."""
    if df is None or getattr(df, "empty", True):
        return []
    for a in adlar:
        if a in df.index:
            return [float(x) for x in df.loc[a].values if x == x]
    return []


def tek(sym, fiyat):
    for deneme in range(2):
        try:
            t = yf.Ticker(sym + ".IS")
            bs, inc, cf = t.quarterly_balance_sheet, t.quarterly_income_stmt, t.quarterly_cashflow
            try:
                adet = t.fast_info.get("shares") or None
            except Exception:
                adet = None
            try:
                sektor = (t.info or {}).get("sector") or ""
            except Exception:
                sektor = ""
            break
        except Exception:
            time.sleep(2)
    else:
        return None
    sektor = locals().get("sektor", "")
    da = al(bs, "Current Assets")
    yk = al(bs, "Total Liabilities Net Minority Interest", "Total Liabilities")
    oz = al(bs, "Stockholders Equity", "Common Stock Equity", "Total Equity Gross Minority Interest")
    borc = al(bs, "Total Debt")
    if not adet:
        adet_l = al(bs, "Share Issued", "Ordinary Shares Number")
        adet = adet_l[0] if adet_l else None
    if not (da and yk and oz and adet):
        return None
    ncav = da[0] - yk[0]
    r = {"s": sym, "p": fiyat, "ncav_hb": round(ncav / adet, 3), "ozsermaye_mn": round(oz[0] / 1e6, 1), "pd_mn": round(fiyat * adet / 1e6, 1)}
    # finans/gayrimenkul (banka, aracı kurum, yatırım ortaklığı, GYO, holding): bilanço yapısı farklı, net-net anlamsız
    fin = sektor in ("Financial Services", "Real Estate") or sym.endswith(("GYO", "YO")) or sym in ("GLRYH", "DERHL", "A1CAP", "INFO", "OSMEN", "OYYAT", "GEDIK")
    r["sektor"] = sektor or None
    r["finans"] = fin
    r["netnet"] = round(fiyat / r["ncav_hb"], 2) if r["ncav_hb"] > 0 and not fin else None     # ≤0,67: Graham'ın %33 güvenlik marjı
    r["pddd"] = round(fiyat * adet / oz[0], 2) if oz[0] > 0 else None
    r["dd_hb"] = round(oz[0] / adet, 3) if oz[0] > 0 else None          # hisse başına defter değeri
    r["borc_oz"] = round(borc[0] / oz[0], 2) if borc and oz[0] > 0 else None
    nk = al(inc, "Net Income", "Net Income Common Stockholders")
    sat = al(inc, "Total Revenue", "Operating Revenue")
    if len(nk) >= 4:
        n4 = sum(nk[:4])
        r["fk"] = round(fiyat * adet / n4, 1) if n4 > 0 else None
        r["kar_4c_mn"] = round(n4 / 1e6, 1)
        if len(nk) >= 8 and sum(nk[4:8]) > 0:
            r["kar_buyume_%"] = round((n4 / sum(nk[4:8]) - 1) * 100, 1)
    if len(sat) >= 8 and sum(sat[4:8]) > 0:
        r["satis_buyume_%"] = round((sum(sat[:4]) / sum(sat[4:8]) - 1) * 100, 1)
    elif len(sat) >= 5 and sat[4] > 0:
        r["satis_buyume_%"] = round((sat[0] / sat[4] - 1) * 100, 1)          # yıllık çeyrek kıyası
    fn = al(cf, "Operating Cash Flow", "Cash Flow From Continuing Operating Activities")
    if fn:
        r["nakit_4c_mn"] = round(sum(fn[:4]) / 1e6, 1)
        r["nakit_pozitif_ceyrek"] = sum(1 for x in fn[:4] if x > 0)
        r["nakit_ceyrek_n"] = min(4, len(fn))
    # değer puanı (videodaki ölçütler): güvenlik marjı, ucuzluk, sağlam bilanço, tutarlı nakit, büyüme
    p, why = 0, []
    if r["netnet"] is not None and r["netnet"] <= 0.67:
        p += 30; why.append(f"NET-NET: fiyat tasfiye değerinin %{r['netnet'] * 100:.0f}'i (≥%33 güvenlik marjı)")
    elif r["netnet"] is not None and r["netnet"] <= 1:
        p += 15; why.append(f"fiyat tasfiye değerinin altında (%{r['netnet'] * 100:.0f})")
    if r["pddd"] is not None and r["pddd"] <= 1:
        p += 15; why.append(f"PD/DD {r['pddd']}")
    elif r["pddd"] is not None and r["pddd"] <= 2:
        p += 7
    if r.get("fk") and r["fk"] <= 10:
        p += 15; why.append(f"F/K {r['fk']}")
    elif r.get("fk") and r["fk"] <= 20:
        p += 7
    if r.get("nakit_ceyrek_n") and r["nakit_pozitif_ceyrek"] == r["nakit_ceyrek_n"] and r["nakit_ceyrek_n"] >= 3:
        p += 15; why.append("nakit akışı tutarlı pozitif")
    elif r.get("nakit_4c_mn", 0) < 0:
        p -= 10; why.append("nakit akışı negatif")
    if r["borc_oz"] is not None and r["borc_oz"] <= 0.5:
        p += 10; why.append("borç düşük")
    elif r["borc_oz"] is not None and r["borc_oz"] >= 2:
        p -= 10; why.append(f"borç yüksek ({r['borc_oz']}× özsermaye)")
    if oz[0] <= 0:
        p -= 30; why.append("özsermaye negatif")
    if (r.get("kar_buyume_%") or 0) > 0 and (r.get("satis_buyume_%") or 0) > 0:
        p += 15; why.append("kâr ve satış büyüyor")
    elif (r.get("satis_buyume_%") or 0) < -15:
        p -= 5; why.append(f"satışlar %{r['satis_buyume_%']:.0f}")
    r["deger_puan"] = max(0, min(100, p))
    r["neden"] = why[:4]
    return r


def main():
    data = json.load(open("docs/data.json", encoding="utf-8"))
    hisse = [(x["s"], x["p"]) for x in data["stocks"] if x.get("p")]
    out = []
    with ThreadPoolExecutor(8) as ex:
        for i, r in enumerate(ex.map(lambda z: tek(*z), hisse)):
            if r:
                out.append(r)
            if i % 50 == 0:
                print(i, len(out))
    # ikinci tur: Yahoo hız sınırına takılanları yavaşça yeniden dene
    eksik = [z for z in hisse if z[0] not in {r["s"] for r in out}]
    print("ikinci tur:", len(eksik))
    with ThreadPoolExecutor(2) as ex:
        for r in ex.map(lambda z: (time.sleep(0.5), tek(*z))[1], eksik):
            if r:
                out.append(r)
    out.sort(key=lambda z: -z["deger_puan"])
    js = {"zaman": datetime.now(TZ).isoformat(timespec="minutes"), "referans_gun": data.get("referans_gun"), "n": len(out),
          "netnet_n": sum(1 for z in out if z.get("netnet") is not None and z["netnet"] <= 0.67), "hisseler": out}
    json.dump(js, open("docs/temel.json", "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print("temel:", len(out), "hisse;", js["netnet_n"], "net-net")
    for z in out[:15]:
        print(z["s"], z["deger_puan"], z.get("netnet"), z.get("pddd"), z.get("fk"), z["neden"])


if __name__ == "__main__":
    main()
