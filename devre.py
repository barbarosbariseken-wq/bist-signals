"""⚡ Devre kesici ve tavan/taban motoru: BÜTÜN hisseler, iki yön, bildirim ayarlarından bağımsız.

Kural (Borsa İstanbul): referans = en son TEK FİYATLA oluşan fiyat (açılış; gün içinde devre kestiyse o seansın eşleşme fiyatı).
Fiyat referanstan ±%5 uzaklaşınca işlem durur: ~10 dk emir toplama + 2 dk eşleştirme. (Yukarı yön 1 Aralık 2026'dan beri.)
Veride "durdu" bilgisi yok; anlaşılması: fiyat sınıra dayanmış + az önce canlı işlem varken hacim donmuş.
  alış teklifi ≥ satış teklifi (kesişen defter, sadece emir toplamada olur): ANINDA
  sınıra çok yakın (≥ %4,6) ve işlemler aniden kesildi (olağan aralığın 4 katı, en az 2 sn): "olası" olarak hemen gösterilir, 15 sn sürerse kesinleşir
  yavaş taramadan (20 sn): ≥ %4,7'de 25 sn, ≥ %4,2'de 60 sn donma
Kaçan devre: fiyat referanstan %5,3'ten fazla uzaksa arada bir devre olmuştur; izdeki en uzun donma geriye dönük kaydedilir.

  python devre.py   → kendi örneklerini çalıştırır"""
import math
import time

ORAN, TOPLAMA, ESLESME = 5.0, 600, 120
ADIM = ((20, .01), (50, .02), (100, .05), (250, .1), (500, .25), (1000, .5), (2500, 1.0))


def adim(p):
    return next((a for ust, a in ADIM if p < ust), 2.5)


def yuvarla(v, f):
    a = adim(v)
    x = f(v / a) * a
    a = adim(x)
    return round(f(v / a) * a, 2)


def baz_fiyat(p, chg):
    """Son fiyat ve günlük değişimden dünkü kapanış (fiyat adımına oturtulur)."""
    b = p / (1 + chg / 100)
    a = adim(b)
    return round(round(b / a) * a, 2)


def sinirlar(baz):
    """Günlük fiyat sınırı: baz ±%10; tavan aşağı, taban yukarı yuvarlanır. 6,84 → tavan 7,52 · taban 6,16"""
    return yuvarla(baz * 1.1, lambda x: math.floor(x + 1e-6)), yuvarla(baz * 0.9, lambda x: math.ceil(x - 1e-6))


def kilit(p, chg):
    """'tavan' / 'taban' / None: fiyat TAM sınırda mı? (yüzdeye bakmak yetmez: 7,50 = +%9,65 ama tavan 7,52)"""
    if not p or chg is None or abs(chg) < 8:
        return None
    tav, tab = sinirlar(baz_fiyat(p, chg))
    e = adim(p) / 2
    return "tavan" if p >= tav - e else "taban" if p <= tab + e else None


class Devre:
    def __init__(self):
        self.S, self.gun, self.kayit = {}, None, []

    def yeni_gun(self, gun):
        if gun != self.gun:
            self.S, self.gun, self.kayit = {}, gun, []

    def ref(self, sym):
        return (self.S.get(sym) or {}).get("ref")

    def aktif(self, sym=None):
        L = {k: z["A"] for k, z in self.S.items() if z.get("A")}
        return L.get(sym) if sym else list(L.values())

    def bugun(self, sym):
        return [d for d in self.kayit if d["sym"] == sym]

    def besle(self, t, sym, g):
        """Yeni fiyat (saniyelik ya da 20 sn'lik tarama). Döner: None | ('basladi'|'bitti'|'gecmis', kayıt)"""
        p, v, o = g.get("c"), g.get("v"), g.get("o")
        if not p or v is None:
            return None
        z = self.S.setdefault(sym, {"ref": None, "iz": [], "son": t, "A": None, "vm": 0})
        if z["ref"] is None:
            z["ref"] = o or p
        iz = z["iz"]
        if iz and t < iz[-1][0]:
            return None                                          # iki kaynaktan geç gelen eski veri
        islem = v > z.get("vm", 0)                               # hacim şimdiye kadarki en yükseği aştı: işlem oldu (yavaş kaynak geriden gelse de yanılmaz)
        z["chg"] = g.get("chg")
        if not islem and z.get("vm", 0) > v and z["A"] is None:
            p, v = z.get("lp", p), z["vm"]                       # geriden gelen kaynağın eski fiyatı sayılmaz
        if islem:
            z["vm"] = v
            z["son"], z["lp"] = t, p                             # son işlemin zamanı ve fiyatı
        A = z["A"]
        if A:
            if islem and t - A["t0"] >= 60:                      # hacim yeniden aktı: eşleşme oldu, yeni referans bu fiyat
                A.update(t1=int(t), esles=p, bitti=True)
                z.update(ref=p, A=None, iz=[(t, p, v)])
                return "bitti", A
            if islem:                                            # 1 dk dolmadan işlem: devre değilmiş
                z["A"] = None; self.kayit.remove(A); iz.append((t, p, v))
                return "iptal", A
            if t - A["t0"] > TOPLAMA + ESLESME + 600:            # çok uzadı: sığ hisse, devre sayma
                z["A"] = None; A.update(t1=int(t), belirsiz=True)
                return None
            if v < z.get("vm", 0) or A.get("yakl"):
                return self._kesin(t, z, A)                      # geriden gelen kaynak teorik fiyatı bozmasın
            if abs(p - A["p0"]) > 1e-9:
                A["tef_var"] = True                              # durma sırasında değişen fiyat = teorik eşleşme
            A["tef"] = p
            return self._kesin(t, z, A)
        iz.append((t, p, v))
        while t - iz[0][0] > 2400:
            iz.pop(0)
        f = (p / z["ref"] - 1) * 100
        if abs(f) > ORAN + 0.3 and islem:                        # sınırı işlem görerek aştı: arada devre olmuş ama görülmemiş
            return self._gecmis(t, sym, z, p)
        return self._bak(t, sym, z, g["c"])

    def _kesin(self, t, z, A):
        if A.get("olasi") and t - A["t0"] >= 15:
            A.pop("olasi"); A["gor2"] = int(t)
            return "kesin", A
        return None

    def yokla(self, t, sym, defter=None):
        """Yeni fiyat gelmeden de çağrılır (saniyede birkaç kez): işlemler kesildi mi? defter: (alış, satış) en iyi teklifler."""
        z = self.S.get(sym)
        if not z or not z["iz"] and not z["A"]:
            return None
        A = z["A"]
        kesisti = bool(defter and defter[0] and defter[1] and defter[0] >= defter[1])
        if A:
            if kesisti:                                          # emir toplamada kesişen defterin ortası ≈ teorik eşleşme
                a = adim(A["p0"]); te = round(round((defter[0] + defter[1]) / 2 / a) * a, 2)
                if abs(te / A["p0"] - 1) < 0.12:
                    A["tef"], A["tef_var"], A["yakl"] = te, True, True
                if A.pop("olasi", None):
                    A["gor2"] = int(t)
                    return "kesin", A
            return self._kesin(t, z, A)
        return self._bak(t, sym, z, z.get("lp"), kesisti)

    def _bak(self, t, sym, z, c, kesisti=False):
        don, p = t - z["son"], z.get("lp")                       # durma fiyatı = son İŞLEM fiyatı (işlemsiz değişen fiyat teorik olabilir)
        if not p:
            return None
        f = abs(p / z["ref"] - 1) * 100
        if f < (3.5 if kesisti else 4.2) or don < 1.5 or kilit(p, z.get("chg")):      # tavanda/tabanda işlem olmaması devre değildir
            return None
        once = [x for x in z["iz"] if z["son"] - 300 <= x[0] <= z["son"]]
        isl = [b[0] for a, b in zip(once[:-1], once[1:]) if b[2] > a[2]]
        if len(isl) < 3:
            return None                                          # zaten seyrek işlem gören hisse: suskunluk olağan
        ara = sorted(b - a for a, b in zip(isl[:-1], isl[1:]))
        olasi = False
        if not kesisti:
            if don >= (25 if f >= 4.7 else 60) and don >= 2 * ara[-1]:
                pass
            elif f >= 4.6 and len(isl) >= 20 and don >= max(2.0, 4 * ara[int(len(ara) * .9)]):
                olasi = True
            else:
                return None
        A = z["A"] = {"sym": sym, "yon": "yukari" if p > z["ref"] else "asagi", "t0": int(z["son"]), "gor": int(t), "ref": z["ref"], "p0": p, "tef": c or p, "tef_var": bool(c) and abs(c - p) > 1e-9,
                      "toplama_bit": int(z["son"]) + TOPLAMA, "bitis": int(z["son"]) + TOPLAMA + ESLESME}
        if olasi:
            A["olasi"] = True
        self.kayit.append(A)
        return "basladi", A

    def _gecmis(self, t, sym, z, p):
        iz, en, i = z["iz"], 0, None
        for j in range(1, len(iz)):                              # hacmin hiç artmadığı en uzun aralık
            k = j
            while k < len(iz) - 1 and iz[k][2] == iz[j - 1][2]:
                k += 1
            if iz[k][0] - iz[j - 1][0] > en:
                en, i = iz[k][0] - iz[j - 1][0], (j - 1, k)
        z["ref"] = p if i is None or en < 240 else iz[i[1]][1]
        z["iz"] = iz[-1:]
        if i is None or en < 240:
            return None                                          # izleme sonradan başladı: ne zaman olduğu bilinmiyor
        a, b = iz[i[0]], iz[i[1]]
        A = {"sym": sym, "yon": "yukari" if p > a[1] or b[1] > a[1] else "asagi", "t0": int(a[0]), "t1": int(b[0]), "gor": int(t), "ref": round(a[1], 4), "p0": a[1], "tef": b[1], "esles": b[1],
             "tef_var": False, "bitti": True, "sonradan": True, "toplama_bit": int(a[0]) + TOPLAMA, "bitis": int(b[0])}
        self.kayit.append(A)
        return "gecmis", A

    def paket(self):
        return {"a": self.aktif(), "g": self.kayit[-120:]}

    def yukle(self, gun, v):
        """Yeniden başlamada bugünkü kayıt geri gelir (süren devre bitince eşleşme yine yakalanır)."""
        if v and gun == v.get("gun"):
            self.yeni_gun(gun)
            self.kayit = [d for d in v.get("g", [])]
            for d in self.kayit:
                z = self.S.setdefault(d["sym"], {"ref": d["ref"], "iz": [], "son": d["t0"], "A": None, "vm": d.get("v") or 0})
                if d.get("esles"):
                    z["ref"] = d["esles"]
                elif not d.get("belirsiz"):
                    z["A"] = d


if __name__ == "__main__":
    assert sinirlar(6.84) == (7.52, 6.16) and kilit(7.50, 9.65) is None and kilit(7.52, 9.94) == "tavan" and kilit(6.16, -9.94) == "taban"
    print("örnekler doğru", time.strftime("%H:%M"))
