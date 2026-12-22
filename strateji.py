"""📈 Alım stratejileri (ajanlar): her biri günlük mumlardan, o günün KAPANIŞINA kadar olan veriyle "yarın açılışta al" sinyali üretir.
Hem strateji_lab.py (geçmiş testi) hem ajan_canli.py (canlı sanal portföyler) aynı fonksiyonları kullanır."""
import numpy as np
import pandas as pd

from destek_direnc import seviyeler

AD = {
    "kirilim": "🚀 Direnç kırılımı",
    "zirve": "🏔️ 52 hafta zirvesi + hacim",
    "sikisma": "🗜️ Sıkışma sonrası kırılım",
    "guc": "💪 Piyasadan güçlü gidenler",
    "geri": "↘️ Trendde geri çekilme (RSI2)",
    "bosluk": "⤴️ Boşlukla açılıp tutunma",
    "agresif": "🔥 Agresif güçlü sepet",
    "azlot": "🪙 Az lotlu ucuz sepeti",
    "liste": "📋 Benim listem sepeti",
    "defter": "📘 Defter değeri altı sepeti",
}
ACIKLAMA = {
    "kirilim": "Yükseliş trendinde (10g ort. > 20g ort.), dün direncin altında kapanan hisse bugün direncin üstünde kapandı.",
    "zirve": "52 haftanın en yüksek kapanışı, hacim 20 günlük ortalamanın en az 1,5 katı.",
    "sikisma": "Bollinger bandı son 6 ayın en dar %20'sindeyken fiyat 20 günlük zirvenin üstünde kapandı.",
    "guc": "Son 3 ayda BIST 100'ü en çok geçen, 50g ortalamanın üstündeki hisseler (haftada bir, cuma kapanışına göre).",
    "geri": "Uzun vadeli yükselişte (fiyat 100g ortalamanın üstünde) 2 günlük RSI 10'un altına düştü: kısa geri çekilme.",
    "bosluk": "Dünün en yükseğinin %1 üstünde açılıp gün içi aralığının üst çeyreğinde kapandı, hacim ortalamanın 1,5 katı.",
    "agresif": "Paranın TAMAMI her hafta piyasadan en güçlü giden birkaç hissede (kazanç laboratuvarının seçtiği ayar: kaç hisse, kaç günlük güç, izleyen stop). Listeden düşen pazartesi açılışta satılır. Yüksek getiri, yüksek düşüş.",
    "defter": "Sadece piyasa değeri defter değerinin (özsermaye) altında olan hisselerde (PD/DD < 1, haftalık temel taramasından), agresif sepetle aynı yöntem: her hafta bu grubun piyasadan en güçlü giden birkaç hissesi, izleyen stoplu. Ucuzluk tek başına alım sebebi değil; ajan ucuzların içinden yükselişe geçeni seçer.",
    "liste": "Sadece 'Benim listem'deki 200 hissede (fiili dolaşım değeri en düşük 200, Ekim 2026 listesi), agresif sepetle aynı yöntem: her hafta listenin piyasadan en güçlü giden birkaç hissesine, izleyen stoplu. Kazanç laboratuvarı bu liste için ayrı ayar seçer.",
    "azlot": "Sadece az lotlu (fiili dolaşımdaki pay ≤ 50 milyon) ve ucuz (≤ 20 TL) hisselerde, agresif sepetle aynı yöntem: her hafta en güçlü birkaç hisseye paranın tamamı, izleyen stop. Bu grup en oynak ve manipülasyona en açık grup: deneme amaçlı.",
}


def rsi(c, n):
    d = c.diff()
    up, dn = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean(), (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def gostergeler(df, xu=None):
    """df: Open/High/Low/Close/Volume (günlük). Her gün için sinyal bayrakları (o günün kapanışında bilinir)."""
    o, h, l, c, v = (df[k].astype(float) for k in ("Open", "High", "Low", "Close", "Volume"))
    f = pd.DataFrame(index=df.index)
    e10, e20, e50 = c.ewm(span=10, adjust=False).mean(), c.ewm(span=20, adjust=False).mean(), c.ewm(span=50, adjust=False).mean()
    sma100 = c.rolling(100).mean()
    v20 = v.rolling(20).mean().shift(1)
    f["trend"] = e10 > e20
    f["zirve"] = (c >= c.shift(1).rolling(250, min_periods=200).max()) & (v >= 1.5 * v20)
    bw = (c.rolling(20).std() / c.rolling(20).mean())
    dar = bw.shift(1) <= bw.shift(1).rolling(120, min_periods=80).quantile(0.2)
    f["sikisma"] = dar & (c > h.shift(1).rolling(20).max())
    f["geri"] = (c > sma100) & (rsi(c, 2) < 10)
    rng = (h - l).replace(0, np.nan)
    f["bosluk"] = (o > h.shift(1) * 1.01) & (c > o) & ((c - l) / rng >= 0.75) & (v >= 1.5 * v20)
    rel = c.pct_change(60) * 100
    if xu is not None:
        rel = rel - (xu.pct_change(60) * 100).reindex(c.index).ffill()
    f["guc_puan"] = rel.where(c > e50)
    return f


def kirilim_mi(h, l, c, i):
    """i günü: dünkü verilere göre en yakın direnci (dün altında) bugün üstünde kapanış + yükseliş trendi. h,l,c numpy."""
    if i < 60:
        return False
    sv = seviyeler(h[:i], l[:i], c[:i])
    R = sv["direnc"][0]["fiyat"] if sv["direnc"] else None
    return bool(R and c[i] > R >= c[i - 1])
