"""Elimdeki hisse için TUT / DİKKAT / ÇIK kararı. Sitedeki 'Benim hissem' paneli aynı kuralları JavaScript ile uygular.
Amaç: zararı küçük tutmak. Trend bozulunca, RSI çökünce ya da zirveden belirgin geri çekilince erken çıkış önerir.
Girdi: docs/data.json'daki hisse kaydı (s), maliyet ve stop (isteğe bağlı), risk eşiği."""


def karar(s, cost=None, stop=None, risk_min=40):
    out, dik, iyi = [], [], []
    p, d1, d5, r, r5 = s["p"], s.get("d1"), s.get("d5"), s.get("rsi"), s.get("rsi5")
    e10, e20, atrp, hi10 = s.get("e10"), s.get("e20"), s.get("atrp"), s.get("hi10")
    stop = stop or (cost * 0.95 if cost else None)
    # ÇIK
    if stop and p <= stop:
        out.append(f"kapanış {p:.2f} TL, stop seviyende ({stop:.2f}) ya da altında")
    if e10 and e20 and p < e20 and e10 < e20:
        out.append("grafik bozuldu: fiyat 20 günlük ortalamanın altına indi ve kısa ortalama uzunun altına döndü")
    if hi10 and atrp:
        geri = max(2 * atrp, 6.0)
        if p <= hi10 * (1 - geri / 100):
            out.append(f"son 10 günün zirvesinden (%{(1 - p / hi10) * 100:.0f}) geri çekildi: izleyen stop ({geri:.0f}%) kırıldı, kalan kârı/sermayeyi koru")
    if r is not None and r < 40:
        out.append(f"RSI {r:.0f}: alıcı gücü kalmadı")
    if s.get("dus"):
        out.append("son 1,5 haftadır düşüş trendinde")
    if s.get("risk") and s["risk"]["score"] >= risk_min:
        out.append(f"risk puanı {s['risk']['score']}")
    if d5 is not None and d5 <= -8:
        out.append(f"son 5 günde %{d5:.1f}")
    # DİKKAT
    if not out:
        if e10 and p < e10:
            dik.append("fiyat 10 günlük ortalamanın altına indi: ilk zayıflama işareti")
        if r is not None and r5 is not None and (r5 - r >= 15 or (r5 >= 60 and r < 50)):
            dik.append(f"RSI {r5:.0f} → {r:.0f}: ivme hızla kayboluyor")
        if d1 is not None and d1 <= -5:
            dik.append(f"bugün %{d1:.1f}")
        elif d5 is not None and d5 <= -4:
            dik.append(f"son 5 günde %{d5:.1f}")
        if r is not None and r >= 75:
            dik.append(f"RSI {r:.0f}: aşırı alım, geri çekilme riski; kârın bir kısmını korumayı düşün")
        if cost and p >= cost * 1.2:
            dik.append(f"maliyete göre %{(p / cost - 1) * 100:.0f} kârdasın; stopu maliyetin üstüne çekmeyi düşün")
    if s.get("tir"):
        iyi.append("son 1,5 haftadır yükseliş trendinde")
    if e10 and e20 and p > e10 > e20:
        iyi.append("fiyat 10 ve 20 günlük ortalamaların üstünde")
    if r is not None and 50 <= r < 75:
        iyi.append(f"RSI {r:.0f}: güçlü, aşırı değil")
    seviye = "cik" if out else "dikkat" if dik else "tut"
    trail = None
    if hi10 and atrp:
        trail = round(hi10 * (1 - max(2 * atrp, 6.0) / 100), 2)
    return {"seviye": seviye, "cik": out, "dikkat": dik, "iyi": iyi, "stop": stop, "izleyen_stop": trail}
