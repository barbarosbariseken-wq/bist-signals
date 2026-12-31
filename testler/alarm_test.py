"""Alarm çekirdeği testi: sahte (yerel) git deposu, sahte saat, sahte fiyat, sahte Telegram, sahte yeniden başlatma. Ağa hiç çıkmaz, hisse.enc açmaz.
Çalıştır: python testler/alarm_test.py    Hata varsa çıkış kodu 1."""
import contextlib
import copy
import importlib.util
import io
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import types
from datetime import datetime, timedelta

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ESKI = "c98e84c"                     # stop kararları bu sürümle birebir aynı olmalı
GECICI = tempfile.mkdtemp(prefix="alarm_test_")
for k in ("TV_SESSION", "PORTFOY", "KOMUT", "TELEGRAM_CHAT_ID"):
    os.environ.pop(k, None)
os.environ.update(TELEGRAM_TOKEN="111:SAHTE-TOKEN", SNAPSHOT_KEY="test-anahtari", PYTHONDONTWRITEBYTECODE="1", GIT_CONFIG_GLOBAL="/dev/null",
                  GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@t", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@t")
sys.dont_write_bytecode = True
sys.path.insert(0, KOK)


class Basladi(BaseException):
    """Gerçek execv geri dönmez; sahtesi de çağıranın 'except Exception'ından kaçar."""


class Saat:
    """Sahte zaman: sleep beklemez, saati ilerletir."""
    def __init__(self):
        self.t = time.time()

    def kur(self, s):
        self.t = datetime.fromisoformat(s).replace(tzinfo=H.TZ).timestamp()

    def time(self):
        return self.t

    def sleep(self, s):
        self.t += s


saat = Saat()


def yukle(yol, ad):
    sp = importlib.util.spec_from_file_location(ad, yol)
    m = importlib.util.module_from_spec(sp)
    sp.loader.exec_module(m)

    def ag_yok(*a, **k):
        raise RuntimeError("testte ağ yok")
    m.time = saat
    m.now = lambda: datetime.fromtimestamp(saat.t, m.TZ)
    m.requests = types.SimpleNamespace(post=ag_yok, get=ag_yok)
    m.CHAT = "1"
    m.mesaj = []
    m.say = lambda text, buttons=None: m.mesaj.append((text, buttons))
    return m


H = yukle(os.path.join(KOK, "hisse_alarm.py"), "hisse_alarm_yeni")
H.CALISAN, H.ADAY, H.HAFIZA = (os.path.join(GECICI, x) for x in ("calisan", "aday", "hafiza.pkl"))
OZGUN = {k: getattr(H, k) for k in ("check_alerts", "handle_commands", "canli_yaz", "site_yaz", "ajan_seans", "hizli_baslat", "quotes", "kod_saglam", "threading", "hafiza_oku")}
EXEC = []


def execv(prog, arg):
    EXEC.append(arg)
    raise Basladi()


H.os = types.SimpleNamespace(**{**{k: getattr(os, k) for k in dir(os)}, "execv": execv})


def git(kls, *a):
    return subprocess.run(["git", *a], cwd=kls, check=True, capture_output=True, text=True).stdout.strip()


def depo():
    """Boş uzak depo + geliştirici klonu + botun klonu (Actions gibi sığ); bot klonuna geçilir. Kod: şu anki .py dosyaları."""
    k = tempfile.mkdtemp(dir=GECICI)
    uzak, gel, bot = (os.path.join(k, x) for x in ("uzak.git", "gel", "bot"))
    git(k, "init", "-q", "--bare", "-b", "main", uzak)
    git(k, "clone", "-q", uzak, gel)
    git(gel, "checkout", "-q", "-B", "main")
    os.makedirs(os.path.join(gel, "docs"))
    for f in os.listdir(KOK):
        if f.endswith(".py"):
            shutil.copy(os.path.join(KOK, f), gel)
    for f in ("docs/kurallar.json", "tatil.txt"):
        shutil.copy(os.path.join(KOK, f), os.path.join(gel, f))
    git(gel, "add", "-A"); git(gel, "commit", "-qm", "ilk"); git(gel, "push", "-q", "origin", "main")
    git(k, "clone", "-q", "--depth", "1", "file://" + uzak, bot)
    os.chdir(bot)
    H.mesaj.clear(); EXEC.clear()
    H._KOD.update(sha="", iyi=None, bozuk=None, sakla_hata=0)
    H._TATIL["t"] = 0
    H._HIZLI.clear(); H._HIZLI.update(t=0, q={})
    H.HIZLI_ACIK, H.KIRLI[0] = False, False
    for ad, f in OZGUN.items():
        setattr(H, ad, f)
    if os.path.exists(H.HAFIZA):
        os.remove(H.HAFIZA)
    H.__dict__["__file__"] = os.path.join(bot, "hisse_alarm.py")
    H.calisan_sakla()
    return uzak, gel, bot


def yukselt(gel, dosya, icerik, ekle=True):
    git(gel, "pull", "-q", "--rebase", "origin", "main")
    with open(os.path.join(gel, dosya), "a" if ekle else "w", encoding="utf-8") as f:
        f.write(icerik)
    git(gel, "add", "-A"); git(gel, "commit", "-qm", "yeni " + dosya); git(gel, "push", "-q", "origin", "main")


def gec(hold, state):
    """izle'nin bir güncelleme turu; yeniden başladıysa True"""
    try:
        if H.kod_guncel_mi():
            H.koda_gec(hold, state, saat.t)
    except Basladi:
        return True
    return False


def sessiz_izle():
    """izle/gece_izle içindeki ağ işleri sahte; iş parçacıkları başlamaz (bekçi elle çağrılır)."""
    bos = lambda *a, **k: False
    H.check_alerts = H.handle_commands = H.canli_yaz = H.site_yaz = H.ajan_seans = bos
    H.hafiza_oku = lambda: None
    H.hizli_baslat = lambda *a: threading.Event()
    H.is_parca = []
    H.threading = types.SimpleNamespace(Event=threading.Event, Thread=lambda target, args=(), daemon=True: types.SimpleNamespace(start=lambda: H.is_parca.append(target)))


# ---------------------------------------------------------------- testler
def t_denetim():
    _, gel, bot = depo()
    d = lambda: subprocess.run([sys.executable, os.path.join(KOK, "kod_denetim.py"), bot], capture_output=True, text=True)
    assert d().returncode == 0, d().stdout
    for dosya, ek in (("hareket.py", "\ndef (\n"), ("ajanlar.py", "\nimport olmayan_modul_x\n"), ("hisse_alarm.py", "\ndel main\n"),
                      ("portfoy.py", "\nimport os\nif 'SNAPSHOT_KEY' in os.environ or 'TELEGRAM_TOKEN' in os.environ: raise SystemExit('anahtar sızdı')\nraise RuntimeError('temiz')\n")):
        asil = open(dosya, encoding="utf-8").read()
        open(dosya, "a", encoding="utf-8").write(ek)
        r = d()
        assert r.returncode == 1, (dosya, r.stdout)
        assert "sızdı" not in r.stdout
        open(dosya, "w", encoding="utf-8").write(asil)
    assert d().returncode == 0


def t_bozuk_commit():
    _, gel, _ = depo()
    hold, state = {"hisseler": []}, {}
    yukselt(gel, "hisse_alarm.py", "\nbozuk satır (\n")
    assert not gec(hold, state) and not EXEC
    assert len(H.mesaj) == 1 and "GEÇMEDİM" in H.mesaj[0][0], H.mesaj
    asil, say_ = H.kod_saglam, []
    H.kod_saglam = lambda k: say_.append(k) or asil(k)
    yukselt(gel, "veri.txt", "veri kaydı: SHA değişir, kod aynı\n")
    for _ in range(3):
        assert not gec(hold, state)
    H._KOD["bozuk"] = None                       # süreç yeniden başlasa da state'te yazılı
    assert not gec(hold, state)
    assert len(H.mesaj) == 1 and not say_, "bozuk kod yeniden denendi"
    git(gel, "revert", "--no-edit", "HEAD~1"); git(gel, "push", "-q", "origin", "main")
    yukselt(gel, "hisse_alarm.py", "\n# düzeltildi\n")
    assert gec(hold, state) and len(EXEC) == 1 and len(H.mesaj) == 1


def t_duzgun_commit():
    _, gel, bot = depo()
    assert not gec({"hisseler": []}, {}) and not EXEC, "değişiklik yokken başlattı"
    yukselt(gel, "veri.txt", "x\n")
    assert not gec({"hisseler": []}, {}) and not EXEC, "veri kaydı başlattı"
    yukselt(gel, "puan.py", "\n# yeni\n")
    assert gec({"hisseler": []}, {}) and EXEC[0][1] == os.path.join(bot, "hisse_alarm.py")
    assert open("puan.py", encoding="utf-8").read().endswith("# yeni\n") and os.path.exists(H.HAFIZA) and not H.mesaj
    H.calisan_sakla()                            # yeni süreç: artık güncel, döngüye girmez
    assert not H.kod_guncel_mi()


def t_sakladan_sonra():
    _, gel, _ = depo()
    yukselt(gel, "puan.py", "\n# yeni\n")
    assert H.sakla({"hisseler": []}, {}) is True
    assert "# yeni" in open("puan.py", encoding="utf-8").read(), "sakla pull yapmadı: senaryo kurulamadı"
    assert gec({"hisseler": []}, {}), "sakla'dan sonra güncelleme algılanmadı"


def t_cekilemezse():
    uzak, gel, _ = depo()
    yukselt(gel, "puan.py", "\n# yeni\n")
    asil = H.sakla
    H.sakla = lambda *a: open("puan.py", "a").write("yerel değişiklik")      # pull reddedilir
    try:
        assert not gec({"hisseler": []}, {}) and not EXEC, "kod çekilemeden yeniden başladı"
    finally:
        H.sakla = asil
    git(".", "checkout", "-q", "puan.py")
    H.sakla = lambda *a: yukselt(gel, "puan.py", "\nbozuk (\n")               # denetimden sonra başka kod geldi
    try:
        assert not gec({"hisseler": []}, {}) and not EXEC, "denetlenmemiş koda geçti"
    finally:
        H.sakla = asil


def t_sakla_hatasi():
    _, gel, _ = depo()
    hold, state = {"hisseler": []}, {}
    assert H.sakla(hold, state) is True
    yukselt(gel, "hisse.enc", "başka kayıt", ekle=False)                       # aynı dosyada çakışma
    saat.kur("2026-12-24T12:00")
    for i in range(1, 6):
        assert H.sakla(hold, state) is False
        assert not os.path.exists(".git/rebase-merge") and not os.path.exists(".git/rebase-apply"), "rebase yarım kaldı"
        assert git(".", "rev-parse", "--abbrev-ref", "HEAD") == "main"
        assert len(H.mesaj) == (1 if i >= 3 else 0), (i, H.mesaj)
    assert H.load_hold() == hold, "yerel kayıt bozuldu"
    saat.t += 86400
    H.sakla(hold, state)
    assert len(H.mesaj) == 2


def t_izle_dongusu():
    """Gerçek izle(): güncelleme gelince yeniden başlar; bozuk kodda seans sonuna kadar döner, tek mesaj."""
    _, gel, _ = depo()
    sessiz_izle()
    saat.kur("2026-12-24T18:00")
    yukselt(gel, "strateji.py", "\nraise RuntimeError('bozuk')\n")
    H.izle({"hisseler": []}, {"stocks": []}, {})
    assert not EXEC and len(H.mesaj) == 1 and saat.t >= datetime(2026, 12, 24, 18, 21, tzinfo=H.TZ).timestamp()
    _, gel, _ = depo()
    sessiz_izle()
    saat.kur("2026-12-24T12:00")
    yukselt(gel, "puan.py", "\n# yeni\n")
    try:
        H.izle({"hisseler": []}, {"stocks": []}, {})
        assert False, "yeniden başlamadı"
    except Basladi:
        assert saat.t < datetime(2026, 12, 24, 12, 3, tzinfo=H.TZ).timestamp()


def t_gece():
    _, gel, _ = depo()
    sessiz_izle()
    bas_ = lambda s: datetime.fromisoformat(s).replace(tzinfo=H.TZ).timestamp()
    saat.kur("2026-12-24T19:00")
    H.gece_izle({"hisseler": []}, {}, {}, bas_("2026-12-24T14:00"))
    assert abs(saat.t - bas_("2026-12-24T19:30")) < 60, "5,5 saat sınırı tutmadı"
    saat.kur("2026-12-24T19:00")
    H.gece_izle({"hisseler": []}, {}, {}, bas_("2026-12-24T18:59"))
    assert abs(saat.t - bas_("2026-12-24T19:50")) < 60, "50 dk sınırı değişmiş"
    yukselt(gel, "puan.py", "\n# yeni\n")
    saat.kur("2026-12-24T19:00")
    try:
        H.gece_izle({"hisseler": []}, {}, {}, saat.t)
        assert False, "gece yeniden başlamadı"
    except Basladi:
        pass


def t_bekci():
    for bozuk in (False, True):
        _, gel, bot = depo()
        sessiz_izle()
        saat.kur("2026-12-24T18:19")
        H.izle({"hisseler": []}, {"stocks": []}, {})
        bekci = next(f for f in H.is_parca if f.__name__ == "ana_bekci")
        if bozuk:
            open("tut_karar.py", "a").write("\n<<<<<<< HEAD\n")
        saat.t += 400
        try:
            bekci()
        except Basladi:
            pass
        assert EXEC[-1][1] == os.path.join(H.CALISAN if bozuk else bot, "hisse_alarm.py"), EXEC
    r = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]); import hisse_alarm, tut_karar; print(tut_karar.__file__, len(tut_karar.KURAL))",
                        H.CALISAN], capture_output=True, text=True, cwd=bot)
    assert r.stdout.startswith(H.CALISAN) and not r.stdout.strip().endswith(" 0"), r.stdout + r.stderr      # kurallar.json da kopyada
    H.__dict__["__file__"] = os.path.join(H.CALISAN, "hisse_alarm.py")
    H.calisan_sakla()                            # kopyadan çalışırken kendini silmesin
    assert os.path.exists(os.path.join(H.CALISAN, "hisse_alarm.py"))


def t_veri_kesik():
    depo()
    H.quotes = lambda syms: {}
    hold, veri, state = {"hisseler": [{"sym": "YOK", "cost": 1}]}, {"stocks": [], "referans_gun": "2026-12-23", "ayar": {"risk_min": 40}}, {}
    say_ = lambda: sum("FİYAT GELMİYOR" in m[0] for m in H.mesaj)

    def gun(g, bas="09:38", son="18:15", veri_var=lambda dk: False):
        saat.kur(f"{g}T{bas}"); H._HIZLI.update(t=0, izle_bas=saat.t)
        ilk = None
        while H.now().strftime("%H:%M") < son:
            if veri_var(H.now().hour * 60 + H.now().minute):
                H._HIZLI["t"] = saat.t
            n = say_()
            H.check_alerts(hold, veri, state)
            if say_() > n:
                ilk = H.now().strftime("%H:%M")
            saat.t += 30
        return ilk
    H.HIZLI_ACIK = False
    assert gun("2026-12-24") is None, "izleme başlamadan uyardı"
    H.HIZLI_ACIK = True
    assert gun("2026-12-24") == "10:05" and say_() == 1                                  # veri hiç gelmedi
    assert gun("2026-12-25", veri_var=lambda dk: dk < 14 * 60) == "14:05" and say_() == 2      # öğleden sonra kesildi
    assert gun("2026-12-28", veri_var=lambda dk: 600 <= dk) is None and say_() == 2            # sağlıklı gün
    assert gun("2026-12-29", bas="17:52") is None and say_() == 2                             # 17:55'ten sonra susar
    assert gun("2027-01-01") is None and gun("2026-12-26") is None and say_() == 2            # tatil, cumartesi


def t_tatil():
    depo()
    for g, s, b in (("2027-01-01T11:00", False, False), ("2026-12-31T11:00", True, True), ("2027-01-04T11:00", True, True), ("2026-12-26T11:00", False, False),
                    ("2026-12-31T09:37", False, True), ("2026-12-31T18:21", False, True)):
        saat.kur(g); H._TATIL["t"] = 0
        assert (H.seans_mi(), H.is_gunu()) == (s, b), g
    saat.kur("2027-01-01T09:45"); H._TATIL["t"] = 0
    assert H.muzayede_evre() == (None, None) and not H.seans_mi(pay=90)
    os.remove("tatil.txt"); H._TATIL["t"] = 0
    assert H.is_gunu() and H.seans_mi(), "dosya yokken iş günü sayılmalı"
    open("tatil.txt", "wb").write(b"\xff\xfe2027-01-01"); H._TATIL["t"] = 0
    assert H.is_gunu(), "bozuk dosyada iş günü sayılmalı"


def t_token():
    def post(url, **k):
        raise ConnectionError(f"Max retries exceeded with url: {url}")
    asil, H.requests = H.requests, types.SimpleNamespace(post=post)
    try:
        b = io.StringIO()
        with contextlib.redirect_stdout(b):
            assert H.tg("sendMessage", text="x") == {}
        assert "ConnectionError" in b.getvalue() and "SAHTE" not in b.getvalue() and "api.telegram" not in b.getvalue(), b.getvalue()
    finally:
        H.requests = asil


def t_acilis_kapanis():
    """09:40 teorik fiyat (elde olan + Canlı'ya eklenen) → 09:55 boş gün grafiği + açılış → 18:00 teorik → 18:10 kapanış."""
    import pandas as pd
    depo()
    M, eski = H, {k: getattr(H, k) for k in ("KEY", "sb_rpc", "izle_listesi", "alt_semboller", "quotes_tv", "_YF")}
    yf_eski = sys.modules.get("yfinance")
    for z_ in (M.MZ, M.MZ0, M.ACILIS, M.MZ_REF, M._WS, M.LIVE_BARS, M.LIVE_TIK):
        z_.clear()
    V = json.load(open(os.path.join(KOK, "docs", "data.json"), encoding="utf-8"))
    x, y = [z for z in V["stocks"] if z.get("p") and z["p"] > 5 and z.get("atrp") and z.get("o")][:2]
    A, B = x["s"], y["s"]
    ref = datetime.fromisoformat(V["referans_gun"])
    gun = next(g for i in range(1, 9) if (g := str((ref + timedelta(days=i)).date())) and (ref + timedelta(days=i)).weekday() < 5 and g != "2027-01-01")
    saat.kur(gun + "T09:41")
    dun = pd.date_range(f"{ref.date()} 10:00", periods=90, freq="5min", tz="Europe/Istanbul")
    kol = pd.MultiIndex.from_product([[A + ".IS", B + ".IS"], ["Open", "High", "Low", "Close", "Volume"]])
    df = pd.DataFrame([[z["p"]] * 4 + [100] + [y["p"]] * 4 + [100] for z in [x] * 90], index=dun, columns=kol)
    sys.modules["yfinance"] = types.SimpleNamespace(download=lambda *a, **k: df)
    yaz = {}
    M.KEY = M.KEY or "k"
    M.sb_rpc = lambda fn, a, timeout=0: yaz.__setitem__(a.get("p_anahtar"), json.loads(json.dumps(a.get("p_veri")))) or True
    M.izle_listesi = lambda: [B]
    M.alt_semboller = lambda d: [B]
    M.quotes_tv = lambda *a, **k: {}
    M._BY.update({z["s"]: z for z in V["stocks"]})
    hold = {"hisseler": [{"sym": A, "cost": x["p"], "date": str(ref.date()), "stop": x["p"] * .95, "target": x["p"] * 1.1, "lot": 10, "peak": x["p"]}], "islemler": []}
    q = lambda fa, fb, v=5.0, o=None: {A: {"c": fa, "chg": 0.0, "o": o and o[0] or x["o"], "v": v, "h": fa, "l": fa}, B: {"c": fb, "chg": 0.0, "o": o and o[1] or y["o"], "v": v, "h": fb, "l": fb}}
    kart = lambda: (M.canli_yaz(hold, V), {k["sym"]: k for k in yaz["canli"]["hisseler"]})[1]
    mz = M.muzayede_izle(hold, V, q(x["p"], y["p"]))
    assert mz[A]["tef"] is None and mz[B]["tef"] is None and mz[B]["evre"] == "acilis"            # kaynak dünkü fiyatta donuk: sahte teorik yok
    M._WS[B] = {"bid": round(y["p"] * 1.03, 2), "ask": round(y["p"] * 1.02, 2), "t": saat.t}
    mz = M.muzayede_izle(hold, V, q(round(x["p"] * 1.01, 2), y["p"]))
    assert mz[A]["kaynak"] == "fiyat" and mz[B]["kaynak"] == "teklif" and mz[B]["tef"] > y["p"], mz
    k = kart(); assert k[B]["muzayede"]["tef"] == mz[B]["tef"] and k[A]["muzayede"]["evre"] == "acilis" and k[B]["gun"] == str(ref.date())
    saat.kur(gun + "T09:56"); M._YF = None
    M.muzayede_izle(hold, V, q(x["p"], y["p"])); k = kart(); assert k[B]["acilis_bekle"] and k[B]["gun"] == gun and len(k[B]["bars"]) == 1
    oA, oB = round(x["p"] * 1.02, 2), round(y["p"] * 0.98, 2)
    mz = M.muzayede_izle(hold, V, q(oA, oB, 9.0, (oA, oB))); k = kart()
    assert mz[B]["acilis"] == oB and k[B]["bars"][0][4] == oB == k[B]["p"] and not k[B]["acilis_bekle"] and k[A]["p"] == oA and k[B]["onceki"] == y["p"], k[B]["p"]
    saat.kur(gun + "T17:59"); M.canli_mum(q(oA, oB, 50.0, (oA, oB))); M.MZ_REF.update({A: oA, B: oB})
    saat.kur(gun + "T18:02"); M._WS.clear(); mz = M.muzayede_izle(hold, V, q(oA, oB)); assert mz[B]["evre"] == "kapanis" and mz[B]["tef"] is None
    kp = round(oB * 1.01, 2); saat.kur(gun + "T18:06"); mz = M.muzayede_izle(hold, V, q(oA, kp)); assert mz[B]["kapanis"] == kp
    saat.kur(gun + "T18:12"); M.canli_mum(q(oA, kp, 60.0, (oA, oB))); k = kart()
    assert k[B]["kapanis"] == kp and k[B]["muzayede"] is None and k[B]["bars"][-1][4] == kp, k[B]["bars"][-2:]
    for k_, v_ in eski.items():
        setattr(M, k_, v_)
    for z_ in (M.MZ, M.MZ0, M.ACILIS, M.MZ_REF, M._WS, M.LIVE_BARS, M.LIVE_TIK):
        z_.clear()
    sys.modules.pop("yfinance", None)
    if yf_eski:
        sys.modules["yfinance"] = yf_eski


def t_acilmadan_kazanc_yok():
    """25.12.2026: 09:38'de dünkü yükseliş bugünün kazancı sayılıp 'HEPSİNİ SAT' uyarısı gitti."""
    B = datetime(2026, 12, 25).date(); bugun, dun = str(B), "2026-12-24"
    hold = {"hisseler": [{"sym": "AAAAA", "cost": 7.2, "date": dun, "lot": 4000}, {"sym": "BBBBB", "cost": 8.4, "date": dun, "lot": 3000}], "islemler": []}
    k = lambda g, p1, p2: [{"sym": "AAAAA", "tutulan": True, "p": p1, "onceki": 6.9 if g == dun else 7.5, "gun": g}, {"sym": "BBBBB", "tutulan": True, "p": p2, "onceki": 8.1 if g == dun else 8.28, "gun": g}]
    assert H.gunluk_kz(hold, {}, k(dun, 7.5, 8.28), bugun) == 0, "gün açılmadan kazanç 0"
    assert H.gunluk_kz(hold, {}, k(bugun, 7.7, 8.28), bugun) == round(4000 * .2)
    assert H.gunluk_kz(hold, {}, k(dun, 7.5, 8.28), dun) == round(4000 * (7.5 - 7.2) + 3000 * (8.28 - 8.4)), "alındığı gün maliyetten"
    hold["islemler"] = [{"sym": "X", "satis_tarih": bugun, "lot": 10, "alis": 10.0, "satis": 11.0}]
    assert H.gunluk_kz(hold, {}, k(dun, 7.5, 8.28), bugun) == 10, "bugünkü satış yine sayılır"


def t_baslangic_parasi():
    """Başlangıç parası açık kodda yazmaz: Telegram'dan şifreli kayda girer, siteye özel kayıtla gider."""
    h = {"hisseler": [], "islemler": []}; assert H.takvim_esik(h, "2026-12-21") is None
    for kotu in ("/baslangic x", "/baslangic 0", "/start hkb_", "/baslangic 5000000"):
        H.run_command(kotu, h, None, {}, {}); assert "hk_bas" not in h, kotu
    H.run_command("/start hkb_50000", h, None, {}, {}); assert h["hk_bas"] == 50000 and H.takvim_esik(h, "2026-12-21") > 50000
    assert H.site_ozet(dict(h, gecikme=[]), {"stocks": []}, {})["hk_bas"] == 50000


def t_kuyruk_iz():
    """Tavanda lot donarsa ne zamandan beri aynı olduğu ve o zamandan beri geçen işlem sayılır; lot değişince baştan başlar."""
    H._KI.clear(); k = lambda lot, v, t, tip="tavan": H.kuyruk_iz("AAA", tip, lot, v, t)
    assert k(304360, 1000, 100) == [100, 0, 0]
    assert k(304360, 1500, 130) == [100, 500, 500] and k(304360, 1700, 175) == [100, 700, 200], "son 1 dk: 130. sn'den beri"
    assert k(300000, 1900, 180) == [180, 0, 400] and k(300000, 2000, 185) == [180, 100, 500]
    assert k(300000, None, 186) == [180, None, None] and k(5, 2100, 190, "taban") == [190, 0, 0]
    H._KI.clear(); q = lambda c, chg: {"c": c, "chg": chg}
    T = H.tt_guncel({"AAA": q(11.0, 10.0), "BBB": q(11.0, 10.0), "CCC": q(10.2, 2.0)}, {"BBB": q(10.9, 9.0), "CCC": q(11.0, 10.0), "XU100": q(11.0, 10.0)})
    assert T == {"CCC": 10.0, "AAA": 10.0} and list(T)[0] == "CCC", T
    e = (dict(H._HIZLI), dict(H._WS))
    try:
        H._WS["AAA"] = {"bid": 11.0, "bid_size": 1234567, "ask_size": 0, "t": H.time.time(), "volume": 900}; H._HIZLI["tt"], H._HIZLI["q"] = {"AAA": 10.0}, {"AAA": {"v": 950}}
        o = H.kuyruk_ozet()["AAA"]; assert o[:4] == ["tavan", 11.0, 1234567, 0] and o[5:] == [0, 0], o
        H._HIZLI["q"] = {"AAA": {"v": 1000}}; assert H.kuyruk_ozet()["AAA"][5:] == [50, 50]
    finally:
        H._HIZLI.clear(); H._HIZLI.update(e[0]); H._WS.clear(); H._WS.update(e[1]); H._KI.clear()


def t_maliyet_duzelt():
    """Siteden mal_SYM_onbinde: sadece o hissenin maliyeti değişir; satış kaydı yok, satışa göre para aynı."""
    by = {"AAAAA": {"s": "AAAAA", "p": 63.25, "atrp": 4.0}, "BBBBB": {"s": "BBBBB", "p": 77.0, "atrp": 3.0}}
    kur = lambda: {"hisseler": [{"sym": "BBBBB", "cost": 75.0, "date": "2026-12-25", "lot": 300, "stop": 70.0, "target": 88.0, "peak": 75.0},
                                {"sym": "AAAAA", "cost": 65.0, "date": "2026-12-25", "lot": 400, "stop": 58.5, "target": 78.0, "peak": 65.0}], "islemler": [], "anapara": 54000.0}
    eski, H.cur_price = H.cur_price, lambda s, b: b[s]["p"]
    try:
        h = kur(); ikinci = dict(h["hisseler"][0]); n = H.nakit_hesap(h); H.mesaj.clear()
        H.run_command("/start mal_AAAAA_641025", h, None, {}, by); k = h["hisseler"][1]
        assert (k["cost"], k["lot"], k["date"], k["peak"]) == (64.1025, 400, "2026-12-25", 64.1025), k
        assert (k["stop"], k["target"]) == H.plan_for(by["AAAAA"], 64.1025) and h["hisseler"][0] == ikinci and h["islemler"] == [], h
        assert abs(H.nakit_hesap(h) - n - 400 * (65 - 64.1025)) < .02
        assert len(H.mesaj) == 1 and "65,00 → 64,1025" in H.mesaj[0][0], H.mesaj
        for kotu in ("/start mal_AAAAA_6410", "/maliyet YOKK 5", "/maliyet AAAAA", "/maliyet AAAAA 0", "/start mal_AAAAA_x"):
            o = copy.deepcopy(h); H.run_command(kotu, h, None, {}, by); assert h == o, kotu
        H.run_command("/maliyet AAAAA 64,10", h, None, {}, by); assert k["cost"] == 64.1
        H.run_command("/maliyet 76,20", h, None, {}, by); assert h["hisseler"][0]["cost"] == 76.2 and k["cost"] == 64.1
        h = kur(); k = h["hisseler"][1]; k["stop"] = 60.0; o = copy.deepcopy(h); n = H.nakit_hesap(h); o["anapara"] = h["anapara"]; H.mesaj.clear()
        H.run_command("/start mal_AAAAA_650000_450", h, None, {}, by); o["hisseler"][1]["lot"] = 450
        assert h == o and len(H.mesaj) == 1 and "400 → 450" in H.mesaj[0][0], ("sadece lot", h, H.mesaj)
        assert abs(H.nakit_hesap(h) - n + 50 * 65) < .02
        H.run_command("/start mal_AAAAA_650000_450", h, None, {}, by); assert h == o, "aynısı: değişmez"
        for kotu in ("/start mal_AAAAA_6500000_460", "/start mal_YOKK_650000_460", "/lot AAAAA", "/lot AAAAA 0", "/lot AAAAA 4,5", "/start mal_AAAAA_650000_0"):
            H.run_command(kotu, h, None, {}, by); assert h == o, kotu
        H.run_command("/start mal_AAAAA_641000_460", h, None, {}, by); assert (k["cost"], k["lot"]) == (64.1, 460)
        H.run_command("/lot AAAAA 1.250", h, None, {}, by); assert k["lot"] == 1250 and h["hisseler"][0]["lot"] == 300
        H.run_command("/lot 320", h, None, {}, by); assert h["hisseler"][0]["lot"] == 320 and h["islemler"] == []
        k.update(cost=60.0, stop=60.0, peak=66.0, stop_el=61.0); H.run_command("/maliyet AAAAA 59", h, None, {}, by)
        assert (k["stop"], k["peak"], H.stop0(k)) == (59.0, 66.0, 61.0), "girişe çekilen ve elle girilen stop korunur"
    finally:
        H.cur_price = eski


def t_kararlar_ayni():
    """Aynı uydurma fiyat yolu eski ve yeni sürüme verilir: mesajlar, durum ve portföy kaydı birebir aynı olmalı."""
    r = subprocess.run(["git", "show", f"{ESKI}:hisse_alarm.py"], cwd=KOK, capture_output=True)
    if r.returncode:
        print(f"   ATLANDI: {ESKI} sürümü bu klonda yok (sığ klon)")
        return
    depo()
    yol = os.path.join(GECICI, "eski_alarm.py")
    open(yol, "wb").write(r.stdout)
    E = yukle(yol, "hisse_alarm_eski")
    V = json.load(open(os.path.join(KOK, "docs", "data.json"), encoding="utf-8"))
    ref = datetime.fromisoformat(V["referans_gun"])
    gunler = [g for g in ("2026-12-24", "2026-12-25", "2026-12-26", "2026-12-28") if g > str(ref.date())] or [str(ref.date())]
    top = {"mesaj": 0, "cik": 0, "kontrol": 0}
    for tohum in range(24):
        R = random.Random(tohum)
        S = R.sample([x for x in V["stocks"] if x.get("p") and x.get("atrp")], 4)
        hold0 = {"hisseler": [{"sym": x["s"], "cost": round(x["p"] * R.uniform(0.9, 1.08), 2), "date": "2026-12-%02d" % R.randint(8, 22), "stop": None, "target": None, "lot": 100}
                              for x in S], "offset": 0}
        yollar = {}
        for x in S:                               # günlük yön: düşüş, çakılma, yükseliş, yatay
            p, egim = x["p"], R.choice((-0.0012, -0.0004, 0, 0.0006))
            yollar[x["s"]] = []
            for i in range(130):
                p *= 1 + egim + R.gauss(0, 0.003)
                yollar[x["s"]].append(round(p, 2))
        gun = R.choice(gunler)
        sonuc = []
        for M in (E, H):
            hold, state = copy.deepcopy(hold0), {}
            for ad in ("MZ", "MZ_REF", "DK", "PX", "LIVE_BARS", "LIVE_TIK", "LIVE_VOL", "ACILIS", "SON_FIYAT", "_WS"):
                getattr(M, ad).clear()
            M.SINIR.clear(); M.mesaj.clear()
            M.DELAY_MIN, M.HIZLI_ACIK, donus = (15 if tohum % 6 == 5 else 0), bool(tohum % 2), []
            M.alt_semboller = M.robot_semboller = lambda *a: []
            saat.kur(gun + "T09:40")
            for i in range(130):                  # 09:40 → 18:20, 4 dk'da bir
                q = {}
                for x in S:
                    y = yollar[x["s"]][:i + 1]
                    q[x["s"]] = {"c": y[-1], "chg": (y[-1] / x["p"] - 1) * 100, "h": max(y), "l": min(y), "o": y[0], "v": 1000.0 * (i + 1)}
                q["XU100"] = {"c": 100 + (tohum % 3 - 1) * i / 100, "chg": 0.1, "o": 100, "h": 101, "l": 99, "v": 1.0}
                M._HIZLI["t"] = saat.t
                M.quotes = lambda syms, q=q: copy.deepcopy(q)
                if M.HIZLI_ACIK and not M.muzayede_evre()[0]:
                    M.canli_mum({k: v for k, v in q.items() if k != "XU100"})
                donus.append(M.check_alerts(hold, V, state))
                saat.t += 240
            sonuc.append(json.dumps([M.mesaj, hold, state, donus, sorted(M.SINIR)], ensure_ascii=False, sort_keys=True))
        sonuc[1] = re.sub(r"🔒 (\w+) kârdasın, stopun maliyetin üstünde \(", r"🟠 \1 ÇIK'a yaklaşıyor (", sonuc[1])      # v2.1: sadece başlığın yazısı değişti
        if sonuc[0] != sonuc[1]:
            i = next(i for i, (x, y) in enumerate(zip(*sonuc)) if x != y)
            raise AssertionError(f"tohum {tohum}: eski ve yeni karar farklı\n   eski …{sonuc[0][i-80:i+120]}\n   yeni …{sonuc[1][i-80:i+120]}")
        top["mesaj"] += len(H.mesaj); top["cik"] += sum("🚨 ÇIK" in m[0] for m in H.mesaj); top["kontrol"] += 130 * 4
    assert top["cik"] >= 10, f"test zayıf: {top}"
    print(f"   {top['kontrol']} hisse kontrolü, {top['mesaj']} mesaj, {top['cik']} ÇIK: eski sürümle birebir aynı")


if __name__ == "__main__":
    hata = 0
    for ad, f in [(k, v) for k, v in list(globals().items()) if k.startswith("t_") and callable(v)]:
        b, t0 = io.StringIO(), time.time()
        try:
            with contextlib.redirect_stdout(b):
                f()
            print(f"✅ {ad[2:]} ({time.time() - t0:.1f} sn)", *[s for s in b.getvalue().splitlines() if re.match("   ", s)], sep="\n")
        except BaseException:
            hata += 1
            print(f"❌ {ad[2:]}\n{b.getvalue()[-1500:]}\n{traceback.format_exc()}")
    os.chdir(KOK)
    shutil.rmtree(GECICI, ignore_errors=True)
    print("SONUÇ:", "hepsi geçti" if not hata else f"{hata} test KALDI")
    sys.exit(1 if hata else 0)
