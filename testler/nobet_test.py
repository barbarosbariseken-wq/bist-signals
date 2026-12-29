"""Nöbetçi kararları. Ağ kullanmaz."""
import datetime as dt
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nobet as N

T = lambda g, h, m=0: dt.datetime(2026, 12, g, h, m, tzinfo=N.TZ)
TAT = {"2027-01-01"}


def t_bugunku_ariza():
    """29.12 sabahı: son iş 03:38'de bitmiş, yeni iş yok → 09:05'te başlatılır."""
    bitti = [{"status": "completed"}] * 5
    assert not N.seansta(T(29, 9, 4), TAT) and N.seansta(T(29, 9, 5), TAT)
    assert N.bekle(T(29, 9, 3), TAT) == 120 and N.bekle(T(29, 3), TAT) == 300 and N.bekle(T(29, 11), TAT) == 60
    assert N.gerekli(T(29, 9, 5), bitti, 0) and not N.gerekli(T(29, 9, 6), bitti, T(29, 9, 5).timestamp()), "başlatınca hemen tekrar etmez"
    for s in N.CANLI:
        assert not N.gerekli(T(29, 9, 5), [{"status": s}] + bitti, 0), s
    assert not N.gerekli(T(29, 9, 5), None, 0), "GitHub okunamazsa dokunmaz"


def t_takvim():
    assert N.devam(T(29, 23), TAT) and N.devam(T(28, 2), TAT) and N.devam(T(27, 21), TAT)
    assert not N.devam(T(26, 12), TAT) and not N.devam(T(25, 19), TAT), "cuma akşamı ve cumartesi biter"
    assert not N.devam(T(31, 19), TAT) and N.devam(T(31, 12), TAT) and not N.seansta(dt.datetime(2027, 1, 1, 11, tzinfo=N.TZ), TAT), "yılbaşı tatil"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("t_"):
            f(); print("✅", k[2:])
    print("SONUÇ: hepsi geçti")
