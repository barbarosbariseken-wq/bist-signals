"""📅 Haftalık rapor: BIST tarafı, ABD tarafı ve ikisinin karşılaştırması. Çıktı: docs/haftalik_rapor.json (sitede hafta sonu pencere olarak açılır).
Puanlar 0–100, iki piyasada aynı formül (bkz. FORMUL). Kişisel portföy bilgisi bu dosyaya GİRMEZ: o kısmı site, giriş yapılınca tarayıcıda hesaplar.
Yatırım tavsiyesi değildir."""
import datetime as dt
import json
import os
import sys
from zoneinfo import ZoneInfo

CIKTI = "docs/haftalik_rapor.json"
FORMUL = {
    "kazanc": "50 = başa baş. Çalışan robotların haftalık ortalama kazancının her %1'i 10 puan (+%5 = 100, −%5 = 0).",
    "koruma": "100 eksi robotların hafta içi tepesinden ortalama düşüşünün 10 katı (%2 geri verdiyse 80, %10 ve fazlası 0).",
    "tutarlilik": "Haftayı artıda bitiren robotların oranı ile endeksi geçtiğimiz günlerin oranının ortalaması.",
    "dogruluk": "Seans süresinin yüzde kaçında canlı veride açık sorun yoktu (test mühendisi ölçüyor; ABD tarafında ölçülmüyor).",
}


def oku(p, v=None):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception:
        return v


def sinir(v):
    return int(round(max(0, min(100, v))))


def hafta_basi(gun):
    return gun - dt.timedelta(days=gun.weekday())


def rapor_haftasi(simdi):
    """En son kapanan hafta: cuma 18:30'dan sonra ve hafta sonu içinde bulunulan hafta, yoksa bir önceki."""
    b = hafta_basi(simdi.date())
    return b if simdi.weekday() >= 5 or (simdi.weekday() == 4 and simdi.hour * 60 + simdi.minute >= 1110) else b - dt.timedelta(days=7)


def dilim(egri, bas):
    """Haftanın değerleri: başta haftadan önceki son değer (yoksa haftanın ilk günü)."""
    b, s = str(bas), str(bas + dt.timedelta(days=6))
    once = [x for x in egri if x[0] < b][-1:]
    return once + [x for x in egri if b <= x[0] <= s]


def dusus(d):
    tepe = d[0]
    en = 0.0
    for v in d:
        tepe = max(tepe, v)
        en = min(en, v / tepe - 1)
    return en * 100


def robotlar(A, bas, cikis_k, disla=()):
    """Haftanın robot satırları. calisti: değeri oynadı ya da işlem yaptı."""
    b, s = str(bas), str(bas + dt.timedelta(days=6))
    L = []
    for k, a in A.items():
        d = dilim(a.get("egri") or [], bas)
        if k in disla or len(d) < 2:
            continue
        v = [x[1] for x in d]
        kap = [t for t in a.get("islemler") or [] if b <= str(t.get(cikis_k) or "")[:10] <= s and t.get("net") is not None]
        L.append({"k": k, "ad": a.get("ad") or k, "hafta": round((v[-1] / v[0] - 1) * 100, 2), "toplam": (a.get("ozet") or {}).get("getiri_%"),
                  "dusus": round(dusus(v), 2), "islem": len(kap), "kazanan": sum(t["net"] > 0 for t in kap), "calisti": bool(kap) or max(v) != min(v)})
    return sorted(L, key=lambda r: (not r["calisti"], -r["hafta"]))


def endeks_gunluk(sembol, bas):
    """[(gün, kapanış)] haftadan önceki son kapanış dahil. Veri gelmezse boş liste."""
    try:
        import yfinance as yf
        c = yf.download(sembol, start=str(bas - dt.timedelta(days=12)), end=str(bas + dt.timedelta(days=7)), interval="1d", progress=False, auto_adjust=True)["Close"]
        c = c.iloc[:, 0] if hasattr(c, "columns") else c
        return dilim([[str(t.date()), float(v)] for t, v in c.dropna().items()], bas)
    except Exception as e:
        print("endeks alınamadı", sembol, repr(e)[:120])
        return []


def puanla(L, A, endeks, bas):
    """Üç puan + haftanın özeti. Çalışan robot yoksa puan yok (None): boş duran robot 'tutarlı' sayılmaz."""
    C = [r for r in L if r["calisti"]]
    r_e = round((endeks[-1][1] / endeks[0][1] - 1) * 100, 2) if len(endeks) > 1 else None
    if not C:
        return {"kazanc": None, "koruma": None, "tutarlilik": None}, {"getiri": 0.0, "endeks": r_e, "calisan": 0, "robot": len(L), "gun": 0, "gun_gecen": 0, "islem": 0, "kazanan": 0, "dusus": 0.0}
    n = len(C)
    ort, dus = sum(r["hafta"] for r in C) / n, sum(r["dusus"] for r in C) / n
    # gün gün: çalışan robotların ortalaması endeksi geçti mi (iki tarafta da kapanışı olan günler)
    G, E = {}, {endeks[i][0]: endeks[i][1] / endeks[i - 1][1] - 1 for i in range(1, len(endeks))}
    for r in C:
        d = dilim(A[r["k"]]["egri"], bas)
        for i in range(1, len(d)):
            G.setdefault(d[i][0], []).append(d[i][1] / d[i - 1][1] - 1)
    ortak = [g for g in G if g in E]
    gecen = sum(sum(G[g]) / len(G[g]) > E[g] for g in ortak)
    arti = sum(r["hafta"] > 0 for r in C) / n * 100
    P = {"kazanc": sinir(50 + 10 * ort), "koruma": sinir(100 + 10 * dus), "tutarlilik": sinir((arti + gecen / len(ortak) * 100) / 2 if ortak else arti)}
    return P, {"getiri": round(ort, 2), "endeks": r_e, "calisan": n, "robot": len(L), "gun": len(ortak), "gun_gecen": gecen,
               "islem": sum(r["islem"] for r in L), "kazanan": sum(r["kazanan"] for r in L), "dusus": round(dus, 2)}


def genel(P):
    v = [P[k] for k in ("kazanc", "koruma", "tutarlilik") if P.get(k) is not None]
    return round(sum(v) / len(v)) if v else None


def dogruluk(bas):
    T = [g for g in (oku("docs/test_raporu.json", {}) or {}).get("gunler", []) if str(bas) <= g["gun"] <= str(bas + dt.timedelta(days=6)) and g.get("denetim")]
    if not T:
        return None, [], 0
    d, s = sum(g["denetim"] for g in T), {}
    for g in T:
        for z in g.get("sorun", []):
            q = s.setdefault(z["ad"], [0, 0.0])
            q[0] += z["kez"]; q[1] += z.get("dk") or 0
    # denetim ~ dakikada bir: sorunun açık kaldığı dakikalar bozuk denetim sayılır (üst üste binenler en uzunu kadar)
    boz = sum(min(g["denetim"], max([z.get("dk") or 0 for z in g.get("sorun", [])] + [0]) * g["denetim"] / 530) for g in T)
    return sinir(100 * (1 - boz / d)), [{"ad": a, "kez": q[0], "dk": round(q[1])} for a, q in sorted(s.items(), key=lambda t: -t[1][1])], len(T)


def pencere(H, n):
    """Son n haftada aynı 6 robot, aynı kurallar: hangi piyasa daha kazançlı, hangisi daha tutarlı."""
    W = H[-n:]
    if len(W) < (n if n < 52 else n * .95):      # tatil haftaları ortak takvimden birkaç hafta eksiltebilir
        return None
    o, n = {"n": n, "hafta": len(W)}, len(W)
    for pz in ("bist", "abd"):
        v = 1.0; e = 1.0; u = 1.0; seri = [1.0]
        for w in W:
            v *= 1 + w[pz + "_tl"] / 100; e *= 1 + w[pz + "_end_tl"] / 100; u *= 1 + w[pz + "_usd"] / 100
            seri.append(v)
        o[pz] = {"tl": round((v - 1) * 100, 1), "usd": round((u - 1) * 100, 1), "endeks_tl": round((e - 1) * 100, 1), "dusus": round(dusus(seri), 1),
                 "arti": round(100 * sum(w[pz + "_tl"] > 0 for w in W) / n), "gecen": round(100 * sum(w[pz + "_tl"] > w[pz + "_end_tl"] for w in W) / n)}
        o[pz]["tutar"] = round((o[pz]["arti"] + o[pz]["gecen"]) / 2)
    sec = lambda k, pay: None if abs(o["bist"][k] - o["abd"][k]) < pay else "bist" if o["bist"][k] > o["abd"][k] else "abd"
    o["kazancli"], o["tutarli"], o["koruyan"] = sec("tl", {1: 0.5, 4: 1, 13: 3, 52: 5}.get(o["n"], 10)), sec("tutar", 5), sec("dusus", 1)
    return o


def main(simdi=None):
    simdi = simdi or dt.datetime.now(ZoneInfo("Europe/Istanbul"))
    bas = rapor_haftasi(simdi)
    B, U, K = (oku("docs/ajanlar.json", {}) or {}), (oku("docs/abd/ajanlar.json", {}) or {}), (oku("docs/abd/karsilastir.json", {}) or {})
    son = str(bas + dt.timedelta(days=6))
    if str(B.get("son_gun") or "") < str(bas):
        print("BIST robotları bu hafta güncellenmemiş, rapor yazılmadı"); return None
    Lb, Lu = robotlar(B.get("ajanlar") or {}, bas, "satis_gun"), robotlar(U.get("ajanlar") or {}, bas, "cikis_t", ("spy",))
    Pb, Ob = puanla(Lb, B.get("ajanlar") or {}, endeks_gunluk("XU100.IS", bas), bas)
    Pu, Ou = puanla(Lu, U.get("ajanlar") or {}, dilim(((U.get("ajanlar") or {}).get("spy") or {}).get("egri") or [], bas), bas)
    Pb["dogruluk"], sorun, dg = dogruluk(bas)
    H = [w for w in K.get("haftalar") or [] if w["h"] <= str(bas)]
    eski = oku(CIKTI, {}) or {}
    gec = [g for g in eski.get("gecmis", []) if g["hafta"] < str(bas)]
    surum = [{"v": s["v"], "ad": s["ad"], "yeni": len(s.get("yeni") or []), "duzeltilen": len(s.get("duzeltilen") or [])}
             for s in (oku("docs/surum.json", {}) or {}).get("surumler", []) if str(bas) <= s["tarih"] <= son]
    kr = (oku("docs/kurallar.json", {}) or {}).get("kurallar") or {}
    gs = oku("docs/guc_sepeti.json", {}) or {}
    out = {"hafta": str(bas), "bitis": str(bas + dt.timedelta(days=4)), "hazir": simdi.isoformat(timespec="minutes"), "formul": FORMUL,
           "bist": {"son": B.get("son_gun"), "puan": Pb, "genel": genel(Pb), "ozet": Ob, "robot": Lb, "sorun": sorun, "dogruluk_gun": dg, "surum": surum,
                    "kural": {"acik": sum(bool(v.get("acik")) for v in kr.values()), "n": len(kr)}, "isik": (gs.get("isik") or {}).get("genislik")},
           "abd": {"son": U.get("son_gun"), "puan": Pu, "genel": genel(Pu), "ozet": Ou, "robot": Lu},
           "karsi": {"son": (H or [{}])[-1].get("h"), "pencere": [p for p in (pencere(H, n) for n in (1, 4, 13, 52, 104)) if p], "seri": H[-26:]},
           "onceki": gec[-1] if gec else None}
    out["gecmis"] = (gec + [{"hafta": str(bas), "bist": dict(Pb, genel=out["bist"]["genel"], getiri=Ob["getiri"]), "abd": dict(Pu, genel=out["abd"]["genel"], getiri=Ou["getiri"])}])[-104:]
    json.dump(out, open(CIKTI, "w", encoding="utf-8"), ensure_ascii=False, separators=(",", ":"))
    print(out["hafta"], "BIST", Pb, Ob, "| ABD", Pu, Ou, "| pencere", [(p["n"], p["kazancli"], p["tutarli"]) for p in out["karsi"]["pencere"]])
    return out


def karsi_eski_mi(simdi=None):
    """Karşılaştırma dosyası rapor haftasını içermiyor mu? (iş akışı gerekirse önce karsilastir.py'yi çalıştırır)"""
    H = (oku("docs/abd/karsilastir.json", {}) or {}).get("haftalar") or []
    return not H or H[-1]["h"] < str(rapor_haftasi(simdi or dt.datetime.now(ZoneInfo("Europe/Istanbul"))))


if __name__ == "__main__":
    if "--eski-mi" in sys.argv:
        print("evet" if karsi_eski_mi() else "hayir")
    else:
        main()
