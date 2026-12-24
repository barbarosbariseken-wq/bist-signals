"""🏦 BofA izi: Bank of America üzerinden gelen alımı gün içinde sezmeye çalışan ajan.

Ne biliyoruz: canlı veride emrin hangi kurumdan geldiği YAZMAZ (o veri ayrı, ücretli lisans). Günlük alış/satış listesi akşam haberlerde yayınlanıyor.
Nasıl sezer: 1 Ekim–24 Aralık 2026 arasında bulunabilen 17 günün listesi (165 kayıt) 5 dakikalık fiyat/hacimle eşleştirildi. Alım günlerinin ortak izi:
fiyat günün ortalama fiyatının (VWAP) üstünde kalıyor, hacmin çoğu yükselen mumlarda, hacim olağandan yüksek, açılış endeksten güçlü.
Gücü (görmediği günlerde): işaretlediği 5 hissenin %22'si o gün gerçekten BofA'nın alış listesindeydi; rastgele seçimde %12. Yani ipucu, kanıt değil.
Her akşam gerçek listeyle kendini puanlar; sonuçlar hesaba özel kayıtta durur. Yatırım tavsiyesi değildir."""
import html
import json
import math
import os
import re
import time
from datetime import datetime

KAYNAK = "https://piyasadetay.com/feed/?s=bofa"
AYLAR = {a: i + 1 for i, a in enumerate("ocak şubat mart nisan mayıs haziran temmuz ağustos eylül ekim kasım aralık".split())}
OZ = ["açılıştan beri endeksten güçlü", "açılışı endeksten güçlü", "günün ortalama fiyatının üstünde kalıyor", "hacmin çoğu yükselen mumlarda", "hacmi olağandan yüksek", "son günlerde endeksten güçlü", "son yarım saatte hızlanıyor"]
ILK, SEC = 11, 5                      # ilk puan 11:00'de; gün içinde en çok 5 hisse işaretlenir


# ---------- akşam listesi ----------
def sayi(s):
    m = re.search(r"([+\-−–]?)\s*([\d.]+(?:,\d+)?)", s)
    if not m:
        return None
    v = float(m[2].replace(".", "").replace(",", "."))
    return v * (1000 if "milyar" in s.lower() else 1)


def ayikla(xml, semboller):
    """RSS → {gun: {"al": {KOD: mn TL}, "sat": {...}}}. Başlıkta/bağlantıda gün yazmayan, iki tablosu da olmayan yazı atlanır."""
    out = {}
    for it in re.findall(r"<item>(.*?)</item>", xml, re.S):
        bag = (re.search(r"<link>(.*?)</link>", it, re.S) or [0, ""])[1].lower(); m = re.search(r"(\d{1,2})-(ocak|subat|mart|nisan|mayis|haziran|temmuz|agustos|eylul|ekim|kasim|aralik)-(\d{4})", bag)
        g = re.search(r"<content:encoded>(.*?)</content:encoded>", it, re.S)
        if not m or not g:
            continue
        ay = {"subat": "şubat", "mayis": "mayıs", "agustos": "ağustos", "eylul": "eylül", "kasim": "kasım", "aralik": "aralık"}.get(m[2], m[2]); gun = f"{m[3]}-{AYLAR[ay]:02d}-{int(m[1]):02d}"
        R = {"al": {}, "sat": {}}
        for t in re.findall(r"<table.*?</table>", g[1].replace("<![CDATA[", "").replace("]]>", ""), re.S):
            S = [[html.unescape(re.sub(r"<[^>]+>", " ", c)).strip() for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", r, re.S)] for r in re.findall(r"<tr.*?</tr>", t, re.S)]
            if len(S) < 4 or len(S[0]) < 2:
                continue
            bas = S[0][1].lower(); yon = "sat" if "satış" in bas or "satım" in bas and "alım" not in bas else "al" if "alım" in bas or "alış" in bas else None
            if not yon or R[yon]:
                continue
            for r in S[1:]:
                k = re.search(r"\b([A-Z0-9]{4,6})\b", r[0]); v = sayi(r[1]) if len(r) > 1 else None
                if k and k[1] in semboller and v:
                    R[yon][k[1]] = round(v, 1)
        if len(R["al"]) >= 3 and len(R["sat"]) >= 3 and not set(R["al"]) & set(R["sat"]):
            out[gun] = R
    return out


# ---------- canlı iz ----------
def ozellik(B, b, onc, kumnorm, X, x_onc, d5):
    """B: hissenin 5 dk mumları [i,o,h,l,c,toplam hacim] · X: endeks {i: kapanış}, X['o'] açılış. Eksik veri varsa None."""
    B = [z for z in B if z[0] <= b]
    if len(B) < 6 or B[0][0] > 0 or not onc or not kumnorm or not x_onc or not X.get("o"):
        return None
    xk = lambda i: next((X[j] for j in range(i, -1, -1) if j in X), None)
    ck = lambda i: next((z[4] for z in reversed(B) if z[0] <= i), None)
    ac, son, onceki, kv, pv, ust, yuk, top = B[0][1], B[-1][4], 0.0, 0.0, 0.0, 0, 0.0, 0.0
    for z in B:
        v = max(0.0, (z[5] or onceki) - onceki); onceki = z[5] or onceki
        kv += v; pv += (z[2] + z[3] + z[4]) / 3 * v
        ust += kv > 0 and z[4] > pv / kv
        if z[4] != z[1]:
            top += v; yuk += v * (z[4] > z[1])
    x0, x6 = xk(b), xk(max(0, b - 6))
    if not x0 or not x6 or not ac or not ck(max(0, b - 6)):
        return None
    yz = lambda a, q: (a / q - 1) * 100
    return [yz(son, ac) - yz(x0, X["o"]), yz(ac, onc) - yz(X["o"], x_onc), ust / len(B), yuk / max(top, 1), math.log(max(kv, 1) / kumnorm), d5, yz(son, ck(max(0, b - 6))) - yz(x0, x6)]


def puan(M, F):
    mu, sd, w = M
    z = [(f - m) / s for f, m, s in zip(F, mu, sd)]
    p = 1 / (1 + math.exp(-max(-30, min(30, w[0] + sum(a * q for a, q in zip(w[1:], z))))))
    return p, [i for i, _ in sorted(enumerate(a * max(-2.5, min(2.5, q)) for a, q in zip(w[1:], z)), key=lambda q: -q[1])][:3]


class Ajan:
    """durum: iz (bugün işaretlenenler), kayit (geçmiş işaretler + sonuçları), liste (akşam listeleri)."""
    def __init__(self, S=None, model=None):
        self.S = {"gun": None, "iz": [], "puan": [], "kayit": [], "liste": {}, "bak": 0, **(S or {})}
        self.M = model or json.load(open(os.path.join("docs", "bofa_model.json"), encoding="utf-8"))

    def bak(self, t, gun, b, mum, g, U, d5):
        """5 dakikada bir. mum/g: Vur-Kaç motorunun mumları ve günlük fiyatları · U: okul.json (olağan hacim) · d5: {sym: son 5 gün %}"""
        S = self.S
        if S["gun"] != gun:
            S.update(gun=gun, iz=[], puan=[])
        if b < ILK or not U:
            return False
        M = self.M["model"][max((k for k in self.M["model"] if int(k) <= b), key=int)]
        xg, xb = g.get("XU100") or {}, mum.get("XU100") or []
        if not xb or xg.get("chg") is None:
            return False
        X, xo = {z[0]: z[4] for z in xb}, xg["c"] / (1 + xg["chg"] / 100); X["o"] = xg.get("o") or (xb[0][1] if xb[0][0] == 0 else None)
        P = []
        for s in self.M["evren"]:
            q, bl = g.get(s) or {}, U["bilgi"].get(s)
            if q.get("chg") is None or not bl or not mum.get(s):
                continue
            F = ozellik(mum[s], b, q["c"] / (1 + q["chg"] / 100), bl[0] * U["pay"][b], X, xo, (d5.get(s) or 0) - (d5.get("XU100") or 0))
            if F:
                P.append((s, q["c"], q["chg"], *puan(M, F)))
        if len(P) < 15:
            return False
        P.sort(key=lambda z: -z[3]); S["puan"] = [[s, p, round(c, 2), round(y * 100), n] for s, p, c, y, n in P[:8]]; S["taban"] = round(sum(z[3] for z in P) / len(P) * 100)
        var = {z["s"] for z in S["iz"]}
        for s, p, c, y, n in P[:SEC]:
            if s not in var and len(S["iz"]) < SEC and y >= 1.5 * S["taban"] / 100 and c < 9:
                S["iz"].append({"s": s, "t": int(t), "p": p, "chg": round(c, 2), "y": round(y * 100), "n": n})
        return True

    def aksam(self, gun, xml, semboller, kap, haric=None):
        """Gerçek liste geldi: bugünkü işaretleri puanla. kap: {sym: kapanış}. True: yeni gün işlendi."""
        S = self.S; L = {g: v for g, v in ayikla(xml, semboller).items() if g != haric}; yeni = [q for q in L if q not in S["liste"]]
        S["liste"].update(L); S["liste"] = dict(sorted(S["liste"].items())[-40:])
        g = S["gun"]
        if g in L and S["iz"] and not any(z["gun"] == g for z in S["kayit"]):
            A = L[g]
            S["kayit"] = (S["kayit"] + [{"gun": g, "s": z["s"], "p": z["p"], "t": z["t"], "kim": "al" if z["s"] in A["al"] else "sat" if z["s"] in A["sat"] else "yok", "k0": kap.get(z["s"]) or (S["kap"][1].get(z["s"]) if (S.get("kap") or [None])[0] == g else None)} for z in S["iz"]])[-400:]
        return bool(yeni)

    def sonraki(self, gun, kap):
        """Geçmiş işaretlere 1. ve 3. işlem günü kapanışını yaz."""
        for z in self.S["kayit"]:
            if z["gun"] < gun and "k3" not in z and z.get("gs") != gun and kap.get(z["s"]) and z.get("k0"):
                z["gs"], z["g"] = gun, z.get("g", 0) + 1
                if z["g"] in (1, 3):
                    z[f"k{z['g']}"] = kap[z["s"]]

    def paket(self, t):
        K = self.S["kayit"]; n = len(K); L = self.S["liste"]; yz = lambda k: [(z[k] / z["p"] - 1) * 100 for z in K if z.get(k) and z.get("p")]
        ort = lambda v: round(sum(v) / len(v), 2) if v else None
        A = {}
        for g in sorted(L)[-5:]:                                      # son 5 listede üst üste alınan / satılanlar
            for y, i in (("al", 1), ("sat", -1)):
                for s, v in L[g][y].items():
                    q = A.setdefault(s, [0, 0, 0.0]); q[0 if i > 0 else 1] += 1; q[2] = round(q[2] + i * v, 1)
        return {"t": round(t, 1), "durum": self.S, "son": sorted(L)[-1] if L else None, "biriken": sorted(([s, *q] for s, q in A.items()), key=lambda z: -z[3])[:6] + sorted(([s, *q] for s, q in A.items()), key=lambda z: z[3])[:6],
                "karne": {"n": n, "al": sum(z["kim"] == "al" for z in K), "sat": sum(z["kim"] == "sat" for z in K), "gun": len({z["gun"] for z in K}), "d0": ort(yz("k0")), "d1": ort(yz("k1")), "d3": ort(yz("k3")), "n3": len(yz("k3"))}}


def liste_al(A, gun, dk, acik, istek, semboller):
    """Akşam 18:30'dan sonra o günün listesi gelene kadar 40 dakikada bir; hiç liste yoksa ya da dünkü kaçtıysa 6 saatte bir. True: denendi."""
    aksam = acik and dk >= 1110
    if gun in A.S["liste"] or not (aksam or not A.S["liste"] or dk < 600) or time.time() - (A.S.get("bak") or 0) < (2400 if aksam else 21600):
        return False
    A.S["bak"] = time.time(); k = A.S.get("kap") or [None, {}]
    A.aksam(gun, istek(KAYNAK), semboller, k[1] if k[0] == gun else {}, haric=None if aksam or not acik else gun)      # gün içinde yayınlanan yarım liste sayılmaz
    return True


def dongu(motor, data, dur, oku, yaz, now, istek, is_gunu):
    """Seansta, kendi iş parçacığında. motor(): Vur-Kaç motoru ya da None · istek(url): metin. Hata verirse sadece kendisi durur."""
    A, bekle = None, 5
    while A is None and not dur.is_set():
        try:
            A = Ajan((oku() or {}).get("durum"))
        except Exception as e:
            print("bofa kaydı okunamadı:", repr(e)[:100]); dur.wait(bekle); bekle = min(120, bekle * 2)
    by = {x["s"]: x for x in (data or {}).get("stocks", [])}; d5 = {s: x.get("d5") for s, x in by.items()}; d5["XU100"] = ((data or {}).get("piyasa") or {}).get("endeks", {}).get("d5")
    son_b, ilk = None, True
    while not dur.is_set():
        try:
            n = now(); dk, gun, degis = n.hour * 60 + n.minute, str(n.date()), ilk; ilk = False; M = motor()
            acik = is_gunu()
            if acik and M and M.S["gun"] == gun and 600 <= dk < 1080:
                b = (dk - 600) // 5 - 1
                if b != son_b and b >= 0:
                    son_b = b; degis = A.bak(time.time(), gun, b, {k: [list(z) for z in v] for k, v in list(M.mum.items())}, dict(M.g), M.U, d5) or degis
            if acik and M and M.S["gun"] == gun and 1076 <= dk < 1080 and (A.S.get("kap") or [None])[0] != gun:      # günün son fiyatı: akşam karnesi ve sonraki günler için
                kap = {k: q.get("c") for k, q in list(M.g.items()) if k in A.M["evren"] or any(z["s"] == k for z in A.S["kayit"])}
                A.sonraki(gun, kap); A.S["kap"] = [gun, kap]; degis = True
            degis = liste_al(A, gun, dk, acik, istek, set(by)) or degis
            if degis:
                yaz(A.paket(time.time()))
        except Exception as e:
            print("bofa:", repr(e)[:160])
        dur.wait(20)
