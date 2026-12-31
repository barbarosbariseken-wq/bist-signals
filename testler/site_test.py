"""Site testi: docs/ yerelde sunulur, Playwright + Chrome ile gezilir. Supabase'in yerine sahte sunucu geçer (canlı sisteme hiç bağlanmaz),
Telegram bağlantıları yakalanır, açılmaz. Çalıştır: python testler/site_test.py [--ekran KLASÖR] [süzgeç]
Saat, data.json'daki son işlem gününden sonraki iş günü 16:30 (TSİ) gibi gösterilir. Hata varsa çıkış kodu 1."""
import math
import copy
import glob
import http.server
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timedelta
from functools import partial
from zoneinfo import ZoneInfo

from playwright.sync_api import sync_playwright

KOK = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DOCS = os.path.join(KOK, "docs")
CHROME = os.environ.get("CHROME", "/usr/bin/google-chrome")
TZ = ZoneInfo("Europe/Istanbul")
SAHIP = "barbarosbaris.eken"
CDN = "https://cdn.jsdelivr.net/npm/lightweight-charts@4.2.3/dist/lightweight-charts.standalone.production.js"
DATA = json.load(open(os.path.join(DOCS, "data.json"), encoding="utf-8"))
BY = {x["s"]: x for x in DATA["stocks"]}

_g = datetime.fromisoformat(DATA["referans_gun"]) + timedelta(days=1)
while _g.weekday() > 4:
    _g += timedelta(days=1)
SANAL = _g.replace(hour=16, minute=30, tzinfo=TZ)            # testte "şimdi"
KAYMA = SANAL.timestamp() - time.time()
BUGUN = str(_g.date())
HAFTA = str((_g - timedelta(days=_g.weekday())).date())
simdi = lambda: time.time() + KAYMA


# ---------- sahte sunucu (şekiller: hisse_alarm.py site_ozet / canli_yaz / hizli_dongu) ----------
def mumlar(acilis, son):
    t0 = int(SANAL.replace(hour=10, minute=0).timestamp())
    n = (int(SANAL.timestamp()) - t0) // 300
    out, once = [], acilis
    for i in range(n):
        c = round(acilis + (son - acilis) * (i + 1) / n + (0.01 if i % 3 else -0.01), 2)
        out.append([t0 + i * 300, once, max(once, c) + 0.01, min(once, c) - 0.01, c, 12000 + (i * 7919) % 30000])
        once = c
    return out


class Sunucu:
    def __init__(self):
        dun = str((_g - timedelta(days=1)).date())
        self.hisseler = [
            {"sym": "SANFM", "cost": 6.01, "stop": 5.75, "stop_kilit": None, "stop_el": None, "hedef_el": None, "target": 6.85, "guncel_stop": 5.9, "stop_neden": "izleyen stop",
             "yakin": [], "date": dun, "peak": 6.35, "gun": 1, "lot": 2200, "sure": 10, "durum": "tut", "son_fiyat": BY["SANFM"]["p"]},
            {"sym": "OZYSR", "cost": 16.1, "stop": 15.2, "stop_kilit": None, "stop_el": None, "hedef_el": None, "target": 17.9, "guncel_stop": 15.6, "stop_neden": "başlangıç stopu",
             "yakin": [], "date": BUGUN, "peak": 16.9, "gun": 0, "lot": 880, "sure": 10, "durum": "dikkat", "son_fiyat": BY["OZYSR"]["p"]}]
        self.islemler = [
            {"sym": "NETGL", "alis": 18.2, "alis_tarih": "2026-12-16", "satis": 19.48, "satis_tarih": dun, "net": 6.63, "nasil": "satış", "lot": 1500, "satis_saat": "15:12",
             "satis_durum": "kar", "alis_durum": "al", "alis_saat": "11:05"},
            {"sym": "MERKO", "alis": 1.2, "alis_tarih": "2026-12-15", "satis": 1.13, "satis_tarih": dun, "net": -6.23, "nasil": "satış", "lot": 9000, "satis_saat": "10:40",
             "satis_durum": "cik", "alis_durum": "alma", "alis_saat": None}]
        self.fiyat = {"SANFM": 6.43, "OZYSR": 16.84}
        self.hk_bas, self.arkadas, self.sizinti = 50000, False, []
        self.gun_kz, self.gun_hedef, self.kz, self.hesap, self.nakit = 1865, 2500, 4921, 59373, 0
        self.adaylar = [a["s"] for a in DATA["adaylar"]][:5]
        self.ek, self.anlik_ek = {}, {}
        self.kapali = self.oturum_yok = False
        self.bulut, self.bulut_t, self.cagri, self.surum, self.canli_var = {}, 0, [], 0, True

    def kart(self, sym, elde):
        b, h = BY[sym], next((z for z in self.hisseler if z["sym"] == sym), {})
        p, onc = self.fiyat.get(sym, round(b["p"] * 1.02, 2)), b["p"]
        stop, hedef = (h["guncel_stop"], h["target"]) if elde else (round(p * 0.95, 2), round(p * 1.1, 2))
        i = 0 if elde else self.adaylar.index(sym) if sym in self.adaylar else 9
        return {"sym": sym, "tutulan": elde, "canli_skor": None if elde else 3 - i, "canli_etiket": None if elde else ["🟢 bugün güçlü", "🟡 nötr", "🔴 bugün zayıf"][min(i, 2)],
                "alici": None if elde else 60 - i * 8, "guven": None if elde else "yuksek" if i == 0 else "puan", "bars": mumlar(b.get("o") or onc, p), "gun": BUGUN, "p": p,
                "d1": round((p / onc - 1) * 100, 2), "onceki": onc, "sr": dict(b["sr"], gun_tepe=p, gun_dip=onc) if b.get("sr") else None, "devre": None, "muzayede": None,
                "hacim_normal": 800000, "acilis": b.get("o"), "tik": [[int(simdi()) - 600 + k * 10, p] for k in range(50)] if elde else [], "seviye": h.get("durum") or "tut", "stop": stop,
                "kademeli": stop, "stop_neden": "izleyen stop", "cik": [], "kar": [], "dikkat": ["fiyat 10 günlük ortalamanın altında"], "iyi": ["trend sağlam"], "yakin": [],
                "gorus": {"karar": "bekle", "metin": "Ben olsam tutardım", "eksi": [], "arti": ["stop uzakta, durum TUT"]} if elde else None, "cost": h.get("cost"), "lot": h.get("lot"),
                "target": hedef if elde else None, "isaret": [[int(SANAL.replace(hour=11, minute=0).timestamp()), "al", p, h.get("lot")]] if elde and h.get("date") == BUGUN else [],
                "alim_yeri": None if elde else {"ideal": round(p * 0.99, 2), "derin": round(p * 0.975, 2), "agresif": p, "neden": "günün ortalama fiyatı (VWAP)", "rr": 2.4, "rr_simdi": 1.9,
                                               "uzak": -1.0, "durum": "bekle"},
                "alim": None if elde else {"karar": "al" if i < 2 else "kararsiz" if i < 4 else "alma", "metin": "Bugün alırdım" if i < 2 else "Kararsız", "eksi": ["açılıştan zayıf"],
                                           "arti": ["piyasadan güçlü"], "plan": f"Plan: stop {stop:.2f} · hedef {hedef:.2f}", "alim": True},
                "gun_sat": {"fiyat": round(p * 1.02, 2), "neden": "açılıştan tipik gün içi yükseliş", "kar_tl": 640} if elde else None}

    def canli(self):
        hs = [self.kart(h["sym"], True) for h in self.hisseler] + [self.kart(s, False) for s in self.adaylar if s not in {h["sym"] for h in self.hisseler}]
        det = [[h["sym"], round(h["lot"] * (self.fiyat[h["sym"]] - BY[h["sym"]]["p"])), "elinde (dünkü kapanıştan)", h["lot"], BY[h["sym"]]["p"]] for h in self.hisseler if h.get("lot")]
        hisse = round(sum((h.get("lot") or 0) * self.fiyat[h["sym"]] for h in self.hisseler))
        return dict({"zaman": datetime.fromtimestamp(simdi(), TZ).isoformat(timespec="minutes"), "seans": True, "gun_kz": self.gun_kz, "gun_detay": det,
                     "gorus_analiz": {"gruplar": [{"tur": "tut", "karar": k, "gun": {"n": 9}, "g1": {"n": 9, "ort": 0.4, "yukari": 60}, "g5": {"n": 0}} for k in ("bekle", "_tum")]},
                     "hafta": {"hafta": HAFTA, "kz": self.kz, "det": ["NETGL satış +1.920", "SANFM elinde +924"], "hesap": self.hesap, "hisse": hisse, "saat": "16:21:05"},
                     "hafta_kayit": [], "gece": None, "hedef_gece": None, "gun_hedef": self.gun_hedef, "gun_zarar": False, "takas": {}, "kuyruk_son": None, "gun_hedef_yuzde": None,
                     "gecikme_dk": 0, "hisseler": hs, "firsat": [], "fiyatlar": {}}, **self.ek)

    def anlik(self):
        f = {s: [p, round((p / BY[s]["p"] - 1) * 100, 2), 100000] for s, p in self.fiyat.items()}
        f["XU100"] = [11210.5, 1.01, 0]
        b = [[x["s"], x["p"], x["d1"]] for x in DATA["stocks"] if x.get("d1") is not None][:30]
        return dict({"t": simdi(), "b": b, "g": [300, 250, 12, 3], "dip": [], "devre": [], "kuyruk": {}, "tt": {}, "seri": [], "f": f}, **self.anlik_ek)

    def cevap(self, fn, a):
        self.cagri.append((fn, a))
        yok = {"hata": "oturum"}
        if fn == "bist_giris":
            if a["p_u"] not in (SAHIP, "arkadas"):
                return {"hata": "yok"}
            return {"u": a["p_u"], "token": "test", "veri": self.bulut, "guncel": self.bulut_t} if a["p_p"] == "deneme-parola" else {"hata": "sifre"}
        if fn == "bist_kayit":
            return {"hata": "var"} if a["p_u"] == "arkadas" else {"u": a["p_u"], "token": "test", "veri": {}, "guncel": 0}
        if fn == "bist_cikis":
            return True
        if self.oturum_yok:
            return yok
        if fn == "bist_oku":
            return {"u": SAHIP, "veri": self.bulut, "guncel": self.bulut_t}
        if fn == "bist_yaz":
            self.bulut, self.bulut_t = a["p_veri"], a["p_guncel"]
            return {"kabul": True, "guncel": self.bulut_t}
        if self.arkadas and fn.startswith("bist_sunucu"):      # gerçek sunucu gibi: arkadaşın satırında bota ait kayıt yok
            self.sizinti.append(fn); return {} if fn == "bist_sunucu_oku" else None
        if fn == "bist_sunucu_oku":
            self.surum += 1
            alarm = {"hisseler": self.hisseler, "gecikme": {"olculen": 0, "bekleyen": 0, "ort": None, "toplam": None, "zararli": 0, "en_kotu": None, "son": []}, "islemler": self.islemler,
                     "nakit": self.nakit, "hk_bas": self.hk_bas, "sermaye": None, "risk": 1.0, "zaman": BUGUN + "T16:20"}
            r = {"alarm": {"veri": alarm, "guncel": BUGUN + "T13:20:00+00:00"},
                 "ajan": {"veri": {"zaman": BUGUN + "T09:15", "ozet": "Sabah notu.", "hisseler": [{"sym": "SANFM", "rol": "elde", "teknik": "t", "bilanco": "b", "risk": "r"}]}, "guncel": BUGUN},
                 "ajan_canli": {"veri": {"ajanlar": {}}, "guncel": BUGUN}}
            if self.canli_var:
                r["canli"] = {"veri": self.canli(), "guncel": f"{BUGUN}T13:30:{self.surum}"}
            return r
        if fn == "bist_sunucu_anlik":
            return {"veri": self.anlik()}
        raise AssertionError("bilinmeyen RPC " + fn)


def kutuphane():
    """Grafik kütüphanesi: CDN yerine npm'den bir kez indirilir."""
    yol = os.path.join(tempfile.gettempdir(), "bist_lwc_4.2.3.js")
    if not os.path.exists(yol):
        with tempfile.TemporaryDirectory() as d:
            subprocess.run(["npm", "pack", "--silent", "lightweight-charts@4.2.3"], cwd=d, check=True, capture_output=True)
            subprocess.run(["tar", "xzf", glob.glob(d + "/*.tgz")[0]], cwd=d, check=True)
            open(yol, "wb").write(open(d + "/package/dist/lightweight-charts.standalone.production.js", "rb").read())
    return open(yol, encoding="utf-8").read()


class Sayfa:
    """Bir tarayıcı oturumu: sahte sunucu, yakalanan Telegram bağlantıları, konsol hataları."""
    def __init__(self, tarayici, gen=1400, srv=None, oturum=SAHIP, sayfa="index.html", depo=None, cdn=True, cevaplar=None):
        self.srv, self.tg, self.hata, self.uyari, self.cdn = srv or Sunucu(), [], [], [], cdn
        self.cx = tarayici.new_context(viewport={"width": gen, "height": 900}, locale="tr-TR", timezone_id="Europe/Istanbul", has_touch=gen < 500, is_mobile=gen < 500)
        self.cevaplar = list(cevaplar or [])
        kur = {"bist_session": oturum, "bist_tok": "test"} if oturum else {}
        kur.update({k: v if isinstance(v, str) else json.dumps(v) for k, v in (depo or {}).items()})
        self.cx.add_init_script("""(()=>{ const R = Date, off = %d; class D extends R { constructor(...a){ a.length ? super(...a) : super(R.now()+off); } static now(){ return R.now()+off; } } window.Date = D;
          if (!sessionStorage.getItem("_kur")){ sessionStorage.setItem("_kur","1"); Object.entries(%s).forEach(([k,v])=>localStorage.setItem(k,v)); } })()""" % (KAYMA * 1000, json.dumps(kur)))
        self.cx.route("**/*", self.yol)
        self.p = self.cx.new_page()
        self.p.on("console", lambda m: m.type == "error" and self.hata.append("konsol: " + m.text[:200]))
        self.p.on("pageerror", lambda e: self.hata.append("sayfa hatası: " + str(e)[:300]))
        self.p.on("response", lambda r: r.status >= 400 and self.hata.append(f"{r.status} {r.url.split('?')[0]}"))
        self.p.on("dialog", self.pencere)
        self.p.goto(f"{ADRES}/{sayfa}")

    def pencere(self, d):
        self.uyari.append(d.message)
        c = self.cevaplar.pop(0) if self.cevaplar else None
        d.accept(c) if c is not None else (d.accept() if d.type == "alert" else d.dismiss())

    def yol(self, r):
        u = r.request.url
        if u.startswith(ADRES) and "_h.json" in u:          # 5 yıllık haftalık mumlar akşam işinde üretilir: örnek veri
            return r.fulfill(json=[[str((_g - timedelta(days=7 * (260 - i))).date()), 5, 6, 4, 5.5] for i in range(260)])
        if u.startswith(ADRES):
            return r.continue_()
        if "t.me/" in u:
            self.tg.append(u.split("start=")[-1])
            return r.fulfill(status=204)
        if u.startswith(CDN):
            return r.fulfill(body=LWC, content_type="application/javascript") if self.cdn else r.abort()
        m = re.search(r"supabase\.co/rest/v1/rpc/(\w+)", u)
        if m:
            if r.request.method == "OPTIONS":
                return r.fulfill(status=204, headers={"Access-Control-Allow-Origin": "*", "Access-Control-Allow-Headers": "*"})
            if self.srv.kapali:
                return r.abort()
            return r.fulfill(json=copy.deepcopy(self.srv.cevap(m.group(1), r.request.post_data_json)), headers={"Access-Control-Allow-Origin": "*"})
        self.hata.append("beklenmeyen istek: " + u[:120])
        r.abort()

    def bekle(self, js, sn=10):
        self.p.wait_for_function(js, timeout=sn * 1000)

    def hazir(self):
        self.bekle("typeof DATA!=='undefined' && !!DATA && document.querySelectorAll('#tabs .tab').length>3")
        self.bekle("!!SV && !!document.querySelector('#hold h3')")
        return self

    def sekme(self, t):
        self.p.evaluate("t=>goTab(t)", t)
        self.p.wait_for_timeout(250)

    def metin(self, s="body"):
        return self.p.locator(s).first.inner_text()

    def bozuk(self):
        """Görünen metinde undefined / NaN / null; telefonda yana taşma."""
        return self.p.evaluate("""()=>{ document.querySelectorAll("details").forEach(d=>d.open=true); const o=[];
          document.body.innerText.split("\\n").forEach(s=>{ if (/\\b(undefined|NaN|null|Infinity)\\b|\\[object/.test(s)) o.push(s.trim().slice(0,140)); });
          document.querySelectorAll("[title],[data-tip]").forEach(e=>{ const t=(e.title||"")+(e.dataset.tip||""); if (/\\b(undefined|NaN|null)\\b/.test(t)) o.push("ipucu: "+t.slice(0,100)); });
          const w=document.documentElement; if (w.scrollWidth > w.clientWidth+1) o.push("yana taşma: "+w.scrollWidth+">"+w.clientWidth);
          return [...new Set(o)]; }""")

    def kapat(self):
        self.cx.close()


# ---------- testler ----------
TESTLER = []
SON = []          # açık sayfalar: test bitince kapanır, hata olursa ekran görüntüsü alınır


def test(ad):
    return lambda f: TESTLER.append((ad, f)) or f


def ac(B, **k):
    s = Sayfa(B, **k)
    SON.append(s)
    return s


def esit(a, b, ne=""):
    assert a == b, f"{ne}: {a!r} ≠ {b!r}"


def cikis_sabit():
    """Bugünün çıkış fiyatı günde bir kez hesaplanır: fiyat yükselse de değişmez."""
    sys.path.insert(0, KOK)
    import hisse_alarm as H
    x, h = {"sym": "A", "gun": "2026-12-22", "p": 6.3, "onceki": 6.29, "acilis": 6.28, "bars": []}, {"sym": "A", "cost": 6.3, "lot": 10, "date": "2026-12-22"}
    return {H.gun_satis_bolgesi(h, dict(x, p=p), {"atrp": 5.8})["fiyat"] for p in (6.2, 6.3, 6.49, 6.8)}


def temiz(s, ne=""):
    assert not s.bozuk(), f"{ne} bozuk metin/taşma: {s.bozuk()[:3]}"
    assert not s.hata, f"{ne} hata: {s.hata[:3]}"


GENLER = (1400, 390)
CANLI_PANEL = "['gecePanel','tutPanel','tajPanel','kuyrukPanel','seriPanel','devrePanel','dipPanel'].filter(i=>{const e=document.getElementById(i);return e&&e.offsetHeight>0})"


@test("dosyalar: bütün .py derlenir, bütün docs json okunur")
def _(B):
    for f in glob.glob(KOK + "/*.py"):
        compile(open(f, encoding="utf-8").read(), f, "exec")
    for f in glob.glob(DOCS + "/**/*.json", recursive=True):
        json.load(open(f, encoding="utf-8"))


@test("sekmeler: hepsi açılır, dolu, bozuk metin / taşma / konsol hatası yok")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir()
        gorunen = s.p.evaluate("TABS.filter(tabVisible).map(t=>t.id)")
        esit(sorted(set(gorunen)), sorted(gorunen), "aynı kimlikli iki sekme")
        esit(sorted(s.p.evaluate("[...document.querySelectorAll('#tabs .tab')].map(b=>b.dataset.t)")), sorted(gorunen), "menü")
        for t in gorunen:
            s.p.evaluate("t=>document.querySelector(`#tabs .tab[data-t=${t}]`).click()", t)
            s.p.wait_for_timeout(500)
            esit(s.p.evaluate("tab"), t)
            if s.p.evaluate("!!currentTab().special"):
                assert len(s.metin("#karne")) > 200, t + " boş"
            else:
                n = s.p.evaluate("DATA.stocks.filter(currentTab().filter).length")
                esit(s.p.locator("#tbody tr.row").count(), min(n, 50), t + " satır")
                assert n or s.p.locator("#tbody .empty").count(), t + " boş mesajı yok"
            temiz(s, f"{g}px {t}")


@test("telefonda geniş yazı tipiyle de yana taşma yok")
def _(B):
    s = ac(B, gen=390).hazir(); s.p.add_style_tag(content="*{font-family:'DejaVu Sans',Verdana,sans-serif!important}")
    for t in ("trader", "canli", "vurkac", "hareket", "muhendis", "kanit", "tum"):
        s.sekme(t); s.p.wait_for_timeout(600); w = s.p.evaluate("[document.documentElement.scrollWidth, document.documentElement.clientWidth]"); assert w[0] <= w[1] + 1, (t, w)


@test("liste: arama, sıralama, satır ayrıntısı, liste bağlantısı, başlık ipucu, gösterim sayısı")
def _(B):
    s = ac(B).hazir(); p = s.p
    s.sekme("tum")
    p.fill("#q", "sanf"); esit(p.locator("#tbody tr.row").count(), 1, "arama")
    p.click("#tbody tr.row td >> nth=2"); assert "Kategori" in s.metin("#tbody tr.det"); temiz(s, "ayrıntı")
    p.click("#tbody tr.det .chip >> nth=0"); p.wait_for_timeout(200); assert s.p.evaluate("tab") != "tum" and p.locator("tr.det").count() == 1
    s.sekme("tum"); p.fill("#q", ""); p.select_option("#lim", "0"); esit(p.locator("#tbody tr.row").count(), min(700, len(DATA["stocks"])), "tümü")
    for k in p.evaluate("[...document.querySelectorAll('#thead th')].map(t=>t.dataset.k)"):
        for _i in range(2):
            p.click(f"#thead th[data-k='{k}']")
            esit(p.evaluate("""k=>{ const c=COLS.concat([{k:"_buy",get:s=>buyInfo(s).sc},{k:"_sc",get:s=>{const v=currentTab().score(s);return v==null?-1:v}}]).find(c=>c.k===k), by=Object.fromEntries(DATA.stocks.map(x=>[x.s,x]));
              const v=[...document.querySelectorAll('#tbody tr.row')].map(r=>c.get(by[r.dataset.s])).filter(x=>x!=null); return v.every((x,i)=>!i || (typeof x==="string" ? v[i-1].localeCompare(x) : v[i-1]-x)*(sortAsc?1:-1) <= 0) }""", k), True, "sıra " + k)
    p.hover("#thead th[data-k='rsi']"); assert p.is_visible("#tip") and s.metin("#tip")
    temiz(s)


@test("grafik: her süre, mum/çizgi, seviyeler, Fibonacci, kapatma; kütüphane gelmezse mesaj ve yeniden deneme")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p
        p.evaluate("openChart('SANFM')"); p.wait_for_selector("#chc canvas")
        for r in p.evaluate("[...document.querySelectorAll('#chr button[data-r]')].map(b=>b.dataset.r)"):
            for m in ("mum", "cizgi"):
                p.click(f"#chr button[data-m={m}]"); p.click(f"#chr button[data-r='{r}']"); p.wait_for_timeout(80)
                assert p.locator("#chc canvas").count() and "Maliyetin" in s.metin("#chl") and "Direnç" in s.metin("#chl"), (r, m)
        for f in ("gunluk", "haftalik"):
            p.click(f"#chr button[data-f={f}]"); p.wait_for_timeout(80); assert "salınım" in s.metin("#chn")
        p.click("#chr button[data-m=cizgi]"); esit(p.evaluate("CHS.fib"), None, "çizgiye basınca fib kapanır")
        temiz(s, f"{g} grafik"); p.keyboard.press("Escape"); assert not p.is_visible("#chm")
    s = ac(B, cdn=False).hazir(); s.p.evaluate("openChart('SANFM')"); s.p.wait_for_timeout(500)
    assert "yüklenemedi" in s.metin("#chc") and "[object" not in s.metin("#chc")
    s.sekme("canli"); s.p.wait_for_timeout(500); assert "Grafik açılamadı" in s.metin("#cl_0")
    s.cdn = True; s.p.evaluate("openChart('SANFM')"); s.p.wait_for_selector("#chc canvas", timeout=5000)
    assert not [h for h in s.hata if "sayfa hatası" in h], s.hata


@test("Canlı: mum/çizgi, hisse ekle/kaldır, anlık fiyat ~1 sn, özel paneller sadece Canlı'da")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p
        s.srv.anlik_ek = {"dip": [{"sym": "THYAO", "tip": "dip", "p": 340.0, "tepe": 350.0, "dip": 335.0, "dus": -4.3, "don": 1.5}], "seri": [["ADEL", 1, True, "düşük", 48, 2.1, 19.42]],
                          "dk": {"a": [dict(sym="BRSAN", yon="asagi", ref=730.0, p0=694.0, tef=694.0, tef_var=False, t0=simdi() - 120, gor=simdi() - 95, toplama_bit=simdi() + 480, bitis=simdi() + 600)], "g": []}, "kuyruk": {"ADEL": ["tavan", 19.42, 1200000, 500]}, "tt": {"ADEL": 9.97}}
        s.srv.ek = {"gece": {"zaman": "17:45", "masraf": 0.4, "aday": [], "elde": [{"sym": "SANFM", "karar": "kal", "metin": "iyi", "oz": {"p": 6.4, "chg": 2.0}}]}}
        s.sekme("canli"); p.wait_for_selector("#clk_SANFM canvas"); p.wait_for_selector("#clk_OZYSR canvas")
        p.click("#cl_cz"); p.wait_for_timeout(700); esit(p.evaluate("CL_SERI.SANFM.mod"), "cizgi"); p.click("#cl_mum"); p.wait_for_timeout(700); esit(p.evaluate("CL_SERI.SANFM.mod"), "mum")
        s.srv.fiyat["SANFM"] = 6.51
        s.bekle("document.querySelector('#clk_SANFM .fiyatBuyuk').innerText.startsWith('6,51') && document.querySelector('#hold [data-pf=SANFM]').innerText==='6,51'", 3)
        a = s.srv.adaylar[2]
        p.check(f".clsec input[data-sec={a}]"); p.wait_for_selector(f"#clk_{a} canvas")
        p.evaluate("s=>document.querySelector(`[data-kaldir=${s}]`).click()", a); p.wait_for_timeout(700); esit(p.locator(f"#clk_{a}").count(), 0, "kaldırıldı")
        s.sekme("tum"); p.evaluate("canliEkle('AKBNK')"); p.wait_for_selector("#clk_AKBNK canvas"); assert p.evaluate("IZLE.includes('AKBNK')")
        p.wait_for_timeout(3500); esit(len(p.evaluate(CANLI_PANEL)), 7, "paneller"); temiz(s, f"{g} canlı")
        s.sekme("trader"); p.wait_for_timeout(2500); esit(p.evaluate(CANLI_PANEL), [], "başka sekmede kalan panel")
        assert p.locator("#pops .pop").count(), "dipten dönüş uyarısı"
        assert any(f == "bist_yaz" and "AKBNK" in a_["p_veri"]["izle"] for f, a_ in s.srv.cagri), "izleme listesi eşitlenmedi"


@test("Canlı: devre kesici, açılış/kapanış seansı, sattığın hisse kartları")
def _(B):
    global KAYMA
    asil_k = KAYMA; KAYMA = SANAL.replace(hour=18, minute=3).timestamp() - time.time()      # kapanış kartı sadece kendi saatinde çizilir
    try:
        for g in GENLER:
            s = ac(B, gen=g).hazir(); asil = s.srv.canli

            def degisik():
                v = asil(); h = v["hisseler"]
                h[0]["devre"] = {"yon": "asagi", "ref": 6.4, "tef": 6.0, "t0": simdi() - 200, "tef_var": True, "toplama_bit": simdi() + 200, "bitis": simdi() + 300, "pazar": "Yıldız"}
                h[1]["muzayede"] = {"evre": "kapanis", "asama": "toplama", "ref": 16.8, "tef": 16.9, "stop": 15.6, "t0": simdi()}
                h[2]["satilan"] = {"fiyat": 280.0, "tarih": BUGUN, "fark": 4.2}
                return v
            s.srv.canli = degisik
            s.sekme("canli"); s.p.wait_for_selector("#clk_OZYSR .mzkart", timeout=8000); s.p.wait_for_selector("#clk_SANFM .dkgolge"); s.p.wait_for_timeout(1200)
            assert "Sattığın hisse" in s.metin("#karne"); assert "DEVRE" in s.metin("#pops"); temiz(s, f"{g} devre")
    finally:
        KAYMA = asil_k


@test("açılış ve kapanış seansı: 09:40 teorik fiyat saniyede bir, elde olmayanda da; 09:55'te kart kalkar, boş gün grafiği; 18:00 teorik, sonra kapanış fiyatı")
def _(B):
    global KAYMA
    asil_k, gun0 = KAYMA, int(SANAL.replace(hour=0, minute=0).timestamp())
    def saat(h, m, sn=0):
        global KAYMA
        KAYMA = SANAL.replace(hour=h, minute=m, second=sn).timestamp() - time.time()
    try:
        for g in GENLER:
            srv = Sunucu(); asil = srv.canli; diger = srv.adaylar[0]; ek = {}; D_ = {"bist_cl_sec": ["SANFM", diger]}
            srv.canli = lambda: (lambda v: [z.update(ek.get(z["sym"], {})) for z in v["hisseler"]] and v)(asil())
            mz = lambda evre, tef, **k: {"mz": {"SANFM": dict({"evre": evre, "asama": "toplama", "ref": 6.3, "tef": tef, "stop": 5.9, "t0": simdi(), "kaynak": "fiyat"}, **k), diger: dict({"evre": evre, "asama": "toplama", "ref": 6.3, "tef": tef, "stop": None, "t0": simdi(), "kaynak": "teklif"}, **k)}}
            saat(9, 48); srv.anlik_ek = mz("acilis", None)
            s = ac(B, gen=g, srv=srv, depo=D_).hazir(); p = s.p; s.sekme("canli"); kart = lambda y: f"(document.querySelector('#clk_{y} .mzkart')||{{innerText:''}}).innerText"
            s.bekle(f"{kart(diger)}.includes('gelmiyor') && {kart('SANFM')}.includes('eşleşmeye')", 8); once = p.evaluate("(document.querySelector('#karne [data-anlik=SANFM] .fiyatBuyuk')||{}).textContent")
            srv.anlik_ek = mz("acilis", 6.4); s.bekle(f"{kart(diger)}.includes('6,40') && {kart(diger)}.includes('yaklaşık') && !{kart(diger)}.includes('stopun') && {kart('SANFM')}.includes('stopun')", 5)
            srv.anlik_ek = mz("acilis", 6.45)
            s.bekle(f"{kart('SANFM')}.includes('6,45')", 4); esit(p.evaluate("(document.querySelector('#karne [data-anlik=SANFM] .fiyatBuyuk')||{}).textContent"), once); temiz(s, f"{g} açılış"); cek(p, f"a{g}"); s.kapat()
            saat(9, 56); bos = lambda f: {"bars": [[gun0 + 36000, f, f, f, f, 0]], "p": f, "acilis": f, "tik": [], "isaret": []}
            ek.update({"SANFM": bos(6.45), diger: dict(bos(6.45), acilis_bekle=True)}); srv.anlik_ek = mz("acilis", 6.45, asama="eslesti", acilis=6.45)
            s = ac(B, gen=g, srv=srv, depo=D_).hazir(); p = s.p; s.sekme("canli"); s.bekle(f"!!document.querySelector('#clk_SANFM .mdsE') && document.querySelector('#clk_{diger}').innerText.includes('açılış fiyatı bekleniyor')", 8); p.wait_for_timeout(1500)
            esit(p.locator(".mzkart").count(), 0); assert "6,45" in s.metin("#clk_SANFM"); temiz(s, f"{g} boş gün"); cek(p, f"b{g}"); s.kapat()
            ek.clear(); saat(18, 3); srv.anlik_ek = mz("kapanis", 6.5); s = ac(B, gen=g, srv=srv, depo=D_).hazir(); p = s.p; s.sekme("canli"); s.bekle(f"{kart(diger)}.includes('KAPANIŞ') && {kart(diger)}.includes('6,50')", 8); temiz(s, f"{g} kapanış"); cek(p, f"k{g}")
            saat(18, 12); srv.anlik_ek = {}; ek["SANFM"] = {"kapanis": 6.5, "p": 6.5}; s.p.evaluate("k=>{const R=Date.now; Date.now=()=>R()+k}", 9 * 60000)
            s.bekle("!document.querySelector('.mzkart')", 8); s.kapat(); s = ac(B, gen=g, srv=srv, depo=D_).hazir(); s.sekme("canli"); s.bekle("document.querySelector('#clk_SANFM')?.innerText.includes('kapanış fiyatı 6,50')", 8); temiz(s, f"{g} kapandı"); s.kapat()
    finally:
        KAYMA = asil_k


@test("dünkü kapanış seansı kaydı sabah kart olarak çıkmaz; akşamdan açık kalan sayfada da kart süresi dolunca kalkar")
def _(B):
    global KAYMA
    asil_k = KAYMA
    def saat(h, m, gun=0):
        global KAYMA
        KAYMA = (SANAL + timedelta(days=gun)).replace(hour=h, minute=m, second=0).timestamp() - time.time()
    kay = lambda evre, tef, t0, **k: dict({"evre": evre, "asama": "eslesti", "ref": 6.3, "tef": tef, "stop": 5.9, "t0": t0, "kaynak": None}, **k)
    try:
        for tef in (None, 6.5):
            saat(18, 6, -1); dun = simdi(); saat(10, 40)
            srv = Sunucu(); asil = srv.canli; ek = {"muzayede": kay("kapanis", tef, dun)}
            srv.canli = lambda: (lambda v: [z.update(ek) for z in v["hisseler"] if z["sym"] == "SANFM"] and v)(asil())
            srv.anlik_ek = {"mz": {"SANFM": kay("kapanis", tef, dun)}}
            s = ac(B, srv=srv).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM canvas"); p.wait_for_timeout(2500)
            esit(p.locator(".mzkart").count(), 0, "dünkü kayıt"); esit(p.locator(".mzveil").count(), 0); temiz(s, "sabah"); s.kapat()
            # aynı günün kaydı ama saati değil (tarihsiz eski kayıt gibi)
            ek["muzayede"]["t0"] = None; srv.anlik_ek = {}; s = ac(B, srv=srv).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM canvas"); p.wait_for_timeout(1500); esit(p.locator(".mzkart").count(), 0, "saat dışı"); s.kapat()
            # gerçek saatinde çıkar; veri kesilse bile 18:10'da kendiliğinden kalkar
            saat(18, 3); ek["muzayede"] = kay("kapanis", tef, simdi(), asama="toplama"); srv.anlik_ek = {"mz": {"SANFM": ek["muzayede"]}}
            s = ac(B, srv=srv).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM .mzkart", timeout=9000)
            p.evaluate("k=>{const R=Date.now; Date.now=()=>R()+k; const D=Date; window.Date=class extends D{constructor(...a){a.length?super(...a):super(R()+k)} static now(){return R()+k}}}", 8 * 60000)
            s.bekle("!document.querySelector('.mzkart') && !document.querySelector('.mzveil')", 5); temiz(s, "süre doldu"); s.kapat()
    finally:
        KAYMA = asil_k


@test("Pusula: durumuna göre konuşur, tekrar etmez, sayılar doğru, panel/sustur/gizle, telefonda taşmaz; girişsiz görünmez")
def _(B):
    for g in GENLER:
        srv = Sunucu(); s = ac(B, gen=g, srv=srv).hazir(); p = s.p; s.bekle("document.querySelector('#pslB.ac .mt')?.innerText.length > 15", 14); p.wait_for_timeout(1500); temiz(s, f"{g} ilk yorum"); cek(p, f"p{g}", None)
        k = p.evaluate("(()=>{const D=pslDurum();return [D.top, D.gk, D.hs.length, D.acik]})()"); assert k[2] == 2 and k[1] == 1865 and k[0] > 25000 and k[3] > 0, k
        # 40 yorum: ard arda aynı cümle yok, konu çeşitli, bozuk sayı yok
        y = p.evaluate("(()=>{localStorage.removeItem('bist_pusula'); const o=[]; for(let i=0;i<40;i++){ if(!pslSoyle(i%2===1)) break; o.push(pslHaf().log[0].m);} return o})()")
        assert len(y) >= 15, len(y); assert all(a != b for a, b in zip(y, y[1:])), "arka arkaya aynı cümle"; assert len(set(y[:15])) == 15, "ilk 15 yorum farklı olmalı"; assert not re.search(r"undefined|NaN|null|Infinity|–", " ".join(y)), [z for z in y if re.search(r"undefined|NaN|null|Infinity|–", z)]
        # senaryolar: her durumda doğru konu
        kos = lambda js: p.evaluate("js=>{const D=pslDurum(); (new Function('D',js))(D); const L=pslYorumlar(D); return Object.fromEntries(L.map(y=>[y.k,y.m.join(' | ')]))}", js)
        z = kos("D.seans=true;D.isg=true;D.hs=[{sym:'AAA',p:9.4,d1:-3,stop:9.5,cost:10,lot:100,tutar:940,kz:-6,stopa:-1,seviye:'tut'}];D.gk=-2600;D.gh=2500"); assert "saAAA" in z and "zr" in z and "tk" in z and "hd" not in z, list(z)
        z = kos("D.seans=true;D.isg=true;D.gk=2700;D.gh=2500;D.hs=[{sym:'AAA',p:11,d1:3,stop:10.5,cost:10,lot:100,tutar:1100,kz:10,stopa:4.7,seviye:'tut'},{sym:'BBB',p:11,d1:3,stop:10,cost:10.8,lot:100,tutar:1100,kz:2,stopa:10,seviye:'tut'}]"); assert "hd" in z and "kkAAA" in z and "dg" in z and "zr" not in z, list(z)
        z = kos("D.isl=[1,2,3].map(i=>({sym:'C'+i,alis:10,satis:9,net:-10,satis_tarih:'2026-12-2'+i}))"); assert "us" in z and "bkC32026-12-23" in z, list(z)
        # panel, sustur, gizle, geri getir
        p.evaluate("pslKapat()"); p.evaluate("document.querySelector('#psl').click()"); assert "Pusula" in s.metin("#pslB") and "bugün +1.865 TL" in s.metin("#pslB"), s.metin("#pslB"); p.wait_for_timeout(500); temiz(s, f"{g} panel"); cek(p, f"q{g}", None)
        p.click("#pslM"); esit(p.evaluate("pslHaf().mod"), "sakin"); p.click("#pslS"); assert not p.locator("#psl").is_visible(); p.reload(); s.hazir(); s.bekle("!!document.querySelector('#pslG')", 8); assert not p.locator("#psl").is_visible(); p.click("#pslG"); assert p.locator("#psl").is_visible()
        k = p.evaluate("(()=>{const o=[];for(const x of [-50,innerWidth+200,innerWidth/2]){pslYer(x,null,0);const r=document.querySelector('#psl').getBoundingClientRect();o.push(PSL.x>=0&&PSL.x+58<=innerWidth&&PSL.y+66<=innerHeight)}return o})()"); esit(k, [True] * 3, "ekran dışına çıkmaz"); s.kapat()
    s = ac(B, oturum=None); s.p.wait_for_timeout(5000); esit(s.p.locator("#psl").count(), 0, "girişsiz")


def cek(p, ad, sec="#clk_SANFM"):
    """EKRAN klasörü verilirse gözle bakmak için resim"""
    if os.environ.get("EKRAN"):
        sec and p.evaluate("s=>document.querySelector(s).scrollIntoView()", sec); p.wait_for_timeout(900); p.screenshot(path=f"{os.environ['EKRAN']}/{ad}.png")


def devre_kaydi(sym, yon="yukari", once=200, **k):
    t0 = int(simdi()) - once
    return dict({"sym": sym, "yon": yon, "t0": t0, "gor": t0 + 25, "ref": 10.0, "p0": 10.5 if yon == "yukari" else 9.5, "tef": 10.5, "tef_var": False, "toplama_bit": t0 + 600, "bitis": t0 + 720}, **k)


@test("devre kesici: hangi hisse olursa olsun listede çıkar, 'Canlı'ya al' ile kartı gelir, geri sayım ve ⚡ işareti görünür; bitince eşleşme yazar")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM .mdsE")
        yeni = next(x["s"] for x in DATA["stocks"] if x["s"] not in s.srv.adaylar + ["SANFM", "OZYSR"] and os.path.exists(os.path.join(DOCS, "grafik", x["s"] + ".json")))
        k = devre_kaydi(yeni); s.srv.anlik_ek = {"dk": {"a": [k], "g": [k]}}
        s.bekle(f"document.querySelector('#devrePanel')?.innerText.includes('{yeni}') && document.querySelector('#devrePanel')?.innerText.includes('emir toplama')", 5)
        p.click(f"[data-dkekle='{yeni}']"); s.srv.adaylar.append(yeni)
        s.bekle(f"document.querySelector('#clk_{yeni}')?.innerText.includes('DEVREDE') && !!document.querySelector('#clk_{yeni} .dkgolge')", 10); temiz(s, "devrede")
        k_ = p.evaluate("y=>{const a=document.querySelector(`#clk_${y} .dkKutu`).getBoundingClientRect(), b=document.querySelector(`#clk_${y} .mdsg`).getBoundingClientRect(); return [a.left-b.left, b.right-a.right]}", yeni); assert min(k_) > -30, k_          # kutu grafikten taşıp kesilmez
        k2 = devre_kaydi("SANFM", "asagi"); s.srv.anlik_ek = {"dk": {"a": [], "g": [dict(k, bitti=True, t1=int(simdi()), esles=10.7), dict(k2, bitti=True, t1=int(simdi()), esles=9.7)]}}
        s.bekle(f"!document.querySelector('#clk_{yeni}').innerText.includes('DEVREDE') && document.querySelector('#clk_{yeni} .dkSatir').innerText.includes('10,50 → 10,70')", 8)
        s.bekle("CL_SERI.SANFM.cs.markers().some(m=>m.text.startsWith('⚡'))", 6); temiz(s, "devre bitti"); s.kapat()


@test("tavan etiketi tam fiyatta: 7,50 tavan değil, 7,52 tavan; kârdaki stop 'ÇIK'a yakın' sayılmaz")
def _(B):
    s = ac(B).hazir(); p = s.p
    esit(p.evaluate("[sinirda(7.50,9.65),sinirda(7.52,9.94),sinirda(6.16,-9.94),sinirda(6.17,-9.8),sinirda(7.50,9.65,6.84),sinirda(5.58,-10)]"), [None, "tavan", "taban", None, None, "taban"])
    sys.path.insert(0, KOK)
    import devre
    for baz in (0.4, 1.27, 6.84, 19.98, 20.5, 48.3, 99.9, 187.2, 340, 471, 905, 2300, 13410):          # site ve bot aynı sınırı hesaplar
        t = p.evaluate("b=>{const t=tavanTaban(b);return [t.tavan,t.taban]}", baz); esit(tuple(t), devre.sinirlar(baz), baz)
    esit(p.evaluate("[karStopu({tutulan:1,cost:7.21,stop:7.25,yakin:['stopa %3.4 kaldı (stop 7.25)']}),karStopu({tutulan:1,cost:7.4,stop:7.25,yakin:['stopa %3.4']}),karStopu({tutulan:1,cost:7.21,stop:7.25,yakin:['stopa %3','RSI 41']})]"), [True, False, False])


@test("devre motoru: yavaş %5 (iki yön), 20 sn'lik tarama, tavan kilidi, sığ hisse, kaçan devre, yeniden başlama")
def _(B):
    import random
    sys.path.insert(0, KOK)
    import devre as D

    def kos(yol, ara=1, ref=10.0, onc=10.0):
        m = D.Devre(); m.yeni_gun("x"); v, L, r = 0, [], random.Random(1)
        for t, (f, isl) in enumerate(yol):
            v += 100 if isl and r.random() < .7 else 0
            if t % ara == 0:
                x = m.besle(1000 + t, "A", {"c": round(f, 2), "v": v, "o": ref, "chg": (f / onc - 1) * 100}); x and x[0] != "kesin" and L.append((x[0], x[1]["yon"], x[1]["gor"] - x[1]["t0"]))
        return L, m
    yavas = [(10 + .5 * i / 3600, 1) for i in range(3600)] + [(10.49, 0)] * 720 + [(10.6, 1)] * 300
    for ara, sinir in ((1, 30), (20, 60)):
        L, m = kos(yavas, ara); esit([z[:2] for z in L], [("basladi", "yukari"), ("bitti", "yukari")], ara); assert L[0][2] <= sinir, L; esit(m.kayit[0]["esles"], 10.6); esit(m.ref("A"), 10.6)
    esit([z[:2] for z in kos([(10 - .5 * i / 600, 1) for i in range(600)] + [(9.51, 0)] * 720 + [(9.4, 1)] * 60)[0]], [("basladi", "asagi"), ("bitti", "asagi")])
    esit(kos([(10.99, 1)] * 200 + [(11.0, 1)] * 60 + [(11.0, 0)] * 900, 1, 10.5)[0], [], "tavanda işlem olmaması devre değil")
    esit(kos([(10.45, i % 90 == 0) for i in range(1800)] + [(10.48, 0)] * 170)[0], [], "sığ hisse")
    esit([z[0] for z in kos([(10 + .3 * i / 600, 1) for i in range(600)] + [(10.3, 0)] * 720 + [(10.6, 1)] * 120)[0]], ["gecmis"], "sınıra gelmeden donup üstten açılan")
    _, m = kos(yavas[:3700]); assert m.aktif("A"); y = D.Devre(); y.yukle("x", json.loads(json.dumps({"gun": "x", **m.paket()}))); assert y.aktif("A")
    esit(y.besle(9e5, "A", {"c": 10.7, "v": 1, "o": 10, "chg": 7})[0], "bitti")
    # hızlı yakalama: 1 sn'lik akışta son işlemden sonra en geç 15 sn; işlem hemen sürerse 'iptal', kayıtta iz kalmaz
    def olay(yol):
        m = D.Devre(); m.yeni_gun("x"); v, L, r = 0, [], random.Random(1)
        for t, (f, isl) in enumerate(yol):
            v += 100 if isl and r.random() < .7 else 0
            x = m.besle(1000 + t, "A", {"c": round(f, 2), "v": v, "o": 10.0, "chg": (f / 10 - 1) * 100}); x and L.append((t, x[0]))
        return L, m
    L, _ = olay(yavas); assert L[0][1] == "basladi" and L[0][0] - 3600 <= 15, L
    L, m = olay(yavas[:3600] + [(10.49, 0)] * 10 + [(10.49, 1)] * 200)
    if L: esit([z[1] for z in L], ["basladi", "iptal"]); esit(m.kayit, [], "iptal edilen devre kayda geçmez")
    m = olay(yavas[:3601])[1]; x = m.yokla(1000 + 3603, "A", (10.6, 10.5)); assert (x and x[0] in ("basladi", "kesin")) or m.aktif("A"), "kesişen defter anında yakalanmalı"


@test("test mühendisi: sorunları bulur, düzelince kapatır; sekme, onay düğmesi ve sürüm; herkese açık özet kişisel bilgi içermez")
def _(B):
    sys.path.insert(0, KOK)
    import devre as D
    import test_muhendisi as TM
    from types import SimpleNamespace as N
    t = 1e6; H = N(_HIZLI={"t": t - 2, "q": {"AAA": {"c": 10.0}}, "tum": {f"H{i}": {"c": 1, "chg": 0} for i in range(600)}, "tum_t": t - 9, "kart": (t - 2, {"AAA": {"p": 10.0, "stop": 9.5}}), "tt": {}}, DELAY_MIN=0, DEVRE=D.Devre(), izle_listesi=lambda: ["AAA"],
                   now=lambda: datetime(2026, 12, 24, 11), _BY={})
    df = TM.Defter(); hold = {"hisseler": [{"sym": "AAA", "cost": 9.0, "date": "x"}]}; bul = lambda: {k: s for k, a, s, y in TM.denetle(H, hold, t, df.S) if s and k != "vurkac"}
    esit(bul(), {}); H.izle_listesi = lambda: ["AAA", "BBB"]; esit(bul(), {}); t += 70; H._HIZLI.update(t=t, tum_t=t, kart=(t, {"AAA": {"p": 10.0, "stop": 9.2}})); r = bul(); esit(sorted(r), ["ekle", "stop:AAA"])
    H.DEVRE.yeni_gun("x"); H.DEVRE.S["AAA"] = {"A": {"sym": "AAA", "gor": t - 60, "t0": t - 90}}; assert "devre" in bul()
    df.isle(t, TM.denetle(H, hold, t, df.S)); assert "AAA" not in json.dumps(df.ozet()) and df.ozet(); n = len(df.acik); H.DEVRE.S.clear(); df.isle(t + 20, TM.denetle(H, hold, t, df.S)); assert len(df.acik) < n and df.kapali

    class S2(Sunucu):
        def cevap(s, fn, a):
            r = super().cevap(fn, a)
            if fn == "bist_sunucu_oku": r["test"] = {"veri": {"t": simdi(), "tur": 12, "son": [{"kod": "fiyat", "ad": "Saniyelik fiyat", "sorun": None, "ay": "1 sn önce"}, {"kod": "devre", "ad": "Devre kesici kartta görünüyor", "sorun": "XYZ devrede ama kartında yazmıyor", "ay": ""}], "acik": [], "kapali": [{"ad": "Canlı kartlar", "m": "60 sn'dir yenilenmedi", "t0": simdi() - 900, "t1": simdi() - 700}]}, "guncel": "x"}
            return r
    for g in GENLER:
        s = ac(B, gen=g, srv=S2()).hazir(); s.bekle("!!document.querySelector('#srmB')"); s.p.click("#srmB"); s.bekle("document.querySelector('#karne').innerText.includes('12. denetim')", 8); t_ = s.metin("#karne")
        S_ = json.load(open(os.path.join(DOCS, "surum.json"), encoding="utf-8")); O = json.load(open(os.path.join(DOCS, "gelistirme.json"), encoding="utf-8"))["oneriler"]
        assert "v" + S_["surum"] in t_ and "XYZ devrede" in t_; esit(S_["surum"], S_["surumler"][0]["v"], "sürüm")
        bek = [o for o in O if o["durum"] == "bekliyor"]; esit(s.p.locator(".onr").count(), 2 * len(bek)); esit(len({o["id"] for o in O}), len(O)); assert all(re.fullmatch(r"[a-z0-9]{2,12}", o["id"]) for o in O)
        temiz(s, "mühendis"); s.kapat()


@test("Canlı: 1G–5Y düğmeleri, mum/çizgi, destek/direnç, tam ekran; stop ve çıkış çizgisi")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM .mdsE")
        assert p.evaluate("document.querySelector('#clk_SANFM .mdsg').clientHeight") >= 500, "boy"
        esit(p.evaluate("CL_SERI.SANFM.G"), 900, "15 dk mum")
        if g > 500:          # tekerlek: günün tamamından fazla uzaklaşmaz, yakınlaşır
            ar = "(()=>{const r=CL_CHARTS[0].timeScale().getVisibleLogicalRange(); return [r.from, r.to]})()"
            p.locator("#cl_0").scroll_into_view_if_needed(); p.hover("#cl_0"); tam = p.evaluate(ar)
            for _i in range(3):
                p.mouse.wheel(0, 900); p.wait_for_timeout(200); esit(p.evaluate(ar), tam, "uzaklaşma")
            for _i in range(12):          # yenileme anına denk gelen tekerlek sayılmayabilir
                p.mouse.wheel(0, -300); p.wait_for_timeout(200); r = p.evaluate(ar)
                if r[1] - r[0] < (tam[1] - tam[0]) * 0.8: break
            assert r[1] - r[0] < (tam[1] - tam[0]) * 0.8, ("yakınlaşmadı", tam, r)
            p.wait_for_timeout(6500); r2 = p.evaluate(ar); assert abs(r2[0] - r[0]) < 0.6 and abs(r2[1] - r[1]) < 0.6, ("yenilenince kaydı", r, r2)
            for _i in range(8):
                p.mouse.wheel(0, 900); p.wait_for_timeout(200)
            esit(p.evaluate(ar), tam, "geri tam gün")
        for k in ("1h", "1a", "3a", "1y", "5y", "1g"):
            p.click(f"#clk_SANFM [data-rng='{k}']"); s.bekle(f"document.querySelector('#clk_SANFM [data-rng=\"{k}\"]').className==='on' && !!document.querySelector('#clk_SANFM .mdsg canvas')")
        p.click("#clk_SANFM [data-svy]"); p.wait_for_timeout(500); p.click("#clk_SANFM [data-mod]"); s.bekle("CL_SERI.SANFM && CL_SERI.SANFM.mod==='cizgi'")
        p.click("#clk_SANFM [data-tam]"); s.bekle("(()=>{const r=document.querySelector('.mdsk.tam')?.getBoundingClientRect(); return r && r.width>=innerWidth-1 && r.height>=innerHeight-1})()")
        p.click("#clk_SANFM [data-tam]"); s.bekle("!document.querySelector('.mdsk.tam') && !document.body.classList.contains('mdsTam')")
        temiz(s, "midas grafik")


@test("Canlı: yeni eklenen hisse önce eski grafikle uyarılı açılır, sunucu kartı gelince görüş yazar; robot satırı")
def _(B):
    s = ac(B).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM .mdsE")
    yeni = next(x["s"] for x in DATA["stocks"] if x["s"] not in s.srv.adaylar + ["SANFM", "OZYSR"] and os.path.exists(os.path.join(DOCS, "grafik", x["s"] + ".json")))
    p.evaluate("s=>izleDegis(s, true)", yeni); p.wait_for_selector(f"#clk_{yeni}", timeout=8000); t = s.metin(f"#clk_{yeni}")
    assert "Bugün alır mıydım" in t and "Ön görüş" in t and "Robotlar:" in t, t[:400]
    for y in [x["s"] for x in DATA["stocks"]][::60]:          # rastgele hisseler: hepsinde görüş çıkar
        G = p.evaluate("s=>{const st=DATA.stocks.find(z=>z.s===s), P=yerelPlan(st.p, st.atrp); return yerelGorus(st, {p:st.p, d1:st.d1, stop:P.stop, plan_hedef:P.hedef, bars:[], gun:'2026-01-01'})}", y)
        assert G and G["metin"] and "NaN" not in str(G) and "undefined" not in str(G), (y, G)
    s.srv.adaylar.append(yeni); s.bekle(f"document.querySelector('#clk_{yeni}')?.innerText.includes('Bugün alır mıydım') && !document.querySelector('#clk_{yeni}').innerText.includes('Ön görüş')", 8)
    t = s.metin(f"#clk_{yeni}"); assert "son günün grafiği" not in t
    assert "tutuyor" in s.metin("#clk_SANFM .robotSatir") or "tutan robot yok" in s.metin("#clk_SANFM .robotSatir")
    temiz(s, "yeni hisse")


@test("bakiye: fiyat/kazanç değişince Canlı dışındaki sekmede ~6 sn içinde güncellenir (hedeften önce ve sonra)")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); s.sekme("trader")
        for f, kz in ((6.6, 2239), (6.75, 2865), (6.7, 2755)):
            s.srv.fiyat["SANFM"], s.srv.gun_kz = f, kz
            hesap = round(sum(h["lot"] * s.srv.fiyat[h["sym"]] for h in s.srv.hisseler))      # iki kart ve Portföyüm: sadece lot × fiyat
            tl = f"{hesap:,}".replace(",", ".")
            s.bekle("""([tl, f, tamam])=>{ const h=document.querySelector('#hedef .big'), k=document.querySelector('#hold'); return h.innerText.includes(tl) && k.innerText.split(tl).length >= 3
              && k.querySelector('.pfSat').dataset.p==f && !!k.querySelector('.hedefTamam')===tamam }""".replace("([tl, f, tamam])=>", f"(()=>{{ const tl='{tl}', f='{f}', tamam={str(kz >= 2500).lower()}; return (()=>") + ")()})()", 6.5)
        assert "59.373" not in s.metin("#hedef") and "Bu hafta" in s.metin("#hedef")
        temiz(s, "bakiye")
        s.cevaplar = [""]; s.p.locator("#hold .hedefTamam a").last.evaluate("a=>{a.target='';a.click()}"); s.p.wait_for_timeout(300)
        esit(s.tg[0][:-5], "hs_SANFM670_OZYSR1684", "hepsini sattım")
        s.srv.gun_kz = -2600; s.bekle("document.querySelector('#hold').innerText.includes('BUGÜN SENİN GÜNÜN DEĞİL')", 6.5)


@test("bakiye kartı: ayarla/kaydet, 1 ay/2 ay")
def _(B):
    s = ac(B).hazir(); p = s.p
    for _i in range(2):          # ikinci kaydetme değeri bozmamalı (1500,5 → 15005 oluyordu)
        p.click("#hd_edit"); _i or p.fill("#hd_d", "50.000,5"); p.click("#hd_save"); esit(p.evaluate("TS.hedef.dip"), 50000.5); esit(s.tg, [])
    p.click("#hd_edit"); assert p.locator("#hd_n").count() == 0; p.fill("#hd_h", "1.250.000"); p.wait_for_timeout(6000); esit(p.input_value("#hd_h"), "1.250.000", "yenileme yazılanı silmez"); p.click("#hd_save")
    p.click(".hkSure[data-a='1']"); assert "/ 22 gün" in s.metin("#hold") or "/ 23 gün" in s.metin("#hold") or "/ 21 gün" in s.metin("#hold"), "1 ay"
    temiz(s)


@test("günlük hedef kartı takvimle aynı: bugün doluysa 'tamam' ve sıradaki gün; değilse bugünün yüzdesi; gerideyse eski gün")
def _(B):
    s = ac(B).hazir(); p = s.p
    p.evaluate("localStorage.setItem('bist_hk_ay','1')"); s.srv.gun_kz = 57
    bi = p.evaluate("hkTakvim(60000).G.indexOf(todayTR())"); assert bi >= 1, bi
    lot = sum(h["lot"] * h["cost"] for h in s.srv.hisseler)          # tikler satışa göre: elindekiler alış fiyatından
    for gun, bek in ((bi + 1.12, ("BUGÜN TAMAM", "doluyor", "%12")), (bi + 0.4, ("bugün %40 dolu",)), (bi - 0.5, ("önce", "doluyor"))):
        hd = p.evaluate("g=>{const T=hkTakvim(60000); return T.HB*Math.pow(1+T.r,g)}", gun); s.srv.nakit = round(hd - lot, 2); assert s.srv.nakit > 0
        s.bekle("document.querySelector('#gunKutu')?.innerText.includes(%r)" % bek[0], 8); t = s.metin("#gunKutu")
        assert all(b in t for b in bek), (gun, bek, t)
        f = s.srv.fiyat["SANFM"]; s.srv.fiyat["SANFM"] = round(f * 1.09, 2); p.wait_for_timeout(6500); esit(s.metin("#gunKutu"), t, "satmadan fiyat artınca kutu dolmaz"); s.srv.fiyat["SANFM"] = f
    kt = p.evaluate("[...document.querySelectorAll('.kutuTL')].map(x=>nz(x.innerText))"); T = p.evaluate("(()=>{const t=hkTakvim(60000);return [t.HH-t.HB,t.N]})()")
    esit(len(kt), T[1]); assert abs(sum(kt) - T[0]) < T[1], (sum(kt), T)          # kutuların TL toplamı = hedefe kalan yol
    s.srv.gun_kz = 2600; s.bekle("document.querySelector('#hedef').innerText.includes('GELDİN')", 8)
    temiz(s, "gün kutusu")


@test("takvim kutusu satışla: +%1 satınca kutu orada kalır, fiyat oynasa da değişmez; zararla satınca düşer")
def _(B):
    s = ac(B).hazir(); p = s.p; v = s.srv
    v.hisseler = [dict(v.hisseler[0], sym="SANFM", cost=6.0, lot=9500)]; v.nakit = 0.0; v.fiyat["SANFM"] = 6.0
    oku = "hkTakvim(portfoyDeger().satis).ilerle"
    s.bekle("Math.abs(portfoyDeger().satis-57000)<1", 8); a = p.evaluate(oku)
    v.fiyat["SANFM"] = 6.06; p.wait_for_timeout(6500); esit(p.evaluate(oku), a, "satmadan değişmez")
    def sat(al, sa):          # hepsini sat; botun yaptığı gibi kâr nakde geçer
        v.islemler.append(dict(v.islemler[0], sym="SANFM", alis=al, satis=sa, lot=9500, alis_tarih=BUGUN, satis_tarih=BUGUN)); v.hisseler = []; v.nakit = 57000 + 9500 * (sa - al)
    sat(6.0, 6.06); s.bekle("Math.abs(portfoyDeger().satis-57570)<1", 8); b = p.evaluate(oku); assert b > a, (a, b)
    v.hisseler = [dict(Sunucu().hisseler[1], cost=16.0, lot=3500)]; v.nakit = 57570 - 56000; v.fiyat["OZYSR"] = 14.6; p.wait_for_timeout(6500)
    assert abs(p.evaluate(oku) - b) < 1e-6, "yeni hisse düşse de satana kadar kutu yerinde"
    v.nakit, v.hisseler = 57570 - 3500 * 1.0, []; s.bekle("Math.abs(portfoyDeger().satis-54070)<1", 8); assert p.evaluate(oku) < a
    temiz(s, "satış kutusu")


@test("günlük hedef çubuğu: tek hissede tek, iki / üç hissede hepsi için hesap; satınca kutu o kadar dolar; dokunma ve yenilenme")
def _(B):
    uc = {"sym": "NETGL", "cost": 19.0, "stop": 18.0, "stop_kilit": None, "stop_el": None, "hedef_el": None, "target": 21.0, "guncel_stop": 18.4, "stop_neden": "x", "yakin": [], "date": BUGUN, "peak": 19.5, "gun": 0, "lot": 300, "sure": 10, "durum": "tut", "son_fiyat": BY["NETGL"]["p"]}
    for g in GENLER:
        for n in (1, 2, 3):
            sv = Sunucu(); sv.hisseler = (sv.hisseler + [uc])[:n]; sv.fiyat["NETGL"] = 19.4
            s = ac(B, gen=g, srv=sv).hazir(); p = s.p
            for kz in (-6811, 2600):
                sv.gun_kz = kz; s.bekle("(document.querySelector('#gunBar')?.dataset.kutu==='1')===%s" % ("true" if kz < 0 else "false"), 8)
                for _i in range(2 if n == 2 else 1):          # ikinci tur: kart yeniden çizildikten sonra
                    p.evaluate("document.querySelector('#gunBar').scrollIntoView({block:'center'})"); p.wait_for_timeout(200); k = p.locator("#gunBar").bounding_box()
                    p.mouse.move(k["x"] + k["width"] * .3, k["y"] + k["height"] / 2); p.mouse.move(k["x"] + k["width"] * .5, k["y"] + k["height"] / 2)
                    assert p.locator("#gunPanel").is_visible(), (g, n, kz); t = s.metin("#gunPanel"); assert "NaN" not in t and "+−" not in t and ("hepsi" in t.lower() or kz > 0), t
                    assert all((h["sym"] in t) for h in sv.hisseler), (n, t); q = p.locator("#gunPanel").bounding_box(); assert q["x"] >= 0 and q["x"] + q["width"] <= g and q["y"] >= 0, q
                    if kz < 0 and not _i:              # panelin fiyatlarından hepsi satılınca kutu gerçekten yarım dolar
                        F = re.findall(r"([A-Z]{4,6})\s+([\d.,]+)\s+şu an", t) if n > 1 else [(sv.hisseler[0]["sym"], re.search(r"([\d.,]+) TL", t)[1])]; esit(len(F), n, t); F = {a_: float(b_.replace(".", "").replace(",", ".")) for a_, b_ in F}
                        y = p.evaluate("F=>{const v=portfoyDeger(); return hkTakvim(v.satis+SV.alarm.veri.hisseler.reduce((t,e)=>t+e.lot*(F[e.sym]-e.cost),0)).kesir}", F); assert abs(y - .5) < .06, (F, y)
                    if n == 2: cek(p, f"bar{g}{'k' if kz < 0 else ''}", None)
                    p.mouse.move(k["x"] + 20, 5); assert not p.locator("#gunPanel").is_visible(); n == 2 and not _i and p.wait_for_timeout(5500)
            temiz(s, "çubuk"); s.kapat()


@test("işlem günlüğü: sol üstte sadece bugün, hafta çubukları, tek yerde grafikli geçmiş; kendiliğinden kayar, dokununca durur; hedef tarihi")
def _(B):
    for g in GENLER:
        sv = Sunucu(); hafta = [str((_g - timedelta(days=i)).date()) for i in range(0, 9)]
        for i in range(18):
            sv.islemler.append({"sym": ["SANFM", "OZYSR", "NETGL", "MERKO"][i % 4], "alis": 10.0, "alis_tarih": hafta[min(8, 8 - i // 2 + 1)], "satis": 10 + (i % 5 - 1.7) * .3, "satis_tarih": hafta[8 - i // 2 if i < 16 else 0], "net": round((i % 5 - 1.7) * 3, 2), "nasil": "satış",
                                "lot": 100, "satis_saat": f"1{i % 8}:3{i % 6}", "satis_durum": ["tut", "cik"][i % 2], "alis_durum": ["al", "alma"][i % 2], "alis_saat": "10:15"})
        ht = {"gun": "2027-01-27", "is_gunu": 23, "erken": "2027-01-06", "iht10": 31, "iht20": 47, "hiz": "yukarı", "ilk": "2027-01-20", "durum": "bekliyor"}
        asil = sv.canli; sv.canli = lambda: (lambda v: [z.update(hedef_tarih=ht) for z in v["hisseler"] if z["tutulan"]] and v)(asil())
        sv.ek = {"hedef_karne": {"n": 4, "bekleyen": 2, "olculen": 2, "vaktinde": 1, "gec": 1, "sapma": 3.0, "d20": None, "son": []}, "aylik_kayit": [{"ay": "2026-11", "islem": 12, "kazanan": 5, "ort_kazanc": 3.0, "ort_kayip": -2.0, "tl": -900, "hedef": {"n": 3, "olculen": 2, "vaktinde": 1, "gec": 0}}]}
        s = ac(B, gen=g, srv=sv).hazir(); p = s.p; s.bekle("document.querySelectorAll('#hold [data-akis=hepsi] .st').length===20", 8); b = s.metin("#hedef [data-akis=bugun]")
        assert "OZYSR" in b and "AL" in b and "MERKO" not in b.split("ELDE")[0] and p.locator("#hedef [data-akis=bugun] .st").count() < 9, b
        esit(p.locator("[data-akis=hepsi]").count(), 1); assert not p.locator("#karneW").is_visible() and "satış +" not in s.metin("#hedef"); esit(p.locator("#hedef .haf>div").count(), 5)
        t = s.metin("#hold"); assert "KAZANAN" in t and "BÜTÜN İŞLEMLER" in t and "27.01" in t and "%47" in t and "Aylık raporlar" in t and "1 tanesi zamanında" in t, t[-900:]
        top = p.evaluate("SV.alarm.veri.islemler.reduce((a,t)=>a+t.lot*(t.satis-t.alis),0)"); assert f"{abs(round(top)):,}".replace(",", ".") in t
        p.evaluate("document.querySelector('[data-akis=hepsi]').scrollIntoView({block:'center'})"); y0 = p.evaluate("ISL.ak.hepsi.y"); p.wait_for_timeout(5000); y1 = p.evaluate("ISL.ak.hepsi.y"); assert y1 > y0, "kendiliğinden kaymıyor"
        cek(p, f"i{g}", "#hold .islG"); temiz(s, f"{g} günlük")
        p.evaluate("document.querySelector('[data-akis=hepsi]').dispatchEvent(new WheelEvent('wheel',{deltaY:1}))"); y1 = p.evaluate("ISL.ak.hepsi.y"); p.wait_for_timeout(1500); assert abs(p.evaluate("ISL.ak.hepsi.y") - y1) < 1, "dokununca durmalı"
        p.evaluate("document.querySelector('.islC [data-isl=alma]').click()"); s.bekle("document.querySelector('.islD')?.innerText.includes('almazdım')", 4); cek(p, f"h{g}", "#hedef .isl"); temiz(s, f"{g} ayrıntı"); s.kapat()


@test("hedef tarihi: hesap, kayıt değişmez, zamanında/geç/gelmedi, tatil ve aylık rapor")
def _(B):
    sys.path.insert(0, KOK)
    import hedef_tarih as H
    T = H.tahmin(8.08, 8.9, 6.0, "2026-12-24", {"2027-01-01"}, 7); esit((T["gun"], T["is_gunu"], T["hiz"]), ("2027-01-27", 23, "yukarı")); assert H.tahmin(8, 8.2, 6, "2026-12-24")["is_gunu"] < 5 and H.tahmin(9, 8.9, 6, "x") is None and H.tahmin(8, 12, 3, "2026-12-24")["gun"] is None
    esit(H.is_gunu_ekle("2026-12-31", 1, {"2027-01-01"}), "2027-01-04"); esit(H.is_gunu_say("2026-12-31", "2027-01-05", {"2027-01-01"}), 2)
    L = []; assert H.kaydet(L, "2026-12-24", "A", 8.08, 8.9, T, "x") and not H.kaydet(L, "2026-12-28", "A", 8.5, 8.9, H.tahmin(8.5, 8.9, 6, "2026-12-28"), "x"); esit(len(L), 1); esit(L[0]["gun"], "2027-01-27")
    H.kaydet(L, "2026-12-24", "B", 8.0, 8.2, H.tahmin(8, 8.2, 6, "2026-12-24"), "x"); H.kaydet(L, "2026-12-24", "C", 8.0, 9.5, H.tahmin(8, 8.3, 6, "2026-12-24"), "x")
    assert not H.izle(L, "2026-12-25", {"A": 8.7}.get); assert H.izle(L, "2027-01-05", {"A": 8.95}.get); H.izle(L, "2027-01-20", {"B": 8.3}.get)
    k = H.karne(L, "2027-02-01"); esit((k["n"], k["olculen"], k["vaktinde"], k["gec"], k["bekleyen"]), (3, 3, 1, 1, 1)); H.izle(L, "2027-04-01", {}.get); esit(L[2]["durum"], "gelmedi")
    r = H.aylik({"islemler": [{"satis_tarih": "2027-01-05", "net": 3, "lot": 10, "alis": 10, "satis": 10.3}, {"satis_tarih": "2027-01-06", "net": -2, "lot": 10, "alis": 10, "satis": 9.8}, {"satis_tarih": "2026-12-30", "net": 9}], "hedef_log": L}, "2027-01", "2027-01-31"); esit((r["islem"], r["kazanan"], r["tl"], r["hedef"]["vaktinde"]), (2, 1, 1, 1))
    H.kaydet(L, "2027-01-05", "C", 8.0, 9.0, T, "x")


@test("grafikte AL oku gerçek alış fiyatında durur; gelmeyen veri aralığı gri")
def _(B):
    class S(Sunucu):
        def kart(s, sym, e):
            k = super().kart(sym, e)
            if sym == "SANFM":
                f = k["bars"][-1][4]; t = k["bars"][-1][0] + 300 + 1500
                k["tik"] = [[t + i * 10, round(f * 1.013, 2)] for i in range(5)]; k["isaret"] = [[t + 5, "al", round(f * 1.013, 2), 100]]
            return k
    for mod in ("cizgi", "mum"):
        s = ac(B, srv=S(), depo={"bist_clmode": mod}).hazir(); s.sekme("canli"); s.p.wait_for_selector("#clk_SANFM .mdsE")
        d = s.p.evaluate("(()=>{const c=CL_CHARTS[0], i=c.__isl[0]; const v=i.data()[0]; return [c.__isl.length, v.value, i.markers()[0].text, i.priceToCoordinate(v.value)]})()")
        esit(d[0], 1); esit(d[2], "AL " + f"{d[1]:.2f}".replace(".", ",")); assert d[3] and d[3] > 0
        esit(s.p.locator("#clk_SANFM .mdsBos").count(), 1 if mod == "cizgi" else 0)
        temiz(s, "al oku"); s.kapat()


@test("etiketler Kanıt testiyle çelişmez: 'güvenilirlik yüksek' yazmaz; kanıtı olmayan liste ✅ almaz")
def _(B):
    s = ac(B).hazir(); s.bekle("!!KN && !!OG && !!window.SLAB"); p = s.p
    KN = json.load(open(os.path.join(DOCS, "kanit.json"), encoding="utf-8"))["listeler"]
    for r in p.evaluate("OG.siralama.filter(r=>r.durum==='güvenilir').map(r=>[r.key, OGD(r)])"):
        esit(r[1], "belirsiz" if KN.get(r[0], {}).get("karar") == "kanıt yok" else "güvenilir", r[0])
    assert "Güvenilirlik: yüksek" not in p.content().split("<script")[0]; E = p.evaluate("[gucEtiket(SLAB.stratejiler[0],0,0), gucEtiket(SLAB.stratejiler[0],80,1)]")
    assert "henüz belli değil" in E[0]["yazi"] and "canlıda işe yaradı" in E[1]["yazi"] and "undefined" not in E[0]["acik"]; s.sekme("kanit"); temiz(s, "etiket")


@test("yarı nakit: kartlarda sadece lot × fiyat, nakit yazmaz; yanlış satış uyarısı; hedef kutusunda tek tek satış; nakitle lot hesabı")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p; s.sekme("trader")
        assert p.locator(".tekSat").count() == 0
        s.srv.gun_kz = 2700; s.bekle("document.querySelectorAll('.tekSat').length===2 && document.querySelector('#hold').innerText.includes('HEPSİNİ sattım')", 7)
        s.srv.hisseler = s.srv.hisseler[:1]; s.srv.nakit = 30466.14; s.srv.gun_kz = 1000
        hs = s.srv.hisseler[0]["lot"] * s.srv.fiyat["SANFM"]; tl = f"{round(hs):,}".replace(",", ".")
        s.srv.islemler.append(dict(s.srv.islemler[0], sym="SANFM", alis=6.2, satis=6.1, lot=2200, alis_tarih=BUGUN, satis_tarih=BUGUN))
        s.bekle(f"(()=>{{const h=document.querySelector('#hedef').innerText,k=document.querySelector('#hold').innerText; return h.includes('{tl}') && k.split('{tl}').length>=3 && !/nakit/i.test(h+k) }})()", 7)
        assert p.locator(".satgeriUyari a[href$='satgeri_SANFM_610']").count() == 1
        p.click("#pfYeni"); p.wait_for_selector("#gcOk"); assert "30.466" in s.metin("#gcIc")
        p.locator("#gcIc .ad").first.click(); assert int(p.input_value("#gcYl")) > 0, "nakitle lot"
        t = s.metin("#gcKaza"); assert "3 hisseye bölersen" in t and "NaN" not in t, t
        p.fill("#gcYl", "1"); assert not s.metin("#gcKaza").strip(), "küçük alımda uyarı yok"
        temiz(s, "yarı nakit")


@test("Sattım / Yeni hisse aldım / stop / Buna geçtim: Telegram bağlantıları ve sayı yazımı")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g, cevaplar=["15,90", "1.250,50"]).hazir(); p = s.p

        def pencere(sel):
            p.evaluate("s=>{document.getElementById('gcModal')?.remove();document.querySelector(s).click()}", sel); p.wait_for_selector("#gcOk")

        def tg():
            p.wait_for_timeout(1000); o = [re.sub(r"_16\d\d$", "_SAAT", x) for x in s.tg]; s.tg.clear(); return o
        pencere(".pfSat[data-s=SANFM]"); assert "OZYSR" not in s.metin("#gcIc"); p.click("#gcNakit"); esit(tg(), ["ds_SANFM_643_2200_SAAT"])
        for yazi in ("6.17", "6,17"):
            pencere(".pfSat[data-s=SANFM]"); p.fill("#gcSp", yazi); p.click("#gcNakit"); esit(tg(), ["ds_SANFM_617_2200_SAAT"], yazi)
        a = s.srv.adaylar[1]; ideal = round(s.srv.kart(a, False)["alim_yeri"]["ideal"] * 100)
        pencere(".pfSat[data-s=SANFM]"); p.click(f"#gcIc .ad[data-s={a}]"); p.click("#gcOk"); esit(tg(), [f"dg_SANFM_643_2200_{a}_{ideal}_{int(2200 * 6.43 / (ideal / 100))}_SAAT"])
        pencere("#pfYeni"); p.click(f"#gcIc .ad[data-s={a}]"); p.fill("#gcYl", "10"); p.click("#gcOk"); esit(tg(), [f"isl_a_{a}_{ideal}_10_SAAT"])
        p.evaluate("document.querySelector('.pfHedef[data-s=OZYSR]').click()"); esit(tg(), ["stop_OZYSR_1590"])
        p.evaluate("document.querySelector('.pfHedef[data-s=OZYSR]').click()"); esit(tg(), ["stop_OZYSR_125050"])
        esit(p.evaluate("[...document.querySelectorAll('#altbox .ai .symlink')].map(e=>e.innerText).filter(s=>['SANFM','OZYSR'].includes(s))"), [], "elindeki hisse alternatiflerde")
        to = p.evaluate("document.querySelector('#altbox .h_go').dataset.to"); pencere("#altbox .h_go"); esit(s.metin("#gcYs"), to, "Buna geçtim")
        p.fill("#gcYl", "5"); p.click("#gcOk"); assert tg()[0].startswith(f"isl_a_{to}_"), "iki hissede sadece alış"
        temiz(s, "geçiş")


@test("İşlemlerim ve kapanan işlemler; hepsi satılınca kart kaybolmaz")
def _(B):
    s = ac(B).hazir(); t = s.metin("#hold")
    assert "2 işlem" in t and "NETGL" in t and "MERKO" in t and "+1.920" in t
    sv = Sunucu(); sv.hisseler = []
    s = ac(B, srv=sv).hazir(); s.p.wait_for_timeout(6000); t = s.metin("#hold")
    assert "elinde hisse yok" in t and "İşlemlerim" in t and s.p.is_visible("#pfYeni"), t[:200]
    temiz(s, "hepsi satıldı")
    sv = Sunucu(); sv.hisseler = []; sv.islemler = []; sv.canli_var = False
    s = ac(B, srv=sv).hazir(); assert "Henüz hisse girmedin" in s.metin("#hold"); temiz(s, "boş portföy")


@test("Benim hissem (sunucuda portföy yokken): plan, yarısını sattım, Hedef/Stop, Değiştirdim, düzenle")
def _(B):
    sv = Sunucu(); asil = sv.cevap; sv.cevap = lambda fn, a: {} if fn == "bist_sunucu_oku" else asil(fn, a)
    s = ac(B, srv=sv, cevaplar=["6,90"], depo={"bist_hold_v1:" + SAHIP: {"sym": "SANFM", "cost": 6.015, "stop": None, "date": DATA["referans_gun"], "lot": 2200, "history": []}, "bist_sync_t:" + SAHIP: "5"})
    p = s.p; s.bekle("!!DATA && !!document.querySelector('#h_edit')"); assert "Satış planı" in s.metin("#hold")
    p.click("#h_edit"); p.click("#h_save"); esit(p.evaluate("HOLD.cost"), 6.015, "düzenle-kaydet maliyeti bozmasın")
    p.evaluate("sellPart(true)"); p.wait_for_timeout(500); esit(s.tg.pop(), "yari_SANFM_690"); esit(p.evaluate("HOLD.lot"), 1100); temiz(s, "geçmiş")
    p.click("#h_hedef"); p.fill("#hd_s", "6,20"); p.click("#hd_sk"); p.wait_for_timeout(200); esit(s.tg.pop(), "stop_SANFM_620")
    p.fill("#hedefKutu #hd_h", "7.10"); p.click("#hd_hk"); p.wait_for_timeout(200); esit(s.tg.pop(), "hedef_SANFM_710")
    p.click("#h_gecis"); p.fill("#gc_ys", "netgl"); p.fill("#gc_yp", "19,50"); p.fill("#gc_lot", "700"); p.click("#gc_ok"); p.wait_for_timeout(200); assert s.tg.pop().endswith("_NETGL_1950_700")


@test("Trade paneli: sermaye yazımı, Lot sütunu; seans içi veri gelince 'marj var'")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p; s.sekme("trade")
        p.click("#tradebox summary >> nth=0"); p.fill("#t_cap", "100.000"); p.press("#t_cap", "Tab"); esit(p.evaluate("TS.capital"), 100000)
        assert p.evaluate("DATA.stocks.filter(s=>s.trade).some(s=>lotsFor(s)>0)")
        p.evaluate("""g=>{ GI={gun:g, zaman:g+"T16:00+03:00", maliyet:0.4, endeks:{c:11200,chg:0.9,son:"16:00"}, hisseler:Object.fromEntries(DATA.stocks.filter(s=>s.trade).slice(0,5).map(s=>[s.s,{o:s.p,h:s.p*1.05,l:s.p*.98,c:s.p*1.02,rng:7,chg:2,pace:1.2,pos:60,marj:true,why:["test"],son:"16:00"}]))}; render(); }""", BUGUN)
        esit(p.locator("#tbody .up:has-text('marj var')").count(), 5, "marj"); temiz(s, "trade")


@test("ajanlar, kanıt, robot, haftalık karne, gelişim, ralli bölümleri dolu")
def _(B):
    s = ac(B).hazir(); s.bekle("document.querySelector('#srobot').innerText.includes('Site robotu')"); s.p.wait_for_timeout(500)
    for sel, m in (("#srobot", "Site robotu"), ("#ajan", "Sabah notu"), ("#hold", "2 işlem"), ("#gelisim", "Sistem ne öğrendi"), ("#ralli", "alli")):
        assert m in s.metin(sel), sel
    s.sekme("ajanlar"); assert s.p.locator("#karne .wk").count() > 5
    s.sekme("kanit")
    for m in ("Kural denetimi", "Uyarı gelince", "Destek / direnç testi", "Haftalık yükselebilecekler", "TUT → ÇIK", "Alınabilirlik puanının karnesi"):
        assert m in s.metin("#karne"), m
    s.p.click("#ralli"); temiz(s)


@test("uyarılar: durum değişince ve fırsatta kutu açılır (oturum açık başlayınca da), ses ayarı; kayan bant")
def _(B):
    s = ac(B).hazir(); p = s.p; s.bekle("!!popGet().d", 9)
    s.srv.hisseler[0]["durum"] = "cik"; s.srv.ek = {"firsat": [{"sym": "TOASO", "p": 292.0, "d1": 2.1, "puan": 88, "stop": 280.0, "hedef": 316.0, "neden": ["güçlü"], "guven": "puan"}]}
    s.bekle("document.querySelector('#pops').innerText.includes('SANFM artık ÇIK') && document.querySelector('#pops').innerText.includes('Fırsat: TOASO')", 7)
    p.click("#popset"); p.click("#pp_s"); assert "kapalı" in s.metin("#pp_s"); temiz(s, "uyarı")
    assert p.locator("#tapein [data-b]").count() >= 40 and "canlı" in s.metin("#xu")


@test("giriş: öncesi, yanlış şifre, bilinmeyen ad, çıkış, kayıt, süresi dolan oturum")
def _(B):
    s = ac(B, oturum=None); p = s.p; p.wait_for_selector("#l_go"); temiz(s, "giriş öncesi"); esit(p.locator("#tbody tr").count(), 0)

    def gir(u, w, bek):
        p.fill("#l_u", u); p.fill("#l_p", w); p.click("#l_go"); s.bekle(f"(document.querySelector('.lerr')||{{innerText:''}}).innerText.includes('{bek}')", 5)
    gir("yokboyle", "x", "bulunamadı"); gir("arkadas", "yanlis", "Şifre yanlış"); gir("arkadas", "", "gerekli")
    s.srv.kapali = True; gir("arkadas", "deneme-parola", "ulaşılamadı"); s.srv.kapali = False; s.hata.clear()
    p.fill("#l_u", SAHIP); p.fill("#l_p", "deneme-parola"); p.click("#l_go"); s.hazir(); assert "eşitlendi" in s.metin("#who"); temiz(s, "giriş")
    p.click("#logout"); p.wait_for_selector("#l_reg"); esit(p.evaluate("localStorage.getItem('bist_tok')"), None)
    p.click("#l_reg")
    for a, b, m in (("deneme-1", "deneme-2", "aynı değil"), ("deneme-1", "deneme-1", "alınmış")):
        p.fill("#r_u", "arkadas"); p.fill("#r_p", a); p.fill("#r_p2", b); p.click("#r_go"); s.bekle(f"document.querySelector('.lerr').innerText.includes('{m}')", 3)
    sv = Sunucu(); sv.oturum_yok = True; s = ac(B, srv=sv); s.p.wait_for_selector("#l_go"); assert "Oturumun kapanmış" in s.metin(".lerr")
    s = ac(B, oturum="arkadas"); s.bekle("!!DATA && document.querySelectorAll('#tabs .tab').length>3")
    assert "canli" not in s.p.evaluate("[...document.querySelectorAll('#tabs .tab')].map(b=>b.dataset.t)") and not s.p.is_visible("#hedef"); temiz(s, "arkadaş")


@test("çevrimdışı Supabase: listeler çalışır, bağlantı gelince kendiliğinden toparlanır")
def _(B):
    sv = Sunucu(); sv.kapali = True; s = ac(B, srv=sv); s.bekle("!!DATA && document.querySelectorAll('#tbody tr.row').length>3")
    assert "çevrimdışı" in s.metin("#cloud")
    for t in ("canli", "ajanlar", "kanit", "tum"):
        s.sekme(t); assert not s.bozuk(), t
    assert not [h for h in s.hata if "sayfa hatası" in h], s.hata
    sv.kapali = False; s.bekle("!!SV && document.querySelector('#hold').innerText.includes('Portföyüm')", 7)


@test("abd.html: tablolar, grafikler, telefonda taşma yok; kütüphane gelmezse tablolar yine dolu")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g, sayfa="abd.html"); s.p.wait_for_selector("#tabBt tr >> nth=3")
        for i in ("tabCanli", "tabH", "kaz", "olay", "kars", "ajanlar"):
            assert len(s.metin("#" + i)) > 100, i
        assert s.p.locator("canvas").count() >= 2; temiz(s, f"abd {g}")
    s = ac(B, sayfa="abd.html", cdn=False); s.p.wait_for_selector("#tabBt tr >> nth=3", timeout=5000); assert len(s.metin("#ajanlar")) > 100


@test("nakit: sat, yanlış sat + geri al, yarısını sat, al: toplam para değişmez")
def _(B):
    sys.path.insert(0, KOK)
    import hisse_alarm as H
    F, eski = {"A": 6.22, "B": 17.33}, (H.say, H.cur_price)
    H.say, H.cur_price = (lambda *a, **k: None), (lambda s, b: F.get(s))
    try:
        h = {"anapara": 1000.0 + 10 * 6.3 + 5 * 17.3, "islemler": [], "hisseler": [{"sym": "A", "cost": 6.3, "lot": 10, "date": "2026-12-01"}, {"sym": "B", "cost": 17.3, "lot": 5, "date": "2026-12-01"}]}
        top = lambda: round(H.nakit_hesap(h) + sum(z["lot"] * F[z["sym"]] for z in h["hisseler"]), 2)
        t0 = top()
        for k in ("/start ds_B_1733_5_1755", "/sat A 6,22", "/ekle A 6,22 10", "/start satgeri_A", "/start satgeri_A", "/yari A 6,22", "/satgeri A 6,22 tekrar", "/islem a B 17,33 3 12:00", "/sat"):
            H.run_command(k, h, None, {}, {}); esit(top(), t0, k)
        esit(sorted((z["sym"], z["lot"]) for z in h["hisseler"]), [("A", 10), ("B", 3)], "belirsiz /sat hepsini satmaz")
    finally:
        H.say, H.cur_price = eski


@test("Canlı listesi: yeni günde en son bıraktığın gibi kalır, ✕ ile kaldırılan geri gelmez, yeni öneri kendiliğinden girmez, cihazlar eşit")
def _(B):
    srv = Sunucu(); A = list(srv.adaylar); dun = str((_g - timedelta(days=1)).date())
    cip = "[...document.querySelectorAll('.clsec input[data-sec]')].map(e=>e.dataset.sec)"; hazir = lambda s: (s.sekme("canli"), s.p.wait_for_selector(".clsec"))
    s = ac(B, srv=srv, depo={"bist_cl_gizli": {A[0]: dun}, "bist_cl_sec": ["SANFM", A[1]]}).hazir(); p = s.p; hazir(s)
    c = p.evaluate(cip); assert A[0] not in c and all(a in c for a in A[1:]), ("dün kaldırılan ilk açılışta da yok", c)
    p.evaluate("s=>document.querySelector(`[data-kaldir=${s}]`).click()", A[2]); s.bekle(f"!({cip}).includes('{A[2]}')", 4)
    s.bekle("true", 1); p.wait_for_timeout(2000); assert A[2] not in srv.bulut["cl"] and A[1] in srv.bulut["cl"], srv.bulut.get("cl")
    kalan = sorted(set(p.evaluate(cip)))
    # yeni gün: A[1] ve A[3] artık önerilmiyor; A[0], A[2] yine öneriliyor, bir de yeni öneri var
    yeni = next(x for x in BY if x not in A and x not in ("SANFM", "OZYSR", "NETGL", "MERKO")); srv.adaylar = [A[0], A[2], A[4], yeni]
    p.reload(); s.hazir(); hazir(s); p.wait_for_timeout(1500); esit(sorted(set(p.evaluate(cip))), kalan, "yeni gün aynı liste")
    assert p.evaluate("IZLE").count(A[1]) == 1 and A[3] not in p.evaluate("IZLE"), "tikli olan canlı izlemeye alınır"
    assert "(3)" in s.metin("#cl_on"); p.click("#cl_on"); p.wait_for_selector(f"[data-oneri={yeni}]"); cek(p, "liste", ".clsec"); p.click(f"[data-oneri={yeni}]"); s.bekle(f"({cip}).includes('{yeni}')", 5); temiz(s, "liste")
    # öbür cihaz: aynı liste
    p.evaluate("s=>document.querySelector(`[data-kaldir=${s}]`).click()", A[4]); t0 = time.time()
    while A[4] in srv.bulut["cl"] and time.time() - t0 < 12: p.wait_for_timeout(300)
    s.bekle(f"({cip}).length>0 && !({cip}).includes('{A[4]}')", 8); son = sorted(set(p.evaluate(cip))); s.kapat()
    s = ac(B, srv=srv, gen=390, depo={"bist_cl_sec": ["SANFM", A[4]], "bist_cl_liste": [A[4], A[2]]}).hazir(); hazir(s); s.p.wait_for_timeout(1500); s.bekle(f"({cip}).length>0", 8); esit(sorted(set(s.p.evaluate(cip))), son, "telefon"); temiz(s, "telefon")


@test("Canlı yan yana: 2'li/3'lü/alt alta dizilir, süre hepsine birden, geniş ekran, seçim hatırlanır, detay geri gelir")
def _(B):
    kutu = "[...document.querySelectorAll('.clGrid>.wk')].map(e=>{const r=e.getBoundingClientRect();return [Math.round(r.left),Math.round(r.top+scrollY),Math.round(r.width)]})"
    for g in GENLER:
        srv = Sunucu(); A = srv.adaylar; s = ac(B, gen=g, srv=srv, depo={"bist_cl_sec": ["SANFM", "OZYSR", A[0], A[1]]}).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector(f"#clk_{A[1]} canvas")
        assert p.locator(".clGrid .akis:visible").count(), "detayda para akışı var"
        def sec(k, kol):
            p.click(f"[data-gor='{k}']"); s.bekle(f"document.querySelector('.clkap:last-child .clGrid').dataset.g==='{k}' && document.querySelectorAll('.clkap').length===1 && document.querySelectorAll('.clGrid canvas').length>=4", 10); p.wait_for_timeout(600)
            K = p.evaluate(kutu); esit([len(K), len({k_[0] for k_ in K})], [4, kol], f"{g} {k} kolon"); assert K[0][1] == K[kol - 1][1]; esit(p.locator(".clGrid .akis:visible").count(), 0)
            assert p.evaluate("[...document.querySelectorAll('.clGrid .mdsg')].every(e=>{const r=e.querySelector('canvas').closest('.tv-lightweight-charts').getBoundingClientRect(),q=e.getBoundingClientRect();return r.width>120&&r.width<=q.width+1&&r.height>200})"), "grafik kutuya sığar"
            cek(p, f"yan{g}_{k}"); temiz(s, f"{g} {k}")
        sec("2", 2); sec("1", 1)
        if g > 760: sec("3", 3)
        else: esit(p.locator("[data-gor='3']:visible").count(), 0); sec("2", 2)
        p.click("[data-rngt='1a']"); s.bekle("Object.values(CL_RNG).filter(z=>z==='1a').length===4", 5); p.wait_for_timeout(900); p.click("[data-rngt='1g']"); p.wait_for_timeout(900)
        p.click("[data-genis]"); p.wait_for_timeout(900); esit(p.evaluate("(r=>[r.left,r.top,r.width])(document.querySelector('#karne').getBoundingClientRect())")[:2], [0, 0]); assert p.evaluate("document.querySelector('#karne').offsetWidth>=innerWidth-20"); cek(p, f"genis{g}"); temiz(s, "geniş")
        srv.fiyat["SANFM"] = 6.51; s.bekle("document.querySelector('#clk_SANFM .fiyatBuyuk').innerText.startsWith('6,51')", 6)
        p.locator("#clk_OZYSR [data-tam]").click(); p.wait_for_timeout(900); assert p.evaluate("(r=>r.width>=innerWidth-20&&r.height>=innerHeight-20)(document.querySelector('.mdsk.tam').getBoundingClientRect())"); p.locator(".mdsk.tam [data-tam]").click(); p.wait_for_timeout(700)
        p.click("[data-genis]"); p.wait_for_timeout(500); assert not p.evaluate("document.body.classList.contains('clGenis')")
        p.reload(); s.hazir(); s.sekme("canli"); p.wait_for_selector(".clGrid.yan"); p.wait_for_selector("[data-gor='detay']"); p.click("[data-gor='detay']"); s.bekle("!document.querySelector('.clGrid.yan')", 6); p.wait_for_timeout(900); assert p.locator(".clGrid .akis:visible").count(); temiz(s, "detay"); s.kapat()


@test("haftalık rapor: hafta sonu bir kez kendiliğinden açılır, üç sekme, senin haftan, düğmeden yine açılır; hafta içi açılmaz")
def _(B):
    global KAYMA
    asil, H = KAYMA, json.load(open(KOK + "/docs/haftalik_rapor.json", encoding="utf-8")); bas = datetime.fromisoformat(H["hafta"]).replace(tzinfo=TZ)
    try:
        for g in GENLER:
            KAYMA = (bas + timedelta(days=5, hours=12)).timestamp() - time.time()
            srv = Sunucu(); srv.islemler[0].update(satis_tarih=H["hafta"]); srv.islemler[1].update(satis_tarih=str((bas + timedelta(days=4)).date()))
            s = ac(B, gen=g, srv=srv).hazir(); p = s.p; p.wait_for_selector("#hrPen .hrpS", timeout=25000); sec = "#hrPen .hrpI"
            assert f"%{H['bist']['genel']}" in s.metin("#hrPen .hrpB") and f"%{H['abd']['genel']}" in s.metin("#hrPen .hrpB")
            t = s.metin(sec); assert "Senin haftan" in t and "2 satış yaptın, 1 tanesi kârlı" in t and "Sitenin doğruluğu" in t, t[:900]
            cek(p, f"hr{g}_1", None); temiz(s, "bist")
            for k, n in (("abd", "ABD robotları"), ("karsi", "Hangi sistem daha iyi?")):
                p.click(f"#hrPen [data-k={k}]"); assert n in s.metin(sec); cek(p, f"hr{g}_{k}", None); temiz(s, k)
                esit(p.evaluate("(e=>e.scrollWidth-e.clientWidth)(document.querySelector('#hrPen .kt'))"), 0, "yana taşma")
            esit(p.locator("#hrPen svg path").count(), 2); p.keyboard.press("Escape"); esit(p.locator("#hrPen").count(), 0)
            p.reload(); s.hazir(); p.wait_for_selector("#hrBtn", timeout=25000); p.wait_for_timeout(1500); esit(p.locator("#hrPen").count(), 0, "ikinci kez kendiliğinden açılmaz")
            p.click("#hrBtn"); p.wait_for_selector("#hrPen .hrpS"); p.click("#hrPen .x"); esit(p.locator("#hrPen").count(), 0); s.kapat()
        KAYMA = (bas + timedelta(days=7, hours=12)).timestamp() - time.time()
        s = ac(B).hazir(); s.p.wait_for_selector("#hrBtn", timeout=25000); s.p.wait_for_timeout(1500); esit(s.p.locator("#hrPen").count(), 0, "pazartesi"); s.kapat()
    finally:
        KAYMA = asil


@test("tavan kuyruğu: lot tam sayı, değişim miktarı kalır; lot donunca ne zamandan beri aynı olduğu ve geçen işlem yazar")
def _(B):
    srv = Sunucu(); kur = lambda lot, yas: srv.anlik_ek.update(kuyruk={"SANFM": ["tavan", 6.6, lot, 0, round(simdi()) - yas, 45200, 1200]}, tt={"SANFM": 10.0})
    asil = srv.fiyat["SANFM"]; tav = None; kur(1234567, 1); s = ac(B, srv=srv).hazir(); p = s.p; s.sekme("canli"); p.wait_for_selector("#clk_SANFM")
    tav = p.evaluate("(()=>{const x=SV.canli.veri.hisseler.find(z=>z.sym==='SANFM');const o=x.onceki||x.p/(1+x.d1/100);for(let k=1100;k>900;k--){const f=Math.round(o*k/10)/100;if(sinirda(f,(f/o-1)*100)==='tavan')return f}})()"); assert tav, "tavan fiyatı"
    srv.fiyat["SANFM"] = tav; yazi = "(document.querySelector('#clk_SANFM .kuyrukSatir')||{innerText:''}).innerText"
    s.bekle(yazi + ".includes('1.234.567')", 9)
    kur(1230067, 0); s.bekle(yazi + ".includes('1.230.067') && " + yazi + ".includes('▼ 4.500')", 6); p.wait_for_timeout(2500); assert "▼ 4.500" in p.evaluate(yazi) and "45.200 lot" in p.evaluate(yazi) and "yenilenmedi" not in p.evaluate(yazi), p.evaluate(yazi)
    kur(1230067, 400); s.bekle(yazi + ".includes('beri yenilenmedi')", 6); assert "1.200" in p.evaluate(yazi); cek(p, "kuyruk"); esit(p.locator("#clk_SANFM .damgaLot").count(), 0)
    srv.anlik_ek.update(kuyruk={}, tt={}); s.bekle("!document.querySelector('.kuyrukSatir')", 6); temiz(s, "kuyruk")


@test("bu hafta çubuğu: satışsız gün 'satış olmadı', bugün 'henüz satış yok', tatil 'borsa kapalı', gelecek gün boş; dar ekranda taşmaz")
def _(B):
    global KAYMA
    asil_k = KAYMA; per = datetime(2026, 12, 31, 14, 30, tzinfo=TZ)
    try:
        for g in GENLER:
            KAYMA = per.timestamp() - time.time(); srv = Sunucu(); srv.islemler[0].update(satis_tarih="2026-12-31")
            for t in srv.islemler[1:]: t.update(satis_tarih="2026-12-24")
            s = ac(B, gen=g, srv=srv).hazir(); p = s.p; s.bekle("!!document.querySelector('.haf')", 9)
            oku = lambda: [re.sub(r"\s+", " ", x).strip() for x in p.evaluate("[...document.querySelectorAll('.haf>div')].map(e=>e.innerText)")]
            t = oku(); esit(t[:3], ["satış olmadı Pzt", "satış olmadı Sal", "satış olmadı Çar"]); esit(t[4], "borsa kapalı Cum"); assert "satış" not in t[3] and "TL" not in t[3] and re.search(r"\d", t[3]), t
            esit(p.evaluate("(e=>e.scrollWidth-e.clientWidth)(document.querySelector('.haf'))"), 0, "taşma"); temiz(s, "hafta"); os.environ.get("EKRAN") and p.locator(".haf").screenshot(path=f"{os.environ['EKRAN']}/haf{g}.png")
            s.kapat(); KAYMA = datetime(2026, 12, 29, 14, 30, tzinfo=TZ).timestamp() - time.time(); srv.islemler[0].update(satis_tarih="2026-12-24")
            s = ac(B, gen=g, srv=srv).hazir(); p = s.p; s.bekle("!!document.querySelector('.haf')", 9); esit(oku()[:3], ["satış olmadı Pzt", "henüz satış yok Sal", "Çar"]); s.kapat()
    finally:
        KAYMA = asil_k


@test("arkadaş hesabı: sahibine ait hiçbir şey yok, tur ilk girişte bir kez, kendi portföyü ekle/düzelt/sat/sil, buluta gider, öbür cihazda aynı")
def _(B):
    for g in GENLER:
        srv = Sunucu(); srv.arkadas = True; srv.bulut, srv.bulut_t = {}, 0
        # aynı cihazda daha önce sahibi girmiş: onun izleri görünmemeli
        s = ac(B, gen=g, srv=srv, oturum="arkadas", depo={"bist_izle": ["SANFM"], "bist_hk_bas": "50000", "bist_hk_son": "59373", "bist_zirve": {"v": 59373}}); p = s.p
        s.bekle("!!DATA && !!document.querySelector('#turK')", 12); esit(p.evaluate("[localStorage.bist_hk_bas||'', localStorage.bist_hk_son||'', localStorage.bist_zirve||'', IZLE.length]"), ["", "", "", 0])
        # tur: her adımda kart ekranda, hedefi vurgulu
        n = int(s.metin("#turK .sub").split("/")[1]); assert n >= 8, n
        for i in range(n):
            p.wait_for_timeout(300); k = p.evaluate("(r=>[r.left>=0,r.top>=0,r.right<=innerWidth,r.bottom<=innerHeight])(document.querySelector('#turK').getBoundingClientRect())"); esit(k, [True] * 4, f"{g} adım {i + 1}")
            if i in (1, 6): cek(p, f"tur{g}_{i}", None)
            if i < n - 1: p.click("#turI")
        assert "tavsiyesi değildir" in s.metin("#turK"); p.click("#turI"); esit(p.locator("#turO").count(), 0); assert p.is_visible("#arkF")
        # portföy
        def doldur(kod, m, l, t="2026-12-22"): p.fill("#arkS", kod); p.fill("#arkM", m); p.fill("#arkA", l); p.fill("#arkT", t); p.click("#arkOk")
        for kod, m, l, h in (("YOKK", "10", "5", "bulamadım"), ("ASELS", "0", "5", "Maliyeti"), ("ASELS", "10", "2,5", "Lotu")): doldur(kod, m, l); assert h in s.metin("#arkF .arkH"), h
        f = BY["ASELS"]["p"]; doldur("asels", "300,50", "1.000"); t = s.metin("#hold"); assert "ASELS" in t and "1.000 lot" in t and "300,50" in t and "stop" in t and any(z in t for z in ("TUT", "ÇIK", "DİKKAT", "KÂR AL")), t[:400]
        p.click("#arkE"); doldur("ASELS", "320,50", "1000"); esit(p.evaluate("ARK.h.map(x=>[x.sym,x.cost,x.lot])"), [["ASELS", 310.5, 2000]], "ortalama maliyet")
        p.click("#arkE"); doldur("THYAO", "250", "10"); esit(p.locator(".arkKart").count(), 2); cek(p, f"ark{g}", "#hold"); temiz(s, "portföy")
        p.click("[data-ad='1']"); p.fill("#arkA", "20"); p.click("#arkOk"); esit(p.evaluate("ARK.h[1].lot"), 20)
        p.click("[data-as='0']"); p.fill("#arkSf", "330"); p.fill("#arkSl", "5000"); p.click("[data-asok]"); assert "arasında" in s.metin("#hold .arkH"); p.fill("#arkSl", "500"); p.click("[data-asok]")
        esit(p.evaluate("[ARK.h[0].lot, ARK.s.length]"), [1500, 1]); assert "+9.750 TL" in s.metin("#hold")
        p.evaluate("window.confirm=()=>true"); p.click("[data-ax='1']"); esit(p.evaluate("ARK.h.length"), 1); p.wait_for_timeout(1800); esit([srv.bulut["ark"]["h"][0]["lot"], srv.bulut["ark"]["tur"]], [1500, True])
        # kendi hedefi
        def hd(b, h, t): p.fill("#ahB", b); p.fill("#ahH", h); p.fill("#ahT", t); p.click("#ahOk")
        p.click("#ahE"); ileri = str((_g + timedelta(days=28)).date())
        for b, h, t, u in (("", "30.000", ileri, "paranı"), ("20.000", "10.000", ileri, "büyük"), ("20.000", "30.000", BUGUN, "İleri")): hd(b, h, t); assert u in s.metin(".ahU"), u
        hd("20.000", "30.000", ileri); t = s.metin("#arkHK"); assert "20.000" in t and "30.000 TL" in t and "%0'i" in t and "çok yüksek" in t, t
        x = p.evaluate("ARK.h[0]"); p.evaluate("ARK.h[0].cost -= 2000/ARK.h[0].lot; arkCizZ()"); t = s.metin("#arkHK"); assert "🚀 Hedefe kaç tavan?" in t and "1,0 tavanlık yol aldın" in t.replace("\n"," "), t; assert "22.000" in t and "%20'i" in t and "öndesin" not in t.split("Kalan")[1], t      # 2.000 TL kâr → yolun %20'si
        esit(p.locator(".ahK>div").count(), p.evaluate(f"isGunler('{BUGUN}','{ileri}').length")); cek(p, f"hed{g}", "#hold"); temiz(s, "hedef")
        p.evaluate("ARK.h[0].cost -= 9000/ARK.h[0].lot; arkCizZ()"); assert "ulaştın" in s.metin("#arkHK"); p.evaluate("arkYaz()"); p.wait_for_timeout(1700); esit(srv.bulut["ark"]["hd"]["hedef"], 30000)
        # menü ve sızıntı
        T = p.evaluate("[...document.querySelectorAll('#tabs .tab')].map(b=>b.dataset.t)"); assert not {"liste", "muhendis", "canli", "kanit", "vurkac", "bofa"} & set(T) and {"traderobot", "trader", "ajanlar", "yonetim", "hareket", "tum"} <= set(T), T
        for x in ("canli", "muhendis", "liste"): p.evaluate("t=>goTab(t)", x); assert p.evaluate("tab") != x
        for x in T:
            s.sekme(x); p.wait_for_timeout(120); b = p.evaluate("document.body.innerText"); assert not re.search(r"Benim listem|100 bin hedefi|İlk kutuya|Senin haftan|28\.965|59\.373|50\.000 → hedef", b), (x, re.search(r"Benim listem|100 bin hedefi|İlk kutuya|Senin haftan|28\.965|59\.373|50\.000 → hedef", b))
            esit(p.locator("a[href*='t.me/']:visible").count(), 0, f"Telegram {x}"); temiz(s, x)
        p.click("#hrBtn"); p.wait_for_timeout(300); assert "Senin haftan" not in s.metin("#hrPen") and "Site bu hafta" not in s.metin("#hrPen"); p.click("#hrPen .x")
        esit([srv.sizinti, s.tg], [[], []], "bot kaydı istenmez"); esit(p.evaluate("SV"), None); s.kapat()
        # öbür cihaz: portföy gelir, tur yeniden açılmaz; bağlantıdan açılır
        s = ac(B, gen=g, srv=srv, oturum="arkadas"); p = s.p; s.bekle("document.querySelectorAll('.arkKart').length===1", 12); p.wait_for_timeout(1500); esit(p.locator("#turO").count(), 0); assert "30.000 TL" in s.metin("#arkHK")
        p.click("#turL"); p.wait_for_selector("#turK"); p.keyboard.press("Escape"); esit(p.locator("#turO").count(), 0); s.kapat()
    s = ac(B).hazir(); s.p.wait_for_timeout(1500); esit([s.p.locator("#turO").count(), s.p.locator("#turL").count(), s.p.locator(".arkKart").count()], [0, 0, 0], "sahibinde yok")


@test("başlangıç parası açık sayfada yazmaz: bottan gelmezse sorar, yazınca takvim çalışır; hesap izi de yok")
def _(B):
    for f in glob.glob(DOCS + "/*.html") + glob.glob(DOCS + "/*.js") + [KOK + "/hisse_alarm.py"]: assert "54452" not in open(f, encoding="utf-8").read(), f
    esit(json.load(open(DOCS + "/users.json")), {"users": []})
    srv = Sunucu(); srv.hk_bas = None; s = ac(B, srv=srv, cevaplar=["50.000"]).hazir(); p = s.p; s.bekle("document.querySelector('#hold').innerText.includes('Başlangıç paramı yaz')", 8); temiz(s, "sorar")
    p.click("text=Başlangıç paramı yaz"); s.bekle("HK.bas===50000 && document.querySelector('#hold').innerText.includes('gün tamam')", 6); p.wait_for_timeout(300); esit(s.tg[-1], "hkb_50000"); temiz(s, "takvim")


@test("Trade robotu: alış aralığı, stop/hedef/süre, para hesabı; sayfası sahibin kaydını okumaz, lotu arkadaşın parasına göre yazar")
def _(B):
    sys.path.insert(0, KOK); import trade_robot as T
    A = [{"s": s, "p": 10.0, "stop": 9.5, "hedef": 11.0, "why": ["trend yukarı"]} for s in ("AAA", "BBB", "CCC", "DDD")]
    q = lambda c, l=None, h=None, o=None, son="11:00", chg=1: {"o": o or c, "h": h or c, "l": l or c, "c": c, "chg": chg, "son": son}
    st = {"basla": "2026-12-28", "nakit": T.BAS, "acik": [], "islem": [], "egri": []}; g = lambda gun, **F: T.adim(st, A, {"gun": gun, "hisseler": F})
    g("2026-12-28", AAA=q(10.0, l=9.0), BBB=q(10.3), CCC=q(9.4), DDD=q(10.1, chg=9.5)); esit([z["s"] for z in st["acik"]], ["AAA"]); esit({a["s"]: a["durum"] for a in st["aday"]}, {"BBB": "kacti", "CCC": "bozuldu", "DDD": "tavan"})
    esit(st["acik"][0]["lot"], 2000, "stopta paranın %1'i"); g("2026-12-28", AAA=q(10.0, l=9.0)); esit(len(st["acik"]), 1, "alıştan önceki dip stop saymaz")
    g("2026-12-29", AAA=q(10.7, l=10.0, h=10.8), BBB=q(10.0, son="17:30")); esit([len(st["acik"]), st["acik"][0]["stop"]], [1, 9.5]); g("2026-12-30", AAA=q(10.5, l=10.4)); esit(st["acik"][0]["stop"], 10.0, "kâr riski geçti: stop alışa")
    g("2026-12-31", AAA=q(9.9, l=9.7, h=11.5, o=9.8)); esit([st["islem"][-1]["c"], st["islem"][-1]["neden"], len(st["acik"])], [9.8, "stop", 0]); assert abs(st["nakit"] - (T.BAS + st["islem"][-1]["tl"])) < 1.5
    g("2027-01-04", BBB=q(10.0)); g("2027-01-05", BBB=q(11.2, h=11.3, l=10.5, o=10.5)); esit([st["islem"][-1]["c"], st["islem"][-1]["neden"]], [11.0, "hedef"])
    g("2027-01-05", CCC=q(10.0));
    for i in (6, 7, 8): g(f"2027-01-0{i}", CCC=q(10.1, l=9.9))
    g("2027-01-11", CCC=q(10.1, l=9.9)); esit(len(st["acik"]), 1); g("2027-01-11", CCC=q(10.1, l=9.9, son="17:40")); esit([st["islem"][-1]["neden"], len(st["acik"])], ["süre", 0])
    kod = open(KOK + "/trade_robot.py", encoding="utf-8").read(); assert not re.search(r"hisse\.enc|benim_liste|supabase|sb_rpc|vurkac", kod)
    A2 = json.loads(json.dumps([dict(s="ASELS", lot=46, g=365.0, a=BUGUN, saat="11:20", stop=350.0, hedef=395.0, risk=15.0, tepe=370.0, son=370.0, gun=1, son_gun=BUGUN, neden=["trend yukarı"])]))
    kayit = {"basla": BUGUN, "zaman": BUGUN + "T14:36+03:00", "gun": BUGUN, "nakit": 83000.0, "deger": 100230, "acik": A2, "egri": [], "islem": [{"s": "SANFM", "lot": 100, "g": 6.0, "a": BUGUN, "c": 5.8, "b": BUGUN, "saat": "12:00", "tl": -22, "net": -3.7, "neden": "stop"}],
             "aday": [{"s": "BIMAS", "p": 408.0, "alt": 400.5, "ust": 414.8, "stop": 389.5, "hedef": 437.6, "durum": "uygun", "neden": []}, {"s": "HALKB", "p": 43.0, "alt": 39.9, "ust": 41.4, "stop": 37.9, "hedef": 45.0, "durum": "kacti", "neden": []}]}
    for g_ in GENLER:
        srv = Sunucu(); srv.arkadas = True; srv.bulut, srv.bulut_t = {"ark": {"h": [], "s": [], "tur": True}}, 1; dolu = [None]
        s = ac(B, gen=g_, srv=srv, oturum="arkadas"); p = s.p; p.route("**/trade_robot.json*", lambda r: r.fulfill(json=dolu[0]) if dolu[0] else r.fulfill(json={}))
        s.bekle("!!DATA && !!document.querySelector('#hold h3')"); s.sekme("traderobot"); s.bekle("document.querySelector('#trb').innerText.includes('ilk seansını bekliyor')", 5)
        dolu[0] = kayit; p.evaluate("trbYukle()"); s.bekle("document.querySelectorAll('.trbK').length===1", 5); p.fill("#trbP", "20.000"); p.keyboard.press("Tab"); p.wait_for_timeout(200)
        t = s.metin("#trb"); assert "kanıtlanmadı" in t and "en çok 10 lot" in t and "kovalama" in t and "+230" not in t, t
        temiz(s, "trade robotu"); cek(p, f"trb{g_}", "#trb"); p.click("[data-trbe='BIMAS']"); esit([p.input_value("#arkS"), p.input_value("#arkM")], ["BIMAS", "408"]); esit([srv.sizinti, s.tg], [[], []])
        assert "Barbaros" not in p.evaluate("document.documentElement.innerText"); s.kapat()


@test("hedefe kaç tavan: baştaki ve şimdiki sayı güncel fiyatla değişir, geride kalınca söyler, arkadaşta da var")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p; v = s.srv; bas = p.evaluate("HK.bas"); T = lambda x: f"{math.log(100000 / x) / math.log(1.1):.1f}".replace(".", ",")
        v.hisseler = [dict(v.hisseler[0], sym="SANFM", cost=6.0, lot=8000)]; v.nakit = float(bas - 48000); v.fiyat["SANFM"] = 6.0; s.bekle("(document.querySelector('.tvKutu')||{innerText:''}).innerText.includes('Başladığın yerdesin')", 9)
        esit(s.metin(".tvKutu").count(T(bas)), 2); v.fiyat["SANFM"] = 6.6; s.bekle("document.querySelector('.tvKutu').innerText.includes('yol aldın')", 9); assert T(bas + 4800) in s.metin(".tvKutu"), s.metin(".tvKutu")
        temiz(s, "tavan"); cek(p, f"tvn{g}", ".tvKutu"); v.fiyat["SANFM"] = 5.4; s.bekle("document.querySelector('.tvKutu').innerText.includes('geridesin')", 9)
        esit(p.evaluate("[tavanKutu(0,5,9), tavanKutu(5,0,9), tavanKutu(50000,100000,100000).includes('ulaştın')]"), ["", "", True]); s.kapat()


@test("maliyet düzelt: karttaki ✏️ pencereyi açar, yeni kâr/zararı gösterir, uzak fiyatı durdurur, Telegram'a doğru kod gider")
def _(B):
    s = ac(B).hazir(); p = s.p; v = s.srv; h = v.hisseler[0]; f = v.fiyat[h["sym"]]
    p.locator(f".pfMal[data-s='{h['sym']}']").click(); kapali = "document.querySelector('#mlG').disabled"
    assert p.evaluate(kapali)
    p.fill("#mlF", str(round(f * 10, 2)).replace(".", ",")); assert p.evaluate(kapali) and "çok uzak" in s.metin("#mlS")
    y = round(f * .98, 2) + .0025; p.fill("#mlF", f"{y:.4f}".replace(".", ",")); assert not p.evaluate(kapali) and "+" in s.metin("#mlS"), s.metin("#mlS")
    p.wait_for_timeout(6500); esit(p.input_value("#mlF"), f"{y:.4f}".replace(".", ","), "yenileme yazılanı silmez")
    cek(p, "maliyet", "#malModal"); p.click("#mlG"); p.wait_for_timeout(400); esit(s.tg[-1], f"mal_{h['sym']}_{round(y * 1e4)}_{h['lot']}")
    s.bekle("!document.querySelector('#malModal')", 4); esit(p.evaluate("[malYaz(65),malYaz(64.1),malYaz(64.1025),malYaz(6.125)]"), ["65,00", "64,10", "64,1025", "6,125"])
    p.locator(f".pfMal[data-s='{h['sym']}']").click(); esit([p.input_value("#mlL"), p.evaluate(kapali)], [str(h["lot"]), True])
    for kotu in ("", "0", "12,5", "abc"): p.fill("#mlL", kotu); assert p.evaluate(kapali), kotu
    p.fill("#mlL", "1.250"); assert not p.evaluate(kapali) and "Alış tutarı" in s.metin("#mlS"); cek(p, "lot", "#malModal")
    p.click("#mlG"); p.wait_for_timeout(400); esit(s.tg[-1], f"mal_{h['sym']}_{round(h['cost'] * 1e4)}_1250", "sadece lot değişir")
    temiz(s, "maliyet")


@test("ilk kutuya kalan çubuk: başlangıcın altında görünür, satılmamış kâr doldurmaz, kârla satınca dolar, geçince kalkar")
def _(B):
    s = ac(B).hazir(); p = s.p; v = s.srv; bas = p.evaluate("HK.bas"); hedef_kisim = "nz((document.querySelector('#ilkKutu')||{innerText:''}).innerText.split('kalan')[1])"
    dolu = "parseFloat(document.querySelector('#ilkKutu .dolu').style.width)"
    def koy(cost, nakit, f): v.hisseler = [dict(v.hisseler[0], sym="SANFM", cost=cost, lot=8000)]; v.nakit = float(nakit); v.fiyat["SANFM"] = f
    koy(6.0, bas - 48000 - 2000, 6.0); s.bekle(hedef_kisim + "===2000", 9); esit(p.evaluate(dolu), 60)
    v.fiyat["SANFM"] = 6.18; s.bekle("document.querySelector('#ilkKutu').innerText.includes('hepsini satsan 560 TL')", 9); esit([p.evaluate(hedef_kisim), p.evaluate(dolu)], [2000, 60], "satılmamış kâr çubuğu doldurmaz")
    if os.environ.get("EKRAN"): p.locator("#ilkKutu").evaluate("e=>e.parentElement.id='ikKart'"); p.locator("#ikKart").screenshot(path=os.environ["EKRAN"] + "/ilk.png")
    koy(6.0, bas - 48000 - 500, 6.0); s.bekle(hedef_kisim + "===500", 9); assert abs(p.evaluate(dolu) - 90) < .2
    if os.environ.get("EKRAN"): p.locator("#ilkKutu").screenshot(path=os.environ["EKRAN"] + "/ilk2.png")
    # çizgili dolum: elindeki kâr açığı geçiyorsa kutu çizgili dolar, tik ve gün sayısı değişmez
    koy(6.0, bas - 48000 - 500, 6.10); s.bekle("document.querySelectorAll('#hold .cz').length===1", 9); y = p.evaluate("+document.querySelector('#hold .cz').innerText.slice(1)")
    esit(y, round(100 * math.log((bas + 300) / bas) / math.log(1 + p.evaluate("hkTakvim(HK.bas).r")))); assert p.evaluate("hkTakvim(portfoyDeger().satis).tam") == 0
    if os.environ.get("EKRAN"): p.locator("#ilkKutu").evaluate("e=>e.parentElement.id='ikKart'"); p.locator("#ikKart").screenshot(path=os.environ["EKRAN"] + "/ilk.png")
    koy(6.0, bas - 48000 + 300, 6.0); s.bekle("!document.querySelector('#ilkKutu')", 9); assert p.evaluate("hkTakvim(portfoyDeger().satis).ilerle") > 0
    temiz(s, "ilk kutu")


@test("bildirim: bot takvimi siteyle aynı; kutu dolunca ve /sus ile sadece eldekiler")
def _(B):
    sys.path.insert(0, KOK)
    import hisse_alarm as H
    s = ac(B).hazir(); s.p.evaluate("localStorage.setItem('bist_hk_ay','1')")
    G, bas, r = s.p.evaluate("(()=>{const t=hkTakvim(60000);return [t.G,t.HB,t.r]})()"); s.kapat()
    for i, g in enumerate(G):
        assert abs(H.takvim_esik({"hk_bas": bas}, g) - bas * (1 + r) ** (i + 1)) < 1, g
    gun = str(H.now().date())
    esit([H.hedef_sessiz({}), H.hedef_sessiz({"sus_gun": gun}), H.hedef_sessiz({"takvim_haber": gun, "ses_gun": gun})], [False, True, False])


@test("çıkış fiyatı fiyatla birlikte yukarı kaçmaz")
def _(B):
    esit(len(cikis_sabit()), 1)


def vurkac_ornek(B=None):
    """Motoru yapay fiyatlarla gerçekten çalıştırıp siteye giden kaydı üretir."""
    import random
    sys.path.insert(0, KOK)
    import vurkac_robot as V
    r, M, g = random.Random(5), V.Motor(), BUGUN
    P = {s: r.uniform(8, 60) for s in ["SANFM", "THYAO", "TOASO", "ENERY", "BALSU", "NETGL", "PGSUS", "ASELS"]}
    b0 = P.copy(); t0 = int(SANAL.replace(hour=10, minute=0, second=0).timestamp()); bit = int(simdi())
    cek = {s: 0 for s in P}
    M.gun_basla(g)
    for t in range(max(t0, bit - 5 * 3600), bit, 15):
        dk = 600 + (t - t0) / 60
        for s in P:
            if r.random() < .004: cek[s] = .035
            x = r.gauss(0, .001) - (.006 if cek[s] > .012 else 0) + (.0022 if 0 < cek[s] <= .012 else 0)
            cek[s] = cek[s] - .006 if cek[s] > .012 else max(0, cek[s] - .0004); P[s] *= 1 + x; M.fiyat(t, s, round(P[s], 2), (P[s] / b0[s] - 1) * 100)
        M.fiyat(t, "XU100", 11000 + (t - t0) / 100, 0.5); M.adim(t, min(dk, 1000), g, list(P))
    return V, M


@test("Vur-Kaç motoru: para hesabı tutar, kapanışta elde kalmaz, kural koyar/kaldırır, ayarı geri alır, yeniden başlatınca devam eder")
def _(B):
    V, M = vurkac_ornek(); S = M.S
    assert S["n"] >= 3 and S["golge_n"] > S["n"], (S["n"], S["golge_n"])
    m = lambda: S["nakit"] + sum(z["lot"] * z["g"] * (1 + V.KOM) for z in S["acik"]) - V.BAS - S["kz"]
    assert abs(m()) < .02 * (S["n"] + 5), m()
    assert all(z["lot"] * z["g"] <= V.DENEME_TL + 1 for z in S["islem"]) and S["deneme_n"] <= V.DENEME_N, "kanıt yokken küçük tutar"; assert all(z.get("oto") in V.NEDEN for z in S["islem"] if z["net"] < 0) and S["oto"] and len(S["acik"]) <= V.YER
    M2 = V.Motor(json.loads(json.dumps(M.paket(1)))["durum"]); esit((M2.S["nakit"], M2.S["n"], M2.S["kol"]), (S["nakit"], S["n"], S["kol"]), "yeniden başlatma")
    for z in list(S["acik"]) + S["golge"]: M.son[z["s"]] = (9e9, M.son[z["s"]][1])
    M.adim(9e9, V.KAPAT, BUGUN, []); esit((len(S["acik"]), len(S["golge"])), (0, 0), "gün sonu")
    K = V.Motor()
    for i in range(80): K.ogren(i, {"k": "hizli", "et": ["e-"], "g": 10.0, "mx": 10.05}, -1.5 + i % 3 * .2); K.ogren(i, {"k": "iz", "et": ["e+"], "g": 10.0, "mx": 10.05}, .8 + i % 3 * .2)
    assert "e-" in K.S["kural"] and "e+" not in K.S["kural"] and "iz" in K.secili() and "hizli" not in K.secili(), (K.S["kural"], K.secili())
    for i in range(400): K.ogren(i, {"k": "hizli", "et": ["e-"], "g": 10.0, "mx": 10.05}, 1.4 + i % 3 * .2)
    assert "e-" not in K.S["kural"]
    for _i in range(4): K.hata_say(1, "erken_stop")
    esit(K.S["ayar"]["stop_k"], 1.12)
    for i in range(60): K.ogren(i, {"k": "sakin", "et": [], "g": 10.0, "mx": 10.05}, -2)
    esit((K.S["ayar"]["stop_k"], K.S["deney"]), (1.0, None), "işe yaramayan ayar geri alınır")
    K = V.Motor(); z = {"s": "A", "k": "iz", "g": 100.0, "lot": 1, "t": 0, "st": 99.0, "hd": 101.0, "mx": 100, "mn": 100, "et": [], "iz": [[0, 100]]}
    esit(K.cikis(z, 103.5, "hedef"), 100.9, "hedefin üstünden satılmış sayılmaz"); esit(K.cikis(z, 97.0, "stop"), 96.95, "canlıda stop gerçek fiyattan")
    K.surekli = True; esit(K.cikis(z, 97.0, "stop"), 98.95, "mum içinde stop fiyatından"); assert M.S["kontrol_n"] > 0
    K = V.Motor(); K.fiyat(1, "A", 10.0); K.fiyat(5, "A", 5.0); esit(K.son["A"][1], 10.0, "tek bozuk fiyat sayılmaz")
    K.S["acik"] = [{"s": "A", "k": "iz", "g": 11.0, "lot": 10, "t": 0, "st": 10.5, "hd": 12, "mx": 11, "mn": 11, "et": [], "iz": [[0, 11]]}]; K.S["gun"] = "x"; K.chg["A"] = -10
    K.adim(6, 700, "x", []); esit(len(K.S["acik"]), 1, "tabanda satılamaz")


@test("Vur-Kaç: kanıt kapısı (tek şanslı gün yetmez), kayıp otopsisi, gün sonu dersi ve usta kalıpları")
def _(B):
    sys.path.insert(0, KOK)
    import random
    import ustalar as US
    import vurkac_robot as V
    def gunler(n, f, fr):
        M, r = V.Motor(), random.Random(3)
        for g in range(n):
            M.gun_basla(f"g{g}")
            for _i in range(30): M.ogren(1, {"k": "hizli", "et": [], "g": 10.0, "mx": 10.05}, f + r.gauss(0, .3)); M.ogren(1, {"k": "hizli", "et": [], "r": 1}, fr + r.gauss(0, .3))
        M.gun_basla("son"); return M
    M = gunler(1, 1.5, 0); assert not M.kanitli("hizli") and M.doz() == 0, "tek şanslı gün"
    M = gunler(12, .5, 0); assert M.kanitli("hizli") and M.secili() == ["hizli"] and M.doz() == 1; assert not gunler(12, .5, .5).kanitli("hizli"), "piyasa yükseldiyse beceri değil"; assert not gunler(12, -.3, -.6).kanitli("hizli"), "zarar eden kanıtlı olamaz"
    M = V.Motor(); M.U = {"yontem": [{"k": "orb", "izin": True}, {"k": "fib", "izin": False}]}; assert M.kanitli("orb") and not M.kanitli("fib"); M.S["kol"]["orb"] = [20.0, -5.0, 9.0]; assert not M.kanitli("orb"), "canlıda bozulan okul izni"
    M = V.Motor(); M.son["XU100"] = (0, 99.0); o = lambda n, **k: M.otopsi(dict({"g": 100.0, "mx": 100.1, "xu": 99.0}, **k), n)
    esit((o(-1, xu=100.0), o(-1, mx=101.5), o(-.1), o(-1), o(-1, mx=100.5, nd="sure"), o(-1, mx=100.5, nd="stop")), ("piyasa", "geri", "masraf", "gitmedi", "sure", "stop"))
    M.S["gun"] = "x"; M.S["oto_gun"] = {"gitmedi": [12, -9.0], "stop": [8, -4.0]}; M.gun_sonucu(5); M.gun_sonucu(6); assert "otopsisi" in M.S["ders"][0]["m"] and M.S["ayar"]["teyit"] == .15 and M.S["deney"]["a"] == "teyit"; esit(len(M.S["ders"]), 2, "günde bir")
    # kalıp: ilk 15 dk 10–10,1; sonra hacimle kırılım
    c = [10.0, 10.05, 10.02, 10.03, 10.15]; o_ = [10.0, 10.0, 10.05, 10.02, 10.03]; h = [10.1, 10.08, 10.06, 10.05, 10.16]; l = [9.95, 9.99, 10.0, 10.0, 10.02]; v = [100.0] * 5
    esit(round(US.sinyal(0, 3, 1.5, o_, h, l, c, v, 4, 9.9, 0, 200.0), 3), 10.025, "orta stop"); esit(US.sinyal(0, 3, 1.5, o_, h, l, c, v, 4, 9.9, 0, 400.0), 0.0, "hacim yetersiz"); esit(US.sinyal(0, 3, 1.5, o_, h, l, c, v, 3, 9.9, 0, 200.0), 0.0)
    # robot aynı kalıbı canlı mumlardan yakalar, gölgede ve deneme tutarıyla alır; eski kayıt (yeni alanlar yok) açılır
    M = V.Motor({"nakit": 1e5, "ayar": {"stop_k": 1, "hedef_k": 1, "koru": 1.3}, "kol": {"hizli": [1, 0, 0]}}); assert M.S["ayar"]["teyit"] == 0 and "orb" in M.S["kolk"]
    M.okula_bak({"yontem": [{"k": "orb", "p": [3, 1.5], "cik": "1sa", "izin": False}], "bilgi": {"A": [1000, 11.0]}, "pay": [.2] * 96}); esit((V.KOLLAR["orb"]["sure"], V.KOLLAR["orb"]["r"]), (60, 0.0)); M.gun_basla("g")
    M.mum["A"] = [[i, o_[i], h[i], l[i], c[i], 100.0 * (i + 1)] for i in range(5)]; M.g["A"] = {"c": 10.15, "o": 10.0, "chg": 2.5}; M.fiyat(1000, "A", 10.15, 2.5); M.adim(1000, 626, "g", ["A"])
    assert any(z["k"] == "orb" for z in M.S["golge"]) and M.S["acik"][0]["lot"] * 10.16 <= 1500, M.S["golge"]; M.fiyat(1001, "A", 10.15, 2.5); M.adim(1001, 626, "g", ["A"]); esit(sum(z["k"] == "orb" for z in M.S["golge"]), 1, "günde bir")


@test("akşam okulu: ekilen üstünlüğü bulur ve izin verir, rastgele piyasada kimseyi geçirmez")
def _(B):
    sys.path.insert(0, KOK)
    try:
        import numba  # noqa: F401
        import numpy as np
        import okul
    except ImportError:
        return print("       (numba yok, atlandı)")
    def piyasa(etki, S=70, G=44):
        r = np.random.default_rng(4); A = np.full((5, G, S, 96), np.nan); p = np.full(S, 15.0)
        for g in range(G):
            f = p * (1 + r.normal(0, .004, S)); x = r.normal(0, .0016, (S, 96)); w = r.uniform(.8, 1.2, (S, 96)) * 1e5
            y = r.random(S) < .25
            if etki: x[y, 5] += .02; x[y, 6:60] += .0006; w[y, :6] *= 5
            c = f[:, None] * np.cumprod(1 + x, 1); o = np.c_[f, c[:, :-1]]; A[0, g], A[3, g], A[4, g] = o, c, w; A[1, g], A[2, g] = np.maximum(o, c) * 1.0005, np.minimum(o, c) * .9995; p = c[:, -1]
        return A
    g = [f"g{i:02d}" for i in range(44)]; S = [f"H{i}" for i in range(70)]
    R = {z["k"]: z for z in okul.calis(piyasa(True), g, S)["yontem"]}; assert R["orb"]["izin"] and R["orb"]["son"]["net"] > .5, R["orb"]
    assert not any(z["izin"] for z in okul.calis(piyasa(False), g, S)["yontem"])


@test("güç sepeti: geleceğe bakmaz, ışık kırmızıyken nakitte kalır, güçlüyü seçer, bölünmede sahte kâr yazmaz; yönetici az işlemle kanıt demez")
def _(B):
    sys.path.insert(0, KOK)
    import numpy as np
    import guc_motor as G
    import guc_sepeti as P
    import yonetici as Y
    r = np.random.default_rng(3); T, N = 330, 60; gun, d = [], datetime(2025, 1, 6)
    while len(gun) < T:
        if d.weekday() < 5: gun.append(str(d.date()))
        d += timedelta(days=1)
    x = r.normal(0, .012, (T, N)); x[:, :10] += .004; x[250:] -= .012; C = 20 * np.exp(np.cumsum(x, 0)); O = np.vstack([C[:1], C[:-1]]) * (1 + r.normal(0, .002, (T, N))); H, L, V = np.maximum(O, C) * 1.004, np.minimum(O, C) * .996, np.full((T, N), 5e6)
    xu = 1e4 * np.exp(np.cumsum(x[:, 10:].mean(1)))
    def oyna(C_, O_=O, k=T):
        D = G.hazirla(O_[:k], np.maximum(H, C_)[:k], np.minimum(L, C_)[:k], C_[:k].copy(), V[:k], xu[:k], gun[:k], k < T); s_ = G.puan(D); return D, s_, G.oyna(D, s_, D["gen"] > .5, 140)
    D, s_, R = oyna(C); E = R[0]; assert np.nanargmax(s_[240]) < 10 and np.mean(np.argsort(-np.nan_to_num(s_[240], nan=-9))[:8] < 10) >= .8, "güçlüler seçilmeli"
    E2 = oyna(C, k=231)[2][0]; assert np.allclose(E[140:230], E2[140:230]), "gelecek veri geçmişi değiştirmemeli"
    assert D["gen"][-1] < .3 and R[2].sum() == 0 and abs(E[-1] - E[-20]) < 1e-9, "zayıf piyasada nakit"; assert E[245] > 1.05
    C3, O3 = C.copy(), O.copy(); C3[200:, 0] /= 5; O3[200:, 0] /= 5; E3 = oyna(C3, O3)[2][0]; assert abs(E3[201] / E3[198] - 1) < .06, "bölünme"
    esit([P.hafta_sonu_mu(g) for g in ("2026-12-24", "2026-12-25", "2026-12-31")], [False, True, True], "yılbaşı tatili haftanın sonu")
    esit([Y.karar(v, rs, g)[0] for v, rs, g in (([5.0] * 10, [-1.0, 1.0] * 20, 40), ([2.0, 1.0, 3.0] * 15, [-1.0, 1.0] * 20, 40), ([2.0, 1.0, 3.0] * 15, [-1.0, 1.0] * 20, 5), ([-4.0, -3.0] * 20, [-1.0, 1.0] * 20, 40), ([9.0] * 20 + [-1.0] * 20, [-1.0, 1.0] * 20, 40))],
         ["olculuyor", "kanitli", "olculuyor", "durdur", "olculuyor"], "karar")
    for g in GENLER:
        s = ac(B, gen=g).hazir(); s.bekle("!!GS && !!YN", 6); s.sekme("yonetim"); s.bekle("document.querySelector('#yn')?.innerText.includes('Robotların karnesi')", 6); t = s.metin("#karne"); J = json.load(open(os.path.join(DOCS, "guc_sepeti.json"), encoding="utf-8"))
        assert {"yesil": "YEŞİL", "sari": "SARI", "kirmizi": "KIRMIZI"}[J["isik"]["renk"]] in t and J["aday"][0]["s"] in t and "Rastgele" in t.replace("rastgele", "Rastgele"), t[:300]; temiz(s, "yönetim")
        s.p.evaluate("document.querySelector('#yn').scrollIntoView()"); cek(s.p, f"y{g}", "#yn"); s.p.locator("#yn").screenshot(path=f"{os.environ['EKRAN']}/Y{g}.png") if os.environ.get("EKRAN") else None; s.kapat()


@test("alım öncesi kontrol: %1 risk lotu, uyarılar, tek dokunuşla lot; düşüş freni tepe / açılma / kapanma")
def _(B):
    for g in GENLER:
        s = ac(B, gen=g).hazir(); p = s.p; s.bekle("!!GS", 6); y = p.evaluate("DATA.stocks.find(z=>z.p>5&&z.p<100&&z.atrp&&GS.sira[z.s]!=null&&!['SANFM','OZYSR'].includes(z.s)).s")
        top = p.evaluate("portfoyDeger().toplam"); p.evaluate("t=>localStorage.setItem('bist_zirve',JSON.stringify({v:t,c:null,a:false}))", top)
        k = p.evaluate("y=>{GS.isik.renk='kirmizi';GS.sira[y]=20;window.ANLIK_F=Object.assign({},window.ANLIK_F,{[y]:[10,8.2,1]});const k=alimKontrol(y,10,1500,null);return k}", y)
        assert abs(k["en"] * (10 - k["stop"]) - top * .01) <= 10 - k["stop"] and .85 <= k["stop"] / 10 < .99, k; esit(len(k["uyari"]), 3); assert "alt yarıda" in k["uyari"][1] and "2 hisselik" in k["uyari"][2] and "3 hissen" in k["uyari"][2], k["uyari"]
        k = p.evaluate("y=>{GS.isik.renk='yesil';GS.sira[y]=95;return alimKontrol(y,10,100,null)}", y); esit(k["uyari"], [], "her şey yolundaysa uyarı yok")
        f = lambda t, ek=0: p.evaluate("([t,ek])=>{const R=Date.now;Date.now=()=>R()+ek;try{return frenDurum(t)}finally{Date.now=R}}", [t, ek]); p.evaluate("localStorage.setItem('bist_zirve',JSON.stringify({v:60000,c:null,a:false}))")
        assert not f(56000)["aktif"] and f(53900)["aktif"] and f(56000)["aktif"] and not f(57100)["aktif"], "10'da açılır, 5'te kapanır"; esit(f(90000)["tepe"], 60000, "anlık hata tepe yapmaz"); f(61000); esit(f(62000, 7e5)["tepe"], 61000)
        p.evaluate("localStorage.setItem('bist_zirve',JSON.stringify({v:portfoyDeger().toplam*1.2,c:null,a:false}))"); k2 = p.evaluate("y=>alimKontrol(y,10,100,null)", y); assert abs(k2["oran"] - .5) < 1e-9 and "yarım lot" in k2["uyari"][0]
        p.evaluate("y=>{SV.canli.veri.hisseler=SV.canli.veri.hisseler.filter(z=>z.sym!==y);GS.isik.renk='kirmizi';gecisAc(null,0,0,y)}", y); p.wait_for_selector("#gcKontrol", state="attached", timeout=6000); p.fill("#gcYp", "10,00"); p.fill("#gcYl", "5000"); s.bekle("document.querySelector('#gcKontrol').innerText.includes('riskle en çok')", 4)
        temiz(s, "kontrol"); p.locator("#gcModal .gk").screenshot(path=f"{os.environ['EKRAN']}/g{g}.png") if os.environ.get("EKRAN") else None
        p.evaluate("document.querySelector('#gcRisk').click()"); assert int(p.input_value("#gcYl")) < 200 and p.locator("#gcRisk").count() == 0; assert "Fren açık" in p.evaluate("pslYorumlar(pslDurum()).map(y=>y.m.join(' ')).join(' ')"); s.kapat()


@test("BofA izi: liste okunur, işaret koyar, akşam puanlar, sonraki günleri izler; sekme boş ve dolu, telefonda taşmaz")
def _(B):
    sys.path.insert(0, KOK)
    import bofa_ajan as F
    tb = lambda bas, r: f"<h2>x</h2><table class='q'><tr><th>Hisse</th><th>{bas}</th></tr>" + "".join(f"<tr><td>{a}</td><td>{b}</td></tr>" for a, b in r) + "</table>"
    xml = "<item><link>https://a/bofa-24-aralik-2026-alim/</link><content:encoded><![CDATA[" + tb("Net alım", [("ASELS", "404,5 milyon TL"), ("KTLEV", "1,2 milyar TL"), ("YOKYK", "9 milyon TL"), ("AKBNK", "+95,8")]) + tb("Net satış (milyon TL)", [("ISCTR", "-377,8"), ("TUPRS", "344,1 milyon TL"), ("KCHOL", "309,4")]) + "]]></content:encoded></item><item><link>https://a/fed-bofa/</link><content:encoded>yok</content:encoded></item>"
    sem = {"ASELS", "KTLEV", "AKBNK", "ISCTR", "TUPRS", "KCHOL"}; L = F.ayikla(xml, sem); esit(L, {"2026-12-24": {"al": {"ASELS": 404.5, "KTLEV": 1200.0, "AKBNK": 95.8}, "sat": {"ISCTR": 377.8, "TUPRS": 344.1, "KCHOL": 309.4}}})
    A = F.Ajan(); E = A.M["evren"]; U = {"bilgi": {s: [96000, 11] for s in E}, "pay": [(i + 1) / 96 for i in range(96)]}
    mum, g = {"XU100": [[i, 100, 100, 100, 100, 0] for i in range(30)]}, {"XU100": {"c": 100.0, "o": 100.0, "chg": 0.0}}
    for j, s in enumerate(E):
        yuk = s == "ASELS"; mum[s] = [[i, 10 + i * .02 * yuk, 10 + (i + 1) * .02 * yuk + .01, 10 + i * .02 * yuk - .01, 10 + (i + 1) * .02 * yuk + (0 if yuk else .005 * (-1) ** (i + j)), (i + 1) * (3000 if yuk else 1000)] for i in range(30)]; g[s] = {"c": mum[s][-1][4], "o": 10.0, "chg": (mum[s][-1][4] / 9.99 - 1) * 100}
    assert not A.bak(1, "2026-12-24", 5, mum, g, U, {}), "11:00'den önce puan yok"; assert A.bak(1, "2026-12-24", 29, mum, g, U, {}); esit(A.S["puan"][0][0], "ASELS"); esit([z["s"] for z in A.S["iz"]], ["ASELS"])
    n = [0]
    def istek(u): n[0] += 1; return xml
    assert not F.liste_al(A, "2026-12-24", 900, True, istek, sem) or n[0] == 1; A.S["bak"] = 0; A.S["liste"] = {}; A.S["kap"] = ["2026-12-24", {"ASELS": 11.0}]; assert F.liste_al(A, "2026-12-24", 1115, True, istek, sem); m = n[0]; assert not F.liste_al(A, "2026-12-24", 1200, True, istek, sem) and n[0] == m, "liste gelince durur"
    z = A.S["kayit"]; esit((len(z), z[0]["kim"], z[0]["k0"]), (1, "al", 11.0))
    for i in range(25, 29): A.sonraki(f"2026-12-{i}", {"ASELS": 11 + (i - 24) * .1}); A.sonraki(f"2026-12-{i}", {"ASELS": 99})
    esit((z[0]["k1"], z[0]["k3"]), (11.1, 11.3)); pk = json.loads(json.dumps(A.paket(5))); esit((pk["karne"]["al"], pk["karne"]["n"], pk["son"]), (1, 1, "2026-12-24")); assert F.Ajan(pk["durum"]).S["kayit"] == z

    class S2(Sunucu):
        bf = None
        def cevap(s, fn, a):
            r = super().cevap(fn, a)
            if fn == "bist_sunucu_oku" and s.bf: r["bofa"] = {"veri": s.bf, "guncel": "x"}
            return r
    pk["durum"].update(gun=BUGUN, iz=[{"s": "ASELS", "t": int(simdi()) - 900, "p": 10.6, "chg": 3, "y": 31, "n": [2, 3, 4]}, {"s": "SANFM", "t": int(simdi()) - 300, "p": 6.3, "chg": 3, "y": 22, "n": [0, 1, 2]}], puan=[["ASELS", 10.6, 3, 33, [2, 3, 4]]])
    for gen in GENLER:
        sv = S2(); s = ac(B, gen=gen, srv=sv).hazir(); s.sekme("bofa"); assert "ilk puan aynı akşam" in s.metin("#karne"); temiz(s, "boş"); sv.bf = pk; s.bekle("document.querySelector('#bf').innerText.includes('ASELS')", 12); t = s.metin("#karne")
        assert "%33" in t and "elinde" in t and "377,8" not in t and "378 mn" in t and "1 gün, 1 işaret" in t, t; temiz(s, "dolu"); cek(s.p, f"bf{gen}", "#bf"); s.kapat()


@test("Vur-Kaç iş parçacığı: eski kayıt okunmadan yazmaz, gecikmeli veride işlem yapmaz, durdurulunca biter")
def _(B):
    import threading
    sys.path.insert(0, KOK)
    import vurkac_robot as V
    V.MOTOR[0] = None; V.HAFIZA = os.path.join(tempfile.mkdtemp(), "h.pkl"); yazilan, okuma, gec, dur = [], [], [15], threading.Event()
    def oku():
        okuma.append(1)
        if len(okuma) == 1: raise OSError("bağlantı yok")
        return {"durum": dict(V.yeni_durum(), nakit=98765.0, n=7), "f": {}}
    class DT: weekday = staticmethod(lambda: 1); hour, minute = 11, 0; date = staticmethod(lambda: BUGUN)
    H = {"tum": {"A": {"c": 10.0, "chg": 1}}, "tum_t": time.time(), "q": {}, "t": 0}
    th = threading.Thread(target=V.dongu, args=(H, {}, {"stocks": [{"s": "A", "p": 10, "hacim": 500}]}, dur, oku, lambda v: yazilan.append(v) or True, lambda: DT, lambda: gec[0], lambda: (None, None)), daemon=True)
    th.start(); time.sleep(2); esit(yazilan, []); time.sleep(3); esit(yazilan, [], "gecikmeli veri")
    gec[0] = 0; time.sleep(2.5); assert yazilan and yazilan[0]["durum"]["nakit"] == 98765.0 and yazilan[0]["durum"]["n"] == 7
    dur.set(); th.join(3); assert not th.is_alive(); V.MOTOR[0] = None


@test("Vur-Kaç penceresi: boş hali, canlı akış, yeni alış/satış canlanır, telefonda taşmaz")
def _(B):
    V, M = vurkac_ornek()
    class S2(Sunucu):
        vk = None
        def cevap(s, fn, a):
            r = super().cevap(fn, a)
            if fn == "bist_sunucu_oku" and s.vk: r["vurkac"] = {"veri": dict(s.vk, t=simdi()), "guncel": "x"}
            return r
    for g in GENLER:
        s = ac(B, gen=g, srv=S2()).hazir(); p = s.p; s.sekme("vurkac"); assert "İlk seansını bekliyor" in s.metin("#vk"); temiz(s, "boş")
        pk = json.loads(json.dumps(M.paket(simdi()))); D = pk["durum"]; al = {"s": "THYAO", "k": "iz", "g": 340.0, "lot": 55, "t": int(simdi()) - 300, "st": 335.0, "hd": 352.0, "mx": 343, "mn": 339, "et": [], "iz": [[int(simdi()) - 300 + i * 10, 340 + i % 7 * .3] for i in range(30)]}
        D["acik"] = []; s.srv.vk = pk; s.bekle("document.querySelector('#vkDur').innerText.includes('CANLI') && document.querySelectorAll('#vkA>div').length>3", 8); temiz(s, "canlı")
        D["acik"] = [al]; D["nakit"] -= 18700; D["olay"] = D["olay"][-39:] + [{"id": D["no"] + 1, "t": int(simdi()), "tip": "al", "s": "THYAO", "p": 340.0, "lot": 55, "k": "iz", "st": 335.0, "hd": 352.0, "m": "deneme"}]; pk["f"] = {"THYAO": 343.0}
        s.bekle("document.querySelector('#vkYer .yer.dolu.ka') && document.querySelector('#vkA .yeni')?.innerText.includes('THYAO') && document.querySelector('#vkYer .yer').innerText.includes('+165')", 8); s.bekle("VK.pc.length>0", 3)
        D["acik"] = []; D["nakit"] += 18850; D["olay"] = D["olay"][-39:] + [{"id": D["no"] + 2, "t": int(simdi()), "tip": "sat", "s": "THYAO", "p": 343.0, "lot": 55, "k": "iz", "net": .7, "tl": 130, "neden": "hedef"}]
        s.bekle("!document.querySelector('#vkYer .dolu') && document.querySelector('#vkA .yeni')?.innerText.includes('+130 TL')", 8)
        s.sekme("trader"); p.wait_for_timeout(300); assert p.evaluate("!window.VK_RAF"), "sekme kapanınca çizim durur"
        temiz(s, "vur-kaç"); s.kapat()


def pazar(S=60, G=24, etki=True, seed=1):
    """Yapay piyasa: etki=True ise her sert hareketten önce hacim artar; düşüş öncesi üst fitil, yükseliş öncesi alt fitil uzar."""
    import numpy as np
    r=np.random.default_rng(seed); D={}; p=r.uniform(10,80,S); 
    for g in range(G):
        o=np.zeros((S,96,5)); q=p*(1+r.normal(0,.01,S)); yon=np.zeros(S); kal=np.zeros(S); xb=0
        ix=11000*np.cumprod(1+r.normal(0,.0003,96)); vol=np.exp(r.normal(0,.4,(S,96)))*2e5
        hz=np.zeros(S,int)
        for i in range(96):
            # önce hacim patlar (3 mum), sonra %70 yukarı / üst fitil+hacim → aşağı
            yeni=(r.random(S)<.004)&(hz==0)&(kal==0); hz[yeni]=4; yn=np.where(r.random(S)<.5,1,-1); yon=np.where(yeni,yn,yon)
            on=hz>1
            vol[on,i]*=6 if etki else 1
            kal[hz==1]=4; hz=np.maximum(0,hz-1)
            x=r.normal(0,.0018,S)+np.where(kal>0,yon*.011,0); kal=np.maximum(0,kal-1)
            c=q*(1+x); u=np.abs(r.normal(0,.0008,S)); u=np.where(on&(yon<0)&etki,.005,u); d=np.abs(r.normal(0,.0008,S)); d=np.where(on&(yon>0)&etki,.005,d)
            o[:,i]=np.stack([q,np.maximum(q,c)*(1+u),np.minimum(q,c)*(1-d),c,vol[:,i]],1); q=c
        p=q; D[f"2026-11-{g+1:02d}"]={**{f"H{j}":o[j] for j in range(S)},"XU100":np.stack([ix,ix,ix,ix,ix*0],1)}
    return D


@test("Hareket kaydı: ekilen örüntüyü bulur, örüntüsüz piyasada yön uydurmaz, geleceğe bakmaz; canlı puan arşivle aynı")
def _(B):
    import numpy as np
    sys.path.insert(0, KOK)
    import hareket as H
    import vurkac_robot as V
    D = pazar(); R = H.analiz(D); json.loads(json.dumps(R)); T = {z["k"]: z for z in R["tekil"]}
    assert T["fitil"]["yon"] < .1 and T["hac15"]["yuk"]["auc"] > .85 and R["sinama"]["auc_yon"] > .9 and R["sinama"]["al"]["net"] > 1, R["sinama"]
    assert abs({z["k"]: z for z in H.analiz(pazar(etki=False))["tekil"]}["fitil"]["yon"] - .5) < .06
    son = sorted(D)[-1]; a = H.ornekle(D); E = copy.deepcopy(D)
    for k in E[son]: E[son][k][50:, :4] *= 1.5
    b = H.ornekle(E); m = [(z[4] == len(D) - 1) & (z[5][:, 1] < 44) for z in (a, b)]; su = [j for j, k in enumerate(H.KEYS) if k != "hac"]          # hac: gün içi hacim profili bütün günlerin ortalaması (mevsimsellik)
    assert np.allclose(a[0][m[0]][:, su], b[0][m[1]][:, su], equal_nan=True, atol=1e-3), "gelecek sızıyor"
    R = H.analiz({k: D[k] for k in sorted(D)[:-1]}); H.analiz(D); sira = H.SIRA[len(D) - 1]; M = V.Motor(); M.H = R; M.gun_basla("x"); G = D[son]; onc = {s: D[sorted(D)[-2]][s][-1, 3] for s in G}; fark = []
    for i in range(60):
        for s, Q in G.items():
            o, h, l, c, v = Q[i]
            for p in ((o, l, h, c) if c >= o else (o, h, l, c)):
                M.mumla(600 + i * 5, s, {"c": p, "chg": (p / onc[s] - 1) * 100, "o": Q[0, 0], "h": Q[:i + 1, 1].max(), "l": Q[:i + 1, 2].min(), "v": Q[:i + 1, 4].sum() if p == c else Q[:i, 4].sum() or 1})
        if i >= 8 and i % 7 == 0:
            P = M.oruntu(i + 1)
            fark += [abs(H.olasilik(R["model"], a[0][q:q + 1])[0][0] - P[sira[a[5][q, 0]]][0]) for q in np.where((a[4] == len(D) - 1) & (a[5][:, 1] == i))[0]]
    assert len(fark) > 200 and np.mean(fark) < .002, (len(fark), np.mean(fark))
    Sayfa.hr = R


@test("Hareket kaydı sekmesi: boş hali, dolu hali, canlı puanlar; Vur-Kaç'ta Örüntü yöntemi; telefonda taşmaz")
def _(B):
    V, M = vurkac_ornek()
    import hareket
    R = getattr(Sayfa, "hr", None) or hareket.analiz(pazar())
    class S2(Sunucu):
        def cevap(s, fn, a):
            r = super().cevap(fn, a)
            if fn == "bist_sunucu_oku": r["vurkac"] = {"veri": dict(json.loads(json.dumps(M.paket(1))), t=simdi(), tahmin=[["SANFM", 31.0, 4.0], ["THYAO", 3.0, 28.0]]), "guncel": "x"}
            return r
    for g in GENLER:
        for icerik in ({}, R):
            s = ac(B, gen=g, srv=S2()); s.cx.route("**/hareket.json*", partial(lambda i, r: r.fulfill(json=i), icerik)); s.p.reload(); s.hazir(); s.sekme("hareket"); t = s.metin("#karne")
            if icerik:
                assert "Yönü ne belli ediyor" in t and "Üst fitil" in t and "✅ Sınamada masrafı geçti" in t and "SANFM 💼" in t, t[:900]
            else:
                assert "İlk ölçüm bekleniyor" in t
            temiz(s, "hareket"); s.sekme("vurkac"); s.bekle("document.querySelector('#vkK').innerText.includes('Örüntü')", 5); temiz(s, "vk"); s.kapat()


@test("bot: sitenin kurduğu bağlantılar hisse_alarm.py'de doğru hisseye işlenir")
def _(B):
    kod = r'''
import json, os, sys
sys.path.insert(0, sys.argv[1]); os.chdir(sys.argv[1]); sys.dont_write_bytecode = True
import requests
def yasak(*a, **k): raise SystemExit("ağ isteği yapıldı")
requests.post = requests.get = requests.request = yasak
import hisse_alarm as H
H.say = lambda *a, **k: None; H.tg = lambda *a, **k: {}; H.quotes = lambda s: {}; H.portfoy_oneri = lambda *a, **k: ("",)
D = json.load(open("docs/data.json", encoding="utf-8")); g = str(H.now().date()); out = {}
for l in json.loads(sys.argv[2]):
    h = {"init": True, "islemler": [], "hisseler": [{"sym": "SANFM", "cost": 6.01, "stop": 5.75, "target": 6.85, "peak": 6.35, "date": g, "lot": 2200}, {"sym": "OZYSR", "cost": 16.1, "stop": 15.2, "target": 17.9, "peak": 16.9, "date": g, "lot": 880}]}
    os.environ["KOMUT"] = ("" if l[0] == "/" else "/start ") + l; H.handle_commands(h, D, {})
    out[l] = [[[z["sym"], z.get("lot"), z.get("stop_el"), z.get("hedef_el")] for z in h["hisseler"]], [[t["sym"], t["satis"], t["lot"]] for t in h["islemler"]]]
print("SONUC" + json.dumps(out))'''
    S, O = ["SANFM", 2200, None, None], ["OZYSR", 880, None, None]
    bek = {"stop_OZYSR_1590": [[S, ["OZYSR", 880, 15.9, None]], []], "stop_SANFM_600": [[["SANFM", 2200, 6.0, None], O], []], "hedef_OZYSR_1790": [[S, ["OZYSR", 880, None, 17.9]], []],
           "/stop 6,00": [[["SANFM", 2200, 6.0, None], O], []], "/hedef 7,10": [[["SANFM", 2200, None, 7.1], O], []], "stop_YOKTR_1590": [[S, O], []],
           "ds_SANFM_643_2200_1630": [[O], [["SANFM", 6.43, 2200]]], "dg_SANFM_643_2200_THYAO_34283_41_1630": [[O, ["THYAO", 41, None, None]], [["SANFM", 6.43, 2200]]],
           "isl_a_TOASO_29486_10_1630": [[S, O, ["TOASO", 10, None, None]], []], "isl_s_OZYSR_1690_100_1512": [[S, ["OZYSR", 780, None, None]], [["OZYSR", 16.9, 100]]],
           "hs_SANFM643_OZYSR1684_1630": [[], [["SANFM", 6.43, 2200], ["OZYSR", 16.84, 880]]], "yari_SANFM_690": [[["SANFM", 1100, None, None], O], [["SANFM", 6.9, 1100]]],
           "sat_SANFM_690": [[O], [["SANFM", 6.9, 2200]]], "ekle_THYAO_34000_5": [[S, O, ["THYAO", 5, None, None]], []]}
    env = {k: v for k, v in os.environ.items() if k not in ("TELEGRAM_TOKEN", "TELEGRAM_CHAT_ID", "SNAPSHOT_KEY", "TV_SESSION")}
    r = subprocess.run([sys.executable, "-c", kod, KOK, json.dumps(list(bek))], capture_output=True, text=True, env=env, timeout=120)
    assert "SONUC" in r.stdout, r.stderr[-500:]
    son = json.loads(r.stdout.split("SONUC")[1])
    for k, v in bek.items():
        esit(son[k], v, k)


def tazelik():
    """Bilgi: gerçek saate göre verinin yaşı (test sonucu sayılmaz; GitHub zamanlaması atlanınca buradan görülür)."""
    s = datetime.now(TZ)
    for f, saat in (("data.json", 30), ("gunici.json", 2), ("temel.json", 24 * 8), ("tavan_ajan.json", 30)):
        try:
            d = json.load(open(os.path.join(DOCS, f), encoding="utf-8")); z = datetime.fromisoformat(d.get("guncelleme") or d["zaman"])
            yas = (s - z).total_seconds() / 3600
            seans = s.weekday() < 5 and 11 <= s.hour < 18
            print(f"  veri {f}: {z:%d.%m %H:%M} ({yas:.0f} saat önce)" + ("  <-- ESKİ" if yas > saat and (f != "gunici.json" or seans) else ""))
        except Exception as e:
            print("  veri", f, repr(e)[:80])


def main():
    global ADRES, LWC
    arg = sys.argv[1:]
    ekran = arg.pop(arg.index("--ekran") + 1) if "--ekran" in arg else None
    suz = next((a for a in arg if a != "--ekran"), "").lower()
    LWC = kutuphane()

    class Sessiz(http.server.SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass
    sv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), partial(Sessiz, directory=DOCS))
    threading.Thread(target=sv.serve_forever, daemon=True).start()
    ADRES = f"http://127.0.0.1:{sv.server_port}"
    kalan = 0
    with sync_playwright() as pw:
        # tarayıcının dışarıya hiçbir bağlantısı yok (ölü vekil); yalnız 127.0.0.1
        B = pw.chromium.launch(executable_path=CHROME, args=["--proxy-server=127.0.0.1:9", "--disable-background-networking"])
        for i, (ad, f) in enumerate(TESTLER):
            if suz not in ad.lower():
                continue
            t0 = time.time()
            try:
                f(B); print(f"GEÇTİ  {ad} ({time.time() - t0:.0f} sn)", flush=True)
            except Exception as e:
                kalan += 1
                yer = [x.lineno for x in traceback.extract_tb(e.__traceback__) if x.filename == os.path.abspath(__file__)]
                print(f"KALDI  {ad}\n       satır {yer[-3:]}: {str(e)[:400]}", flush=True)
                if ekran and SON:
                    os.makedirs(ekran, exist_ok=True); SON[-1].p.screenshot(path=f"{ekran}/{i}.png")
            for s in SON:
                s.kapat()
            SON.clear()
        B.close()
    tazelik()
    print(f"\n{kalan} test kaldı" if kalan else "\nhepsi geçti")
    sys.exit(1 if kalan else 0)


if __name__ == "__main__":
    main()
