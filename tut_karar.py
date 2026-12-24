"""Elimdeki hisse için karar: TUT / DİKKAT / KÂR AL / ÇIK. Sitedeki 'Benim hissem' ve 'Sanal pozisyonlarım' aynı kuralları
JavaScript ile uygular.
Kademeli stop (yalnızca yukarı gider): başlangıç stopu · izleyen = en yüksek kapanış - max(1,5xATR, %4) · en yüksek kapanış
maliyetin %3 üstünü gördüyse en az maliyet+%0,5 · %8 üstünü gördüyse görülen kârın yarısı kilitlenir.
ÇIK: kapanış <= kademeli stop · grafik bozuldu · RSI<40 ve fiyat<10g ort. · düşüş trendi · risk · 5 günde -%8 · yavaş erime ·
1,5 hafta (8 gün) yerinde sayma. KÂR AL (sadece maliyete göre %3+ kârdaysan): hedef · RSI>=75 · 20g ort. %15+ üstü · RSI dönüşü.
Telegram'da alış tarihi bilinmediği için 'en yüksek kapanış' olarak son 10 günün zirvesi kullanılır."""


def _spark_stats(s):
    sp = [v for v in (s.get("spark") or []) if v]
    if len(sp) < 9:
        return None
    w = sp[-8:]
    return {"r8": (sp[-1] / sp[-9] - 1) * 100, "rng8": (max(w) - min(w)) / (sum(w) / len(w)) * 100}


def kademeli_stop(p, cost, stop0, atrp, peak, peak_canli=None):
    tiers = []
    # 22.12: gün içi zirve (alıştan beri canlı en yüksek) sadece BÜYÜK hareketlerde stopu çeker: küçük kıpırtı (+%3) stopu
    # başabaşa kilitleyip normal dalgada çıkarmasın (NETGL 21.12); ama +%6 / +%8 görülen kâr tamamen geri verilmesin
    if cost and peak_canli and peak_canli >= cost * 1.06:
        tiers.append((cost * 1.005, f"başabaş: gün içinde +%{(peak_canli / cost - 1) * 100:.0f} gördü, stop maliyetin üstüne çekildi"))
    if cost and peak_canli and peak_canli >= cost * 1.08:
        tiers.append((cost + (peak_canli - cost) * 0.35, f"kâr kilidi: gün içi zirve {peak_canli:.2f}, görülen kârın %35'i korunuyor"))
    pct = max(1.5 * (atrp or 4.0), 4.0)
    tiers.append((peak * (1 - pct / 100), f"izleyen: en yüksek kapanışın (%{pct:.0f}) altı"))
    if cost and peak >= cost * 1.03:
        tiers.append((cost * 1.005, "başabaş: stop maliyetin üstüne çekildi"))
    if cost and peak >= cost * 1.08:
        tiers.append((cost + (peak - cost) * 0.5, "kâr kilidi: görülen kârın yarısı korunuyor"))
    if stop0:                       # en sona: eşitlikte asıl neden (başabaş, kâr kilidi…) yazsın
        tiers.append((stop0, "başlangıç stopu" if not cost or stop0 < cost else "daha önce yukarı taşınan stop (aşağı inmez)"))
    tiers.sort(key=lambda t: -round(t[0], 3))
    return tiers[0]


def gunluk_stop(acilis, eff, atrp, cost=None):
    """Günün stop seviyesi (her sabah açılışa göre): açılış - günlük ortalama hareket (ATR%) - kârın yarısı kadar ek pay.
    Kademeli stopun altına inmez; gün içinde fiyat buraya inerse ÇIK. Testte (6 ay ve 1 yıl, ertesi gün açılıştan alım)
    kapanışta kontrol edilen kademeli stoptan iyi ya da ona denk çıktı, kazanan işlem oranı ~%36'dan ~%48'e çıktı.
    Fitilleri yok sayıp kapanışı beklemek ('dökme koruması') testte iki dönemde de daha KÖTÜ sonuç verdi."""
    if not acilis:
        return None
    kar = max(0.0, (acilis / cost - 1) * 100) if cost else 0.0
    room = (atrp or 3.0) + 0.5 * kar
    return round(max(eff, acilis * (1 - room / 100)), 4)


import json as _json
import os as _os


def _kurallar():
    """docs/kurallar.json (haftalık kural denetimi): testte ya da gerçekte tutmayan kural kendiliğinden kapanır."""
    try:
        K = _json.load(open(_os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "docs", "kurallar.json"), encoding="utf-8"))["kurallar"]
        return {k: bool(v.get("acik", True)) for k, v in K.items()}
    except Exception:
        return {}


KURAL = _kurallar()
# Testler (uyari_test) kuralları "dondurmasın": UYARI_OLC=1 iken uyarıyı ÇIK'a çeviren kurallar kapalı sayılır,
# böylece o uyarının kendisi (çıkmak mı kalmak mı) her hafta yeniden ölçülebilir. "kar_akilli" de kapalı sayılır
# ki kâr bölgesindeki iki durum da ölçülsün.
if _os.environ.get("UYARI_OLC") == "1":
    KURAL = {**KURAL, **{k: False for k in ("d5_cik", "sahte_cik", "rsi_yakin_cik")}, "kar_akilli": True}
acik = lambda k: KURAL.get(k, True)
ERKEN_CIK = ("rsi",) if acik("rsi_yakin_cik") else ()     # uyari_test'te "çık" çıkan 🟠 türleri; "stop" da eklenebilir (bkz. aşağıdaki not)


def karar(s, cost=None, stop=None, risk_min=40, days_held=None, target=None, peak=None, acilis=None, peak_canli=None):
    out, kar, dik, iyi = [], [], [], []
    p, d1, d5, r, r5 = s["p"], s.get("d1"), s.get("d5"), s.get("rsi"), s.get("rsi5")
    e10, e20, atrp, hi10 = s.get("e10"), s.get("e20"), s.get("atrp"), s.get("hi10")
    st = _spark_stats(s)
    stop0 = stop or (cost * 0.95 if cost else None)
    # alıştan beri en yüksek KAPANIŞ (kural kapanışlarla test edildi). Gün içi canlı fiyat zirveye katılmaz: yoksa %7'lik
    # oynaklığı olan bir hisse gün içinde bir anlık %3 kıpırdayınca stop başabaşa kilitlenip normal dalgada ÇIK verir (NETGL 21.12)
    peak = (max(peak, p) if not s.get("canli") else peak) if peak else max(hi10 or p, p)
    eff, why = kademeli_stop(p, cost, stop0, atrp, peak, peak_canli)
    gs = gunluk_stop(acilis, eff, atrp, cost) if acilis and days_held != 0 else None
    if p <= eff:
        out.append(f"fiyat {p:.2f} TL, stop seviyende ({eff:.2f}: {why})")
    elif gs and p <= gs:
        out.append(f"fiyat {p:.2f} TL, bugünkü stop seviyesinin altında ({gs:.2f}: açılış {acilis:.2f} - günlük hareket payı)")
    if e10 and e20 and p < e20 and e10 < e20:
        out.append("grafik bozuldu: fiyat 20 günlük ortalamanın altına indi ve kısa ortalama uzunun altına döndü")
    if r is not None and r < 40 and e10 and p < e10:
        out.append(f"RSI {r:.0f} ve fiyat 10 günlük ortalamanın altında: yükseliş gücü bitti")
    if s.get("dus"):
        out.append("son 1,5 haftadır düşüş trendinde")
    if s.get("risk") and s["risk"]["score"] >= risk_min:
        out.append(f"risk puanı {s['risk']['score']}")
    if d5 is not None and d5 <= -8:
        out.append(f"son 5 günde %{d5:.1f}")
    if st and st["r8"] <= -4 and e10 and p < e10 and not out:
        out.append(f"yavaş yavaş eriyor: 8 günde %{st['r8']:.1f}")
    if st and abs(st["r8"]) <= 3 and st["rng8"] <= 6 and (days_held is None or days_held >= 8):   # yeni alınmışsa değil
        out.append(f"1,5 haftadır yerinde sayıyor (8 günde %{st['r8']:+.1f}): para boşta bekliyor")
    in_profit = bool(cost and p >= cost * 1.03)
    hot = []
    hedefte = bool(target and p >= target)
    if not out:
        if r is not None and r >= 75:
            hot.append(f"RSI {r:.0f}: aşırı alım")
        if e20 and p >= e20 * 1.15:
            hot.append(f"20 günlük ortalamanın %{(p / e20 - 1) * 100:.0f} üstünde")
    # kötüleşme işaretleri (kâr bölgesinde olsun olmasın hesaplanır)
    boz = []
    if not out:
        if e10 and p < e10:
            boz.append("fiyat 10 günlük ortalamanın altına indi: ilk zayıflama işareti")
        if r is not None and r5 is not None and (r5 - r >= 15 or (r5 >= 60 and r < 50)):
            boz.append(f"RSI {r5:.0f} → {r:.0f}: ivme hızla kayboluyor")
        if st and st["r8"] >= 15 and r is not None and r5 is not None and r < r5 and r5 >= 70:
            boz.append(f"8 günde %{st['r8']:.0f} yükseldi ama RSI dönmeye başladı ({r5:.0f} → {r:.0f})")
        if d1 is not None and d1 <= -5:
            boz.append(f"bugün %{d1:.1f}")
        elif d5 is not None and d5 <= -4:
            # uyari_test: 5 günde %4+ düşüşte çıkmak, kalmaktan ort. %0,58 iyi (t -2,8) → ÇIK
            if acik("d5_cik"):
                out.append(f"son 5 günde %{d5:.1f} (testte burada çıkmak kalmaktan ort. %0,6 iyi)")
            else:
                boz.append(f"son 5 günde %{d5:.1f}")
    # 💰 KÂR AL ayrımı (kullanıcı isteği + uyari_test): kâr bölgesindeyken (hedefte ya da aşırı uzamış)
    #   • kötüleşme YOKSA → KÂR AL deme, TUT: stop yükselerek kârı korur
    #   • kötüleşme VARSA → KÂR AL: yarısını sat, kalanı stopla
    #   • ÇIK koşulu varsa → tamamen sat (ÇIK)
    kar_bolge = bool(in_profit and (hedefte or hot))
    if not out:
        neden = ("🎯 hedefe ulaştı" if hedefte else "") + ((" · " if hedefte else "") + ", ".join(hot) if hot else "")
        if kar_bolge and boz:
            kar.append(f"💰 kâr bölgesinde kötüleşme başladı ({neden}; {boz[0].split(':')[0]}): yarısını sat, kalanı stopla bırak (testte burada kalmak/satmak arasında fark yok; yarısını satmak riski azaltır)")
            dik += boz[1:]
        elif kar_bolge and acik("kar_akilli"):
            iyi.append(f"💰 kâr bölgesinde ({neden}) ama trend sağlam: satma, stop yükselerek kârını koruyor (testte burada kalmak ort. +%1,5)")
        elif kar_bolge:
            kar.append(f"💰 kâr bölgesinde ({neden}): tamamını satma; istersen yarısını sat")
        else:
            dik += boz
            if hot and cost:
                kp = (p / cost - 1) * 100
                dik += [h + (f": maliyete göre %{kp:+.1f}, kâr bölgesi (%+3) değil: stopa sadık kal" if kp > 0 else ": kârda değilsin, stopa sadık kal") for h in hot]
    # 🧱 destek / direnç (sr_test: 177 hisse · 3 yıl · 40 bin gün; yükseliş trendindeki hisselerde, tabana göre):
    #   • desteğin altında kapanış → sonraki 5 gün ort. -%1,1 (t -6,7)  → ÇIK
    #   • dirence değip altında kalma → sonraki 5 gün ort. -%0,5 (t -4,8) → DİKKAT (ivme kesiliyor; kâr alma düşünülebilir)
    #   • direnci yukarı kırma        → sonraki 3 gün ort. +%0,5 (t +4,7) → iyi işaret
    #   • desteğe değip sekme: anlamlı fark yok → karara katılmaz
    sr = s.get("sr") or {}
    R, S = sr.get("R"), sr.get("S")
    pay_sr = 0.25 * (atrp or 3.0) / 100
    srd = None
    #   • direnç kırılımı sonrası (sr_kirilim_test, 5.635 kırılım): en iyisi TUTMAK (10 gün ort. +%2,0). Kırılımların %43'ü 3 gün içinde
    #     direncin altına geri dönüyor (sahte kırılım), ama sonrasında 5 gün ort. sadece -%0,1 → sahte kırılım ÇIK değil DİKKAT.
    #     "kırılan direncin altına inince sat" ortalamayı az düşürüyor (-%0,2), en kötü %10'u -%11,4'ten -%7,7'ye indiriyor.
    if S and p < S["f"] and S.get("g", 1) >= 2 and acik("destek_cik"):
        if S.get("taze"):
            # uyari_test (12.038 pozisyon): bu uyarıda çıkmak, kalmaktan ort. %0,41 iyi (t -3,0) → ÇIK (kural denetimi kapatırsa DİKKAT)
            (out if acik("sahte_cik") else dik).append(f"↩️ sahte kırılım: kırdığı direncin ({S['f']:.2f}) altına geri döndü"
                                                       + (" (testte burada çıkmak kalmaktan ort. %0,4 iyi)" if acik("sahte_cik") else ""))
            srd = "sahte_kirilim"
        else:
            out.append(f"🧱 destek {S['f']:.2f} kırıldı ({S['g']} kez test edilmiş seviye; testte kırılım sonrası 5 günde ort. -%1,1)")
            srd = "destek_kirildi"
    if R:
        hi = s.get("dh") or p
        if p > R["f"]:
            iyi.append(f"🚀 direnç {R['f']:.2f} kırıldı: artık yeni destek (testte kırılımı tutmak 10 günde ort. +%2,0; satma)")
            srd = srd or "direnc_kirildi"
        elif hi >= R["f"] * (1 - pay_sr) and acik("direnc_dikkat"):
            dik.append(f"🧱 direnç {R['f']:.2f}'e değdi ve altında kaldı ({R['g']} kez test edilmiş): ivme kesilebilir, ama testte burada çıkmakla kalmak arasında fark yok → satma, stopa güven")
            srd = srd or "direncten_dondu"
    if s.get("tir"):
        iyi.append("son 1,5 haftadır yükseliş trendinde")
    if e10 and e20 and p > e10 > e20:
        iyi.append("fiyat 10 ve 20 günlük ortalamaların üstünde")
    seviye = "cik" if out else "kar" if kar else "dikkat" if dik else "tut"
    # 🟠 ÇIK'a yaklaşma: henüz ÇIK yokken, ÇIK koşullarından birine az kaldıysa (gecikmeli veride önceden haber vermek için).
    # Pay: hissenin günlük hareketinin (ATR) yarısı, en az %1 — yani "15-20 dakikalık normal bir oynamayla oraya varabilir".
    yakin = []
    if not out:
        pay = max(1.0, 0.5 * (atrp or 3.0))
        bs = max(eff, gs or 0)
        dist = (p / bs - 1) * 100 if bs else None
        if dist is not None and dist <= pay:
            yakin.append(("stop", f"stopa %{dist:.1f} kaldı (stop {bs:.2f})"))
        if e10 and e20 and e10 < e20 * 1.005 and p < e20 * (1 + pay / 100):
            yakin.append(("grafik", f"20 günlük ortalamaya (%{(p / e20 - 1) * 100:.1f} uzakta, {e20:.2f}) yaklaştı ve kısa ortalama uzunu aşağı kesmek üzere: altında kapanırsa grafik bozulur"))
        if r is not None and r < 46 and e10 and p < e10 * (1 + pay / 100):
            yakin.append(("rsi", f"RSI {r:.0f} (40 altı ÇIK) ve fiyat 10 günlük ortalamaya %{(p / e10 - 1) * 100:.1f} uzakta"))
        if d5 is not None and -8 < d5 <= -6:
            yakin.append(("d5", f"son 5 günde %{d5:.1f} (−%8 ÇIK)"))
        if s.get("risk") and risk_min - 8 <= s["risk"]["score"] < risk_min:
            yakin.append(("risk", f"risk puanı {s['risk']['score']} ({risk_min} ÇIK)"))
        if S and S.get("g", 1) >= 2 and S["f"] <= p <= S["f"] * (1 + pay_sr * 2):
            yakin.append(("destek", f"destek {S['f']:.2f}'e %{(p / S['f'] - 1) * 100:.1f} kaldı: altında kapanırsa ÇIK (testte kırılım sonrası 5 günde ort. -%1,1)"))
        if st and abs(st["r8"]) <= 3.5 and st["rng8"] <= 7 and days_held is not None and 6 <= days_held < 8:
            yakin.append(("yatay", f"{days_held} gündür yerinde sayıyor (8 günde ÇIK)"))
    # uyari_test (12.038 pozisyon, 200 gün): 🟠 stopa yaklaştı → çıkmak ort. %0,32 iyi (t -3,1); 🟠 RSI 40'a yaklaştı → %1,1 iyi (t -3,9)
    #   → bu ikisi artık ÇIK. Diğer 🟠'ler (20g ortalama, 5 gün -%6..-8, risk, destek) ve DİKKAT'ler: fark yok → uyarı olarak kalır, satma.
    #   Not: "stopa yaklaştı" şimdilik ÇIK yapılmadı (kullanıcı kararı bekliyor): yüksek oynaklıktaki hissede payı %3'e kadar çıktığı için
    #   stopu fiilen bugünkü fiyata çeker (SANFM: 6,04 → ~6,22). Sadece uyarı metninde test sonucu yazar.
    erken = [(c_, t_) for c_, t_ in yakin if c_ in ERKEN_CIK]
    if erken and not out:
        out += [t_ + " (testte burada çıkmak kalmaktan iyi)" for _, t_ in erken]
        yakin = [(c_, t_) for c_, t_ in yakin if c_ not in ERKEN_CIK]
        seviye = "cik"
    yakin = [(c_, t_ + (" · testte burada çıkmak kalmaktan ort. %0,3 iyi" if c_ == "stop" else "")) for c_, t_ in yakin]
    return {"seviye": seviye, "cik": out, "kar": kar, "dikkat": dik, "iyi": iyi, "yakin": [t for _, t in yakin],
            "yakin_kod": [c for c, _ in yakin], "stop": round(eff, 2), "stop_neden": why,
            "izleyen_stop": round(eff, 2), "gunluk_stop": round(gs, 2) if gs else None,
            "bugun_stop": round(max(eff, gs or 0), 2), "sr": {"R": R, "S": S, "olay": srd}}
