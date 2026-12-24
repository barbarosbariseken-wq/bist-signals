"""Bekçi testi: sahte GitHub + Telegram yanıtlarıyla (ağa çıkmaz). Çalıştır: python testler/bekci_test.py"""
import contextlib
import glob
import io
import json
import os
import re
import sys
import tempfile
import urllib.parse
from datetime import datetime, timedelta, timezone

ASIL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ASIL)
import bekci as B  # noqa: E402

os.environ.update(GITHUB_REPOSITORY="a/b", GH_TOKEN="gh", TELEGRAM_TOKEN="GIZLI-TOKEN", TELEGRAM_CHAT_ID="1")
B.time.sleep = lambda s: None
IS = {"bist-site": (11, "bist-site.yml"), "hisse-alarm": (12, "hisse-alarm.yml"), "bist-bekci": (13, "bekci.yml"), "bist-gunici": (14, "gunici.yml")}
utc = lambda t: datetime.fromisoformat(t).replace(tzinfo=B.TZ).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def kos(no, ad, bas, son, sonuc="failure", **k):
    return dict({"id": no, "name": ad, "display_title": ad, "workflow_id": IS[ad][0], "path": ".github/workflows/" + IS[ad][1], "status": "completed" if sonuc else "in_progress",
                 "conclusion": sonuc, "created_at": utc(bas), "run_started_at": utc(bas), "updated_at": utc(son), "run_attempt": 1, "event": "schedule", "html_url": f"https://github.com/a/b/actions/runs/{no}"}, **k)


ALARM = kos(1, "hisse-alarm", "2026-12-23 09:10", "2026-12-23 14:45", "success")


class Dunya:
    """Sahte GitHub (süzgeç ve sayfalama gerçek API gibi) + Telegram."""
    def __init__(self, simdi, kosular=(), ref="2026-12-23", tatil=None, tg=True, gh=True):
        self.k, self.mesaj, self.tg, self.gh = list(kosular), [], tg, gh
        self.d = tempfile.TemporaryDirectory()
        os.mkdir(self.d.name + "/docs")
        json.dump({"referans_gun": ref}, open(self.d.name + "/docs/data.json", "w"))
        if tatil is not None:
            open(self.d.name + "/tatil.txt", "w").write(tatil)
        B.KOK, B.istek = self.d.name, self.istek
        self.saat(simdi)

    def saat(self, t):
        z = datetime.fromisoformat(t).replace(tzinfo=B.TZ)
        B.now = lambda: z

    def istek(self, url, veri=None, baslik=None):
        if "api.telegram.org" in url:
            if not self.tg:
                raise OSError("bağlanamadı: " + url)
            self.mesaj.append(veri["text"])
            return {"ok": True}
        if not self.gh:
            raise OSError("kapalı")
        u = urllib.parse.urlparse(url)
        q = dict(urllib.parse.parse_qsl(u.query))
        m = re.search(r"/workflows/([^/]+)/runs", u.path)
        r = [x for x in self.k if (not m or m[1] in (str(x["workflow_id"]), x["path"].split("/")[-1])) and x["created_at"] >= q["created"][2:]
             and q.get("status") in (None, x["status"], x["conclusion"]) and q.get("event") in (None, x["event"])]
        r.sort(key=lambda x: x["created_at"], reverse=True)
        n, s = int(q["per_page"]), int(q["page"])
        return {"total_count": len(r), "workflow_runs": r[(s - 1) * n:s * n]}

    def olay(self, r):
        self.k.append(r)
        n = len(self.mesaj)
        with contextlib.redirect_stdout(io.StringIO()):
            B.olay(r)
        return len(self.mesaj) - n

    def tara(self):
        n = len(self.mesaj)
        with contextlib.redirect_stdout(io.StringIO()):
            B.tarama()
        return self.mesaj[n:]


def esit(a, b, ne):
    assert a == b, f"{ne}: {a!r} ≠ {b!r}"


def test_olay():
    w = Dunya("2026-12-23 12:00", [kos(90, "bist-site", "2026-12-22 18:50", "2026-12-22 19:00")])          # dünkü hata bugünü susturmaz
    esit(w.olay(kos(101, "bist-site", "2026-12-23 11:00", "2026-12-23 11:10")), 1, "ilk hata")
    assert "bist-site hata verdi (11:10)" in w.mesaj[0], w.mesaj
    esit(w.olay(kos(102, "bist-site", "2026-12-23 11:20", "2026-12-23 11:30")), 0, "ikinci hata")
    esit(w.olay(kos(103, "bist-site", "2026-12-23 11:20", "2026-12-23 11:31", "timed_out")), 0, "üçüncü, süre dolması")
    esit(w.olay(kos(104, "bist-gunici", "2026-12-23 11:20", "2026-12-23 11:32", "timed_out")), 1, "başka iş")
    for i, s in enumerate(("cancelled", "success", "skipped")):
        esit(w.olay(kos(110 + i, "hisse-alarm", "2026-12-23 11:20", "2026-12-23 11:33", s)), 0, s)
    esit(w.olay(kos(120, "hisse-alarm", "2026-12-23 11:20", "2026-12-23 11:34")), 1, "iptalden sonraki ilk hata")
    w.saat("2026-12-24 01:00")
    esit(w.olay(kos(130, "hisse-alarm", "2026-12-23 19:30", "2026-12-24 00:50")), 1, "dün başlayıp bugün düşen")
    esit(w.olay(kos(131, "hisse-alarm", "2026-12-24 00:51", "2026-12-24 00:55")), 0, "onun ardından gelen")
    esit(w.olay(kos(132, "bist-site", "2026-12-24 00:51", "2026-12-24 00:55", event="pull_request")), 0, "PR")
    esit(w.olay(kos(133, "bist-site", "2026-12-24 00:51", "2026-12-24 00:56", run_attempt=2)), 0, "yeniden deneme")


def test_ayni_anda():
    a, b = kos(1, "bist-site", "2026-12-23 11:00", "2026-12-23 11:10"), kos(2, "bist-site", "2026-12-23 11:00", "2026-12-23 11:10")
    w = Dunya("2026-12-23 12:00", [a, b])
    B.olay(b), B.olay(a)
    esit(len(w.mesaj), 1, "aynı anda düşen iki çalışma")


def test_tatil():
    t = "# resmî tatiller\n2027-01-01  # yılbaşı\n"
    w = Dunya("2027-01-01 12:00", tatil=t)
    esit(w.olay(kos(1, "bist-site", "2027-01-01 11:00", "2027-01-01 11:10")), 0, "tatilde hata")
    w.saat("2027-01-01 21:45"); esit(w.tara(), [], "tatilde tarama")
    w.saat("2027-01-02 01:00"); esit(w.tara(), [], "gece yarısını aşan tatil taraması")
    esit(Dunya("2026-12-31 12:00", tatil=t).olay(kos(1, "bist-site", "2026-12-31 11:00", "2026-12-31 11:10")), 1, "tatil olmayan gün")


def test_tarama():
    esit(Dunya("2026-12-23 21:45", [ALARM]).tara(), [], "sorunsuz gün")
    m = Dunya("2026-12-23 21:45", [ALARM], ref="2026-12-22").tara()
    assert len(m) == 1 and "site verisi bugünün değil (2026-12-22)" in m[0] and "hisse-alarm" not in m[0], m
    m = Dunya("2026-12-24 00:40", [ALARM], ref="2026-12-22").tara(); assert len(m) == 1 and "23.12" in m[0], m          # geciken tarama
    esit(Dunya("2026-12-23 14:00", [], ref="2026-12-22").tara(), [], "gündüz elle çalıştırma")
    esit(Dunya("2026-12-26 21:45", [], ref="2026-12-25").tara(), [], "cumartesi")
    # sırada bekleyip iptal edilen, 2 dakikada düşen, yalnız gece çalışan: hiçbiri "çalıştı" sayılmaz
    m = Dunya("2026-12-23 21:45", [kos(2, "hisse-alarm", "2026-12-23 10:00", "2026-12-23 17:00", "cancelled"), kos(3, "hisse-alarm", "2026-12-23 18:20", "2026-12-23 20:00", "success"),
                                   kos(4, "hisse-alarm", "2026-12-23 11:00", "2026-12-23 11:02", "success"), kos(5, "hisse-alarm", "2026-12-23 11:00", "2026-12-23 11:02", None, status="pending")]).tara()
    assert len(m) == 1 and "hisse-alarm bugün seansta çalışmamış" in m[0], m
    esit(Dunya("2026-12-23 21:45", [kos(2, "hisse-alarm", "2026-12-23 17:00", "2026-12-23 17:01", None)]).tara(), [], "süren iş")


def test_tarama_hatalar():
    h = [kos(10, "bist-site", "2026-12-23 18:50", "2026-12-23 19:00"), kos(11, "bist-site", "2026-12-23 19:40", "2026-12-23 19:50")]
    bek = lambda no, s="success": kos(500, "bist-bekci", "2026-12-23 19:01", "2026-12-23 19:02", s, display_title=f"uyarı {no}", event="workflow_run")
    m = Dunya("2026-12-23 21:45", [ALARM] + h).tara()
    assert len(m) == 1 and "bist-site: 2 kez düştü, ilki 19:00" in m[0], m
    esit(Dunya("2026-12-23 21:45", [ALARM, bek(10)] + h).tara(), [], "haberi gitmiş hata tekrar yazılmaz")
    esit(len(Dunya("2026-12-23 21:45", [ALARM, bek(10, "failure")] + h).tara()), 1, "bekçinin gönderemediği haber")
    cok = [kos(1000 + i, "bist-bekci", "2026-12-23 20:00", "2026-12-23 20:01", "success", display_title=f"uyarı {9000 + i}", event="workflow_run") for i in range(250)]
    esit(Dunya("2026-12-23 21:45", [ALARM, bek(10)] + h + cok).tara(), [], "sayfalama")


def test_ariza():
    w = Dunya("2026-12-23 12:00", gh=False)
    esit(w.olay(kos(1, "bist-site", "2026-12-23 11:00", "2026-12-23 11:10")), 1, "GitHub yanıt vermezse haber yine gider")
    w.saat("2026-12-23 21:45"); m = w.tara(); assert len(m) == 1 and "okunamadı" in m[0], m
    w = Dunya("2026-12-23 12:00", tg=False)
    c = io.StringIO()
    with contextlib.redirect_stdout(c):
        try:
            B.olay(kos(1, "bist-site", "2026-12-23 11:00", "2026-12-23 11:10")); raise SystemExit("Telegram hatası yutuldu")
        except RuntimeError as e:
            import traceback
            yazi = c.getvalue() + "".join(traceback.format_exception(e))
    assert "GIZLI" not in yazi, "token kayda sızdı"


def test_adlar():
    """bekci.yml'deki adlar gerçek; zamanlanmış her açık iş listede."""
    yol = ASIL + "/.github/workflows/"
    oku = lambda f: open(f, encoding="utf-8").read()
    isler = {os.path.basename(f): oku(f) for f in glob.glob(yol + "*.yml")}
    adi = {f: re.search(r"^name:\s*(\S+)", s, re.M)[1] for f, s in isler.items()}
    liste = set(re.findall(r"^      - (\S+)$", isler["bekci.yml"].split("workflows:")[1].split("schedule:")[0], re.M))
    kapali = {"bist.yml", "canli.yml", "dipler.yml", "gunsonu.yml", "portfoy.yml", "portfoy_haftalik.yml", "simule.yml"}
    haric = kapali | {"bekci.yml", "puan-ogren.yml", "tv-ws-tani.yml"}          # son ikisinin zamanlaması kaldırılıyor
    assert liste <= set(adi.values()), liste - set(adi.values())
    assert not liste & {adi[f] for f in haric}
    eksik = {adi[f] for f, s in isler.items() if re.search(r"^\s+- cron:", s, re.M) and f not in haric} - liste
    assert not eksik, f"bekci.yml'e ekle: {eksik}"


if __name__ == "__main__":
    kalan = 0
    for ad, f in list(globals().items()):
        if ad.startswith("test_"):
            try:
                f(); print("GEÇTİ ", ad)
            except Exception as e:
                kalan += 1; print("KALDI ", ad, repr(e)[:500])
    print(f"{kalan} test kaldı" if kalan else "hepsi geçti")
    sys.exit(1 if kalan else 0)
