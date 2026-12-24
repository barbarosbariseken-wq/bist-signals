"""🎓 Usta yöntemleri: profesyonel gün içi alım kalıpları, tek yerde. Akşam okulu (okul.py) geçmişte sınar, Vur-Kaç robotu AYNI fonksiyonla canlıda gölgede dener.

Kaynaklar: açılış aralığı kırılımı ve 'günün hissesi' (Zarattini, Barbon, Aziz 2024: olağan üstü hacimli hisselerle sınırlanınca kârlı bulundu, ABD) ·
VWAP trendi (Zarattini, Aziz 2023) · bayrak / gün tepesi, dünkü tepe, boşluk (day trading kitaplarının ortak kalıpları) · Fibonacci geri çekilmesi (yaygın kullanım; akademik testlerde
sıradan seviyelerden üstün bulunmadı, burada da sıradan seviyeyle yan yana ölçülür) · tuzak kırılım (Raschke 'turtle soup').
sinyal(...) biten son muma (b) bakar; geçerli sinyalde STOP fiyatını, yoksa 0 döndürür. Alış bir sonraki fiyattan."""
import math

try:
    from numba import njit
except ImportError:                      # canlı botta numba yok: saf Python (5 dakikada bir ~400 hisse, sorun değil)
    def njit(f):
        return f

AD = {"orb": "Açılış aralığı kırılımı", "vwapg": "VWAP'a geri çekilme", "bayrak": "Bayrak / gün tepesi", "fib": "Fibonacci geri çekilmesi", "tuzak": "Tuzak kırılım", "dunt": "Dünkü tepe kırılımı", "bosluk": "Boşluklu açılış"}
NO = {k: i for i, k in enumerate(AD)}
ANLAT = {"orb": "ilk 15–30 dakikanın tepesini hacimle geçen", "vwapg": "güçlü günde ortalama fiyata inip dönen", "bayrak": "dar bantta dinlenip günün tepesini geçen", "fib": "yükselişin Fibonacci kadarını geri verip dönen",
         "tuzak": "sabahın dibini kırıp geri alan", "dunt": "dünkü tepeyi hacimle geçen", "bosluk": "yukarı boşlukla açılıp sürdüren"}
IZGARA = {"orb": [(3, 1.5), (3, 2.5), (3, 4), (6, 1.5), (6, 2.5), (6, 4)], "vwapg": [(.02, 1), (.02, 2), (.04, 1), (.04, 2)], "bayrak": [(.01, 1), (.01, 2), (.018, 1), (.018, 2), (.018, 3)],
          "fib": [(.38, .025), (.38, .04), (.5, .025), (.5, .04), (.618, .025), (.618, .04)], "tuzak": [(1, 0), (2, 0)], "dunt": [(1.5, 0), (3, 0)], "bosluk": [(.01, 1.5), (.01, 4), (.025, 1.5), (.025, 4)]}
CIKIS = {"2R": {"r": 2.0, "iz": 0.0, "sure": 480}, "iz2": {"r": 0.0, "iz": 2.0, "sure": 480}, "1sa": {"r": 0.0, "iz": 0.0, "sure": 60}, "tut": {"r": 0.0, "iz": 0.0, "sure": 480}}


@njit
def sinyal(y, a1, a2, o, h, l, c, v, b, onc, ph, norm):
    """o..v: günün 5 dk mumları (0 = 10:00, v mum hacmi), b: biten son mum, onc: dünkü kapanış, ph: dünkü tepe, norm: bu saate kadarki olağan toplam hacim."""
    if b < 3 or b > 88 or not (onc > 0) or not (norm > 0):
        return 0.0
    p = c[b]
    if not (p > 0) or abs(p / onc - 1) > 0.085:
        return 0.0
    kum = pv = 0.0
    tepe = 0.0; dip = 1e18; it = 0
    for i in range(b + 1):
        kum += v[i]; pv += (h[i] + l[i] + c[i]) / 3 * v[i]
        if h[i] >= tepe:
            tepe = h[i]; it = i
        if l[i] < dip:
            dip = l[i]
    vw = pv / kum if kum > 0 else p
    rv = kum / norm
    if y == 0:                                                      # açılış aralığı kırılımı
        n = int(a1)
        if b < n or b > 40 or rv < a2 or p < vw:
            return 0.0
        H = 0.0; L = 1e18
        for i in range(n):
            H = max(H, h[i]); L = min(L, l[i])
        for i in range(n, b):
            if c[i] > H:
                return 0.0
        return (L + H) / 2 if H < p < H * 1.02 else 0.0
    if y == 1:                                                      # VWAP'a geri çekilme
        if b < 10 or b > 80 or rv < a2 or tepe / onc - 1 < a1 or p <= onc or p <= o[b] or p <= vw or l[b] > vw * 1.003:
            return 0.0
        k = q = 0.0; ust = 0
        for i in range(b):
            k += v[i]; q += (h[i] + l[i] + c[i]) / 3 * v[i]
            if i >= b - 8 and k > 0 and c[i] > q / k:
                ust += 1
        return vw * 0.993 if ust >= 7 else 0.0
    if y == 2:                                                      # bayrak: dar bant sonrası gün tepesi
        if b < 10 or b > 84 or rv < a2 or p / onc - 1 < 0.015:
            return 0.0
        rh = 0.0; rl = 1e18; t0 = 0.0; vo = 0.0
        for i in range(b):
            t0 = max(t0, h[i])
            if i >= b - 6:
                rh = max(rh, h[i]); rl = min(rl, l[i]); vo += v[i] / 6
        return rl if p > t0 and (rh - rl) / p < a1 and rh >= t0 * 0.995 and v[b] >= 1.5 * vo else 0.0
    if y == 3:                                                      # Fibonacci: a1 seviyesinin ±0,06'sında dönen
        if b < 9 or it < 3 or b - it < 2:
            return 0.0
        P = 1e18
        for i in range(it + 1):
            P = min(P, l[i])
        if tepe / P - 1 < a2:
            return 0.0
        m = 1e18
        for i in range(it, b + 1):
            m = min(m, l[i])
        g = (tepe - m) / (tepe - P)
        return m * 0.999 if abs(g - a1) <= 0.06 and p > o[b] and p > h[b - 1] else 0.0
    if y == 4:                                                      # tuzak: sabah dibini kırıp geri alan
        if b < 7 or b > 80 or rv < a1:
            return 0.0
        L = 1e18
        for i in range(6):
            L = min(L, l[i])
        if not (p > L * 1.001 and p > o[b]):
            return 0.0
        alt = False; m = 1e18
        for i in range(max(6, b - 4), b):
            if l[i] < L * 0.997 and c[i] < L:
                alt = True
        for i in range(max(0, b - 5), b + 1):
            m = min(m, l[i])
        return m * 0.999 if alt else 0.0
    if y == 5:                                                      # dünkü tepe kırılımı
        if b > 60 or not (ph > 0) or o[0] >= ph or rv < a1 or p <= vw or not (ph < p < ph * 1.015):
            return 0.0
        for i in range(b):
            if c[i] > ph:
                return 0.0
        return min(vw * 0.995, p * 0.985)
    if y == 6:                                                      # boşluklu açılış, ilk 15 dk tepesi
        if b > 24 or o[0] / onc - 1 < a1 or rv < a2:
            return 0.0
        H = 0.0; L = 1e18
        for i in range(3):
            H = max(H, h[i]); L = min(L, l[i])
        for i in range(3, b):
            if c[i] > H:
                return 0.0
        return L if p > H else 0.0
    return 0.0
