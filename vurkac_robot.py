"""⚡ Vur-Kaç robotu: gün boyu düşeni dipten toplayıp yükselince satan SANAL (100.000 TL) robot. Gerçek emir vermez.

Sinyal: son 20 dk tepesinden sert düşüş + dipten ilk dönüş. 5 yöntem ("kol") aynı anda GÖLGEDE denenir (para bağlamadan, masraf dahil);
robotun parası ölçülen ortalaması en iyi kollara gider. Öğrenme üç yerden:
  1) kollar     : gölge işlemlerin net ortalaması (yeni sonuçlar ağır basar), az veride sıfıra çekilir
  2) kurallar   : her sinyalin etiketleri (endeks yönü, saat, günlük değişim, düşüş hızı, fiyat adımı); genelden belirgin kötü olan etikette alım durur,
                  gölgede denenmeye devam eder, düzelirse kural kendiliğinden kalkar
  3) hatalar    : satıştan sonra 20 dk izlenir (erken stop / erken satış / kârı geri verme); tekrarlayan hatada tek ayar değişir, 60 gölge işlem sonra
                  sonuç kötüleştiyse geri alınır
Masraf: alışta 1 adım yukarıdan, satışta 1 adım aşağıdan. Hedefte en çok hedef fiyatından satılmış sayılır.
Kontrol: her sinyalle aynı anda RASTGELE bir hisse aynı planla gölgede alınır; yöntemler bunu geçemiyorsa beceri yok demektir.

  python vurkac_robot.py test [N]   → son ~60 günün 5 dk verisiyle dener, docs/vurkac_test.json yazar (robotun başlangıç tecrübesi)"""
import copy
import json
import math
import os
import pickle
import random
import re
import sys
import threading
import time
from collections import deque

BAS, KOM, PENCERE = 100000.0, 0.0, 1200          # KOM 0: kullanıcı kararı (24.12.2026, komisyonu maliyete kendisi katıyor; Akbank tarifesi her yön %0,2 + BSMV). Makas ve kayma birer fiyat adımı olarak düşülür
YER, PAY = 5, 0.19                 # aynı anda en çok 5 hisse, her birine paranın ~%19'u
AC, SON_AL, KAPAT = 10 * 60 + 5, 17 * 60 + 25, 17 * 60 + 50
GUN_ZARAR = -2.0                   # gün içinde %2 kayıpta (küçük lotla denerken %0,7) yeni alım durur
UNUT = 0.995
KOLLAR = {
    "hizli":   {"ad": "Hızlı", "dus": 1.5, "don": 0.35, "hedef": 1.0, "stop": 0.9, "sure": 25},
    "sakin":   {"ad": "Teyitli", "dus": 2.0, "don": 0.8, "hedef": 1.5, "stop": 1.2, "sure": 50},
    "derin":   {"ad": "Derin dip", "dus": 3.0, "don": 0.6, "hedef": 2.0, "stop": 1.6, "sure": 60},
    "tepe":    {"ad": "Yarı yol", "dus": 2.0, "don": 0.4, "hedef": None, "stop": 1.2, "sure": 45},      # hedef: düşüşün %60'ını geri alması
    "iz":      {"ad": "Kovalayan", "dus": 2.0, "don": 0.5, "hedef": 6.0, "stop": 1.2, "sure": 120, "iz": 0.9},   # stop kârı arkadan izler
    "model":   {"ad": "Örüntü", "dus": 0, "don": 0, "hedef": 2.5, "stop": 1.3, "sure": 40, "iz": 0.9, "tip": "model"},   # hareket.py: yükselişten önceki ortak özellikler görülünce
}
import ustalar as US
for _k, _ad in US.AD.items():                    # 🎓 usta yöntemleri: ayarları her akşam okul.py seçer (docs/okul.json)
    KOLLAR[_k] = {"ad": _ad, "dus": 0, "don": 0, "hedef": 0, "stop": 0, "sure": 480, "tip": "usta", "p": US.IZGARA[_k][0], "r": 2.0}
USTA = list(US.AD)
DENEME_TL, DENEME_N = 1500.0, 12                 # kanıtlanmış yöntem yokken: işlem başına en çok bu tutar, günde en çok bu kadar deneme
NEDEN = {"piyasa": "piyasa düşerken yakalandım", "gitmedi": "alır almaz düştü, giriş yanlıştı", "geri": "kârdaydım, geri verdim", "masraf": "fiyat kıpırdadı ama alış-satış farkını karşılamadı", "sure": "beklediğim hareket gelmedi, süre doldu", "stop": "önce gitti sonra döndü, stop çalıştı"}
DIP_KOL = [k for k in KOLLAR if not KOLLAR[k].get("tip")]
ETIKET = {"e-": "endeks düşerken", "e0": "endeks yatayken", "e+": "endeks yükselirken", "s1": "10:00–11:00 arası", "s2": "11:00–14:00 arası", "s3": "14:00–16:30 arası", "s4": "16:30 sonrası",
          "g-": "gün içinde %4'ten çok düşmüş hissede", "g0": "günü hafif ekside hissede", "g+": "günü artıda hissede", "h1": "5 dakikadan hızlı düşüşte", "h2": "yavaş düşüşte",
          "a1": "fiyat adımı küçük hissede", "a2": "fiyat adımı kaba hissede",
          "c+": "çakılma puanı yüksek hissede", "c0": "çakılma puanı normal hissede", "y+": "yükseliş puanı yüksek hissede", "y0": "yükseliş puanı normal hissede"}
AYAR = {"stop_k": 1.0, "hedef_k": 1.0, "koru": 1.3, "teyit": 0.0}
AYAR_AD = {"stop_k": "stop mesafesi", "hedef_k": "kâr hedefi", "koru": "kârı koruma eşiği", "teyit": "dönüş teyidi"}


def adim(p):
    for ust, a in ((20, .01), (50, .02), (100, .05), (250, .1), (500, .25), (1000, .5), (2500, 1.0)):
        if p < ust:
            return a
    return 2.5


def yuv(p, yukari=False):
    a = adim(p)
    return round((math.ceil(p / a - 1e-9) if yukari else math.floor(p / a + 1e-9)) * a, 2)


def net(giris, cikis):
    return (cikis * (1 - KOM) / (giris * (1 + KOM)) - 1) * 100


def saat(dk):
    return f"{int(dk) // 60:02d}:{int(dk) % 60:02d}"


# ---- unutan ortalama: [ağırlık, toplam, kare toplam]
def ekle(z, x, w=1.0):
    z[0], z[1], z[2] = z[0] * UNUT + w, z[1] * UNUT + w * x, z[2] * UNUT + w * x * x


def ort(z):
    return z[1] / z[0] if z[0] else 0.0


def sapma(z):
    return math.sqrt(max(0.05, z[2] / z[0] - ort(z) ** 2)) if z[0] else 1.0


def yeni_durum():
    return {"surum": 1, "nakit": BAS, "acik": [], "islem": [], "olay": [], "ders": [], "no": 0, "gun": None, "gun_bas": BAS, "gun_n": 0, "gun_kaz": 0, "gun_durdu": False,
            "gunler": [], "egri": [], "n": 0, "kaz": 0, "kz": 0.0, "kol": {k: [0.0, 0.0, 0.0] for k in KOLLAR}, "kol_n": {k: 0 for k in KOLLAR}, "genel": [0.0, 0.0, 0.0],
            "et": {}, "kural": {}, "ayar": dict(AYAR), "deney": None, "hata": {}, "takip": [], "golge": [], "golge_n": 0, "tohum": False, "kontrol": [0.0, 0.0, 0.0], "kontrol_n": 0,
            "kolk": {k: [0.0, 0.0, 0.0] for k in KOLLAR}, "oto": {}, "oto_gun": {}, "deneme_n": 0, "oto_son": None, "gk": {}, "gk_gun": {}}


class Motor:
    def __init__(self, durum=None):
        self.S = yeni_durum()
        for k, v in (durum or {}).items():
            if k in self.S:
                self.S[k] = v
        for k in KOLLAR:
            self.S["kol"].setdefault(k, [0.0, 0.0, 0.0]); self.S["kol_n"].setdefault(k, 0); self.S["kolk"].setdefault(k, [0.0, 0.0, 0.0])
        for k, v in AYAR.items():
            self.S["ayar"].setdefault(k, v)
        self.U = None                                    # akşam okulu sonucu
        self.iz, self.son, self.chg, self.bekle, self.supheli, self.radar = {}, {}, {}, {}, {}, []
        self.H, self.mum, self.g, self.tahmin, self.son_bar, self.son_usta = None, {}, {}, {}, None, None
        self.surekli, self.sem, self.zar = False, [], random.Random(7)

    # ---------- kayıt ----------
    def olay(self, t, tip, **k):
        self.S["no"] += 1
        self.S["olay"] = (self.S["olay"] + [dict({"id": self.S["no"], "t": int(t), "tip": tip}, **k)])[-40:]

    def ders(self, t, tip, metin):
        metin = re.sub(r"(?<=\d)\.(?=\d)", ",", metin)          # 65.18 → 65,18
        self.S["ders"] = (self.S["ders"] + [{"t": int(t), "tip": tip, "m": metin}])[-40:]
        self.olay(t, "ders", m=metin)

    def deger(self):
        return self.S["nakit"] + sum(z["lot"] * self.son.get(z["s"], (0, z["g"]))[1] for z in self.S["acik"])

    # ---------- öğrenme ----------
    def puan(self, k):
        z = self.S["kol"][k]
        return z[1] / (z[0] + 15)                       # az veride sıfıra çekilir

    def en_iyi(self):
        return max([self.puan(k) for k in KOLLAR if self.S["kol"][k][0] >= 12] or [0.0])

    def kanitli(self, k):
        """Büyük para sadece kanıta. Tek şanslı gün kanıt değildir: en az 10 ayrı günde denenmiş, günlük ortalamaları masraf sonrası kârlı ve aynı andaki
        rastgele alımdan iyi, ikisi de şansla açıklanması zor (gün bazında t ≥ 2). Ya da akşam okulunu geçmiş ve canlıda bozulmamış."""
        L = self.S["gk"].get(k, []); z = self.S["kol"][k]
        def saglam(v):
            o = sum(v) / len(v); s_ = math.sqrt(sum((x - o) ** 2 for x in v) / (len(v) - 1)); return o > 0.05 and o / (s_ / math.sqrt(len(v)) + 1e-9) >= 2
        if len(L) >= 10 and saglam([q[0] for q in L]) and saglam([q[1] for q in L]) and ort(z) > 0:
            return True
        okul = next((y for y in (self.U or {}).get("yontem", []) if y["k"] == k), None)
        return bool(okul and okul["izin"] and (z[0] < 12 or ort(z) > 0))

    def secili(self):
        """Paranın gideceği kollar: kanıtlılar; hiç yoksa küçük tutarla denenen en iyiler."""
        K = [k for k in KOLLAR if self.kanitli(k)]
        if K:
            return K
        en = self.en_iyi()
        model_ok = ((((self.H or {}).get("sinama") or {}).get("al") or {}).get("net") or -1) > 0       # sınamada masrafı geçemeyen model önce gölgede kanıtlasın
        return [k for k in KOLLAR if (self.S["kol"][k][0] < 12 and (k != "model" or model_ok)) or (self.S["kol"][k][0] >= 12 and self.puan(k) >= en - 0.06)]

    def doz(self):
        """1: kanıtlı yöntem var, tam tutar · 0: kanıt yok, işlem başına en çok DENEME_TL."""
        return 1.0 if any(self.kanitli(k) for k in KOLLAR) else 0.0

    def otopsi(self, z, n):
        """Bu işlem neden kaybetti? (tek neden, en açıklayıcı olandan başlayarak)"""
        x = self.son.get("XU100", (0, None))[1]; mx = (z["mx"] / z["g"] - 1) * 100
        if z.get("xu") and x and (x / z["xu"] - 1) * 100 <= -0.25:
            return "piyasa"
        if mx >= 0.8:
            return "geri"
        if n > -2.1 * adim(z["g"]) / z["g"] * 100:
            return "masraf"
        return "gitmedi" if mx < 0.25 else "sure" if z.get("nd") == "sure" else "stop"

    def gun_sonucu(self, t):
        """Kapanışta: bugünkü kayıp denemelerin otopsisi → ders + gerekiyorsa tek bir ayar denemesi."""
        S = self.S; O = S["oto_gun"]; n = sum(v[0] for v in O.values())
        if S["oto_son"] == S["gun"] or n < 15:
            return
        S["oto_son"] = S["gun"]
        L = sorted(O.items(), key=lambda q: q[1][1])[:2]
        self.ders(t, "otopsi", f"Bugünün otopsisi, {n} kayıp deneme: " + " · ".join(f"%{v[0] / n * 100:.0f} {NEDEN[k]}" for k, v in L) + ".")
        if L[0][0] == "gitmedi" and O["gitmedi"][0] / n >= .4 and not S["deney"] and S["ayar"]["teyit"] < .6:
            S["deney"] = {"a": "teyit", "eski": S["ayar"]["teyit"], "once": round(ort(S["genel"]), 3), "n": 0, "top": 0.0}
            S["ayar"]["teyit"] = round(S["ayar"]["teyit"] + .15, 2)
            self.ders(t, "ayar", "Çoğu kayıp daha ilk anda başlıyor: erken alıyorum. Dipten dönüşün biraz daha belirginleşmesini bekleyeceğim.")

    def ogren(self, t, z, n):
        """Gölge işlem kapandı: kol, etiket ve (varsa) ayar deneyi güncellenir."""
        S = self.S
        if z.get("r"):
            S["kontrol_n"] += 1; ekle(S["kontrol"], n); ekle(S["kolk"][z["k"]], n); q = S["gk_gun"].setdefault(z["k"], [0, 0.0, 0, 0.0]); q[2] += 1; q[3] += n; return
        q = S["gk_gun"].setdefault(z["k"], [0, 0.0, 0, 0.0]); q[0] += 1; q[1] += n
        if n < 0:
            q = self.otopsi(z, n)
            for O in (S["oto"], S["oto_gun"]):
                v = O.setdefault(q, [0, 0.0]); v[0] += 1; v[1] = round(v[1] + n, 3)
        S["golge_n"] += 1; S["kol_n"][z["k"]] += 1
        ekle(S["kol"][z["k"]], n); ekle(S["genel"], n, 0.25)
        for e in z["et"]:                                # aynı fırsatı 5 kol birden denediği için çeyrek ağırlık
            ekle(S["et"].setdefault(e, [0.0, 0.0, 0.0]), n, 0.25)
            E, G = S["et"][e], S["genel"]
            tt = (ort(E) - ort(G)) / (sapma(E) / math.sqrt(max(1, E[0])))
            if e not in S["kural"] and E[0] >= 10 and ort(E) < 0 and tt < -2.0 and not any(x[0] == e[0] for x in S["kural"]):
                S["kural"][e] = {"t": int(t), "ort": round(ort(E), 2)}
                self.ders(t, "kural", f"{ETIKET[e].capitalize()} aldıklarım ortalama %{ort(E):+.2f}; genel ortalamam %{ort(G):+.2f}. Artık {ETIKET[e]} almıyorum.")
            elif e in S["kural"] and (tt > -0.8 or ort(E) > 0.05):
                S["kural"].pop(e)
                self.ders(t, "kural", f"{ETIKET[e].capitalize()} alımlar gölgede düzeldi (ortalama %{ort(E):+.2f}); yasağı kaldırdım.")
        D = S["deney"]
        if D:
            D["n"] += 1; D["top"] += n
            if D["n"] >= 60:
                y = D["top"] / D["n"]
                if y < D["once"] - 0.08:
                    S["ayar"][D["a"]] = D["eski"]
                    self.ders(t, "ayar", f"{AYAR_AD[D['a']].capitalize()} değişikliği işe yaramadı (önce %{D['once']:+.2f}, sonra %{y:+.2f}); eski haline döndüm.")
                else:
                    self.ders(t, "ayar", f"{AYAR_AD[D['a']].capitalize()} değişikliğini tuttum (önce %{D['once']:+.2f}, sonra %{y:+.2f}).")
                S["deney"] = None

    def hata_say(self, t, tip):
        H = self.S["hata"]
        H[tip] = H.get(tip, 0) + 1
        if self.S["deney"]:
            return
        A, v = self.S["ayar"], lambda k: H.get(k, 0)
        yap = None
        if v("erken_stop") >= 4 and v("erken_stop") >= v("dogru_stop"):
            yap = ("stop_k", min(1.6, round(A["stop_k"] * 1.12, 2)), f"{v('erken_stop')} kez stop olup sattıktan sonra fiyat geri döndü. Stopu biraz genişletiyorum.")
        elif v("dogru_stop") >= 8 and v("dogru_stop") >= 4 * max(1, v("erken_stop")):
            yap = ("stop_k", max(0.75, round(A["stop_k"] * 0.92, 2)), f"{v('dogru_stop')} stopun çoğunda fiyat düşmeye devam etti. Stopu daraltıp daha erken çıkacağım.")
        elif v("erken_sat") >= 4 and v("erken_sat") >= v("iyi_sat"):
            yap = ("hedef_k", min(1.6, round(A["hedef_k"] * 1.12, 2)), f"{v('erken_sat')} kez sattıktan sonra yükseliş sürdü. Kâr hedefini büyütüyorum.")
        elif v("geri_verdi") >= 4:
            yap = ("koru", max(0.8, round(A["koru"] - 0.15, 2)), f"{v('geri_verdi')} kez kârdayken zarara döndüm. Kârı daha erken kilitleyeceğim.")
        if yap:
            for k in {"stop_k": ("erken_stop", "dogru_stop"), "hedef_k": ("erken_sat", "iyi_sat"), "koru": ("geri_verdi",)}[yap[0]]:
                H[k] = 0
            if yap[1] != A[yap[0]]:
                self.S["deney"] = {"a": yap[0], "eski": A[yap[0]], "once": round(ort(self.S["genel"]), 3), "n": 0, "top": 0.0}
                A[yap[0]] = yap[1]
                self.ders(t, "ayar", yap[2])

    # ---------- işlem ----------
    def plan(self, k, p, dip, tepe):
        K, A = KOLLAR[k], self.S["ayar"]
        g = round(p + adim(p), 2)                                                # alış: bir adım yukarıdan
        if K.get("tip") == "usta":                                               # okulda sınanan planın aynısı: stop sinyalden, hedef riskin katı
            st = yuv(min(dip, g * 0.997))
            return g, st, yuv(g + K["r"] * (g - st) if K["r"] else g * 1.3, True)
        s = K["stop"] * A["stop_k"] / 100
        st = yuv(max(g * (1 - 1.7 * s), min(g * (1 - s), dip - adim(dip))))
        hd = g + (tepe - dip) * 0.6 * A["hedef_k"] - (p - dip) if K["hedef"] is None else g * (1 + K["hedef"] * A["hedef_k"] / 100)
        return g, st, yuv(max(hd, g * 1.008), True)

    def cik_mi(self, z, p, t, dk):
        """Açık (ya da gölge) işlem: stopu günceller, çıkış nedenini döndürür."""
        z["mx"] = max(z["mx"], p)
        kar = (z["mx"] / z["g"] - 1) * 100
        K = KOLLAR[z["k"]]; usta = K.get("tip") == "usta"
        if K.get("iz") and (usta or kar >= 0.9):
            z["st"] = max(z["st"], yuv(z["mx"] * (1 - K["iz"] / 100)))
        if not usta and kar >= self.S["ayar"]["koru"]:
            z["st"] = max(z["st"], yuv(z["g"] * 1.004, True))
        if p <= z["st"]:
            return "iz" if z["st"] > z["g"] else "stop"
        if p >= z["hd"]:
            return "hedef"
        if t - z["t"] > KOLLAR[z["k"]]["sure"] * 60:
            return "sure"
        return "gun_sonu" if dk >= KAPAT else None

    def cikis(self, z, p, neden):
        """Satış fiyatı: hedefte en çok hedef; stopta gerçek fiyat (geçmiş testinde mum içi kesintisiz harekette stop fiyatı); hepsi bir adım aşağıdan."""
        if neden == "hedef":
            p = min(p, z["hd"])
        elif neden in ("stop", "iz") and self.surekli:
            p = max(p, z["st"])
        return round(p - adim(p - 1e-9), 2)

    def al(self, t, sym, k, p, dip, tepe, et, neden):
        S = self.S
        g, st, hd = self.plan(k, p, dip, tepe)
        tam = self.doz() > 0
        if not tam and S["deneme_n"] >= DENEME_N:
            return False
        butce = min(self.deger() * PAY if tam else DENEME_TL, S["nakit"] / (1 + KOM))
        lot = int(butce / g)
        if lot < 1 or lot * g < 1000:
            return False
        S["nakit"] = round(S["nakit"] - lot * g * (1 + KOM), 2); S["deneme_n"] += not tam
        S["acik"].append({"s": sym, "k": k, "g": g, "lot": lot, "t": int(t), "st": st, "hd": hd, "mx": p, "mn": p, "et": et, "dip": dip, "tepe": tepe, "iz": [[int(t), p]], "xu": self.son.get("XU100", (0, None))[1]})
        self.olay(t, "al", s=sym, p=g, lot=lot, k=k, st=st, hd=hd, m=neden.replace(".", ","))
        return True

    def sat(self, t, z, p, neden):
        S = self.S
        c = self.cikis(z, p, neden)
        n = net(z["g"], c)
        tl = z["lot"] * (c * (1 - KOM) - z["g"] * (1 + KOM))
        S["nakit"] = round(S["nakit"] + z["lot"] * c * (1 - KOM), 2)
        S["acik"].remove(z)
        S["n"] += 1; S["kaz"] += n > 0; S["kz"] = round(S["kz"] + tl, 2); S["gun_n"] += 1; S["gun_kaz"] += n > 0
        S["islem"] = (S["islem"] + [{"s": z["s"], "k": z["k"], "g": z["g"], "c": c, "lot": z["lot"], "t": z["t"], "t2": int(t), "net": round(n, 2), "tl": round(tl, 1), "neden": neden, **({"oto": self.otopsi(dict(z, nd=neden), n)} if n < 0 else {})}])[-60:]
        self.olay(t, "sat", s=z["s"], p=c, lot=z["lot"], k=z["k"], net=round(n, 2), tl=round(tl), neden=neden)
        self.bekle[z["s"], "al"] = t + 600
        if n <= 0 and (z["mx"] / z["g"] - 1) * 100 >= 0.8:
            self.ders(t, "hata", f"{z['s']}: %{(z['mx'] / z['g'] - 1) * 100:.1f} kârdaydım, bekleyip %{n:+.1f} ile çıktım. Hata: kârı geri verdim.")
            self.hata_say(t, "geri_verdi")
        if neden in ("stop", "hedef", "iz", "sure"):
            S["takip"].append({"s": z["s"], "c": c, "g": z["g"], "t": int(t), "neden": neden, "net": round(n, 2), "mx": p, "mn": p, "et": z["et"]})

    def takip_et(self, t, gun_sonu=False):
        """Satıştan sonraki 20 dk: karar doğru muydu?"""
        kalan = []
        for z in self.S["takip"]:
            p = self.son.get(z["s"], (0, None))[1]
            if p:
                z["mx"], z["mn"] = max(z["mx"], p), min(z["mn"], p)
            if t - z["t"] < 1200 and not gun_sonu:
                kalan.append(z); continue
            yuk = (z["mx"] / z["c"] - 1) * 100
            if z["neden"] == "stop":
                if z["mx"] >= z["g"] * 1.002:
                    self.ders(t, "hata", f"{z['s']}: stop {z['c']:.2f}, 20 dk içinde fiyat yine {z['mx']:.2f}. Hata: stop dardı."); self.hata_say(t, "erken_stop")
                else:
                    self.hata_say(t, "dogru_stop")
                    if z["mn"] < z["c"] * 0.99:
                        self.ders(t, "dogru", f"{z['s']}: stopla çıktım ({z['c']:.2f}), sonra {z['mn']:.2f} gördü. Doğru karar.")
            elif z["neden"] in ("hedef", "iz"):
                if yuk >= 1.2:
                    self.ders(t, "hata", f"{z['s']}: satış {z['c']:.2f}, sonra fiyat {z['mx']:.2f} oldu (%{yuk:.1f} kaçtı). Hata: erken sattım."); self.hata_say(t, "erken_sat")
                else:
                    self.hata_say(t, "iyi_sat")
            elif z["net"] < 0:
                self.ders(t, "hata", f"{z['s']}: beklediğim yükseliş gelmedi, süre dolunca %{z['net']:+.1f} ile çıktım.")
        self.S["takip"] = kalan

    # ---------- her adım ----------
    def fiyat(self, t, sym, p, chg=None):
        """Yeni fiyatı kaydeder; bir anda %4'ten çok sıçrayan fiyat ikinci kez gelmeden sayılmaz."""
        if not p or p <= 0:
            return
        e = self.son.get(sym)
        if e and t - e[0] < 120 and abs(p / e[1] - 1) > 0.04 and self.supheli.get(sym) != p:
            self.supheli[sym] = p
            return
        self.supheli.pop(sym, None)
        self.son[sym] = (t, p)
        if chg is not None:
            self.chg[sym] = chg
        D = self.iz.setdefault(sym, deque())
        if not D or D[-1][1] != p or t - D[-1][0] >= 15:
            D.append((t, p))
        while D and t - D[0][0] > PENCERE:
            D.popleft()

    def etiketler(self, t, dk, sym, p, t_tepe, t_dip):
        X, et = self.iz.get("XU100"), []
        if X and len(X) > 3:
            d = (X[-1][1] / next((z[1] for z in X if X[-1][0] - z[0] <= 900), X[0][1]) - 1) * 100
            et.append("e-" if d < -0.12 else "e+" if d > 0.12 else "e0")
        et.append("s1" if dk < 660 else "s2" if dk < 840 else "s3" if dk < 990 else "s4")
        c = self.chg.get(sym)
        if c is not None:
            et.append("g-" if c < -4 else "g0" if c < 0 else "g+")
        et.append("h1" if t_dip - t_tepe < 300 else "h2")
        et.append("a2" if adim(p) / p > 0.002 else "a1")
        T = self.tahmin.get(sym)
        if T:
            et += ["c+" if T[1] >= self.H["model"]["risk"] else "c0", "y+" if T[0] >= self.H["model"]["umut"] else "y0"]
        return et

    def gun_basla(self, gun):
        S = self.S
        if S["gun"] == gun:
            return
        if S["gun"] and (S["gun_n"] or S["egri"]):
            S["gunler"] = (S["gunler"] + [[S["gun"], round(self.deger()), round(self.deger() - S["gun_bas"]), S["gun_n"], S["gun_kaz"]]])[-90:]
        for k, (n, t_, m, r) in S["gk_gun"].items():                 # günün özeti: [ortalama, rastgeleden fark, deneme]; en az 3 deneme olan gün sayılır
            if n >= 3 and m:
                S["gk"][k] = (S["gk"].get(k, []) + [[round(t_ / n, 3), round(t_ / n - r / m, 3), n]])[-60:]
        S.update({"gun": gun, "gk_gun": {}, "deneme_n": 0, "oto_gun": {}, "gun_n": 0, "gun_kaz": 0, "gun_durdu": False, "egri": [], "golge": [], "takip": []})
        self.iz, self.bekle, self.supheli, self.radar = {}, {}, {}, []
        self.mum, self.g, self.tahmin, self.son_bar, self.son_usta = {}, {}, {}, None, None
        self.son = {z["s"]: self.son.get(z["s"], (0, z["g"])) for z in S["acik"]}
        S["gun_bas"] = round(self.deger(), 2)

    def mumla(self, dk, sym, g):
        """Canlı fiyattan 5 dakikalık mum (hareket.py özellikleri için). g: {c, chg, o, h, l, v} · v: günün toplam hacmi."""
        p, i = g.get("c"), int((dk - 600) // 5)
        if not p or i < 0:
            return
        self.g[sym] = g
        B = self.mum.setdefault(sym, [])
        if B and B[-1][0] == i:
            z = B[-1]; z[2], z[3], z[4], z[5] = max(z[2], p), min(z[3], p), p, g.get("v") or z[5]
        else:
            B.append([i, B[-1][4] if B else p, p, p, p, g.get("v")])

    def oruntu(self, i):
        """Biten mumla (i-1) bütün hisselerin yükseliş / çakılma olasılığı: arşivdekiyle aynı fonksiyon."""
        import numpy as np
        import hareket as HK
        W, son = HK.W, i - 1
        s = [k for k in self.H["bilgi"] if k in self.mum and self.mum[k][0][0] <= son - 6 and self.mum[k][-1][0] >= son - 3 and self.g[k].get("o")]
        if len(s) < 5 or son < 6 or son >= HK.BAR:
            return {}
        A = np.full((len(s), W, 5), np.nan)
        for j, k in enumerate(s):
            M, onc = {z[0]: z for z in self.mum[k]}, None
            for q in range(son - 15, son + 1):
                z, w = M.get(q), q - son + W - 1
                if w >= 0:
                    if z:
                        A[j, w] = [z[1], z[2], z[3], z[4], max(0, z[5] - onc[5]) if onc and z[5] and onc[5] else np.nan]
                    elif onc:
                        A[j, w] = [onc[4]] * 4 + [0]
                onc = z or onc
        X, xg = {z[0]: z[4] for z in self.mum.get("XU100", [])}, self.g.get("XU100") or {}
        al = lambda f: np.array([f(k) if f(k) is not None else np.nan for k in s], float)
        G = {"ac": al(lambda k: self.g[k]["o"]), "tepe": al(lambda k: self.g[k].get("h")), "dip": al(lambda k: self.g[k].get("l")), "kum": al(lambda k: self.g[k].get("v")),
             "onc": al(lambda k: self.g[k]["c"] / (1 + self.g[k]["chg"] / 100) if self.g[k].get("chg") is not None else None), "ort": al(lambda k: self.H["bilgi"][k][0]), "r5g": al(lambda k: self.H["bilgi"][k][1]),
             "pay": self.H["pay"][son], "x15": (X[son] / X[son - 3] - 1) * 100 if son in X and son - 3 in X else None, "xg": xg.get("chg"), "saat": 10 + i / 12}
        pu, pd = HK.olasilik(self.H["model"], HK.ozellikler(*(A[:, :, j] for j in range(5)), G))
        return {k: (float(pu[j]), float(pd[j])) for j, k in enumerate(s) if np.isfinite(pu[j]) and np.isfinite(pd[j])}

    def okula_bak(self, U):
        """Akşam okulunun seçtiği ayarları al."""
        self.U = U
        for y in (U or {}).get("yontem", []):
            if y["k"] in USTA and y.get("p"):
                C = US.CIKIS[y["cik"]]; KOLLAR[y["k"]].update(p=tuple(y["p"]), r=C["r"], iz=C["iz"], sure=C["sure"])

    def ustalar(self, t, b, semboller, golge, secili):
        """Biten b. mumda usta kalıpları (okuldakiyle aynı fonksiyon). Günün ilk mumundan beri kaydı olmayan hisse atlanır."""
        if b < 3 or b >= 89:
            return
        for sym in semboller:
            B, g, bl = self.mum.get(sym), self.g.get(sym) or {}, (self.U.get("bilgi") or {}).get(sym)
            c = g.get("chg")
            if not B or not bl or B[0][0] > 0 or c is None or not (-8.5 < c < 8.5) or t - self.son.get(sym, (0, 0))[0] > 90:
                continue
            o, h, l, k_, v, onc, j = [], [], [], [], [], 0.0, 0
            for i in range(b + 1):                                    # boş mum: son fiyat, hacim 0
                if j < len(B) and B[j][0] == i:
                    z = B[j]; j += 1
                    o.append(z[1]); h.append(z[2]); l.append(z[3]); k_.append(z[4]); v.append(max(0.0, (z[5] or onc) - onc)); onc = z[5] or onc
                else:
                    o.append(k_[-1]); h.append(k_[-1]); l.append(k_[-1]); k_.append(k_[-1]); v.append(0.0)
            o[0] = g.get("o") or o[0]; h[0], l[0] = max(h[0], o[0]), min(l[0], o[0])
            p = self.son[sym][1]
            if adim(p) / p > 0.003:
                continue
            for k in USTA:
                if (sym, k) in golge or t < self.bekle.get((sym, k), 0):
                    continue
                st = US.sinyal(US.NO[k], *KOLLAR[k]["p"], o, h, l, k_, v, b, g["c"] / (1 + c / 100), bl[1], bl[0] * self.U["pay"][b])
                if st > 0 and st < p:
                    self.dene(t, sym, k, p, st, p, self.etiketler(t, 600 + (b + 1) * 5, sym, p, t, t), "usta kalıbı: " + US.ANLAT[k], secili)
                    self.bekle[sym, k] = t + 86400                    # okulda da günde bir: ilk sinyal

    def dene(self, t, sym, k, p, dip, tepe, et, neden, secili):
        """Sinyal: gölgede her zaman, kol seçiliyse ve kurallar izin veriyorsa parayla da."""
        S = self.S
        self.bekle[sym, k] = t + 1200
        g, st, hd = self.plan(k, p, dip, tepe)
        S["golge"].append({"s": sym, "k": k, "g": g, "t": int(t), "st": st, "hd": hd, "mx": p, "et": et, "xu": self.son.get("XU100", (0, None))[1]})
        aday = [x for x in self.sem if x != sym and x in self.son and t - self.son[x][0] <= 90 and -9 < (self.chg.get(x) or 0) < 8.5]
        if aday:                                             # kontrol: aynı an, aynı plan, rastgele hisse
            x = self.zar.choice(aday); q = self.son[x][1]; g, st, hd = self.plan(k, q, q * dip / p, q * tepe / p)
            S["golge"].append({"s": x, "k": k, "g": g, "t": int(t), "st": st, "hd": hd, "mx": q, "et": [], "r": 1})
        if (k in secili and not S["gun_durdu"] and len(S["acik"]) < YER and not any(z["s"] == sym for z in S["acik"]) and t >= self.bekle.get((sym, "al"), 0)
                and not any(e in S["kural"] for e in et)):
            self.al(t, sym, k, p, dip, tepe, et, neden)

    def adim(self, t, dk, gun, semboller):
        """Fiyatlar self.fiyat ile girildikten sonra: çıkışlar → gölgeler → yeni sinyaller."""
        self.gun_basla(gun)
        self.sem = [x for x in semboller if x != "XU100"]
        S = self.S
        taze = lambda s: s in self.son and t - self.son[s][0] <= 90
        for z in list(S["acik"]):
            if not taze(z["s"]):
                continue
            p = self.son[z["s"]][1]
            z["mn"] = min(z["mn"], p)
            if t - z["iz"][-1][0] >= 10:
                z["iz"] = (z["iz"] + [[int(t), p]])[-70:]
            neden = self.cik_mi(z, p, t, dk)
            if neden and (self.chg.get(z["s"]) or 0) > -9.85:       # tabanda alıcı yok: satamazsın, beklersin
                self.sat(t, z, p, neden)
        kalan = []
        for z in S["golge"]:
            if not taze(z["s"]):
                if dk < KAPAT + 5:
                    kalan.append(z)
                continue
            p = self.son[z["s"]][1]
            neden = self.cik_mi(z, p, t, dk)
            if neden and (self.chg.get(z["s"]) or 0) > -9.85:
                z["nd"] = neden
                self.ogren(t, z, max(-8.0, min(8.0, net(z["g"], self.cikis(z, p, neden)))))
            else:
                kalan.append(z)
        S["golge"] = kalan
        self.takip_et(t, dk >= KAPAT + 5)
        if dk >= KAPAT + 5:
            self.gun_sonucu(t)
        v = self.deger()
        if not S["egri"] or t - S["egri"][-1][0] >= 120:
            S["egri"] = (S["egri"] + [[int(t), round(v)]])[-260:]
        if not S["gun_durdu"] and (v / S["gun_bas"] - 1) * 100 <= GUN_ZARAR * (1.0 if self.doz() else 0.35):
            S["gun_durdu"] = True
            self.ders(t, "fren", f"Bugün %{(v / S['gun_bas'] - 1) * 100:.1f} kaybettim. Yeni alımı bugünlük durdurdum; gölgede denemeye devam ediyorum.")
        if not (AC <= dk <= SON_AL):
            self.radar = []
            return
        secili, radar = self.secili(), []
        golge = {(z["s"], z["k"]) for z in S["golge"] if not z.get("r")}
        i = int((dk - 600) // 5)
        if self.U and i != self.son_usta:                             # yeni 5 dk mumu: usta yöntemleri
            self.son_usta = i; self.ustalar(t, i - 1, semboller, golge, secili)
        if self.H and i != self.son_bar:                              # yeni 5 dk mumu: örüntü puanları
            self.son_bar, m = i, self.H["model"]
            self.tahmin = self.oruntu(i)
            for sym in sorted(semboller, key=lambda z: self.tahmin.get(z, (0, 1))[1] - self.tahmin.get(z, (0, 1))[0]):
                T, c = self.tahmin.get(sym), self.chg.get(sym) or 0
                if not T or T[0] - T[1] < m["al"] or not taze(sym) or not (-9 < c < 8.5) or (sym, "model") in golge or t < self.bekle.get((sym, "model"), 0):
                    continue
                p = self.son[sym][1]
                if adim(p) / p <= 0.004:
                    self.dene(t, sym, "model", p, min(z[3] for z in self.mum[sym][-4:]), p, self.etiketler(t, dk, sym, p, t, t), f"yükseliş öncesi örüntü: 30 dk içinde %3 yükseliş ihtimali %{T[0] * 100:.0f}, çakılma %{T[1] * 100:.0f}", secili)
        for sym in semboller:
            D = self.iz.get(sym)
            if sym == "XU100" or not D or len(D) < 6 or D[-1][0] - D[0][0] < 240 or not taze(sym):
                continue
            p, c = self.son[sym][1], self.chg.get(sym) or 0
            i, tepe = max(enumerate(z[1] for z in D), key=lambda z: (z[1], z[0]))
            dip, t_dip = tepe, D[i][0]
            for j in range(i, len(D)):
                if D[j][1] <= dip:
                    dip, t_dip = D[j][1], D[j][0]
            dus, don = (dip / tepe - 1) * 100, (p / dip - 1) * 100
            if dus > -1.2:
                continue
            radar.append([sym, round(p, 2), round(dus, 2), round(don, 2)])
            if not (-9 < c < 8.5) or t - t_dip > 600 or p >= tepe * 0.996 or p - dip < 2 * adim(p) - 1e-9 or adim(p) / p > 0.004:
                continue
            et = None
            for k in sorted(DIP_KOL, key=lambda k_: -self.puan(k_)):
                K, ty = KOLLAR[k], S["ayar"]["teyit"]
                if -dus < K["dus"] or not (K["don"] + ty <= don <= K["don"] + ty + 0.8) or (sym, k) in golge or t < self.bekle.get((sym, k), 0):
                    continue
                et = et or self.etiketler(t, dk, sym, p, D[i][0], t_dip)
                self.dene(t, sym, k, p, dip, tepe, et, f"tepeden %{-dus:.1f} düştü, dipten %{don:.1f} döndü", secili)
        self.radar = sorted(radar, key=lambda z: z[2])[:12]

    # ---------- dışarı ----------
    def tohumla(self, T):
        """Geçmiş testin sonuçları başlangıç tecrübesi olur (en çok 40 işlem ağırlığında; canlı sonuçlar zamanla baskın çıkar)."""
        S = self.S
        if S["tohum"] or not T or not T.get("tohum"):
            return
        for ad, ust in (("kol", 40), ("et", 25)):
            for k, z in T["tohum"][ad].items():
                if z[0] and (ad == "et" and k in ETIKET or k in KOLLAR):
                    o = min(1, ust / z[0]); Z = S[ad].setdefault(k, [0.0, 0.0, 0.0])
                    S[ad][k] = [Z[0] + z[0] * o, Z[1] + z[1] * o, Z[2] + z[2] * o]
        G = T["tohum"]["genel"]; o = min(1, 40 / G[0]) if G[0] else 0
        S["genel"] = [S["genel"][i] + G[i] * o for i in range(3)]
        S["tohum"] = True

    def paket(self, t):
        """Siteye ve kalıcı kayda giden tek kayıt: durum + ekranda lazım olan hesaplar."""
        S = copy.deepcopy(self.S)
        S["golge"] = S["golge"][-60:]
        return {"t": round(t, 1), "durum": S, "deger": round(self.deger(), 1), "radar": self.radar, "secili": self.secili(), "doz": self.doz(), "kanit": [k for k in KOLLAR if self.kanitli(k)], "deneme": [DENEME_TL, self.S["deneme_n"], DENEME_N],
                "oto": [[k, NEDEN[k], v[0], round(v[1], 1)] for k, v in sorted(self.S["oto"].items(), key=lambda q: q[1][1])], "kontrol": [self.S["kontrol_n"], round(ort(self.S["kontrol"]), 2)],
                "tahmin": [[k, round(self.tahmin[k][0] * 100, 1), round(self.tahmin[k][1] * 100, 1)] for k in dict.fromkeys(
                    sorted(self.tahmin, key=lambda z: self.tahmin[z][1] - self.tahmin[z][0])[:8] + sorted(self.tahmin, key=lambda z: -self.tahmin[z][1])[:8] + [z["s"] for z in self.S["acik"] if z["s"] in self.tahmin])],
                "f": {z["s"]: self.son[z["s"]][1] for z in S["acik"] if z["s"] in self.son},
                "kollar": [[k, KOLLAR[k]["ad"], S["kol_n"][k], round(ort(S["kol"][k]), 2), round(self.puan(k), 3), KOLLAR[k]["dus"], KOLLAR[k]["don"], round(ort(S["kolk"][k]), 2), KOLLAR[k].get("tip"), len(S["gk"].get(k, []))] for k in KOLLAR],
                "kurallar": [[e, ETIKET[e], round(ort(S["et"][e]), 2)] for e in S["kural"] if e in S["et"]]}


# ---------- canlı (hisse_alarm.py içinde ayrı iş parçacığı) ----------
MOTOR, KILIT = [None], threading.Lock()
HAFIZA, KISA = "/tmp/vurkac_hafiza.pkl", ("iz", "son", "chg", "bekle", "mum", "g", "tahmin", "son_bar", "son_usta")


def sabahi_doldur(M, syms, gun):
    """Günün başındaki eksik mumlar (Yahoo 5 dk, ~15 dk gecikmeli); hacim günün toplamı olarak yazılır."""
    try:
        import yfinance as yf
        for i in range(0, len(syms), 60):
            df = yf.download([s + ".IS" for s in syms[i:i + 60]], period="1d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
            for s in syms[i:i + 60]:
                try:
                    x = df[s + ".IS"].dropna(subset=["Close"])
                except KeyError:
                    continue
                x.index = x.index.tz_convert("Europe/Istanbul"); Y, top = [], 0.0
                for q, o, h, l, c, v in zip(x.index, x["Open"], x["High"], x["Low"], x["Close"], x["Volume"].fillna(0)):
                    b = (q.hour * 60 + q.minute - 600) // 5; top += float(v)
                    if str(q.date()) == gun and 0 <= b < 96:
                        Y.append([int(b), float(o), float(h), float(l), float(c), top])
                with KILIT:
                    B = M.mum.setdefault(s, []); ilk = B[0][0] if B else 999
                    if M.S["gun"] == gun:
                        B[:0] = [z for z in Y if z[0] < ilk]
    except Exception as e:
        print("vur-kaç sabah mumları:", repr(e)[:120])


def dongu(H, istenen, data, dur, oku, yaz, now, gecikme, evre):
    """Kendi iş parçacığında döner; hata verse de elindeki hisselerin stop takibine dokunmaz. H: hisse_alarm._HIZLI (fiyatlar)."""
    likit = [x["s"] for x in (data or {}).get("stocks", []) if (x.get("hacim") or 0) >= 100 and x.get("p")]
    bekle = 3
    while MOTOR[0] is None and not dur.is_set():          # eski kayıt okunamadan başlama: tecrübenin üstüne boş kayıt yazılmasın
        try:
            v = oku() or {}
            M = Motor(v.get("durum"))
            for s, p in (v.get("f") or {}).items():
                M.son[s] = (0, p)
            try:
                M.tohumla(json.load(open(os.path.join("docs", "vurkac_test.json"), encoding="utf-8")))
            except FileNotFoundError:
                pass
            with KILIT:
                MOTOR[0] = MOTOR[0] or M
        except Exception as e:
            print("vur-kaç kaydı okunamadı:", repr(e)[:120])
            dur.wait(bekle); bekle = min(60, bekle * 2)
    tum_t, son_yaz, son_no, q_t, h_gun, hep, gun_dol = 0, 0, -1, 0, None, [], None
    try:                                                      # aynı makinede yeniden başlama (kod güncellemesi): fiyat izi ve bekleme süreleri kalsın
        with open(HAFIZA, "rb") as f:
            z = pickle.load(f)
        if time.time() - z["t"] < 600 and z["gun"] == str(now().date()) and MOTOR[0].S["gun"] == z["gun"] and not MOTOR[0].iz:
            for k in KISA:
                setattr(MOTOR[0], k, z[k])
    except Exception:
        pass
    son_haf = time.time()
    while not dur.is_set():
        t0 = time.time()
        try:
            n_ = now(); dk = n_.hour * 60 + n_.minute
            if n_.weekday() < 5 and 600 <= dk < 1080 and not evre()[0] and not gecikme():
                with KILIT:
                    if dur.is_set():
                        break
                    M = MOTOR[0]
                    M.gun_basla(str(n_.date()))
                    if h_gun != str(n_.date()):                       # günlük hareket ölçümü (dün akşamki model)
                        h_gun = str(n_.date())
                        try:
                            hj = json.load(open(os.path.join("docs", "hareket.json"), encoding="utf-8"))
                            yas = (n_.date() - n_.date().fromisoformat(hj["son"])).days if hj.get("model") else 99
                            M.H = hj if yas <= 6 else None            # akşam ölçümü günlerdir yenilenmediyse eski modelle oynama
                        except Exception as e:
                            M.H = None; print("vur-kaç hareket modeli yok:", repr(e)[:100])
                        try:
                            M.okula_bak(json.load(open(os.path.join("docs", "okul.json"), encoding="utf-8")))
                        except Exception as e:
                            print("vur-kaç okul:", repr(e)[:100])
                        hep = sorted(set((M.H or {}).get("bilgi") or []) | (set((M.U or {}).get("bilgi") or []) & set(likit)))
                    if dk > 606 and gun_dol != str(n_.date()):         # gün ortasında yeni makinede başladıysa sabahın mumlarını Yahoo'dan tamamla
                        gun_dol = str(n_.date())
                        if sum(1 for s in hep if (M.mum.get(s) or [[9]])[0][0] == 0) < len(hep) / 2:
                            threading.Thread(target=sabahi_doldur, args=(M, hep, gun_dol), daemon=True).start()
                    if H.get("tum_t") and H["tum_t"] != tum_t:
                        tum_t = H["tum_t"]
                        for s in likit:
                            g = H["tum"].get(s)
                            if g:
                                M.fiyat(tum_t, s, g.get("c"), g.get("chg"))
                        for s in hep:
                            if H["tum"].get(s):
                                M.mumla(dk, s, H["tum"][s])
                    if H.get("t") and H["t"] != q_t:
                        q_t = H["t"]; lk = set(likit) | {"XU100"} | {z["s"] for z in M.S["acik"]}
                        for s, g in list(H["q"].items()):
                            if s in lk:
                                M.fiyat(q_t, s, g.get("c"), g.get("chg"))
                                if s == "XU100":
                                    M.mumla(dk, s, g)
                    M.adim(t0, dk, str(n_.date()), likit)
                    # açık, izlenen ve dönmeye yakın hisseler saniyelik fiyata alınır
                    for s in [z["s"] for z in M.S["acik"]] + [z["s"] for z in M.S["takip"]] + [z[0] for z in M.radar[:10]]:
                        istenen[s] = t0
                    if t0 - son_haf > 20:
                        son_haf = t0
                        with open(HAFIZA + ".y", "wb") as f:
                            pickle.dump({"t": t0, "gun": M.S["gun"], **{k: getattr(M, k) for k in KISA}}, f)
                        os.replace(HAFIZA + ".y", HAFIZA)
                    yeni = M.S["no"] != son_no
                    pk = M.paket(t0) if (yeni and t0 - son_yaz >= 1) or t0 - son_yaz >= 5 else None
                if pk:
                    son_yaz = t0
                    if yaz(pk):
                        son_no = pk["durum"]["no"]
        except Exception as e:
            print("vur-kaç:", repr(e)[:200])
            dur.wait(5)
        dur.wait(max(0.2, 1 - (time.time() - t0)))


# ---------- geçmiş testi ----------
def gecmis(barlar, endeks=None, sinif=Motor, okul=None):
    """barlar: {sym: {gun: [(dk, o, h, l, c)], ...}}, önceki kapanış gün içinden hesaplanır. Mum içi sıra: yükselen mumda dip önce, düşende tepe önce."""
    M = sinif()
    M.okula_bak(okul)
    gunler = sorted({g for B in barlar.values() for g in B})
    kap = {}
    for gi, gun in enumerate(gunler):
        T, HM = {}, {}
        for s, B in list(barlar.items()) + ([("XU100", endeks)] if endeks else []):
            kum, tp, dp, ac = 0, 0, 1e18, None
            for dk, o, h, l, c, *v in B.get(gun, []):
                if v and okul:
                    kum += v[0]; tp, dp, ac = max(tp, h), min(dp, l), ac or o
                    HM.setdefault(dk, []).append((s, [int((dk - 600) // 5), o, h, l, c, kum], {"c": c, "o": ac, "h": tp, "l": dp, "v": kum, "chg": (c / kap[s] - 1) * 100 if s in kap else None}))
                for j, p in enumerate((o, l, h, c) if c >= o else (o, h, l, c)):
                    T.setdefault((dk, j), []).append((s, round(p, 4)))
        for (dk, j) in sorted(T):
            t = gi * 86400 + dk * 60 + j * 75
            M.gun_basla(gun)
            M.surekli = j > 0                                 # mum açılışı boşluklu olabilir: stop o fiyattan; mum içinde stop fiyatından
            for s, p in T[dk, j]:
                M.fiyat(t, s, p, (p / kap[s] - 1) * 100 if s in kap else None)
            M.adim(t, dk + j * 1.25, gun, barlar)
            if j == 3:
                for s, z, g in HM.get(dk, []):
                    M.mum.setdefault(s, []).append(z); M.g[s] = g
        for s, B in barlar.items():
            if B.get(gun):
                kap[s] = B[gun][-1][4]
    M.gun_basla("son")
    return M


def arsivden(kls, L):
    """Hareket arşivinden (veri dalı) 5 dk mumlar, hacimli: usta yöntemleri de oynanır."""
    import numpy as np
    barlar, E = {}, {}
    for f in sorted(os.listdir(os.path.join(kls, "gun")))[-60:]:
        z = np.load(os.path.join(kls, "gun", f), allow_pickle=False); yer = {str(s): i for i, s in enumerate(z["s"])}
        for s in L + ["XU100"]:
            if s in yer:
                F, H = z["f"][yer[s]], z["v"][yer[s]]
                (E if s == "XU100" else barlar.setdefault(s, {}))[f[:-4]] = [(600 + b * 5, *map(float, F[b]), *([] if s == "XU100" else [float(H[b])])) for b in range(96) if F[b, 3] == F[b, 3]]
    return barlar, E


def test(n=120, arsiv=None):
    from datetime import datetime
    d = json.load(open(os.path.join("docs", "data.json"), encoding="utf-8"))
    L = [x["s"] for x in sorted(d["stocks"], key=lambda x: -(x.get("hacim") or 0)) if (x.get("hacim") or 0) >= 100][:n]

    def cevir(df):
        df = df.dropna(subset=["Close"]); df.index = df.index.tz_convert("Europe/Istanbul"); B = {}
        for i, o, h, l, c in zip(df.index, df["Open"], df["High"], df["Low"], df["Close"]):
            dk = i.hour * 60 + i.minute
            if 600 <= dk < 1080:
                B.setdefault(str(i.date()), []).append((dk, float(o), float(h), float(l), float(c)))
        return B
    if arsiv:
        barlar, E = arsivden(arsiv, L)
        M = gecmis(barlar, E, okul=json.load(open(os.path.join("docs", "okul.json"), encoding="utf-8")))
    else:
        import yfinance as yf
        barlar = {}
        for i in range(0, len(L), 25):
            df = yf.download([s + ".IS" for s in L[i:i + 25]], period="60d", interval="5m", group_by="ticker", auto_adjust=False, progress=False, threads=True)
            for s in L[i:i + 25]:
                try:
                    B = cevir(df[s + ".IS"])
                    if len(B) > 10:
                        barlar[s] = B
                except Exception:
                    pass
        x = yf.download("XU100.IS", period="60d", interval="5m", auto_adjust=False, progress=False)
        if hasattr(x.columns, "levels"):
            x.columns = x.columns.get_level_values(0)
        M = gecmis(barlar, cevir(x) if len(x) else None)
    S, Y = M.S, len(M.S["gunler"]) // 2
    r = {"zaman": datetime.now().isoformat(timespec="minutes"), "hisse": len(barlar), "gun": len(S["gunler"]), "deger": round(M.deger()), "getiri": round((M.deger() / BAS - 1) * 100, 2),
         "islem": S["n"], "kazanan": round(S["kaz"] / max(1, S["n"]) * 100), "ilk_yari": round((S["gunler"][Y - 1][1] / BAS - 1) * 100, 2) if Y else None,
         "ikinci_yari": round((M.deger() / S["gunler"][Y - 1][1] - 1) * 100, 2) if Y else None, "golge": S["golge_n"], "gunler": S["gunler"],
         "kontrol": {"n": S["kontrol_n"], "son_ort": round(ort(S["kontrol"]), 3)},
         "kollar": {k: {"n": S["kol_n"][k], "son_ort": round(ort(S["kol"][k]), 3)} for k in KOLLAR}, "kural": {ETIKET[e]: v["ort"] for e, v in S["kural"].items()}, "ayar": S["ayar"],
         "tohum": {"kol": S["kol"], "et": S["et"], "genel": S["genel"]}}
    json.dump(r, open(os.path.join("docs", "vurkac_test.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print({k: v for k, v in r.items() if k not in ("tohum", "gunler")})


if __name__ == "__main__":
    if sys.argv[1:2] == ["test"]:
        test(int(sys.argv[2]) if len(sys.argv) > 2 else 120, sys.argv[3] if len(sys.argv) > 3 else None)
