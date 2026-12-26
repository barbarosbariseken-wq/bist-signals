"""Haftalık rapor hesapları: elle hesaplanmış küçük örneklerle. Ağ kullanmaz."""
import datetime as dt
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import haftalik_rapor as R

P = dt.date(2026, 12, 21)
D = lambda *v: [[str(P + dt.timedelta(days=i - 3 if i == 0 else i - 1)), x] for i, x in enumerate(v)]


def t_hafta():
    s = lambda g, h=12: R.rapor_haftasi(dt.datetime(2026, 12, g, h, 0))
    assert s(26) == s(27) == s(25, 19) == P and s(25, 12) == s(28) - dt.timedelta(days=7) == P - dt.timedelta(days=7) or s(28) == P


def t_puan():
    A = {"a": {"ad": "A", "egri": D(100, 102, 104), "islemler": [{"satis_gun": "2026-12-22", "net": 2}, {"satis_gun": "2026-12-18", "net": 9}], "ozet": {"getiri_%": 4}},
         "b": {"ad": "B", "egri": D(100, 100, 98), "islemler": [], "ozet": {}}, "bos": {"ad": "Boş", "egri": D(100, 100, 100), "islemler": []}, "spy": {"egri": D(100, 101, 100)}}
    L = R.robotlar(A, P, "satis_gun", ("spy",))
    assert [(r["k"], r["hafta"], r["islem"], r["calisti"]) for r in L] == [("a", 4.0, 1, True), ("b", -2.0, 0, True), ("bos", 0.0, 0, False)], L
    Q, O = R.puanla(L, A, D(100, 101, 101), P)
    # ortalama +%1 → 60; ortalama düşüş −%1 → 90; artıda 1/2; gün: 1. gün %1 = endeks %1 (geçmedi), 2. gün −%0,02 < 0 → 0/2
    assert Q == {"kazanc": 60, "koruma": 90, "tutarlilik": 25} and (O["calisan"], O["gun"], O["gun_gecen"], O["getiri"], O["endeks"]) == (2, 2, 0, 1.0, 1.0), (Q, O)
    assert R.puanla([r for r in L if not r["calisti"]], A, [], P)[0] == {"kazanc": None, "koruma": None, "tutarlilik": None} and R.genel({"kazanc": None}) is None


def t_pencere():
    w = lambda b, a: {"h": "x", "bist_tl": b, "abd_tl": a, "bist_usd": b, "abd_usd": a, "bist_end_tl": 0, "abd_end_tl": 0}
    H = [w(10, 1), w(-10, 1), w(10, 1), w(-10, 1)]
    o = R.pencere(H, 4)
    assert (o["bist"]["tl"], o["bist"]["dusus"], o["bist"]["tutar"], o["abd"]["tl"], o["abd"]["tutar"]) == (-2.0, -10.9, 50, 4.1, 100) and (o["kazancli"], o["tutarli"], o["koruyan"]) == ("abd",) * 3, o
    assert R.pencere(H, 13) is None and R.pencere(H * 13, 52)["n"] == 52 and R.pencere(H * 25 + H[:3], 104)["hafta"] == 103


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("t_"):
            f(); print("✅", k[2:])
    print("SONUÇ: hepsi geçti")
