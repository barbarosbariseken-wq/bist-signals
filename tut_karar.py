"""Elimdeki hisse için karar: TUT / DİKKAT / KÂR AL / ÇIK. Sitedeki 'Benim hissem' paneli aynı kuralları JavaScript ile uygular.
ÇIK    : zarar büyümeden ya da para boşta beklemesin diye çık (stop, grafik bozuldu, izleyen stop, RSI çöktü, düşüş trendi,
         risk, 5 günde -%8, yavaş yavaş eriyor, 2-3 haftadır yerinde sayıyor).
KÂR AL : yükseliş uzadı, düzeltme riski arttı; kârı al ve daha sakin bir hisseye geç.
DİKKAT : ilk zayıflama işaretleri.
Girdi: docs/data.json'daki hisse kaydı (s), maliyet ve stop (isteğe bağlı)."""


def _spark_stats(s):
    sp = [v for v in (s.get("spark") or []) if v]
    if len(sp) < 16:
        return None
    w = sp[-8:]
    mean = sum(w) / len(w)
    return {"r8": (sp[-1] / sp[-9] - 1) * 100, "rng8": (max(w) - min(w)) / mean * 100, "r15": (sp[-1] / sp[-16] - 1) * 100}


def karar(s, cost=None, stop=None, risk_min=40, days_held=None, target=None):
    out, kar, dik, iyi = [], [], [], []
    p, d1, d5, r, r5 = s["p"], s.get("d1"), s.get("d5"), s.get("rsi"), s.get("rsi5")
    e10, e20, atrp, hi10 = s.get("e10"), s.get("e20"), s.get("atrp"), s.get("hi10")
    st = _spark_stats(s)
    stop = stop or (cost * 0.95 if cost else None)
    # ---- ÇIK ----
    if stop and p <= stop:
        out.append(f"kapanış {p:.2f} TL, stop seviyende ({stop:.2f}) ya da altında")
    if e10 and e20 and p < e20 and e10 < e20:
        out.append("grafik bozuldu: fiyat 20 günlük ortalamanın altına indi ve kısa ortalama uzunun altına döndü")
    if hi10 and atrp:
        geri = max(2 * atrp, 6.0)
        if p <= hi10 * (1 - geri / 100):
            out.append(f"son 10 günün zirvesinden %{(1 - p / hi10) * 100:.0f} geri çekildi: izleyen stop kırıldı, kalanı koru")
    if r is not None and r < 40:
        out.append(f"RSI {r:.0f}: alıcı gücü kalmadı")
    if s.get("dus"):
        out.append("son 1,5 haftadır düşüş trendinde")
    if s.get("risk") and s["risk"]["score"] >= risk_min:
        out.append(f"risk puanı {s['risk']['score']}")
    if d5 is not None and d5 <= -8:
        out.append(f"son 5 günde %{d5:.1f}")
    if st and st["r8"] <= -4 and e10 and p < e10 and not out:
        out.append(f"yavaş yavaş eriyor: 8 günde %{st['r8']:.1f}, stopa değmeden kaybettiriyor")
    if st and abs(st["r8"]) <= 3 and st["rng8"] <= 7 and abs(st["r15"]) <= 5:
        out.append(f"2–3 haftadır yerinde sayıyor (15 günde %{st['r15']:+.1f}): para boşta bekliyor, daha iyi giden hisseye geç")
    elif days_held is not None and days_held >= 10 and cost and abs(p / cost - 1) <= 0.03:
        out.append(f"{days_held} işlem günüdür maliyetin ±%3'ünde: para boşta bekliyor")
    # ---- KÂR AL ----
    if not out:
        if target and p >= target:
            kar.append(f"🎯 hedefine ulaştı ({target:.2f} TL): yarısını sat, kalanın stopunu maliyete çek")
        if r is not None and r >= 75:
            kar.append(f"RSI {r:.0f}: aşırı alım bölgesi, düzeltme ihtimali yüksek")
        if e20 and p >= e20 * 1.15:
            kar.append(f"fiyat 20 günlük ortalamanın %{(p / e20 - 1) * 100:.0f} üstünde: çok uzadı, ortalamaya dönüş beklenir")
        if st and st["r8"] >= 15 and r is not None and r5 is not None and r < r5:
            kar.append(f"8 günde %{st['r8']:.0f} yükseldi ama RSI dönmeye başladı ({r5:.0f} → {r:.0f})")
        if cost and p >= cost * 1.15 and r is not None and r5 is not None and r5 >= 70 and r < r5:
            kar.append(f"maliyete göre %{(p / cost - 1) * 100:.0f} kârdasın ve ivme azalıyor")
    # ---- DİKKAT ----
    if not out and not kar:
        if e10 and p < e10:
            dik.append("fiyat 10 günlük ortalamanın altına indi: ilk zayıflama işareti")
        if r is not None and r5 is not None and (r5 - r >= 15 or (r5 >= 60 and r < 50)):
            dik.append(f"RSI {r5:.0f} → {r:.0f}: ivme hızla kayboluyor")
        if d1 is not None and d1 <= -5:
            dik.append(f"bugün %{d1:.1f}")
        elif d5 is not None and d5 <= -4:
            dik.append(f"son 5 günde %{d5:.1f}")
        if cost and p >= cost * 1.2:
            dik.append(f"maliyete göre %{(p / cost - 1) * 100:.0f} kârdasın; stopu maliyetin üstüne çekmeyi düşün")
    if s.get("tir"):
        iyi.append("son 1,5 haftadır yükseliş trendinde")
    if e10 and e20 and p > e10 > e20:
        iyi.append("fiyat 10 ve 20 günlük ortalamaların üstünde")
    if r is not None and 50 <= r < 75:
        iyi.append(f"RSI {r:.0f}: güçlü, aşırı değil")
    seviye = "cik" if out else "kar" if kar else "dikkat" if dik else "tut"
    trail = round(hi10 * (1 - max(2 * atrp, 6.0) / 100), 2) if hi10 and atrp else None
    return {"seviye": seviye, "cik": out, "kar": kar, "dikkat": dik, "iyi": iyi, "stop": stop, "izleyen_stop": trail}
