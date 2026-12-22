"""💰 Kazanç laboratuvarı: "işlem başına iyi" yetmez, PARA BÜYÜMELİ. Testi geçen tek seçim kuralını (💪 piyasadan güçlü gidenler)
gerçek bir portföy gibi çalıştırır ve farklı ayarlarını (kaç hisse, ne zaman satılır, stop, ne kadar risk) karşılaştırır.

Portföy simülasyonu (gerçekçi):
  • Her cuma kapanışında likit hisseler son L günde BIST 100'ü ne kadar geçtiğine göre sıralanır (50g ortalamanın üstündekiler).
  • Pazartesi AÇILIŞTAN ilk N alınır (tavanda açılırsa alınmaz), listeden düşen satılır. Masraf %0,2 alış + %0,2 satış.
  • Stop (varsa): gün içi en düşük stopa değerse stoptan (stopun altında açıldıysa açılıştan) satılır; boşalan yer cumaya kadar nakit.
  • Ağırlık: eşit (paranın tamamı N hisseye) — "risk severim" ayarı; ya da oynaklığa göre (sakin hisseye daha çok).
Ölçülenler: toplam getiri, yıllık getiri, en büyük düşüş (tepeden dibe), kazanan hafta %, BIST 100 ve tüm likit hisselerle kıyas.
DÜRÜSTLÜK: ayar ilk yarıda seçilir, ikinci yarıda (hiç görmediği dönemde) sınanır — "geçmişe uydurma" ayrı raporlanır.
Çıktı: docs/kazanc_lab.json. Kullanım: python kazanc_lab.py"""
import itertools
import json
import os

import numpy as np
import pandas as pd
import yfinance as yf

from fiyat import all_bist
from haftalik import INDEX_SYMBOL
from sinyal import MIN_AVG_TL_VOLUME, SYMBOLS
from site_uret import clean, download_frames

OUT = os.path.join("docs", "kazanc_lab.json")
MASRAF = 0.2


def hazirla(frames, idx):
    """Her hisse için hizalı tablolar: açılış, yüksek, düşük, kapanış, likidite, atr%, e50."""
    gunler = idx.index
    O, H, L, C, LIK, ATR, E50 = {}, {}, {}, {}, {}, {}, {}
    global ATILAN
    ATILAN = []
    for t, df in frames.items():
        if len(df) < 120:
            continue
        # veri temizliği: BIST'te günlük hareket ±%10 ile sınırlı. %11'i aşan gün = bölünme/bedelsiz düzeltmesi eksik ya da hatalı veri:
        # bu hisse hiç kullanılmaz (yoksa sahte +%100'ler getiriyi şişirir)
        if (df["Close"].astype(float).pct_change().abs() > 0.11).any() or (df["Open"].astype(float) / df["Close"].astype(float).shift() - 1).abs().max() > 0.11:
            ATILAN.append(t)
            continue
        df = df.reindex(gunler)
        c = df["Close"].astype(float)
        O[t], H[t], L[t], C[t] = df["Open"].astype(float), df["High"].astype(float), df["Low"].astype(float), c
        LIK[t] = (c * df["Volume"].astype(float)).rolling(20, min_periods=15).mean()
        tr = pd.concat([df["High"] - df["Low"], (df["High"] - c.shift()).abs(), (df["Low"] - c.shift()).abs()], axis=1).max(axis=1)
        ATR[t] = tr.rolling(14, min_periods=10).mean() / c * 100
        E50[t] = c.ewm(span=50, adjust=False).mean()
    f = lambda d: pd.DataFrame(d)
    return f(O), f(H), f(L), f(C), f(LIK), f(ATR), f(E50)


def simule(D, idx, N=5, L=60, stop_k=None, agirlik="esit", bas=None, son=None, filtre=False, evren=None):
    O, H, Lo, C, LIK, ATR, E50 = D
    gunler = C.index
    rel = C.pct_change(L) * 100 - (idx.pct_change(L) * 100).values[:, None]
    uygun = (C > E50) & (LIK >= MIN_AVG_TL_VOLUME)
    skor = rel.where(uygun)
    if evren is not None:
        skor = skor[[c for c in skor.columns if c in evren]]
    i0 = gunler.searchsorted(bas) if bas is not None else 260
    i1 = gunler.searchsorted(son) if son is not None else len(gunler) - 1
    nakit, poz, egri, haftalik = 1.0, {}, [], []
    hedef_liste = None
    for i in range(max(i0, L + 5), min(i1, len(gunler) - 1) + 1):
        d = gunler[i]
        # 1) pazartesi (cumadan sonraki ilk gün) açılış: yeniden dengele
        if hedef_liste is not None:
            for t in list(poz):
                if t not in hedef_liste:
                    px = O.at[d, t]
                    px = C.iat[i - 1, C.columns.get_loc(t)] if not px or np.isnan(px) else px
                    nakit += poz[t]["lot"] * px * (1 - MASRAF / 100)
                    del poz[t]
            deger = nakit + sum(p["lot"] * (C.iat[i - 1, C.columns.get_loc(t)]) for t, p in poz.items())
            yeni = [t for t in hedef_liste if t not in poz]
            if yeni:
                if agirlik == "esit":
                    w = {t: 1.0 / N for t in yeni}
                else:                                   # oynaklığa göre: atr küçükse pay büyük
                    inv = {t: 1.0 / max(0.5, ATR.iat[i - 1, ATR.columns.get_loc(t)] or 3) for t in hedef_liste}
                    s_ = sum(inv.values())
                    w = {t: inv[t] / s_ for t in yeni}
                for t in yeni:
                    px = O.at[d, t]
                    onceki = C.iat[i - 1, C.columns.get_loc(t)]
                    if not px or np.isnan(px) or px >= onceki * 1.095:      # tavanda açılış: alınamaz
                        continue
                    tutar = min(nakit, deger * w[t])
                    if tutar <= 0:
                        continue
                    lot = tutar / (px * (1 + MASRAF / 100))
                    nakit -= tutar
                    atr = ATR.iat[i - 1, ATR.columns.get_loc(t)] or 3
                    st = px * (1 - min(10, max(3, stop_k * atr)) / 100) if stop_k else None
                    poz[t] = {"lot": lot, "giris": px, "stop": st, "peak": px}
            hedef_liste = None
        # 2) gün içi stop
        if stop_k:
            for t in list(poz):
                p = poz[t]
                lo, op = Lo.at[d, t], O.at[d, t]
                if p["stop"] and lo == lo and lo <= p["stop"]:
                    px = min(p["stop"], op) if op == op else p["stop"]
                    nakit += p["lot"] * px * (1 - MASRAF / 100)
                    del poz[t]
                else:
                    c_ = C.at[d, t]
                    if c_ == c_ and c_ > p["peak"]:
                        p["peak"] = c_
                        atr = ATR.at[d, t] or 3
                        p["stop"] = max(p["stop"], c_ * (1 - min(10, max(3, stop_k * atr)) / 100))   # izleyen stop, sadece yukarı
        deger = nakit + sum(p["lot"] * (C.at[d, t] if C.at[d, t] == C.at[d, t] else p["giris"]) for t, p in poz.items())
        egri.append((d, deger))
        # 3) cuma kapanışı: gelecek haftanın listesi
        if d.weekday() == 4 or (i + 1 < len(gunler) and gunler[i + 1].isocalendar()[1] != d.isocalendar()[1]):
            sk = skor.iloc[i].dropna().sort_values(ascending=False)
            hedef_liste = list(sk.index[:N])
            # 🛡 piyasa filtresi: BIST 100, 100 günlük ortalamasının altındaysa sepet boşaltılır (nakitte beklenir)
            if filtre and i >= 100 and idx.iloc[i] < idx.iloc[i - 99:i + 1].mean():
                hedef_liste = []
    if len(egri) < 20:
        return None
    e = pd.Series([v for _, v in egri], index=[d for d, _ in egri])
    hf = e.resample("W-FRI").last().pct_change().dropna()
    tepe = e.cummax()
    yil = len(e) / 250
    return {"toplam_%": round((e.iloc[-1] - 1) * 100, 1), "yillik_%": round((e.iloc[-1] ** (1 / yil) - 1) * 100, 1) if yil > 0.2 else None,
            "max_dusus_%": round(float(((e / tepe) - 1).min()) * 100, 1), "kazanan_hafta_%": round(100 * float((hf > 0).mean()), 0),
            "hafta": int(len(hf)), "egri": [[str(d.date()), round(float(v), 4)] for d, v in e.iloc[::5].items()]}


def kiyas(D, idx, bas, son):
    C, LIK = D[3], D[4]
    sl = slice(C.index.searchsorted(bas), C.index.searchsorted(son) + 1)
    x = idx.iloc[sl]
    likit = C.iloc[sl].where(LIK.iloc[sl] >= MIN_AVG_TL_VOLUME)
    ort = (1 + likit.pct_change().mean(axis=1).fillna(0)).cumprod()
    return {"bist100_%": round((float(x.iloc[-1] / x.iloc[0]) - 1) * 100, 1), "tum_likit_%": round((float(ort.iloc[-1]) - 1) * 100, 1)}


def main():
    uni = all_bist()
    tickers = sorted(uni) if uni else [t[:-3] for t in SYMBOLS]
    frames = download_frames(tickers, "3y")
    raw = yf.download(INDEX_SYMBOL, period="3y", interval="1d", auto_adjust=True, progress=False)
    if isinstance(raw.columns, pd.MultiIndex):
        raw.columns = raw.columns.get_level_values(0)
    idx = clean(raw)["Close"].astype(float)
    D = hazirla(frames, idx)
    gunler = idx.index
    bas, son = gunler[260], gunler[-1]
    orta = gunler[(gunler.searchsorted(bas) + len(gunler) - 1) // 2]
    ayarlar = list(itertools.product([3, 5, 10], [20, 60, 120], [None, 2.0, 3.0], ["esit", "oynak"], [False, True]))
    sonuc = []
    for N, L, sk, ag, fl in ayarlar:
        r1 = simule(D, idx, N, L, sk, ag, bas, orta, fl)
        r2 = simule(D, idx, N, L, sk, ag, orta, son, fl)
        rt = simule(D, idx, N, L, sk, ag, bas, son, fl)
        if not (r1 and r2 and rt):
            continue
        sonuc.append({"N": N, "L": L, "stop": sk, "agirlik": ag, "filtre": fl, "ilk": {k: r1[k] for k in r1 if k != "egri"},
                      "ikinci": {k: r2[k] for k in r2 if k != "egri"}, "tum": {k: rt[k] for k in rt if k != "egri"}, "egri": rt["egri"]})
        print(N, L, sk, ag, fl, "ilk", r1["toplam_%"], "ikinci", r2["toplam_%"], "tüm", rt["toplam_%"], "düşüş", rt["max_dusus_%"])
    # 🪙 az lotlu ucuz hisseler evreni (docs/az_lot.json; bugünkü liste — geçmişe uygulanınca yaklaşık sonuç)
    try:
        AZ = {x["s"] for x in json.load(open(os.path.join("docs", "az_lot.json"), encoding="utf-8")).get("liste", [])}
    except Exception:
        AZ = set()
    az = []
    if AZ:
        for N, L, sk, ag, fl in itertools.product([3, 5], [20, 60, 120], [2.0, 3.0], ["esit"], [False, True]):
            r1 = simule(D, idx, N, L, sk, ag, bas, orta, fl, AZ)
            r2 = simule(D, idx, N, L, sk, ag, orta, son, fl, AZ)
            rt = simule(D, idx, N, L, sk, ag, bas, son, fl, AZ)
            if r1 and r2 and rt:
                az.append({"N": N, "L": L, "stop": sk, "agirlik": ag, "filtre": fl, "ilk": {k: r1[k] for k in r1 if k != "egri"},
                           "ikinci": {k: r2[k] for k in r2 if k != "egri"}, "tum": {k: rt[k] for k in rt if k != "egri"}})
                print("azlot", N, L, sk, fl, r1["toplam_%"], r2["toplam_%"], rt["max_dusus_%"])
    # 📋 benim listem (docs/benim_liste.json)
    try:
        LS = {x["s"] for x in json.load(open(os.path.join("docs", "benim_liste.json"), encoding="utf-8")).get("liste", [])}
    except Exception:
        LS = set()
    ls = []
    if LS:
        for N, L, sk, ag, fl in itertools.product([3, 5, 10], [20, 60, 120], [2.0, 3.0], ["esit"], [False, True]):
            r1 = simule(D, idx, N, L, sk, ag, bas, orta, fl, LS)
            r2 = simule(D, idx, N, L, sk, ag, orta, son, fl, LS)
            rt = simule(D, idx, N, L, sk, ag, bas, son, fl, LS)
            if r1 and r2 and rt:
                ls.append({"N": N, "L": L, "stop": sk, "agirlik": ag, "filtre": fl, "ilk": {k: r1[k] for k in r1 if k != "egri"},
                           "ikinci": {k: r2[k] for k in r2 if k != "egri"}, "tum": {k: rt[k] for k in rt if k != "egri"}})
                print("liste", N, L, sk, fl, r1["toplam_%"], r2["toplam_%"], rt["max_dusus_%"])
    canli_ls = max(ls, key=lambda r: min(r["ilk"]["toplam_%"], r["ikinci"]["toplam_%"]) + 0.5 * min(r["ilk"]["max_dusus_%"], r["ikinci"]["max_dusus_%"])) if ls else None
    # 📘 defter değerinin altı (PD/DD < 1; bugünkü bilançoya göre — geriye dönük testte bugünün üyeliği kullanılır, iyimser olabilir)
    try:
        DF = {x["s"] for x in json.load(open(os.path.join("docs", "temel.json"), encoding="utf-8")).get("hisseler", []) if x.get("pddd") is not None and x["pddd"] < 1}
    except Exception:
        DF = set()
    dfa = []
    if DF:
        for N, L, sk, ag, fl in itertools.product([3, 5, 10], [20, 60, 120], [2.0, 3.0], ["esit"], [False, True]):
            r1 = simule(D, idx, N, L, sk, ag, bas, orta, fl, DF)
            r2 = simule(D, idx, N, L, sk, ag, orta, son, fl, DF)
            rt = simule(D, idx, N, L, sk, ag, bas, son, fl, DF)
            if r1 and r2 and rt:
                dfa.append({"N": N, "L": L, "stop": sk, "agirlik": ag, "filtre": fl, "ilk": {k: r1[k] for k in r1 if k != "egri"},
                            "ikinci": {k: r2[k] for k in r2 if k != "egri"}, "tum": {k: rt[k] for k in rt if k != "egri"}})
    canli_df = max(dfa, key=lambda r: min(r["ilk"]["toplam_%"], r["ikinci"]["toplam_%"]) + 0.5 * min(r["ilk"]["max_dusus_%"], r["ikinci"]["max_dusus_%"])) if dfa else None
    df_kiyas = None
    try:
        C = D[3]
        r = (C.loc[son] / C.loc[bas] - 1) * 100
        r = r.replace([np.inf, -np.inf], np.nan).dropna()
        ic, dis = r[[c for c in r.index if c in DF]], r[[c for c in r.index if c not in DF]]
        df_kiyas = {"defter_ort_%": round(float(ic.mean()), 1), "defter_ortanca_%": round(float(ic.median()), 1), "defter_n": int(len(ic)),
                    "diger_ort_%": round(float(dis.mean()), 1), "diger_ortanca_%": round(float(dis.median()), 1), "diger_n": int(len(dis))}
        print("DEFTER KIYAS", df_kiyas, "en iyi ayar", canli_df and (canli_df["N"], canli_df["L"], canli_df["stop"], canli_df["filtre"], canli_df["tum"]))
    except Exception as e:
        print("defter kıyas:", repr(e)[:100])
    # listedeki hisseleri al-tut vs diğerleri (eşit ağırlık, tüm dönem)
    ls_kiyas = None
    try:
        C = D[3]
        r = (C.loc[son] / C.loc[bas] - 1) * 100
        r = r.replace([np.inf, -np.inf], np.nan).dropna()
        ic, dis = r[[c for c in r.index if c in LS]], r[[c for c in r.index if c not in LS]]
        ls_kiyas = {"liste_ort_%": round(float(ic.mean()), 1), "liste_ortanca_%": round(float(ic.median()), 1), "liste_n": int(len(ic)),
                    "diger_ort_%": round(float(dis.mean()), 1), "diger_ortanca_%": round(float(dis.median()), 1), "diger_n": int(len(dis))}
        print("LİSTE KIYAS", ls_kiyas)
    except Exception as e:
        print("liste kıyas:", repr(e)[:100])
    canli_az = max(az, key=lambda r: min(r["ilk"]["toplam_%"], r["ikinci"]["toplam_%"]) + 0.5 * min(r["ilk"]["max_dusus_%"], r["ikinci"]["max_dusus_%"])) if az else None
    # dürüst seçim: İLK yarıda en iyi (getiri / düşüş dengesi) → İKİNCİ yarıda ne yaptı?
    puan = lambda r: r["toplam_%"] + 0.5 * r["max_dusus_%"]
    sonuc.sort(key=lambda r: -puan(r["ilk"]))
    sec = sonuc[0] if sonuc else None
    mevcut = next((r for r in sonuc if r["N"] == 5 and r["L"] == 60 and r["stop"] == 2.0 and r["agirlik"] == "esit" and not r["filtre"]), None)
    # 🔥 canlı sepetin ayarı: İKİ yarıda da iyi olan (en kötü yarısı en iyi olan) + düşüş cezası; stopsuz ayar seçilmez (düşüş -%60'lara iniyor)
    sag = [r for r in sonuc if r["stop"]]
    canli = max(sag, key=lambda r: min(r["ilk"]["toplam_%"], r["ikinci"]["toplam_%"]) + 0.5 * min(r["ilk"]["max_dusus_%"], r["ikinci"]["max_dusus_%"])) if sag else None
    out = {"guncel": str(pd.Timestamp.today().date()), "donem": [str(bas.date()), str(orta.date()), str(son.date())],
           "kiyas": {"ilk": kiyas(D, idx, bas, orta), "ikinci": kiyas(D, idx, orta, son), "tum": kiyas(D, idx, bas, son)},
           "secilen": sec, "mevcut_ayar": mevcut,
           "canli_ayar": ({k: canli[k] for k in ("N", "L", "stop", "agirlik", "filtre", "ilk", "ikinci", "tum")} if canli else None),
           "ikinci_yari_en_iyi5": sorted([{k: r[k] for k in r if k != "egri"} for r in sonuc], key=lambda r: -r["ikinci"]["toplam_%"])[:5],
           "tum_ayarlar": [{k: r[k] for k in r if k != "egri"} for r in sonuc],
           "azlot": {"evren": len(AZ), "ayarlar": az, "veride_olan": len([t for t in AZ if t in D[3].columns])},
           "canli_ayar_azlot": canli_az,
           "liste": {"evren": len(LS), "ayarlar": ls, "kiyas": ls_kiyas, "veride_olan": len([t for t in LS if t in D[3].columns])},
           "canli_ayar_liste": canli_ls,
           "defter": {"evren": len(DF), "ayarlar": dfa, "kiyas": df_kiyas},
           "canli_ayar_defter": canli_df,
           "veri_temizlik": {"atilan_hisse": len(ATILAN), "kullanilan": int(D[3].shape[1])},
           "kurgu": "günlük ±%11'i aşan (hatalı/bölünmüş veri) hisseler çıkarıldı; her cuma sıralama, pazartesi açılıştan al, masraf %0,4; ayar ilk yarıda seçildi, ikinci yarıda sınandı"}
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1)
    if sec:
        print("SEÇİLEN (ilk yarıda en iyi):", {k: sec[k] for k in ("N", "L", "stop", "agirlik")}, "ilk", sec["ilk"]["toplam_%"], "→ ikinci yarı", sec["ikinci"]["toplam_%"], out["kiyas"])


if __name__ == "__main__":
    main()
