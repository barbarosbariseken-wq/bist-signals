"""Elimdeki hisse için Telegram alarmı + Telegram'dan hisse değiştirme. Her 5 dakikada bir çalışır.
1) Telegram komutlarını okur (sadece TELEGRAM_CHAT_ID'den gelenler):
   - ÇIK / KÂR AL mesajındaki düğmeler: "➡️ PGSUS" (o hisseye geçtim), "💵 Sattım" (nakitteyim)
   - /gec PGSUS [fiyat] · /sat · /maliyet PGSUS 164,10 · /durum · /yardim
   - sitedeki "Buna geçtim" düğmesi: /start gec_PGSUS_16790 (fiyat kuruş)
2) Tuttuğun hisse(ler)i hisse.enc dosyasında ŞİFRELİ saklar (SNAPSHOT_KEY). İlk çalışmada PORTFOY secret'ından başlar.
3) Gecikmeli canlı fiyatla (TradingView) kararı hesaplar (tut_karar.py, site paneliyle aynı kurallar) ve
   SADECE durum değişince yazar: 🟠 ÇIK.a yaklaşıyor · ⏳ ÇIK sınırı · 🚨 ÇIK · 💰 KÂR AL · ✅ tekrar TUT. Durum değişmeden tekrar yazmaz."""
import base64
import copy
import hashlib
import hmac
import json
import os
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import re
import shutil
import devre
import tarfile
import requests
from cryptography.fernet import Fernet, InvalidToken

from tut_karar import acik as KURAL_ACIK
from tut_karar import karar

TZ = ZoneInfo("Europe/Istanbul")
FILE = "hisse.enc"
STATE = "uyari_durum.json"
TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
CHAT = str(os.environ.get("TELEGRAM_CHAT_ID", "")).strip()
API = f"https://api.telegram.org/bot{TOKEN}/"
KEY = (os.environ.get("SNAPSHOT_KEY") or "").strip()
VERI_MODU = ""   # TradingView'ın bildirdiği: "streaming" = gerçek zamanlı, "delayed_streaming_900" = 15 dk gecikmeli
DELAY_MIN = int(os.environ.get("VERI_GECIKME_DK", "15"))   # ücretsiz veri ~15 dk gecikmeli; gerçek zamanlı veride 0
OPEN_MUTE_MIN = 30      # açılıştan sonraki ilk 30 dk: ÇIK yok, sadece ⚡ bilgi (sert kırılma hariç)
CONFIRM_CHECKS = 2      # (eski, sayım) — artık süreye bakılıyor:
CONFIRM_MIN = 10        # gün içi ÇIK: koşul 10 dk sürerse (dökme/iğneye kurban olmamak için); sert kırılmada beklemeden
IZLE_SN = 2             # sürekli izlemede kontrol aralığı (saniye): fiyat 2 sn'de bir
IZ = {}                 # hızlı düşüş takibi için son fiyatlar (sadece bellekte): {sym: [(t, fiyat), ...]}
MZ = {}                 # 🌅🌇 açılış/kapanış seansı teorik eşleşme takibi: {sym: {"evre", "tef", "ref", "stop", "taraf", "t0"}}
ACILIS = {}             # bugünün resmi açılış fiyatı (09:55 eşleşmesi): {sym: (gün, fiyat)}
ALT_N = 6               # Alternatifler'den canlı izlenecek hisse sayısı
XU_SON = None           # son BIST 100 fiyatı (ajan görüşü için)
LIVE_TIK = {}           # çizgi grafik için gerçek zamanlı fiyat izi: {sym: [[t, fiyat], ...]} (fiyat değişince ya da 30 sn'de bir)
LIVE_VOL = {}           # gerçek zamanlı 5 dk mum hacmi için: {sym: {mum_baş: o andaki günlük toplam hacim, "son": ...}}
MZ_REF = {}             # kapanış seansı referansı: 18:00'den önceki son sürekli işlem fiyatı
DEVRE = devre.Devre()   # ⚡ bütün hisselerin devre kesici kaydı (iki yön; devre.py)
DEVRE_KILIT = threading.Lock()
DK = {}                 # ⚡ devre kesici takibi (bellekte): {sym: {"yon", "t0", "ref", "tef", "msg"}}
PX = {}                 # son 20 dk fiyat/hacim: {sym: [(t, fiyat, hacim), ...]}
DK_ESIK = 4.6           # pay bazında devre kesici %5 (yukarı yön 1 Aralık 2026'dan beri); veri yuvarlaması için biraz altı
DK_DONMA = 60           # bu kadar saniye hiç işlem olmazsa (hacim değişmezse) işlem durmuş say
SINIR = set()           # ÇIK sınırında, 5 dk mum kapanışı beklenen hisseler (site aynı şeyi göstersin)
LIVE_BARS = {}          # canlı fiyattan kurulan 5 dk mumlar: {sym: {bucket_ts: [o, h, l, c]}}
SURE_GUN = 10          # bu kadar iş günü içinde hedef 1 gelmezse ÇIK (süre testinde en iyi)
SEVERE_PCT = 2.0        # stopun %2'den fazla altı (açılışta %4) ya da gün içi -%8: beklemeden ÇIK


def now():
    return datetime.now(TZ)


_TATIL = {"t": 0, "gun": set()}


def is_gunu():
    """Bugün borsa açık mı: hafta içi ve tatil.txt'te yazmıyor. Dosya yoksa/okunamazsa hafta içi her gün iş günü sayılır."""
    if now().weekday() >= 5:
        return False
    if time.time() - _TATIL["t"] > 600:
        try:
            with open("tatil.txt", encoding="utf-8") as f:
                gun = {s_[:10] for s_ in f if s_[:1].isdigit()}
        except Exception:
            gun = set()
        _TATIL.update(t=time.time(), gun=gun)
    return str(now().date()) not in _TATIL["gun"]


def fernet():
    if not KEY:
        raise SystemExit("SNAPSHOT_KEY yok")
    k = hashlib.pbkdf2_hmac("sha256", KEY.encode(), b"bist-hisse-alarm", 200_000)
    return Fernet(base64.urlsafe_b64encode(k))


def load_hold():
    if os.path.exists(FILE):
        try:
            with open(FILE, "rb") as f:
                return json.loads(fernet().decrypt(f.read()).decode())
        except InvalidToken:
            raise SystemExit("hisse.enc açılamadı (SNAPSHOT_KEY değişmiş olabilir)")
    # ilk çalışma: PORTFOY secret'ından başla
    from portfoy import parse_portfolio
    hs = [{"sym": h["sym"], "cost": h["cost"], "date": str(now().date()), "stop": h["stop"], "target": h.get("target")}
          for h in parse_portfolio(os.environ.get("PORTFOY", ""))]
    return {"hisseler": hs, "offset": 0}


def save_hold(d):
    with open(FILE, "wb") as f:
        f.write(fernet().encrypt(json.dumps(d, ensure_ascii=False).encode()))


def hk(*parts):
    return hmac.new((KEY or "bist").encode(), "|".join(parts).encode(), hashlib.sha256).hexdigest()[:20]


def load_json(p, default):
    try:
        with open(p, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def tg(method, **payload):
    try:
        r = requests.post(API + method, json=payload, timeout=30)
        return r.json()
    except Exception as e:
        print("telegram hatası:", type(e).__name__)      # hata metninde adres (token) var: yazma
        return {}


def say(text, buttons=None):
    p = {"chat_id": CHAT, "text": text}
    if buttons:
        p["reply_markup"] = {"inline_keyboard": buttons}
    tg("sendMessage", **p)


HIZLI_ACIK = False
_HIZLI = {"t": 0, "q": {}, "acele": threading.Event()}        # hızlı fiyat döngüsünün son verisi (aynı fiyatı TradingView'e iki kez sormamak için)


_ISTENEN = {}     # sembol → son istenme zamanı: hızlı döngü bunları da çeker (TradingView'e TEK kapıdan, saniyede ~1 istek)


def quotes(syms):
    """Hızlı döngü çalışıyorsa TradingView'e ayrıca SORMAZ: onun 5 sn'den taze verisini kullanır, eksik sembolleri
    bir sonraki tura ekletir (çok sık istek kaynağın bizi yavaşlatmasına yol açıyordu). Hızlı döngü yoksa/durduysa doğrudan sorar."""
    if not syms:
        return {}
    t_ = time.time()
    for s_ in syms:
        _ISTENEN[s_] = t_
    if HIZLI_ACIK and t_ - (_HIZLI.get("nabiz") or 0) < 15:
        if t_ - _HIZLI["t"] > 15:            # hızlı döngü ayakta ama veri alamıyor: üstüne bir istek daha bindirme
            return {s_: dict(_HIZLI["q"][s_]) for s_ in syms if s_ in _HIZLI["q"]} if t_ - _HIZLI["t"] < 120 else {}
        for _ in range(6):                   # eksik varsa bir sonraki turu bekle (≤3 sn)
            if all(s_ in _HIZLI["q"] for s_ in syms):
                break
            time.sleep(0.5)
        return {s_: dict(_HIZLI["q"][s_]) for s_ in syms if s_ in _HIZLI["q"]}
    return quotes_tv(syms)


def quotes_tv(syms, timeout=20, mod_guncelle=True):
    """TradingView'dan son fiyatlar (BIST için ~15 dk gecikmeli): {sym: {c, chg, h, l}}"""
    global DELAY_MIN, VERI_MODU
    if not syms:
        return {}
    try:
        # TV_SESSION (GitHub secret): TradingView hesabının oturum çerezi; BIST gerçek zamanlı paketi varsa fiyat gecikmesiz gelir.
        # Gerçek zamanlı veri yalnız Telegram'a ve şifreli Supabase'e gider, herkese açık dosyalara yazılmaz.
        sess = os.environ.get("TV_SESSION", "").strip()
        hdr = {"Origin": "https://www.tradingview.com", "Referer": "https://www.tradingview.com/"}
        if sess:
            hdr["Cookie"] = f"sessionid={sess}"
        r = requests.post("https://scanner.tradingview.com/turkey/scan", timeout=timeout, headers=hdr, json={
            "symbols": {"tickers": ["BIST:" + s for s in syms]}, "columns": ["name", "close", "change", "high", "low", "open", "update_mode", "volume"]})
        if r.status_code != 200:
            _HIZLI["son_hata"] = f"HTTP {r.status_code}"
            return {}
        out, modlar = {}, []
        for it in r.json().get("data", []):
            d = it["d"]
            mod = str(d[6] if len(d) > 6 else "")
            if mod:
                modlar.append(mod)
        # gecikme durumu: listedeki TEK bir gecikmeli kâğıt (endeks, varant, sığ hisse) tüm sistemi "gecikmeli" sanmasın
        if mod_guncelle and modlar:
            VERI_MODU = "streaming" if "streaming" in modlar else modlar[-1]
            DELAY_MIN = 0 if VERI_MODU == "streaming" else int(os.environ.get("VERI_GECIKME_DK", "15"))
        for it in r.json().get("data", []):
            d = it["d"]
            if d[1]:
                out[d[0]] = {"c": float(d[1]), "chg": float(d[2] or 0), "h": float(d[3] or d[1]), "l": float(d[4] or d[1]),
                             "o": float(d[5]) if len(d) > 5 and d[5] else None, "v": float(d[7]) if len(d) > 7 and d[7] else None}
        return out
    except Exception as e:
        _HIZLI["son_hata"] = type(e).__name__
        print("fiyat alınamadı:", repr(e)[:200])
        return {}


def num(x):
    try:
        return float(str(x).replace(",", "."))
    except ValueError:
        return None


def maliyet_duzelt(h, c, by):
    """Yanlış girilen alış maliyetini düzeltir: satış kaydı açılmaz, lot ve tarih aynı kalır; stop ve hedef yeni maliyete göre yeniden kurulur."""
    eski, c = h.get("cost"), round(c, 4)
    st, hd = plan_for(by.get(h["sym"]), c)
    if eski and (h.get("stop") or 0) >= eski:      # yarısı satılınca stop girişe çekilmişti: yeni girişte kalsın
        st = c
    if (h.get("peak") or 0) <= (eski or 0):        # zirve, hiç görülmemiş yanlış alış fiyatıydı
        h["peak"] = c
    h["cost"], h["stop"], h["target"], h["peak"] = c, st, hd, max(h.get("peak") or c, c)
    f = lambda v: f"{v:.4f}".rstrip("0").ljust(len(f"{v:.2f}"), "0").replace(".", ",")
    say(f"✅ {h['sym']} maliyeti düzeltildi: {f(eski) if eski else '-'} → {f(c)}. Tarih aynı, satış kaydı açılmadı.\n"
        f"🛑 stop {f(round(stop0(h), 2))} · 🎯 hedef {f(hd)}")


def fiyat_supheli(sym, fiyat, by, parts):
    """Girilen işlem fiyatı şu anki fiyattan %25'ten fazla uzaksa (virgül/sıfır hatası; günlük sınır ±%10) kaydetme, sor.
    Eski bir alışsa komutun sonuna "eminim" yazılır."""
    p = cur_price(sym, by)
    if not fiyat or not p or "eminim" in [str(z).lower() for z in parts] or abs(fiyat / p - 1) <= 0.25:
        return False
    say(f"⚠️ {sym} için {fiyat:.2f} TL yazılmış, oysa fiyat şu an ≈ {p:.2f}. Yanlış olabilir diye KAYDETMEDİM.\n"
        f"Doğru fiyatla tekrar yaz. Fiyat gerçekten buysa komutun sonuna \"eminim\" ekle: {' '.join(str(z) for z in parts)} eminim")
    return True


def plan_for(s, cost):
    atrp = (s or {}).get("atrp") or 4.0
    stop0 = min(cost * 0.97, max(cost * (1 - 2 * atrp / 100), cost * 0.90))
    return round(stop0, 2), round(cost + 2 * (cost - stop0), 2)


# ---------- komutlar ----------
def parse_date(x):
    """'16.12', '16.12.2026', '2026-12-16' -> '2026-12-16'"""
    x = x.strip()
    try:
        if "-" in x:
            return str(datetime.strptime(x, "%Y-%m-%d").date())
        p = x.split(".")
        y = int(p[2]) if len(p) > 2 and p[2] else now().year
        y = y + 2000 if y < 100 else y
        d = datetime(y, int(p[1]), int(p[0])).date()
        if d > now().date():
            d = d.replace(year=d.year - 1)
        return str(d)
    except Exception:
        return None


def lot_text(hold, price, stop):
    """Pozisyon büyüklüğü: sermayenin en fazla risk%'i stopta kaybedilecek şekilde (sermaye /sermaye ile girilir)."""
    cap, rp = hold.get("sermaye"), hold.get("risk", 1.0)
    if not cap or not price or not stop or stop >= price:
        return ""
    lot = int(min(cap * rp / 100 / (price - stop), cap / price))
    tl = lambda v: f"{v:,.0f}".replace(",", ".")
    return f" · {lot} lot (≈{tl(lot * price)} TL; stopta en fazla {tl(lot * (price - stop))} TL kayıp)"


def log_trade(hold, h, exit_price, nasil, lot=None):
    if not h or not exit_price or not h.get("cost"):
        return None
    t = {"sym": h["sym"], "alis": h["cost"], "alis_tarih": h.get("date"), "satis": round(exit_price, 4),
         "satis_tarih": str(now().date()), "net": round((exit_price / h["cost"] - 1) * 100 - 0.4, 2), "nasil": nasil,
         "lot": lot if lot is not None else h.get("lot")}
    nakit_hesap(hold)                                    # anapara kaydı yoksa satıştan ÖNCE kurulsun
    hold.setdefault("islemler", []).append(t)
    for e_ in hold["islemler"][:-200]:                   # listeden düşen eski işlemin kârı anaparaya geçer (nakit değişmez)
        hold["anapara"] += (e_.get("lot") or 0) * ((e_.get("satis") or 0) - (e_.get("alis") or 0))
    hold["islemler"] = hold["islemler"][-200:]
    satilan_ekle(hold, t["sym"], t["satis"], t["satis_tarih"])
    t["satis_saat"] = now().strftime("%H:%M")
    t["satis_durum"] = (_SON_DURUM.get(t["sym"]) or {}).get("seviye")
    t["alis_durum"] = h.get("alis_durum")
    t["alis_saat"] = h.get("saat")
    isaret_ekle(hold, t["sym"], "sat", t["satis"], t.get("lot"))
    return t


def nakit_hesap(hold):
    """💵 Hesaptaki nakit = anapara + kapanan işlemlerin kârı − elindekilerin alış tutarı. Al, sat, düzelt, geri al: hepsinde
    kendiliğinden doğru kalır (ayrı bir nakit sayacı tutulmaz). Komisyon düşülmez; /nakit 30466 ile gerçek tutara eşitlenir."""
    kar = lambda L: sum((t.get("lot") or 0) * (t["satis"] - t["alis"]) for t in L if t.get("alis") and t.get("satis"))
    T = hold.get("islemler", [])
    if hold.get("anapara") is None:
        # 22.12.2026 17:25: hesabın tamamı hissedeydi (SANFM 4.555 × 6,30 + OZYSR 1.758 × 17,30), nakit 0
        once = [t for t in T if (t.get("satis_tarih") or "") < "2026-12-22" or (t.get("satis_tarih") == "2026-12-22" and (t.get("satis_saat") or "") < "17:26")]
        hold["anapara"] = round(4555 * 6.30 + 1758 * 17.30 - kar(once), 2)
        KIRLI[0] = True
    return round(hold["anapara"] + kar(T) - sum((h.get("lot") or 0) * (h.get("cost") or 0) for h in hold.get("hisseler", [])), 2)


def satis_parasi(hold):
    """Sadece SATIŞLA değişen para: elindekiler alış fiyatından + satışlardan kalan (açık kâr/zarar sayılmaz). Takvim kutuları bununla dolar."""
    return round(nakit_hesap(hold) + sum((h.get("lot") or 0) * (h.get("cost") or 0) for h in hold.get("hisseler", [])), 2)


def isaret_ekle(hold, sym, tip, p, lot, saat=None):
    """Canlı grafikte gösterilecek alış/satış işareti (bugünün)."""
    if tip == "al":
        for h_ in hold.get("hisseler", []):
            if h_["sym"] == sym and not h_.get("alis_durum"):
                d_ = _SON_DURUM.get(sym) or {}
                h_["alis_durum"] = d_.get("alim") or d_.get("seviye") or "izlenmiyordu"
    hold.setdefault("isaret", []).append({"sym": sym, "tip": tip, "p": round(p, 4), "lot": lot, "gun": str(now().date()), "saat": saat or now().strftime("%H:%M")})
    hold["isaret"] = hold["isaret"][-60:]


BOT_ADI = "BistIstanbulSinyal_bot"
SATILAN_GUN = 10          # sattığın hisse kaç gün izlensin (yeniden alım fırsatı için)
_SATILAN = []             # alt_semboller'e eklenir: canlı fiyat + "bugün alır mıydım" görüşü hesaplanır


def satilan_ekle(hold, sym, fiyat, tarih):
    L = [z for z in hold.get("satilan", []) if z["sym"] != sym]
    L.append({"sym": sym, "fiyat": round(fiyat, 4), "tarih": tarih})
    hold["satilan"] = L[-8:]


def satilan_guncelle(hold):
    """Elde olmayan, son SATILAN_GUN içinde satılan hisseler (eski işlemlerden de doldurur)."""
    global _SATILAN
    if "satilan" not in hold:
        hold["satilan"] = []
        for t in hold.get("islemler", [])[-20:]:
            if t.get("satis_tarih"):
                satilan_ekle(hold, t["sym"], t["satis"], t["satis_tarih"])
    sinir = str((now() - timedelta(days=SATILAN_GUN * 7 // 5 + 1)).date())
    eldeki = {h["sym"] for h in hold.get("hisseler", [])}
    hold["satilan"] = [z for z in hold["satilan"] if z["tarih"] >= sinir and z["sym"] not in eldeki]
    _SATILAN = [z["sym"] for z in hold["satilan"]]


def takas_isle(hold, data, m):
    """🔐 Takas ajanı: Telegram'a gönderilen 'Takas Analizi' ekran görüntüsünü OCR ile okur (takas_ajan.py)."""
    import takas_ajan
    fid = (m["photo"][-1]["file_id"] if m.get("photo") else m["document"]["file_id"])
    fp = (tg("getFile", file_id=fid).get("result") or {}).get("file_path")
    if not fp:
        say("🔐 Görüntüyü indiremedim; tekrar gönderir misin?"); return
    yol = "/tmp/takas_" + fid[-10:] + ".jpg"
    open(yol, "wb").write(requests.get(f"https://api.telegram.org/file/bot{TOKEN}/{fp}", timeout=60).content)
    S = {x["s"] for x in (data or {}).get("stocks", [])}
    r = takas_ajan.oku(yol, S)
    x = next((z for z in (data or {}).get("stocks", []) if z["s"] == r.get("sym")), None)
    if r.get("ocr_ok"):
        T = hold.setdefault("takas", {})
        T[r["sym"]] = dict(r, gun=str(now().date()), p=(x or {}).get("p"))
        hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": str(now().date()), "sym": r["sym"], "tur": "takas",
                                                 "karar": "kilit" if r["kilit"] else "yogun" if (r.get("top5") or 0) >= 55 else "dagnik", "p": (x or {}).get("p")})
        KIRLI[0] = True
    say(takas_ajan.mesaj(r, x))


def handle_commands(hold, data, state):
    by = {s["s"]: s for s in data["stocks"]} if data else {}
    first = not hold.get("init")
    args = {"timeout": 0, "allowed_updates": ["message", "callback_query"]}
    if hold.get("offset"):
        args["offset"] = hold["offset"] + 1
    res = tg("getUpdates", **args)
    changed = False
    texts = [t.strip() for t in (os.environ.get("KOMUT") or "").split(";") if t.strip()]   # elle tetiklemeden (sadece repo sahibi)
    changed = changed or bool(texts)
    for up in res.get("result", []):
        hold["offset"] = up["update_id"]
        changed = True
        if first:                     # ilk çalışma: eski mesajları komut olarak işleme, sadece atla
            continue
        if "callback_query" in up:
            cq = up["callback_query"]
            chat = str(cq.get("message", {}).get("chat", {}).get("id"))
            tg("answerCallbackQuery", callback_query_id=cq["id"])
            if chat != CHAT:
                continue
            d = cq.get("data", "")
            if d == "sat":
                texts.append("/sat")
            elif d.startswith("gec:"):
                texts.append("/gec " + d[4:])
            elif d.startswith("ekle:"):                 # ekle:SYM:LOT
                _, sy, lt = (d.split(":") + ["", ""])[:3]
                texts.append(f"/ekle {sy} - {lt}")
            elif d.startswith("hepsi:"):                # hepsi:SYM.LOT,SYM.LOT
                for it in d[6:].split(","):
                    sy, _, lt = it.partition(".")
                    texts.append(f"/ekle {sy} - {lt}")
            elif d.startswith("sat:"):
                texts.append("/sat " + d[4:])
            elif d.startswith("yari:"):
                texts.append("/yari " + d[5:])
        else:
            m = up.get("message") or {}
            if str(m.get("chat", {}).get("id")) != CHAT:
                continue
            if m.get("photo") or (m.get("document") or {}).get("mime_type", "").startswith("image"):
                try:
                    takas_isle(hold, data, m)
                except Exception as e:
                    print("takas görüntüsü:", type(e).__name__)      # indirme adresinde token var: yazma
                    say("🔐 Takas görüntüsünü işlerken hata oldu; tekrar gönderir misin?")
                changed = True
                continue
            texts.append((m.get("text") or "").strip())
    # 🔁 siteden tek dokunuşla hisse değişimi: /start gecis_ESKİ_satışkuruş_YENİ_alışkuruş_lot → /sat + /gec + /lot
    _t2 = []
    for text in texts:
        if text.startswith("/start gecis_"):
            p_ = text.split("_")
            if len(p_) >= 6 and p_[2].isdigit() and p_[4].isdigit() and p_[5].isdigit():
                if any(h["sym"] == p_[1].upper() for h in hold["hisseler"]):
                    _t2.append(f"/sat {p_[1].upper()} {int(p_[2]) / 100}")
                _t2 += [f"/gec {p_[3].upper()} {int(p_[4]) / 100}", f"/lot {int(p_[5])}"]
                continue
        _t2.append(text)
    texts = _t2
    for text in texts:
        run_command(text, hold, data, state, by)
    if first:
        hold["init"] = True
        changed = True
    return changed


def cur_price(sym, by):
    q = quotes([sym]).get(sym)
    return q["c"] if q else (by.get(sym) or {}).get("p")


def run_command(text, hold, data, state, by):
    if text.startswith("/start dg_") or text.startswith("/start ds_"):   # siteden: dg_ESKI_satkurus_lot_YENI_aliskurus_lot_HHMM | ds_ESKI_satkurus_lot_HHMM
        p_ = text.split()[1].split("_")
        try:
            saat = p_[-1][:2] + ":" + p_[-1][2:4] if p_[-1].isdigit() and len(p_[-1]) == 4 else now().strftime("%H:%M")
            run_command(f"/islem s {p_[1]} {int(p_[2]) / 100} {p_[3]} {saat}", hold, data, state, by)
            if p_[0] == "dg" and len(p_) >= 8:
                run_command(f"/islem a {p_[4]} {int(p_[5]) / 100} {p_[6]} {saat}", hold, data, state, by)
        except Exception as e:
            say(f"❓ Geçiş okunamadı: {repr(e)[:80]}")
        return
    if text.startswith("/start hs_"):        # 🎯 hedef tamam → hepsini sattım: hs_SANFM629_NETGL1985_HHMM
        p_ = text.split()[1].split("_")[1:]
        saat = p_[-1][:2] + ":" + p_[-1][2:4] if p_ and p_[-1].isdigit() and len(p_[-1]) == 4 else now().strftime("%H:%M")
        for z in p_:
            h_ = next((h for h in list(hold["hisseler"]) if z.startswith(h["sym"]) and z[len(h["sym"]):].isdigit()), None)
            if h_:
                run_command(f"/islem s {h_['sym']} {int(z[len(h_['sym']):]) / 100} {h_.get('lot') or ''} {saat}".replace("  ", " "), hold, data, state, by)
        say("✅🏁 Bugün tamam: hepsi satıldı olarak işlendi. Bugün yeni alım uyarısı göndermiyorum; 17:50'den sonra kapanışa 2-3 dk kala yarına girilebilecek adayları yazarım.")
        hold["gun_kapali"] = str(now().date())
        return
    if text.startswith("/start gec_"):
        parts = text.split("_")
        text = f"/gec {parts[1]} {int(parts[2]) / 100 if len(parts) > 2 and parts[2].isdigit() else ''}"
    elif text.startswith("/start yari_") or text.startswith("/start sat_"):     # siteden: yari_SYM_kurus / sat_SYM_kurus
        parts = text.split("_")
        cmd0 = "/yari" if text.startswith("/start yari_") else "/sat"
        text = f"{cmd0} {parts[1]} {int(parts[2]) / 100 if len(parts) > 2 and parts[2].isdigit() else ''}".strip()
    elif text.startswith("/start satfix_"):                                     # siteden: satfix_SYM_kurus
        parts_ = text.split("_")
        text = f"/satduzelt {parts_[1]} {int(parts_[2]) / 100}" if len(parts_) > 2 and parts_[2].isdigit() else text
    elif text.startswith("/start hedef_") or text.startswith("/start stop_"):  # siteden: hedef_SYM_kurus / stop_SYM_kurus
        parts = text.split("_")
        cmd0 = "/hedef" if text.startswith("/start hedef_") else "/stop"
        text = f"{cmd0} {parts[1]} {int(parts[2]) / 100 if len(parts) > 2 and parts[2].isdigit() else ''}".strip()
    elif text.startswith("/start mal_"):                                        # siteden: mal_SYM_onbinde (64,1025 → 641025)
        parts = text.split("_")
        if len(parts) > 3 and parts[2].isdigit() and parts[3].isdigit():         # mal_SYM_onbinde_lot: hangisi değiştiyse o düzelir
            c_, l_ = int(parts[2]) / 10000, int(parts[3])
            h_ = next((h for h in hold["hisseler"] if h["sym"] == parts[1].upper()), None)
            if h_ and h_.get("lot") == l_ and abs((h_.get("cost") or 0) - c_) < 5e-5:
                say(f"✅ {h_['sym']} zaten {l_} lot, maliyet {c_:.2f}. Değişen bir şey yok.")
                return
            if h_ and abs((h_.get("cost") or 0) - c_) >= 5e-5:
                run_command(f"/maliyet {parts[1]} {c_}", hold, data, state, by)
                if abs((h_.get("cost") or 0) - c_) >= 5e-5:                      # maliyet şüpheli bulundu: lota da dokunma
                    return
            if h_ and h_.get("lot") == l_:
                return
            text = f"/lot {parts[1]} {l_}"
        else:
            text = f"/maliyet {parts[1]} {int(parts[2]) / 10000}" if len(parts) > 2 and parts[2].isdigit() else text
    elif text.startswith("/start hkb_"):                                        # siteden: 100 bin hedefinin başlangıç parası (TL)
        text = "/baslangic " + text.split("_")[1]
    elif text.startswith("/start nakit_"):                                      # siteden: nakit_kurus
        text = "/nakit " + (f"{int(text.split('_')[1]) / 100:.2f}".replace(".", ",") if text.split("_")[1].isdigit() else "")
    elif text.startswith("/start oneri_"):                                      # siteden: oneri_ID_e | oneri_ID_h
        _, id_, kr_ = (text.split("_") + ["", ""])[:3]
        say(muhendis_karar(id_, kr_ == "e"))
        return True
    elif text.startswith("/start satgeri_"):                                    # siteden: satgeri_SYM
        text = "/satgeri " + " ".join(z if i != 1 or not z.isdigit() else str(int(z) / 100) for i, z in enumerate(text.split("_")[1:3]))
    elif text.startswith("/start isl_"):                                        # grafikten: isl_a|s_SYM_kurus_lot_HHMM
        p_ = text.split("_")
        if len(p_) >= 6 and p_[3].isdigit():
            text = f"/islem {p_[1]} {p_[2]} {int(p_[3]) / 100} {p_[4]} {p_[5][:2]}:{p_[5][2:4]}"
    elif text.startswith("/start ekle_"):                                       # siteden: ekle_SYM_kurus_lot
        parts = text.split("_")
        text = f"/ekle {parts[1]} {int(parts[2]) / 100 if len(parts) > 2 and parts[2].isdigit() else '-'} {parts[3] if len(parts) > 3 else ''}".strip()
    parts = text.split()
    if not parts:
        return
    cmd = parts[0].lower().split("@")[0]
    if cmd == "/gec" and len(parts) >= 2:
        sym = parts[1].upper()
        price = num(parts[2]) if len(parts) > 2 else None
        if not price:
            price = cur_price(sym, by)
        if not price:
            say(f"❓ {sym} bulunamadı. Örnek: /gec PGSUS 167,90")
            return
        olds = hold["hisseler"]
        same = [h for h in olds if h["sym"] == sym]
        if same:                                  # aynı hisse: sadece maliyeti düzelt, işlem kaydı yok
            h = same[0]
            h["cost"] = round(price, 4)
            h["stop"], h["target"] = plan_for(by.get(sym), price)
            h["peak"] = max(h.get("peak") or price, price)
            say(f"✅ {sym} zaten izleniyor; maliyet {price:.2f} olarak güncellendi · başlangıç stopu {h['stop']:.2f} · hedef 1 {h['target']:.2f}"
                f"{lot_text(hold, price, h['stop'])}\nAlış tarihi farklıysa: /tarih 16.12")
            return
        kayit = []
        for h in olds:
            t = log_trade(hold, h, cur_price(h["sym"], by), "geçiş")
            if t:
                kayit.append(f"{t['sym']} %{t['net']:+.1f}")
        stop0, tgt = plan_for(by.get(sym), price)
        hold["hisseler"] = [{"sym": sym, "cost": round(price, 4), "date": str(now().date()), "stop": stop0, "target": tgt, "peak": round(price, 4)}]
        state.pop(hk(sym), None)
        isaret_ekle(hold, sym, "al", price, None)
        say(f"✅ Tamam, artık {sym} hissesini izliyorum" + (f" ({', '.join(kayit)} karnene işlendi)" if kayit else "") +
            f".\nMaliyet {price:.2f} · başlangıç stopu {stop0:.2f} · hedef 1 {tgt:.2f}{lot_text(hold, price, stop0)}\n"
            "Stop fiyat yükseldikçe yukarı taşınır. Maliyet farklıysa: /maliyet 167,50 · tarih farklıysa: /tarih 16.12")
    elif cmd == "/sat":
        args = parts[1:]
        target_sym = args[0].upper() if args and not num(args[0]) else None
        if target_sym:
            args = args[1:]
        sp = num(args[0]) if args else None
        if not target_sym and len(hold["hisseler"]) > 1:      # hangisi belli değilse hepsini satma, sor
            say("❓ Hangisini sattın? Dokun ya da yaz: /sat " + hold["hisseler"][0]["sym"] + " 6,40", [[{"text": f"💵 {h['sym']} sattım", "callback_data": f"sat:{h['sym']}"}] for h in hold["hisseler"]])
            return
        if target_sym and not any(h["sym"] == target_sym for h in hold["hisseler"]):
            say(f"❓ {target_sym} izlenen hisseler arasında yok. İzlenenler: {', '.join(h['sym'] for h in hold['hisseler']) or '-'}")
            return
        kayit = []
        sat = [h for h in hold["hisseler"] if not target_sym or h["sym"] == target_sym]
        for h in sat:
            t = log_trade(hold, h, sp or cur_price(h["sym"], by), "satış")
            if t:
                kayit.append(f"{t['sym']} {t['alis']:.2f} → {t['satis']:.2f} (%{t['net']:+.1f})")
        hold["hisseler"] = [h for h in hold["hisseler"] if h not in sat]
        kalan = ", ".join(h["sym"] for h in hold["hisseler"])
        say(f"💵 Tamam, satıldı olarak işaretlendi: {', '.join(kayit) or 'hisse'}. Karnene işlendi"
            f"{'' if sp else ' (satış fiyatı ~15 dk gecikmeli son fiyat; farklıysa /sat SEMBOL 6,40 yaz)'}. "
            + (f"İzlemeye devam: {kalan}." if kalan else "Şu an nakittesin. Portföy önerisi için: /portfoy"))
    elif cmd == "/yari":
        args = parts[1:]
        target_sym = args[0].upper() if args and not num(args[0]) else (hold["hisseler"][0]["sym"] if len(hold["hisseler"]) == 1 else None)
        if args and not num(args[0]):
            args = args[1:]
        h = next((x for x in hold["hisseler"] if x["sym"] == target_sym), None)
        if not h:
            say("❓ Hangi hissenin yarısını sattın? Örnek: /yari SANFM 6,80")
            return
        sp = (num(args[0]) if args else None) or cur_price(h["sym"], by)
        lot_s = (h.get("lot") or 0) // 2
        t = log_trade(hold, h, sp, "yarısı", lot=lot_s or None)
        if h.get("lot"):
            h["lot"] -= lot_s
        h["yarim"] = True
        h["stop"] = max(h.get("stop") or 0, h["cost"])          # planda: hedefte yarısını sat, stopu girişe çek
        nakit = lot_s * sp if lot_s else None
        tl = lambda v: f"{v:,.0f}".replace(",", ".")
        say(f"✂️ {h['sym']} yarısı satıldı olarak işaretlendi: {sp:.2f} TL (%{t['net']:+.1f})"
            + (f" · {lot_s} lot ≈ {tl(nakit)} TL nakit" if nakit else "") + f". Kalan {h.get('lot') or 'yarı'} lot izlenmeye devam ediyor; "
            f"stop en az maliyetine ({h['cost']:.2f}) çekildi, kalan kısım zararla kapanamaz.")
        if nakit:
            say(*portfoy_oneri(hold, data, by, n=3, butce=nakit, baslik="💡 Yarısından gelen paranla alabileceklerin"))
    elif cmd == "/ekle" and len(parts) >= 2:
        sym = parts[1].upper()
        price = num(parts[2]) if len(parts) > 2 and parts[2] != "-" else None
        lot = int(num(parts[3].replace(".", "")) or 0) if len(parts) > 3 else 0
        price = price or cur_price(sym, by)
        if not price:
            say(f"❓ {sym} bulunamadı. Örnek: /ekle PGSUS 167,90 100")
            return
        if fiyat_supheli(sym, price, by, parts):
            return
        ex = [h for h in hold["hisseler"] if h["sym"] == sym]
        if ex:                                   # aynı hisseye ekleme: ortalama maliyet
            h = ex[0]
            if lot and h.get("lot"):
                h["cost"] = round((h["cost"] * h["lot"] + price * lot) / (h["lot"] + lot), 4)
                h["lot"] += lot
            say(f"✅ {sym} güncellendi: ortalama maliyet {h['cost']:.2f}" + (f" · {h['lot']} lot" if h.get("lot") else ""))
            return
        stop0, tgt = plan_for(by.get(sym), price)
        hold["hisseler"].append({"sym": sym, "cost": round(price, 4), "date": str(now().date()), "stop": stop0,
                                 "target": tgt, "peak": round(price, 4), "lot": lot or None})
        state.pop(hk(sym), None)
        isaret_ekle(hold, sym, "al", price, lot or None)
        say(f"➕ {sym} portföye eklendi: maliyet {price:.2f}" + (f" · {lot} lot (≈{lot * price:,.0f} TL)".replace(",", ".") if lot else "")
            + f" · başlangıç stopu {stop0:.2f} · hedef 1 {tgt:.2f}. Stop fiyatla yukarı taşınacak. İzlenenler: "
            + ", ".join(h["sym"] for h in hold["hisseler"]))
    elif cmd == "/portfoy":
        say(*portfoy_oneri(hold, data, by))
    elif cmd == "/maliyet" and len(parts) >= 2 and hold["hisseler"]:      # /maliyet PGSUS 164,10 ya da /maliyet 64,10 (ilk hisse)
        h = hold["hisseler"][0] if num(parts[1]) is not None else next((h for h in hold["hisseler"] if h["sym"] == parts[1].upper()), None)
        c = num(parts[1]) if num(parts[1]) is not None else num(parts[2]) if len(parts) > 2 else None
        if not h:
            say(f"❓ {parts[1].upper()} elinde görünmüyor. Elindekiler: {', '.join(x['sym'] for x in hold['hisseler'])}")
        elif not c or c <= 0:
            say(f"❓ Fiyatı anlayamadım. Örnek: /maliyet {h['sym']} 64,10")
        elif not fiyat_supheli(h["sym"], c, by, parts):
            maliyet_duzelt(h, c, by)
    elif cmd == "/baslangic" and len(parts) >= 2:
        n_ = parts[1].replace(".", "")
        if n_.isdigit() and 100 <= int(n_) < 100000:
            hold["hk_bas"] = int(n_)
            say("✅ 100 bin hedefinin başlangıç paran kaydedildi (şifreli).")
        else:
            say("❓ Tutarı anlayamadım. Örnek: /baslangic 50000")
    elif cmd == "/tarih" and len(parts) >= 2 and hold["hisseler"]:
        d = parse_date(parts[1])
        if not d:
            say("❓ Tarih anlaşılamadı. Örnek: /tarih 16.12")
            return
        h = hold["hisseler"][0]
        h["date"] = d
        x = by.get(h["sym"]) or {}
        try:
            import numpy as _np
            k = int(_np.busday_count(d, (data or {}).get("referans_gun", d))) + 1
        except Exception:
            k = 1
        sp = (x.get("spark") or [])[-k:]
        h["peak"] = round(max([h.get("cost") or 0] + [v for v in sp if v]), 4)     # alıştan beri en yüksek kapanış
        h["target"] = h.get("target") or plan_for(x, h["cost"])[1]
        say(f"✅ {h['sym']} alış tarihi {d} oldu. Alıştan beri en yüksek kapanış {h['peak']:.2f} (stop buna göre). "
            f"Süre: {SURE_GUN} işlem günü bu tarihten sayılıyor.")
    elif cmd == "/lot" and len(parts) >= 2 and hold["hisseler"]:          # /lot PGSUS 450 ya da /lot 450 (ilk hisse)
        tek = parts[1].replace(".", "").isdigit()
        h = hold["hisseler"][0] if tek else next((h for h in hold["hisseler"] if h["sym"] == parts[1].upper()), None)
        ham = (parts[1] if tek else parts[2] if len(parts) > 2 else "").replace(".", "")
        l = int(ham) if ham.isdigit() else 0
        if not h:
            say(f"❓ {parts[1].upper()} elinde görünmüyor. Elindekiler: {', '.join(x['sym'] for x in hold['hisseler'])}")
        elif l <= 0:
            say(f"❓ Lotu anlayamadım. Örnek: /lot {h['sym']} 450")
        else:
            eski, h["lot"] = h.get("lot"), l
            p = cur_price(h["sym"], by) or h["cost"]
            say((f"✅ {h['sym']} lotu düzeltildi: {eski or '-'} → {l}. Alış/satış kaydı açılmadı.\n"
                 f"Değer ≈ {l * p:,.0f} TL · kâr/zarar ≈ {l * (p - h['cost']):+,.0f} TL").replace(",", "."))
    elif cmd == "/satduzelt" and len(parts) >= 3:          # son satışın fiyatını düzelt: /satduzelt SANFM 6,15
        sym_, v = parts[1].upper(), num(parts[2])
        t = next((t for t in reversed(hold.get("islemler", [])) if t["sym"] == sym_), None)
        if t and v:
            eski = t["satis"]
            t["satis"] = round(v, 4)
            t["net"] = round((v / t["alis"] - 1) * 100 - 0.4, 2)
            satilan_ekle(hold, sym_, v, t.get("satis_tarih") or str(now().date()))
            say(f"✅ {sym_} satışı düzeltildi: {eski:.2f} → {v:.2f} (net %{t['net']:+.1f}). Karnen güncellendi.\n"
                f"🔁 {sym_}'i {SATILAN_GUN} işlem günü izliyorum: yeniden alım için koşullar oluşursa sitede ve burada haber veririm.")
        else:
            say(f"❓ {sym_} için kayıtlı satış bulamadım.")
    elif cmd in ("/sus", "/sesac"):
        g_ = str(now().date())
        hold["sus_gun"], hold["ses_gun"] = (g_, None) if cmd == "/sus" else (None, g_)
        el_ = ", ".join(h["sym"] for h in hold["hisseler"]) or "elinde hisse yok"
        say(f"🔕 Bugün sadece elindeki hisselerin uyarıları gelecek ({el_}): stop, ÇIK, hedef. Açmak için: /sesac" if cmd == "/sus" else "🔔 Yeni alım uyarıları bugün açık. Kapatmak için: /sus")
    elif cmd == "/nakit":
        v = num(parts[1].replace(".", "") if len(parts) > 1 and "," in parts[1] or len(parts) > 1 and re.match(r"^\d{1,3}(\.\d{3})+$", parts[1]) else parts[1]) if len(parts) > 1 else None
        eski = nakit_hesap(hold)
        if v is not None and v >= 0:
            hold["anapara"] = round(hold["anapara"] + v - eski, 2)
        tl = lambda z: f"{z:,.0f}".replace(",", ".")
        say(f"💵 Nakit {tl(v)} TL olarak kaydedildi (sistemin hesabı {tl(eski)} TL idi)." if v is not None and v >= 0 else f"💵 Nakit ≈ {tl(eski)} TL. Farklıysa: /nakit 30466")
    elif cmd == "/satgeri" and len(parts) >= 2:             # yanlış yazılan son satışı geri al
        sym_ = parts[1].upper()
        fy_ = num(parts[2]) if len(parts) > 2 else None                 # siteden gelen bağlantı satış fiyatını taşır: sadece o kayıt silinir
        i_ = next((i for i in range(len(hold.get("islemler", [])) - 1, -1, -1) if hold["islemler"][i]["sym"] == sym_ and (not fy_ or abs(hold["islemler"][i]["satis"] - fy_) < 0.006)), None)
        if (hold.get("satgeri_gun") or {}).get(sym_) == str(now().date()) and "tekrar" not in parts:      # düğmeye iki kez basıldıysa eski satışı da silme
            say(f"ℹ️ {sym_} satışı bugün zaten geri alındı; ikinci basışı saymadım. Bir satışı daha silmek istiyorsan: /satgeri {sym_} FİYAT tekrar"); return
        if i_ is None:
            say(f"❓ {sym_} için kayıtlı satış bulamadım."); return
        hold.setdefault("satgeri_gun", {})[sym_] = str(now().date())
        nakit_hesap(hold)
        t = hold["islemler"].pop(i_)
        h = next((h for h in hold["hisseler"] if h["sym"] == sym_), None)
        if h and h.get("lot") and t.get("lot") and (h["lot"] != t["lot"] or (h["cost"] == t["alis"] and h.get("date") == t.get("alis_tarih"))):
            h["cost"] = round((h["cost"] * h["lot"] + t["alis"] * t["lot"]) / (h["lot"] + t["lot"]), 4)      # kısmi satış: lotlar geri eklenir
            h["lot"] += t["lot"]
        else:                                                # tamamı satılmış yazılmış (sonra elle yeniden eklenmişse o kayıt eskisine döner)
            stop_, tgt = plan_for(by.get(sym_), t["alis"])
            yeni = {"sym": sym_, "cost": t["alis"], "date": t.get("alis_tarih") or str(now().date()), "saat": t.get("alis_saat"), "stop": stop_, "target": tgt,
                    "peak": max(t["alis"], (h or {}).get("peak") or 0), "lot": t.get("lot"), "alis_durum": t.get("alis_durum")}
            if h:
                yeni.update({k_: h[k_] for k_ in ("stop_el", "hedef_el", "zirve_canli") if h.get(k_)})
                j_ = next((j for j in range(len(hold.get("isaret", [])) - 1, -1, -1) if hold["isaret"][j]["sym"] == sym_ and hold["isaret"][j]["tip"] == "al"), None)
                if j_ is not None and hold["isaret"][j_]["saat"] >= (t.get("satis_saat") or ""):
                    hold["isaret"].pop(j_)
                hold["hisseler"][hold["hisseler"].index(h)] = yeni
            else:
                hold["hisseler"].append(yeni)
            h = yeni
        j_ = next((j for j in range(len(hold.get("isaret", [])) - 1, -1, -1) if hold["isaret"][j]["sym"] == sym_ and hold["isaret"][j]["tip"] == "sat"), None)
        if j_ is not None and hold["isaret"][j_]["gun"] == t.get("satis_tarih"):
            hold["isaret"].pop(j_)
        hold["satilan"] = [z for z in hold.get("satilan", []) if z["sym"] != sym_]
        hold.pop("gun_kapali", None)
        say(f"↩️ {sym_} satış kaydı silindi ({t['satis']:.2f}). Elinde: {h.get('lot') or '?'} lot, maliyet {h['cost']:.2f} · stop {h['stop']:.2f}. Nakit ≈ " + f"{nakit_hesap(hold):,.0f}".replace(",", ".") + " TL.")
    elif cmd == "/islem" and len(parts) >= 5:                # /islem a|s SYM fiyat lot [HH:MM] — grafikteki noktadan alış/satış
        tip, sym, fiyat = parts[1].lower(), parts[2].upper(), num(parts[3])
        lot = int(num(parts[4].replace(".", "")) or 0)
        saat = parts[5] if len(parts) > 5 and re.match(r"^\d\d:\d\d$", parts[5]) else now().strftime("%H:%M")
        if not fiyat or lot <= 0:
            say("❓ Fiyat ya da lot okunamadı."); return
        if fiyat_supheli(sym, fiyat, by, parts):
            return
        if tip == "s":
            h = next((h for h in hold["hisseler"] if h["sym"] == sym), None)
            if not h:
                say(f"❓ {sym} elinde görünmüyor."); return
            lot_s = min(lot, h.get("lot") or lot)
            t = log_trade(hold, h, fiyat, "satış", lot=lot_s)
            t["satis_saat"] = saat
            if h.get("lot") and lot_s < h["lot"]:
                h["lot"] -= lot_s
                kalan = f"Kalan {h['lot']} lot izlenmeye devam."
            else:
                hold["hisseler"] = [z for z in hold["hisseler"] if z is not h]
                kalan = "Hissenin tamamı satıldı; 10 işlem günü yeniden alım için izliyorum."
            hold["isaret"][-1]["saat"] = saat
            tlz = f"{lot_s * (fiyat - t['alis']):+,.0f}".replace(",", ".")
            say(f"🔴 {sym} {saat}'te {fiyat:.2f}'den {lot_s} lot SATIŞ kaydedildi (net %{t['net']:+.1f}, ≈ {tlz} TL). " + kalan
                + " Grafikte işaretlendi.")
        else:
            ex = next((h for h in hold["hisseler"] if h["sym"] == sym), None)
            if ex and ex.get("lot"):
                ex["cost"] = round((ex["cost"] * ex["lot"] + fiyat * lot) / (ex["lot"] + lot), 4)
                ex["lot"] += lot
                msg = f"ortalama maliyet {ex['cost']:.2f} · toplam {ex['lot']} lot"
            else:
                stop_, tgt = plan_for(by.get(sym), fiyat)
                hold["hisseler"].append({"sym": sym, "cost": round(fiyat, 4), "date": str(now().date()), "saat": saat, "stop": stop_,
                                         "target": tgt, "peak": round(fiyat, 4), "lot": lot})
                state.pop(hk(sym), None)
                msg = f"başlangıç stopu {stop_:.2f} · hedef {tgt:.2f} · stopta en fazla ≈ {lot * (fiyat - stop_):,.0f} TL kayıp".replace(",", ".")
            hold["satilan"] = [z for z in hold.get("satilan", []) if z["sym"] != sym]
            isaret_ekle(hold, sym, "al", fiyat, lot, saat)
            say(f"🟢 {sym} {saat}'te {fiyat:.2f}'den {lot} lot ALIŞ kaydedildi: {msg}. Grafikte işaretlendi.")
    elif cmd == "/gorus":
        hold_ref[0] = hold
        A = hold.get("gorus_analiz")
        say(gorus_ozet_metin(A) if A else f"🧪 Henüz sonuç yok: {len(hold.get('gorus_log', []))} görüş kaydedildi; ilk sonuçlar ertesi gün akşamı (18:00 sonrası) hesaplanır.")
    elif cmd == "/gunhedef" and len(parts) >= 2 and ("%" in parts[1] or (num(parts[1].replace("%", "")) or 0) <= 20):
        y = num(parts[1].replace("%", ""))
        if y and 0 < y <= 20:
            hold["gun_hedef_yuzde"] = y
            say(f"💵 Günlük hedef portföyünün %{y:g}'i (her gün güncel değerle hesaplanır). Gelince yazarım. Sabit TL'ye dönmek için: /gunhedef 2500")
    elif cmd == "/gunhedef" and len(parts) >= 2:
        v = num(parts[1].replace(".", ""))
        hold.pop("gun_hedef_yuzde", None)
        if v and v > 0:
            hold["gun_hedef"] = v
            say(f"💵 Günlük kazanç hedefi {v:,.0f} TL.".replace(",", ".") + " Bugünkü kâr buraya gelince yazarım (günde bir kez).")
    elif cmd in ("/hedef", "/stop") and len(parts) >= 2 and num(parts[1]) is None and not any(h["sym"] == parts[1].upper() for h in hold["hisseler"]):
        say(f"❓ {parts[1].upper()} elinde görünmüyor. İzlenenler: {', '.join(h['sym'] for h in hold['hisseler']) or '-'}")
    elif cmd == "/hedef" and hold["hisseler"]:                 # /hedef 7,10 (ilk hisse) ya da /hedef OZYSR 17,90
        h = next((h for h in hold["hisseler"] if len(parts) >= 2 and h["sym"] == parts[1].upper()), None)
        parts = parts if h is None else parts[:1] + parts[2:]
        h = h or hold["hisseler"][0]
        v = num(parts[1]) if len(parts) >= 2 else None
        h["hedef_el"] = v
        h.pop("hedef_el_haber", None)
        say(f"🎯 {h['sym']} satış hedefin {v:.2f} TL. Fiyat buraya gelince ANINDA yazarım (gün içinde, 2 sn'de bir bakıyorum)." if v
            else f"🎯 {h['sym']} satış hedefi kaldırıldı.")
    elif cmd == "/stop" and len(parts) >= 2 and hold["hisseler"]:      # /stop 5,90 (ilk hisse) ya da /stop OZYSR 15,90
        h = next((h for h in hold["hisseler"] if h["sym"] == parts[1].upper()), None) or hold["hisseler"][0]
        v = num(parts[-1])
        if v:
            eski = globals()["stop0"](h) or 0
            if v >= eski:
                h["stop_el"] = round(v, 4)
            yeni = globals()["stop0"](h)
            say(f"🛑 {h['sym']} stopu {yeni:.2f} TL" + (" (senin belirlediğin)" if v >= eski else f" — {v:.2f} mevcut stoptan ({eski:.2f}) aşağıda; stop aşağı inmez, {eski:.2f}'de kaldı")
                + f". Fiyat buraya inerse anında yazarım.{lot_text(hold, cur_price(h['sym'], by) or h['cost'], yeni)}")
    elif cmd == "/sermaye" and len(parts) >= 2:
        c = num(parts[1].replace(".", "").replace(" ", ""))
        if c and c > 0:
            hold["sermaye"] = c
            say(f"✅ Sermaye {c:,.0f} TL.".replace(",", ".") + f" Geçiş önerilerinde kaç lot alman gerektiğini yazacağım (stopta en fazla %{hold.get('risk', 1.0):g} kayıp). Riski değiştirmek için: /risk 1,5")
    elif cmd == "/risk" and len(parts) >= 2:
        r = num(parts[1])
        if r and 0.1 <= r <= 5:
            hold["risk"] = r
            say(f"✅ İşlem başına risk %{r:g}: stop çalışırsa sermayenin en fazla %{r:g}'i kaybedilecek şekilde lot hesaplanır.")
    elif cmd == "/karne":
        say(karne_text(hold))
    elif cmd == "/gecikme":
        say(gecikme_rapor(hold))
    elif cmd == "/veri":
        q = quotes(["THYAO"] + [h["sym"] for h in hold.get("hisseler", [])][:3])
        oturum = "var ✅" if os.environ.get("TV_SESSION", "").strip() else "yok ❌ (GitHub'da TV_SESSION secret'ı eklenmemiş)"
        if VERI_MODU == "streaming":
            dur = "⚡ GERÇEK ZAMANLI: fiyatlar gecikmesiz geliyor."
        elif VERI_MODU:
            dur = f"⏳ gecikmeli ({VERI_MODU}). Oturum çerezi eskimiş olabilir ya da hesapta BIST gerçek zamanlı paketi yok."
        else:
            dur = "TradingView yanıt vermedi."
        say(f"📡 Veri kaynağı: TradingView\nOturum çerezi: {oturum}\nDurum: {dur}\n"
            + "\n".join(f"{k}: {v['c']:.2f}" for k, v in q.items()))
    elif cmd == "/durum":
        say(status_text(hold, data) or "Şu an izlenen hisse yok. Yeni hisse: /gec SEMBOL")
    elif cmd in ("/yardim", "/yardım", "/start", "/help"):
        say("Komutlar:\n/gec PGSUS [fiyat] – o hisseye geçtim\n/sat [fiyat] – sattım, nakitteyim\n/maliyet PGSUS 164,10 – maliyetimi düzelt\n"
            "/tarih 16.12 – alış tarihimi düzelt\n/lot PGSUS 450 – lotumu düzelt\n/portfoy – önerilen hisselerle portföy\n/ekle PGSUS 167,9 100 – portföye hisse ekle\n/yari SANFM [fiyat] – yarısını sattım\n/sat PGSUS [fiyat] – tek hisseyi sat\n/sermaye 100000 – lot hesabı için\n/risk 1 – işlem başına risk %\n/nakit 30466 – hesabımdaki nakit\n/sus – bugün sadece elimdekiler yazsın (/sesac ile açılır)\n/satgeri SANFM – yanlış yazılan satışı geri al\n"
            "/durum – şu anki durum\n/veri – fiyat gerçek zamanlı mı?\n/karne – gerçek işlemlerim\n/gecikme – canlı veri bana ne kazandırırdı?")


def portfoy_oneri(hold, data, by, n=3, butce=None, baslik=None):
    """Geçiş adaylarından (⭐ sırasıyla) n hisselik portföy: stop çalışırsa sermayenin %risk'i, tek hisseye en fazla 1/n."""
    held = {h["sym"] for h in hold["hisseler"]}
    deger = sum((h.get("lot") or 0) * (cur_price(h["sym"], by) or h["cost"]) for h in hold["hisseler"])
    cap = butce or hold.get("sermaye") or deger
    if not cap:
        return ("📦 Portföy önerisi için önce paranı yaz: /sermaye 57000 (ya da elindeki hissenin lotunu: /lot 9130)",)
    rp = hold.get("risk", 1.0)
    e = ((data or {}).get("piyasa") or {}).get("endeks") or {}
    zayif = bool(e.get("sma50") and e.get("deger") and e["deger"] < e["sma50"])
    if zayif:
        rp = rp / 2                      # piyasa 50 günlük ortalamanın altında: testlerde listeler zayıfladı → yarım risk
    toplam = deger + (butce or 0) if butce else cap
    cands = [a for a in (data or {}).get("adaylar", []) if a["s"] not in held and a.get("stop") and a["stop"] < a["p"]][:n]
    if not cands:
        return ("📦 Şu an uygun aday yok.",)
    tl = lambda v: f"{v:,.0f}".replace(",", ".")
    lines = [f"{baslik} ({tl(cap)} TL, ⭐ sırasıyla; birini seç):" if baslik else f"📦 Önerilen portföy ({tl(cap)} TL, işlem başına risk %{rp:g}, ⭐ sırasıyla):"]
    btn, hepsi, top = [], [], 0
    for i, a in enumerate(cands, 1):
        if butce:   # bütçe: tek hisse, ama stopta toplam paranın en fazla %risk'i gitsin; artan nakitte kalır
            lot = int(min(cap / a["p"], toplam * rp / 100 / (a["p"] - a["stop"])))
        else:
            lot = int(min(cap * rp / 100 / (a["p"] - a["stop"]), cap / n / a["p"]))
        top += lot * a["p"]
        lines.append(f"{i}) {a['s']} {a['p']:.2f} TL · {lot} lot ≈ {tl(lot * a['p'])} TL · stop {a['stop']:.2f} · hedef {a['hedef']:.2f} · ⭐ {a.get('alinabilirlik', '-')}" + (f" · ÇIK riski %{a['cik_risk']}" if a.get("cik_risk") is not None else "") + f" · {', '.join(a.get('kaynak') or [])}")
        btn.append({"text": f"➕ {a['s']} aldım", "callback_data": f"ekle:{a['s']}:{lot}"})
        hepsi.append(f"{a['s']}.{lot}")
    lines.append("Aldığına bas; fiyatın farklıysa: /ekle SEMBOL fiyat lot" if butce else f"Toplam ≈ {tl(top)} TL. Aldıklarına bas; fiyatın farklıysa: /ekle SEMBOL fiyat lot")
    lines.append(f"📐 Lotlar risk sınırlı: stop çalışırsa toplam paranın en fazla %{rp:g}'i gider" + (" (piyasa zayıf: BIST 100 50 günlük ortalamanın altında, risk yarıya indirildi)" if zayif else "") + ".")
    lines.append("Her birinin stopu ayrı izlenir ve fiyatla yukarı taşınır. Yatırım tavsiyesi değildir.")
    kb = [btn[i:i + 3] for i in range(0, len(btn), 3)] + ([] if butce else [[{"text": "✅ Hepsini aldım", "callback_data": "hepsi:" + ",".join(hepsi)}]])
    return ("\n".join(lines), kb)


def karne_text(hold):
    tr = hold.get("islemler", [])
    if not tr:
        return "📒 Karnen boş: /gec ile hisse değiştirdiğinde ya da /sat ile sattığında işlemlerin buraya yazılır."
    n = [t["net"] for t in tr]
    lines = [f"📒 Gerçek karnen: {len(tr)} işlem · ortalama %{sum(n) / len(n):+.2f} · kazanan {sum(1 for x in n if x > 0)}/{len(n)} · toplam %{sum(n):+.1f} (masraf %0,4 düşülü)"]
    for t in tr[-8:][::-1]:
        lines.append(f"• {t['sym']}{' (yarısı)' if t.get('nasil') == 'yarısı' else ''} {t.get('alis_tarih') or '?'} → {t['satis_tarih']}: {t['alis']:.2f} → {t['satis']:.2f} (%{t['net']:+.1f})")
    lines.append("Robotla karşılaştırma sitede (📒 Karnen kartı).")
    return "\n".join(lines)


def status_text(hold, data):
    if not hold["hisseler"] or not data:
        return ""
    by = {s["s"]: s for s in data["stocks"]}
    q = quotes([h["sym"] for h in hold["hisseler"]])
    lines = []
    for h in hold["hisseler"]:
        s = copy.deepcopy(by.get(h["sym"]) or {})
        if not s or not h.get("cost"):
            continue
        if h["sym"] in q:
            s["p"], s["d1"] = q[h["sym"]]["c"], q[h["sym"]]["chg"]
        k = karar(s, h["cost"], stop0(h), data["ayar"]["risk_min"], days_held=bd_held(h), target=h.get("target"), peak=h.get("peak"),
                  acilis=(q.get(h["sym"]) or {}).get("o") or (s.get("o") if (data or {}).get("referans_gun", "") >= h.get("date", "") else None), peak_canli=h.get("zirve_canli"))
        lvl = {"cik": "🚨 ÇIK", "kar": "💰 KÂR AL", "dikkat": "⚠️ DİKKAT", "tut": "✅ TUT"}[k["seviye"]]
        if h.get("lot"):
            lines.append(f"💼 {h['lot']} lot · değer {h['lot'] * s['p']:,.0f} TL · kâr/zarar {h['lot'] * (s['p'] - h['cost']):+,.0f} TL".replace(",", "."))
        lines.append(f"{h['sym']} {s['p']:.2f} TL (gün %{s['d1']:+.1f}) · maliyete göre %{(s['p'] / h['cost'] - 1) * 100:+.1f}\n"
                     f"{lvl} · bugünkü stop {k['bugun_stop']:.2f}" + (" (açılışa göre)" if k.get("gunluk_stop") and k["gunluk_stop"] > k["stop"] else f" ({k['stop_neden']})")
                     + f" · kademeli stop {k['stop']:.2f} · hedef {h.get('target') or 0:.2f}")
    return "\n".join(lines)


# ---------- alarmlar ----------
def stop0(h):
    """Stop sadece yukarı gider: başlangıç stopu ile bugüne kadar ulaşılan en yüksek stopun (kilit) büyüğü."""
    return max(h.get("stop") or 0, h.get("stop_kilit") or 0, h.get("stop_el") or 0) or None


def bd_held(h):
    try:
        import numpy as _np
        return int(_np.busday_count(h.get("date") or str(now().date()), str(now().date())))
    except Exception:
        return None


def check_alerts(hold, data, state):
    try:
        satilan_guncelle(hold)
    except Exception as e:
        print("satılan listesi:", repr(e)[:120])
    if not hold["hisseler"] or not data:
        return False
    by = {s["s"]: s for s in data["stocks"]}
    _BY.update(by)
    held_ = [h["sym"] for h in hold["hisseler"]]
    ek_ = [a for a in alt_semboller(data) if a not in held_]
    q = quotes(held_ + ek_ + [r_ for r_ in robot_semboller() if r_ not in held_ and r_ not in ek_] + ["XU100"])   # Alternatifler de canlı izlenir (sadece mum/sıralama için)
    XU = q.pop("XU100", None)            # BIST 100: hisse tek başına mı düşüyor, piyasayla mı?
    for k_, v_ in q.items():
        SON_FIYAT[k_] = [v_.get("c"), v_.get("chg")]
    global XU_SON
    XU_SON = XU
    today = str(now().date())
    open_now = is_gunu() and 10 * 60 <= now().hour * 60 + now().minute <= 18 * 60 + 15
    EVRE, ASAMA = muzayede_evre()
    if open_now and DELAY_MIN == 0 and not EVRE and not HIZLI_ACIK:
        canli_mum(q)              # tek fiyat seanslarında teorik eşleşme fiyatı mum sayılmaz (hızlı döngü açıksa mumları o kurar)
    changed = False
    # ⚠️ gerçek zamanlı veri koptuysa (oturum çerezi süresi doldu ya da abonelik bitti) günde bir kez haber ver:
    # aksi halde sistem sessizce 15 dk gecikmeli çalışır ve hızlı stop/devre kesici uyarıları geç kalır
    if open_now and q and DELAY_MIN and state.get("veri_uyari") != today and now().hour * 60 + now().minute >= 10 * 60 + 5:
        state["veri_uyari"] = today
        changed = True
        neden = ("TV_SESSION secret'ı yok" if not os.environ.get("TV_SESSION", "").strip()
                 else "TradingView oturumu düşmüş ya da BIST gerçek zamanlı aboneliği bitmiş olabilir")
        say(f"⚠️ Veri şu an {DELAY_MIN} dk GECİKMELİ geliyor ({neden}). Stop ve devre kesici uyarıları geç kalabilir.\n"
                        "Düzeltmek için: TradingView'e gir → çıkış yap/giriş yap → yeni sessionid'yi GitHub'da TV_SESSION secret'ına koy. /veri ile kontrol et.")
    # 📵 fiyat hiç gelmiyorsa (kaynak yanıt vermiyor) günde bir kez haber ver: stop takibi o sırada kör
    son_ = max(_HIZLI["t"], _HIZLI.get("izle_bas") or 0)          # ilk veri hiç gelmediyse izlemenin başından say
    if (HIZLI_ACIK and is_gunu() and not EVRE and 10 * 60 + 5 <= now().hour * 60 + now().minute < 17 * 60 + 55
            and time.time() - son_ > 300 and state.get("fiyat_uyari") != today):
        state["fiyat_uyari"] = today
        changed = True
        say(f"📵 FİYAT GELMİYOR: {int((time.time() - son_) // 60)} dk'dır fiyat alamıyorum ({_HIZLI.get('son_hata') or 'boş yanıt'}). "
            "Bu sürede stopunu izleyemem; fiyatı aracı kurumundan takip et. Denemeye devam ediyorum.")
    # 📅 TradingView aboneliği (otomatik yenileme kapalı) bitmeden 7 gün ve 1 gün önce hatırlat
    try:
        bit = datetime.strptime(os.environ.get("TV_ABONE_BITIS", "2027-01-20"), "%Y-%m-%d").date()
        kalan = (bit - now().date()).days
        if kalan in (7, 1) and state.get("abone_uyari") != today and now().hour >= 9:
            state["abone_uyari"] = today
            changed = True
            say(f"📅 TradingView Essential + BIST gerçek zamanlı aboneliğin {kalan} gün sonra ({bit.strftime('%d.%m.%Y')}) bitiyor; otomatik yenileme kapalı.\n"
                "Yenilemezsen sistem 15 dk gecikmeli veriyle çalışmaya devam eder (uyarılar geç kalır). Yenilersen başka bir şey yapmana gerek yok.")
    except Exception as e:
        print("abonelik hatırlatma:", repr(e))
    for h in hold["hisseler"]:
        sym = h["sym"]
        base = by.get(sym)
        if not base:
            continue
        if not h.get("cost"):                      # maliyet bilinmiyorsa son kapanışı maliyet say
            h["cost"] = base["p"]
            h["stop"], h["target"] = plan_for(base, base["p"])
            changed = True
        if not h.get("target") or not h.get("stop"):           # PORTFOY'da boş bırakıldıysa planı hesapla
            st0, t0 = plan_for(base, h["cost"])
            h["stop"], h["target"] = h.get("stop") or st0, h.get("target") or t0
            changed = True
        s = copy.deepcopy(base)
        g = q.get(sym)
        live = bool(g) and (open_now or data.get("referans_gun", "") < today)
        if live:
            s["p"], s["d1"] = g["c"], g["chg"]
            s["canli"] = bool(open_now)                    # gün içi fiyat: stop zirvesine katılmaz (sadece kapanışlar)
            if g.get("h"):
                s["dh"] = g["h"]          # bugünün gün içi en yükseği (dirence değdi mi?)
            zc_ = max(g.get("h") or 0, g["c"]) if open_now else 0
            if zc_ and zc_ > (h.get("zirve_canli") or 0) + 1e-9:
                h["zirve_canli"] = round(zc_, 4)          # alıştan beri canlı en yüksek (büyük harekette stopu çeker)
                changed = True
        if h.get("date") == today and h.get("stop_kilit") and h["stop_kilit"] > (h.get("stop") or 0) + 1e-9:
            h["stop_kilit"] = None                         # alış günü kapanış yok: kilit olamaz (gün içi fiyatla kilitlenmiş hatalı kilit temizlenir)
            changed = True
        if h.get("peak") and data.get("referans_gun", "") >= h.get("date", ""):
            if base["p"] > h["peak"]:                      # zirveyi kapanışlarla güncelle (alıştan beri)
                h["peak"] = base["p"]
                changed = True
        # 🎯 kullanıcının satış hedefi: fiyat ilk kez buraya gelince anında haber (her hedef için bir kez)
        if live and h.get("hedef_el") and s["p"] >= h["hedef_el"] and h.get("hedef_el_haber") != h["hedef_el"]:
            h["hedef_el_haber"] = h["hedef_el"]
            changed = True
            say(f"🎯🎯 {sym} SATIŞ HEDEFİNE GELDİ: {s['p']:.2f} TL (hedefin {h['hedef_el']:.2f})\n"
                f"Maliyete göre %{(s['p'] / h['cost'] - 1) * 100:+.1f}" + (f" · ≈ {h['lot'] * (s['p'] - h['cost']):+,.0f} TL".replace(",", ".") if h.get("lot") else "")
                + "\nÇıkmak istiyorsan şimdi. Satınca: siteden 🔁 Değiştirdim ya da /sat", None)
        acilis = g.get("o") if (live and g) else (base.get("o") if data.get("referans_gun", "") >= h.get("date", "") else None)
        k = karar(s, h["cost"], stop0(h), data["ayar"]["risk_min"], days_held=bd_held(h), target=h.get("target"), peak=h.get("peak"), acilis=acilis, peak_canli=h.get("zirve_canli"))
        # 🔒 stop sadece yukarı: kademeli stop her kontrolde, bugünkü (açılışa göre) stop gün kapanınca kilitlenir
        kil = max(h.get("stop_kilit") or 0, k["stop"] if s["p"] > k["stop"] else 0, (k["bugun_stop"] if not (live and open_now) and s["p"] > k["bugun_stop"] else 0))
        if kil > (h.get("stop_kilit") or 0) + 1e-9:
            h["stop_kilit"] = round(kil, 4)
            changed = True
        # 🛑 canlı stop bildirimi: yeni aldığın hissede hemen; sonra stop her belirgin yükselişte (≥ %0,5, en sık 10 dk'da bir)
        try:
            ef = k.get("bugun_stop") or k["stop"]
            sb = h.get("stop_bildir") or {}
            if live and open_now and ef and ef < s["p"] and (not sb.get("f") or (ef >= sb["f"] * 1.005 and time.time() - sb.get("t", 0) >= 600)):
                neden_ = ("bugünkü seviye: açılış − günlük hareket payı" if k.get("gunluk_stop") and k["gunluk_stop"] > k["stop"] else k.get("stop_neden") or "")
                risk_tl = f" · stopta ≈ {h['lot'] * (s['p'] - ef):,.0f} TL risk".replace(",", ".") if h.get("lot") else ""
                if not sb.get("f"):
                    say(f"🛑 {sym} STOPUN: {ef:.2f} TL (şimdi {s['p']:.2f}, %{(ef / s['p'] - 1) * 100:.1f} aşağıda; maliyet {h['cost']:.2f}){risk_tl}\n"
                        f"Nasıl: {neden_}. Stop sadece YUKARI gider; her yükselişte yazarım. Kendi stopun için: /stop 6,10")
                else:
                    say(f"🛑⬆️ {sym} stop yükseldi: {sb['f']:.2f} → {ef:.2f} (şimdi {s['p']:.2f}){risk_tl}\nNeden: {neden_}")
                h["stop_bildir"] = {"f": round(ef, 4), "t": time.time()}
                changed = True
        except Exception as e:
            print("stop bildirimi:", repr(e)[:120])
        key = hk(sym)
        prev = state.get(key, {})
        old = json.dumps(prev, sort_keys=True)
        when = now().strftime("%H:%M") + (f" (~{DELAY_MIN} dk gecikmeli)" if live and DELAY_MIN else "")
        head = f"{sym}: {s['p']:.2f} TL (gün %{s['d1']:+.1f}) · maliyete göre %{(s['p'] / h['cost'] - 1) * 100:+.1f} · {when}"
        msgs, buttons, olay = [], None, []
        try:
            import numpy as _np
            bd = int(_np.busday_count(h.get("date") or today, today))
        except Exception:
            bd = 0
        tgt = h.get("target")
        if bd >= SURE_GUN and not (tgt and s["p"] >= tgt) and KURAL_ACIK("sure_cik"):
            k["cik"].append(f"süre doldu: {SURE_GUN} işlem gününde hedef 1 ({tgt or 0:.2f}) gelmedi, para boşta beklemesin")
            k["seviye"] = "cik"
        lvl = k["seviye"]
        names = {"cik": "ÇIK", "kar": "KÂR AL", "dikkat": "DİKKAT", "tut": "TUT"}
        mins = now().hour * 60 + now().minute - DELAY_MIN          # verinin ait olduğu dakika
        intraday = live and open_now
        if prev.get("day") != today:
            prev["day"], prev["dus"], prev["pend"], prev["pend_t"], prev["pend_msg"], prev["sr_gun"] = today, [], 0, None, False, []
        # --- gün içi ÇIK filtresi: açılış gürültüsü + teyit; sert kırılmada beklemeden ---
        # --- ⚡ devre kesici: işlem durdu mu? (hacim DK_DONMA sn değişmedi + son 20 dk'da ~%5 hareket)
        dk = devre_kontrol(sym, g, intraday and not EVRE)   # tek fiyat seansında hacim donar: devre kesici sanılmasın
        if dk:
            st_ = k["bugun_stop"]
            d_ = DK.get(sym, {})
            alti = dk["tef"] <= st_
            if dk["olay"] == "basladi":
                d_["taraf"] = "alti" if alti else "ustu"
                d_["stop"] = st_
                if dk["yon"] == "asagi":
                    msgs.append(f"⚡ {sym} AŞAĞI YÖNLÜ DEVRE KESTİ: sürekli işlem durdu, tek fiyat emir toplama.\n"
                                f"⏱ Tahmini: emir toplama ~{datetime.fromtimestamp(d_.get('toplama_bit', 0), TZ):%H:%M}'e, işlemler ~{datetime.fromtimestamp(d_.get('bitis', 0), TZ):%H:%M}'de başlar.\n"
                                f"Son işlem {dk['tef']:.2f} (referans ~{dk['ref']:.2f}, %{(dk['tef'] / dk['ref'] - 1) * 100:+.1f}) · bugünkü stop {st_:.2f}\n"
                                "Teorik eşleşme fiyatı veri kaynağında gelirse değiştikçe yazarım; gelmezse aracı kurumunun ekranından izle.\n"
                                + ("🔻 Eşleşme STOPUN ALTINDA → satış emrini gir (stop civarı limitli). Emir toplama süresince emrini iptal edebilirsin; "
                                   "fiyat stopun üstüne çıkarsa hemen 'emri geri çek' diye yazarım. Takip ediyorum."
                                   if alti else
                                   "⏸ Fiyat stopun üstünde → acele satma. İzliyorum; stopun altına inerse hemen yazarım."))
                else:
                    msgs.append(f"⚡ {sym} YUKARI YÖNLÜ DEVRE KESTİ (%5 kuralı): sürekli işlem durdu, tek fiyat emir toplama.\n"
                                f"⏱ Tahmini: işlemler ~{datetime.fromtimestamp(d_.get('bitis', 0), TZ):%H:%M}'de başlar.\n"
                                f"Son işlem {dk['tef']:.2f} (referans ~{dk['ref']:.2f}). Yeni bir kural; satma, izlemeye devam ediyorum. Durum {names.get(lvl, lvl)}.")
                prev["alarm"] = True
                olay.append("devre")
            elif dk["olay"] == "surer" and d_.get("tef_var"):
                yeni = "alti" if alti else "ustu"
                if yeni != d_.get("taraf"):
                    d_["taraf"] = yeni
                    if yeni == "alti":
                        msgs.append(f"🔻 {sym} teorik eşleşme {dk['tef']:.2f} → bugünkü stopun ({st_:.2f}) ALTINA indi: satış emrini gir. Takip ediyorum.")
                    else:
                        msgs.append(f"🔺 {sym} teorik eşleşme {dk['tef']:.2f} → stopun ({st_:.2f}) ÜSTÜNE çıktı: satış emri verdiysen GERİ ÇEK. Tekrar düşerse yazarım.")
                    prev["alarm"] = True
            elif dk["olay"] == "bitti":
                msgs.append(f"✅ {sym} devre kesici bitti, işlemler sürüyor: eşleşme {dk['tef']:.2f} TL (gün %{s['d1']:+.1f}) · durum {names.get(lvl, lvl)} · stop {st_:.2f}")
            if dk["olay"] != "bitti" and dk.get("durdu"):
                # emir toplama sırasında ÇIK/ teyit işlemesin: karar teorik eşleşme fiyatına göre (yukarıdaki SAT/BEKLE mesajı)
                lvl = prev.get("lvl") if prev.get("lvl") in ("cik", "kar") else "dikkat"
        mz_on = False
        # --- 🌅🌇 açılış / kapanış seansı: teorik eşleşme fiyatı (TEF) stopa göre izlenir; ÇIK bu fiyatla verilmez
        if EVRE and g and DELAY_MIN == 0:
            st_ = k["stop"]
            ref = base["p"] if EVRE == "acilis" else MZ_REF.get(sym, base["p"])
            m_ = MZ.get(sym)
            if not m_ or m_.get("evre") != EVRE or m_.get("gun") != today:
                m_ = MZ[sym] = {"evre": EVRE, "gun": today, "t0": time.time(), "ref": ref, "taraf": None}
            # TradingView tarayıcısı emir toplamada teorik fiyatı göndermeyebiliyor (21.12.2026 açılışında fiyat dünkü kapanışta dondu):
            # referansla birebir aynıysa "veri yok" sayılır — sahte "teorik eşleşme" gösterilmez, mesaj atılmaz
            # websocket: emir toplamada son fiyat (lp) değişiyorsa o; değilse alış ≥ satış (kesişen defter) ise ortası ≈ teorik eşleşme
            tef_, kay_ = tef_bul(sym, g, ref)
            if tef_:
                g, m_["kaynak"] = dict(g, c=tef_), kay_
            if abs(g["c"] - ref) < 1e-9 and not m_.get("veri"):
                m_.update({"tef": None, "stop": st_, "asama": ASAMA})
                lvl = prev.get("lvl") or "tut"
                mz_on, mz_end, mz_prev = True, len(msgs), copy.deepcopy(prev)
                continue_mz = False
            else:
                m_["veri"] = True
                continue_mz = True
            m_.update({"tef": g["c"] if continue_mz else None, "stop": st_, "asama": ASAMA})
            # günlük herkese açık: fiyat yazılmaz (lisanslı gerçek zamanlı veri), sadece TEF'in referanstan farklı gelip gelmediği
            print(f"[{now().strftime('%H:%M:%S')}] {EVRE}/{ASAMA} {sym}: TEF {'referanstan FARKLI (canlı geliyor)' if abs(g['c'] - ref) > 1e-9 else 'referansla AYNI (gelmiyor olabilir)'}", flush=True)
            yeni = ("alti" if g["c"] <= st_ else "ustu") if continue_mz else m_["taraf"]
            ad, ad_k = ("AÇILIŞ", "açılış") if EVRE == "acilis" else ("KAPANIŞ", "kapanış")
            if continue_mz and ASAMA == "toplama" and yeni != m_["taraf"]:
                if m_["taraf"] is None and yeni == "alti":
                    msgs.append(f"{'🌅' if EVRE == 'acilis' else '🌇'} {sym} {ad} SEANSI: teorik eşleşme {g['c']:.2f} (%{(g['c'] / ref - 1) * 100:+.1f}) stopun ({st_:.2f}) ALTINDA.\n"
                                f"Böyle kalırsa {'stopun altında açılır' if EVRE == 'acilis' else 'stopun altında kapanır'}. Emir toplama {'09:55' if EVRE == 'acilis' else '18:05'}'e kadar sürüyor; "
                                "satış emri verebilir, istersen iptal edebilirsin. Stopun üstüne çıkarsa hemen yazarım.")
                    prev["alarm"] = True
                elif m_["taraf"] is not None:
                    msgs.append(f"🔻 {sym} {ad_k} teorik eşleşme {g['c']:.2f} → stopun ({st_:.2f}) ALTINA indi: satış emrini gir. Takip ediyorum."
                                if yeni == "alti" else
                                f"🔺 {sym} {ad_k} teorik eşleşme {g['c']:.2f} → stopun ({st_:.2f}) ÜSTÜNE çıktı: satış emri verdiysen GERİ ÇEK.")
                    prev["alarm"] = True
                m_["taraf"] = yeni
            lvl = prev.get("lvl") or "tut"          # durum emir toplamadaki fiyatla değişmez; sürekli işlem başlayınca yeniden değerlendirilir
            mz_on, mz_end, mz_prev = True, len(msgs), copy.deepcopy(prev)
        elif g and open_now and not EVRE:
            MZ_REF[sym] = g["c"]
        # --- gün içi ÇIK teyidi (iğne testi, 150 hisse · 60 gün · 4.055 olay sonucuna göre):
        #     • bekledikçe kayıp büyüyor: "10 dk bekle" en kötü kuraldı → artık 5 dk mum kapanışı yeterli
        #     • endeks yukarıdayken stopu delen hisse tek başına zayıf (ertesi gün ort. -%1,7) → beklemeden ÇIK
        #     • stopun %2 altına sert kırılma → beklemeden ÇIK
        #     • iğne (uzun alt fitille stopun üstünde kapanan mum) → ÇIK yok, haber verilir
        cur_b = int(time.time() // 300 * 300)
        lb = LIVE_BARS.get(sym, {})
        if intraday and lvl == "cik":
            sev = SEVERE_PCT
            severe = s["p"] < k["bugun_stop"] * (1 - sev / 100) or (s["d1"] or 0) <= -8
            yeni_delis = not prev.get("pend_t")
            if yeni_delis:
                prev["pend_t"] = now().isoformat(timespec="seconds")
                prev["pend_b"] = cur_b
                prev["tek"] = bool(XU and XU.get("o") and XU["c"] >= XU["o"])
            kapanis = [lb[b][3] for b in sorted(lb) if prev.get("pend_b", cur_b) <= b < cur_b]
            bekledi = (now() - datetime.fromisoformat(prev["pend_t"])).total_seconds() / 60
            altta_kapandi = (kapanis and kapanis[-1] < k["bugun_stop"]) or (not lb and bekledi >= 5)
            prev["teyit"] = "sert kırılma" if severe else "endeks yukarıdayken tek başına kırdı" if prev.get("tek") else "5 dk mum stopun altında kapandı" if altta_kapandi else ""
            prev["pend"] = CONFIRM_CHECKS if prev["teyit"] else 1
            if prev["teyit"]:
                SINIR.discard(sym)
            if not prev["teyit"]:
                lvl = "dikkat"                                     # mum kapanışı bekleniyor: anında haber ver
                SINIR.add(sym)
                if not prev.get("pend_msg"):
                    prev["pend_msg"] = True
                    neden = (k["cik"] or ["ÇIK koşulu oluştu"])[0]
                    kalan = max(0, int((cur_b + 300 - time.time()) // 60))
                    msgs.append(f"⏳ {sym} ÇIK sınırında: {s['p']:.2f} TL (gün %{s['d1']:+.1f}) · bugünkü stop {k['bugun_stop']:.2f}\n• {neden}\n"
                                + (f"• BIST 100 de düşüşte (%{XU['chg']:+.1f}): piyasa geneli\n" if XU and XU.get("o") and XU["c"] < XU["o"] else "")
                                + f"Bu 5 dk'lık mum (~{kalan + 1} dk sonra) stopun altında kapanırsa ÇIK diyeceğim; stopun %{sev:.0f} altına inerse hemen.")
                    prev["alarm"] = True
                    olay.append("sinir")
        elif intraday and prev.get("pend_t"):
            # fiyat stopun üstüne çıktı; ama karar mum kapanışında: 5 dk mum üstte kapanmadan "geri döndü" deme (titremesin)
            son = [lb[b] for b in sorted(lb) if prev.get("pend_b", cur_b) <= b < cur_b]
            bekledi = (now() - datetime.fromisoformat(prev["pend_t"])).total_seconds() / 60
            if son and son[-1][3] < k["bugun_stop"] and prev.get("lvl") != "cik":
                # mum stopun altında kapandı, fiyat şu an biraz üstte olsa da kural kapanışa bakar → ÇIK
                lvl = "cik"
                prev["teyit"] = "5 dk mum stopun altında kapandı"
                k["cik"] = k["cik"] or [f"5 dk mum {son[-1][3]:.2f} TL'de, bugünkü stopun ({k['bugun_stop']:.2f}) altında kapandı"]
            elif (son and son[-1][3] >= k["bugun_stop"]) or (not lb and bekledi >= 5):
              if prev.get("pend_msg"):
                igne = ""
                if son:
                    o_, h_, l_, c_ = son[-1][:4]
                    if h_ > l_ and l_ < k["bugun_stop"] <= c_ and (min(o_, c_) - l_) / (h_ - l_) >= 0.5:
                        igne = f"\n🪡 İğne: stopun altına {l_:.2f}'e kadar indi ama uzun alt fitille üstte kapandı (stop avı gibi). Yeni dikkat seviyesi iğnenin dibi {l_:.2f}."
                msgs.append(f"↩️ {sym} ÇIK sınırından geri döndü: {s['p']:.2f} TL · 5 dk mum stopun ({k['bugun_stop']:.2f}) üstünde kapandı · durum {names[lvl]}" + igne)
              prev["pend"], prev["pend_t"], prev["pend_msg"], prev["tek"] = 0, None, False, False
              SINIR.discard(sym)
        if lvl in ("cik", "kar") and prev.get("lvl") != lvl:
            body = [("🚨 ÇIK: " if lvl == "cik" else "💰 KÂR AL: ") + head] + [f"• {x}" for x in (k["cik"] if lvl == "cik" else k["kar"])]
            body.append(f"Stop: {k['bugun_stop']:.2f} " + (f"(bugünkü seviye: açılış {acilis:.2f} - günlük hareket payı)" if k.get("gunluk_stop") and k["gunluk_stop"] > k["stop"] else f"({k['stop_neden']})"))
            if intraday and lvl == "cik":
                body.append(f"(gün içi teyit: {prev.get('teyit') or 'stop kırıldı'})")
            cands = [a for a in data.get("adaylar", []) if a["s"] != sym][:5]
            if cands:
                body.append("\n🔁 Geçebileceğin hisseler (geçtiysen düğmeye bas, bundan sonra onu izlerim):")
                body += [f"{i}) {a['s']} {a['p']:.2f} TL · stop {a['stop']:.2f} · hedef {a['hedef']:.2f}{lot_text(hold, a['p'], a['stop'])}" for i, a in enumerate(cands, 1)]
                buttons = [[{"text": f"➡️ {a['s']}", "callback_data": "gec:" + a["s"]} for a in cands[i:i + 3]] for i in range(0, len(cands), 3)]
            buttons = (buttons or []) + ([[{"text": f"✂️ {sym} yarısını sattım", "callback_data": f"yari:{sym}"},
                                           {"text": "💵 Hepsini sattım", "callback_data": f"sat:{sym}"}]] if lvl == "kar"
                                         else [[{"text": f"💵 {sym} sattım", "callback_data": f"sat:{sym}"}]])
            body.append("📦 Tek hisse yerine 3 hisselik portföy önerisi için: /portfoy")
            msgs.append("\n".join(body))
            prev["alarm"] = True
            prev["pend_msg"] = False
            prev["cik_b"] = cur_b
            olay.append(lvl)
        # --- 🧱 destek/direnç olayı (günde bir kez her biri; destek kırılımı zaten ÇIK mesajında) ---
        so = (k.get("sr") or {}).get("olay")
        if intraday and so in ("direncten_dondu", "direnc_kirildi") and so not in prev.setdefault("sr_gun", []):
            prev["sr_gun"].append(so)
            R = k["sr"]["R"]
            if so == "direncten_dondu":
                msgs.append(f"🧱 {sym} dirence değdi, geçemedi: gün içi {s.get('dh', s['p']):.2f} · direnç {R['f']:.2f} ({R['g']} kez test edilmiş) · şimdi {s['p']:.2f} TL\n"
                            f"İvme kesilebilir (testte sonraki 5 gün ortalamadan %0,5 kötü), ama elindeki hissede burada çıkmakla kalmak arasında fark çıkmadı → satma, stopa güven. "
                            f"Durum {names.get(lvl, lvl)} · kâr {((s['p'] / h['cost'] - 1) * 100):+.1f}% · stop {k['bugun_stop']:.2f}.")
            else:
                R2 = (base.get("sr") or {}).get("R2")
                msgs.append(f"🚀 {sym} direnci kırdı: {s['p']:.2f} TL > {R['f']:.2f}\n"
                            f"• Ne yapmalı: TUT. Testte (5.635 kırılım) kırılımdan sonra tutmak 10 günde ort. +%2,0 getirdi; kâr almak ya da hemen satmak ortalamayı düşürdü.\n"
                            f"• Kırılan direnç ({R['f']:.2f}) artık destek. Kırılımların %43'ü 3 gün içinde bunun altına geri dönüyor (sahte kırılım); o olursa ÇIK diyeceğim (testte orada çıkmak daha iyi). Stop {k['bugun_stop']:.2f}.\n"
                            + (f"• Sıradaki direnç: {R2['f']:.2f} (%{(R2['f'] / s['p'] - 1) * 100:.1f} yukarıda)" if R2 else "• Üstte yakın direnç yok"))
            prev["alarm"] = True
            olay.append("sr")
        # --- 🟠 ÇIK'a yaklaşma (gün içinde ve akşam kapanışa göre; her koşul günde bir kez) ---
        if lvl != "cik" and k.get("yakin_kod"):
            if prev.get("yk_gun") != today:
                prev["yk_gun"], prev["yk"] = today, []
            ilk = not prev.get("yk_aktif")          # sadece TUT → 🟠 geçişinde bir kez haber ver
            prev["yk_aktif"] = True
            yeni = [(c, t) for c, t in zip(k["yakin_kod"], k["yakin"]) if c not in prev["yk"]]
            if not ilk:
                prev["yk"] += [c for c, _ in yeni]
                yeni = []
            if yeni:
                prev["yk"] += [c for c, _ in yeni]
                kar_ = all(c.startswith("stop") for c, _ in yeni) and k["bugun_stop"] >= h["cost"]
                msgs.append((f"🔒 {sym} kârdasın, stopun maliyetin üstünde ({s['p']:.2f} TL, {when}):\n" if kar_ else f"🟠 {sym} ÇIK'a yaklaşıyor ({s['p']:.2f} TL, {when}):\n") + "\n".join(f"• {t}" for _, t in yeni)
                            + "\nHenüz ÇIK değil; satış planını hazır tut." + (" Fiyat ~15 dk gecikmeli: gerçekte daha yakın olabilir." if live and DELAY_MIN else ""))
        # --- ÇIK'a yakınlık geçti: koşullar düzeldi, yeniden rahat TUT ---
        elif lvl in ("tut", "kar") and prev.get("yk_aktif") and not k.get("yakin_kod"):
            prev["yk_aktif"] = False
            msgs.append(f"✅ {sym} ÇIK'a yakınlıktan çıktı ({s['p']:.2f} TL): koşullar düzeldi, durum {names[lvl]} · stop {k['bugun_stop']:.2f}")
        # --- toparlanma: alarm sonrası stopun üstüne ve düşüşün çoğunu geri aldıysa ---
        ust_kapanis = (not intraday) or not lb or any(prev.get("cik_b", 0) <= b < cur_b and lb[b][3] >= k["bugun_stop"] for b in lb)
        if prev.get("alarm") and prev.get("lvl") == "cik" and lvl != "cik" and s["p"] >= k["stop"] and (s["d1"] or 0) > -2.5 and ust_kapanis:
            msgs.append(f"✅ {sym} yeniden {names[lvl]}, toparladı: {s['p']:.2f} TL (gün %{s['d1']:+.1f}) · stop {k['stop']:.2f} üstünde · durum {names[lvl]}"
                        + ("" if live else " (kapanışa göre)"))
            prev["alarm"] = False
        if lvl in ("cik", "kar") or not intraday:
            prev["lvl"] = lvl
        elif prev.get("lvl") in ("cik", "kar") and lvl in ("tut", "dikkat"):
            prev["lvl"] = lvl
        if mz_on:                                   # tek fiyat seansında sadece teorik eşleşme mesajları; diğer durumlar sürekli işlemde
            msgs, buttons, prev = msgs[:mz_end], None, mz_prev
        state[key] = prev
        if msgs:
            say("\n\n".join(msgs) + "\n\nYatırım tavsiyesi değildir.", buttons)
            if intraday and olay and DELAY_MIN:      # gecikme ölçümü: akşam gerçek fiyatla karşılaştırılacak
                hold.setdefault("gecikme", []).append({"t": now().isoformat(timespec="minutes"), "sym": sym, "olay": olay,
                                                       "p": round(s["p"], 4), "dk": DELAY_MIN})
                changed = True
        changed = changed or json.dumps(prev, sort_keys=True) != old
    return changed


# ---------- gecikme ölçümü: alarm gerçek zamanlı olsaydı ne fark ederdi? ----------
def gecikme_olc(hold):
    """Akşam: ölçülmemiş her alarm için Yahoo'nun 1 dakikalık mumlarından, alarmın gönderildiği andaki gerçek fiyatı bulur.
    Gecikmeli veri alarmı (T - gecikme) anındaki fiyatla tetikledi; gerçek zamanlı sistem o anda haber verirdi.
    Sen ise mesajı T anında aldın. Satış yönündeki alarmlar için kayıp = (o anki fiyat - T anındaki fiyat) / o anki fiyat."""
    bek = [g for g in hold.get("gecikme", []) if "gercek" not in g]
    if not bek:
        return False
    if now().hour < 19 and is_gunu():
        return False
    import pandas as pd
    import yfinance as yf
    changed = False
    for sym in sorted({g["sym"] for g in bek}):
        try:
            df = yf.download(sym + ".IS", period="7d", interval="1m", progress=False, auto_adjust=False)
            if isinstance(df.columns, pd.MultiIndex):
                df.columns = df.columns.get_level_values(0)
            cl = df["Close"].dropna()
            cl.index = cl.index.tz_convert(TZ) if cl.index.tz is not None else cl.index.tz_localize("UTC").tz_convert(TZ)
        except Exception as e:
            print("1 dk veri alınamadı", sym, repr(e))
            continue
        for g in bek:
            if g["sym"] != sym:
                continue
            t = datetime.fromisoformat(g["t"])
            t_data = t - pd.Timedelta(minutes=g["dk"])
            a, b = cl[cl.index <= t], cl[cl.index <= t_data]
            if a.empty or b.empty or (t - a.index[-1]).total_seconds() > 1800:
                if (now() - t).days > 6:
                    g["gercek"] = None          # veri yok, bir daha deneme
                    changed = True
                continue
            g["gercek"] = round(float(a.iloc[-1]), 4)        # mesajı aldığın andaki gerçek fiyat
            g["erken"] = round(float(b.iloc[-1]), 4)         # gerçek zamanlı alarmın çalacağı andaki fiyat
            g["kayip"] = round((g["erken"] - g["gercek"]) / g["erken"] * 100, 2)   # + = gecikme yüzünden daha kötü fiyat
            changed = True
    return changed


def gecikme_rapor(hold, gun=None):
    ol = [g for g in hold.get("gecikme", []) if g.get("kayip") is not None]
    if gun:
        sinir = (now() - __import__("datetime").timedelta(days=gun)).isoformat()
        ol = [g for g in ol if g["t"] >= sinir]
    if not ol:
        return "Gecikme ölçümü: henüz ölçülmüş alarm yok. (Seans içinde alarm gelince akşam gerçek fiyatla karşılaştırılır.)"
    k = [g["kayip"] for g in ol]
    ort = sum(k) / len(k)
    kotu = sum(1 for x in k if x > 0)
    lines = [f"⏱ Gecikme ölçümü ({len(ol)} alarm{'' if not gun else f', son {gun} gün'}):",
             f"Gerçek zamanlı veri olsaydı ortalama fark: %{ort:+.2f} (+ = gecikme yüzünden daha kötü fiyat)",
             f"Gecikmenin zarar verdiği alarm: {kotu}/{len(k)} · en kötü %{max(k):+.2f} · en iyi %{min(k):+.2f}",
             f"10.000 TL'lik pozisyonda alarm başına ≈ {ort * 100:+.0f} TL · toplam ≈ {sum(k) * 100:+.0f} TL"]
    for g in ol[-5:]:
        lines.append(f"• {g['t'][5:16].replace('T', ' ')} {g['sym']} {'/'.join(g['olay'])}: gecikmeli {g['erken']:.2f} → sen gördüğünde {g['gercek']:.2f} (%{g['kayip']:+.2f})")
    lines.append("Not: Kayıp yalnızca o alarm üzerine satış yaptıysan gerçekleşir. TradingView canlı veri ≈ $15 + BIST paketi/ay.")
    return "\n".join(lines)


# ---------- siteye özel bilgi: Supabase'de sadece sahibin hesabına (supabase_sunucu.sql) ----------
SB_URL = "https://smkiahpxmikkpgkcposv.supabase.co"
SB_KEY = "sb_publishable_s9Qb4kihzZ-rb2kdf6U5fw_iSp-1n9L"     # herkese açık olacak şekilde tasarlanmış anahtar
SAHIP = "barbarosbaris.eken"


def sb_rpc(fn, args, timeout=20):
    r = requests.post(f"{SB_URL}/rest/v1/rpc/{fn}", json=args, timeout=timeout,
                      headers={"apikey": SB_KEY, "Content-Type": "application/json"})
    r.raise_for_status()
    return r.json() if r.text else None


def site_ozet(hold, data, state):
    by = {s["s"]: s for s in (data or {}).get("stocks", [])}
    hs = []
    for h in hold["hisseler"]:
        prev = state.get(hk(h["sym"]), {})
        try:
            import numpy as _np
            bd = int(_np.busday_count(h.get("date") or str(now().date()), str(now().date())))
        except Exception:
            bd = 0
        gs = gn = None
        yk = []
        if by.get(h["sym"]) and h.get("cost"):
            try:
                kk = karar(by[h["sym"]], h["cost"], stop0(h), (data or {}).get("ayar", {}).get("risk_min", 40),
                           days_held=bd, target=h.get("target"), peak=h.get("peak"), acilis=by[h["sym"]].get("o"))
                yk = kk.get("yakin", [])
                gs, gn = kk["bugun_stop"], ("bugünkü seviye: açılışa göre" if kk.get("gunluk_stop") and kk["gunluk_stop"] > kk["stop"] else kk["stop_neden"])
            except Exception:
                pass
        hs.append({"sym": h["sym"], "cost": h.get("cost"), "stop": h.get("stop"), "stop_kilit": h.get("stop_kilit"), "stop_el": h.get("stop_el"), "hedef_el": h.get("hedef_el"), "target": h.get("target"),
                   "guncel_stop": gs, "stop_neden": gn, "yakin": yk,
                   "date": h.get("date"), "peak": h.get("peak"), "gun": bd, "lot": h.get("lot"), "sure": SURE_GUN, "durum": prev.get("lvl"),
                   "son_fiyat": (by.get(h["sym"]) or {}).get("p")})
    ol = [g for g in hold.get("gecikme", []) if g.get("kayip") is not None]
    k = [g["kayip"] for g in ol]
    gec = {"olculen": len(ol), "bekleyen": sum(1 for g in hold.get("gecikme", []) if "gercek" not in g),
           "ort": round(sum(k) / len(k), 2) if k else None, "toplam": round(sum(k), 2) if k else None,
           "zararli": sum(1 for x in k if x > 0), "en_kotu": max(k) if k else None,
           "son": [{"t": g["t"], "sym": g["sym"], "olay": g["olay"], "erken": g["erken"], "gercek": g["gercek"],
                    "kayip": g["kayip"], "dk": g["dk"]} for g in ol[-20:]][::-1]}
    return {"hisseler": hs, "gecikme": gec, "islemler": hold.get("islemler", [])[-100:], "nakit": nakit_hesap(hold), "hk_bas": hold.get("hk_bas"), "sermaye": hold.get("sermaye"),
            "risk": hold.get("risk", 1.0), "zaman": now().isoformat(timespec="minutes")}


def site_yaz(hold, data, state):
    if not KEY:
        return False
    secret = hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest()
    oz = site_ozet(hold, data, state)
    sig = hashlib.sha256(json.dumps({k: v for k, v in oz.items() if k != "zaman"}, sort_keys=True).encode()).hexdigest()[:16]
    if hold.get("sb_sig") == sig and hold.get("sb_gun") == str(now().date()):
        return False                                       # değişiklik yok
    try:
        if not hold.get("sb_kayitli"):
            if not sb_rpc("bist_sunucu_kaydol", {"p_secret": secret}):
                print("Supabase: sunucu anahtarı kabul edilmedi (başka bir anahtar kayıtlı)")
                return False
            hold["sb_kayitli"] = True
        ok = sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "alarm", "p_veri": oz})
        if ok:
            hold["sb_sig"], hold["sb_gun"] = sig, str(now().date())
            return True
        print("Supabase: yazma reddedildi")
    except Exception as e:
        print("Supabase yazılamadı (SQL kurulmamış olabilir):", repr(e)[:200])
    return False


# ---------- 🔴 Canlı sekmesi: seans içinde 5 dakikalık mumlar + anlık TUT / ÇIK / KÂR AL ----------
CANLI_V = 9      # hesaplama değişince seans dışında da kartlar yeniden yazılsın


_YF = None
FIRSAT_PUAN = 85        # ⭐ alınabilirlik en az bu kadar
FIRSAT_GUN = (1.0, 6.0) # bugün en az %1 yukarıda ama tavana koşmuyor (%6'yı geçmemiş)


def firsat_tara(data, held):
    """Robotun en sevdiği adaylar içinde, gerçek zamanlı fiyata göre 'şimdi yükselişe geçiyor' diyebileceğimiz hisseler.
    İnce eleme: önce testi geçen ajanların seçimleri (güven: yüksek), sonra ⭐ ≥ 85 (güven: düşük); ÇIK riski yüksek değil, canlı kararda TUT ve ÇIK'a yakınlık yok, bugün açılışın üstünde ve %1..%6 artıda,
    gün içi tepeden %1,5'ten fazla geri vermemiş. Sadece seans içinde ve gerçek zamanlı veriyle."""
    by = {x["s"]: x for x in data["stocks"]}
    ad = [dict(a, guven="dusuk") for a in data.get("adaylar", []) if a["s"] not in held and (a.get("alinabilirlik") or 0) >= FIRSAT_PUAN
          and (a.get("cik_risk") is None or a["cik_risk"] < 60)][:8]
    # ✅ testi geçen ajanların (strateji_lab "canli") seçimleri önce gelir: güvenilirliği ölçülmüş tek kaynak bunlar
    try:
        lab = {r["key"]: r for r in json.load(open(os.path.join("docs", "strateji_lab.json"), encoding="utf-8")).get("stratejiler", [])}
        aj = json.load(open(os.path.join("docs", "ajanlar.json"), encoding="utf-8")).get("ajanlar", {})
        kanitli = []
        for k_, a_ in aj.items():
            if not (lab.get(k_) or {}).get("canli"):
                continue
            for sy in [x["sym"] for x in a_.get("bekleyen", [])] + [x["sym"] for x in a_.get("pozlar", [])]:
                b_ = by.get(sy)
                if sy in held or not b_ or any(z["s"] == sy for z in kanitli):
                    continue
                pct_ = min(10.0, max(3.0, 2 * (b_.get("atrp") or 3.0)))
                st_ = b_["p"] * (1 - pct_ / 100)
                kanitli.append({"s": sy, "alinabilirlik": (b_.get("buy") or {}).get("sc"), "stop": st_, "hedef": b_["p"] + 2 * (b_["p"] - st_),
                                "kaynak": [lab[k_]["ad"]], "why": [f"{lab[k_]['ad']}: testte işlem başına kontrolden %{lab[k_].get('fark', 0):+.1f} iyi"],
                                "guven": "yuksek"})
        ad = kanitli[:6] + [a for a in ad if not any(z["s"] == a["s"] for z in kanitli)]
    except Exception as e:
        print("kanıtlı aday okunamadı:", repr(e))
    if not ad:
        return []
    q = quotes([a["s"] for a in ad])
    if DELAY_MIN:              # sadece gerçek zamanlı veriyle (gecikmeli fiyatla "şimdi yükseliyor" denmez)
        return []
    out = []
    for a in ad:
        g, base = q.get(a["s"]), by.get(a["s"])
        if not g or not base or not g.get("o"):
            continue
        if not (FIRSAT_GUN[0] <= g["chg"] <= FIRSAT_GUN[1]) or g["c"] <= g["o"] or (g["h"] and g["c"] < g["h"] * 0.985):
            continue
        s_ = copy.deepcopy(base)
        s_["p"], s_["d1"] = g["c"], g["chg"]
        try:
            k = karar(s_, g["c"], a.get("stop"), data["ayar"]["risk_min"], days_held=0, target=a.get("hedef"), peak=g["c"], acilis=g["o"])
        except Exception:
            continue
        if k["seviye"] != "tut" or k.get("yakin_kod"):
            continue
        out.append({"sym": a["s"], "p": g["c"], "d1": round(g["chg"], 2), "puan": a.get("alinabilirlik"), "stop": a.get("stop"),
                    "hedef": a.get("hedef"), "kaynak": a.get("kaynak") or [], "neden": (a.get("why") or [])[:3], "guven": a.get("guven")})
    return out


def sr_canli(sr, p, bars):
    """🧱 Destek/direnç gün içinde de güncel kalsın: fiyat direnci kırarsa o seviye destek olur, sıradaki direnç devreye girer;
    desteği kırarsa o seviye direnç olur, alttaki destek devreye girer (rol değişimi). Gün içi tepe/dip de gösterilir."""
    if not sr:
        return None
    lv = sorted([dict(x, ad=k) for k, x in sr.items() if isinstance(x, dict) and x.get("f")], key=lambda x: x["f"])
    ust = [x for x in lv if x["f"] > p]
    alt = [x for x in lv if x["f"] <= p]
    R = dict(ust[0], kirildi=ust[0]["ad"].startswith("S")) if ust else None
    S = dict(alt[-1], kirildi=alt[-1]["ad"].startswith("R")) if alt else None
    out = {"R": R, "S": S, "R2": ust[1] if len(ust) > 1 else None, "S2": alt[-2] if len(alt) > 1 else None}
    out["kisa"] = [z for z in (sr.get("kisa") or []) if isinstance(z, dict) and z.get("f")]
    if bars:
        out["gun_tepe"] = max(b[2] for b in bars)
        out["gun_dip"] = min(b[3] for b in bars)
    return out


def muzayede_evre():
    """Borsa İstanbul tek fiyat seansları (borsaistanbul.com işlem saatleri):
    açılış: 09:40-09:55 emir toplama (30 sn içinde rastgele kesilir), 09:55 eşleşme, 10:00'a kadar açılış fiyatından işlem;
    kapanış: 18:01-18:05 emir toplama, 18:05 eşleşme, 18:08-18:10 kapanış fiyatından işlem.
    Döner: (evre, aşama) — evre "acilis"/"kapanis"/None, aşama "toplama"/"eslesti"."""
    if not is_gunu():
        return None, None
    m = now().hour * 60 + now().minute + now().second / 60
    if 9 * 60 + 40 <= m < 10 * 60:
        return "acilis", ("toplama" if m < 9 * 60 + 55.5 else "eslesti")
    if 18 * 60 <= m < 18 * 60 + 10:
        return "kapanis", ("toplama" if m < 18 * 60 + 5.5 else "eslesti")
    return None, None


def devre_kontrol(sym, g, intraday):
    """⚡ Pay bazında devre kesici tespiti (gerçek zamanlı veriyle). Borsa ekranı gibi doğrudan bir 'durdu' bilgisi yok:
    hacim DK_DONMA saniyedir hiç değişmiyorsa ve fiyat son 20 dakikada ~%5 hareket ettiyse işlem durmuş (tek fiyat emir toplama) sayılır.
    Durma sırasında fiyat değişirse bu teorik eşleşme fiyatıdır. Dönen: None ya da {"olay": basladi|tef_stop_alti|bitti|surer, ...}"""
    if not intraday or not g or g.get("v") is None or DELAY_MIN:
        return None
    t = time.time()
    h = [x for x in PX.get(sym, []) if t - x[0] <= 1200] + [(t, g["c"], g["v"])]
    PX[sym] = h
    d = DK.get(sym)
    son_degisim = max((x[0] for x, y in zip(h[1:], h[:-1]) if x[2] != y[2]), default=h[0][0])
    durdu = t - son_degisim >= DK_DONMA and len(h) >= 4
    A = DEVRE.aktif(sym)
    if A and not (d and d.get("aktif")):                         # genel motor (açılış fiyatına göre %5) yakaladı: daha erken ve yavaş harekette de çalışır
        DK[sym] = {"aktif": True, "yon": A["yon"], "ref": A["ref"], "tef": g["c"], "t0": A["t0"], "p0": A["p0"], "tef_var": A["tef_var"],
                   "toplama_bit": A["toplama_bit"], "bitis": A["bitis"]}
        return {"olay": "basladi", "tef": g["c"], "yon": A["yon"], "ref": A["ref"], "durdu": True}
    if d and d.get("aktif") and t > (d.get("bitis") or d["t0"] + 1020) + 180:
        d["aktif"] = False                                       # beklenen süreden çok uzun: gerçek durma değildi (sığ işlem), sessizce kapat
        return None
    if d and d.get("aktif"):
        if not durdu and not A:                                  # hacim yeniden akıyor: eşleşme oldu, işlem devam
            d["aktif"] = False
            return {"olay": "bitti", "tef": g["c"], "yon": d["yon"], "ref": d["ref"]}
        if abs(g["c"] - d.get("p0", g["c"])) > 1e-9:
            d["tef_var"] = True              # durma sırasında fiyat değişti: gelen fiyat teorik eşleşme
        d["tef"] = g["c"]
        return {"olay": "surer", "tef": g["c"], "yon": d["yon"], "ref": d["ref"], "durdu": True}
    if not durdu:
        return None
    fiyatlar = [x[1] for x in h]
    # izleme yeni başladıysa (20 dk geçmiş yok) ya da hareket daha önce olduysa: günün en yüksek/düşüğü ve son 30 dk'lık
    # gerçek zamanlı mumlar da referans alınır; bu durumda yanlış alarm olmasın diye donma süresi 2 dk aranır
    # izleme yeni başladıysa (20 dk geçmiş yok): son 20 dk'lık gerçek zamanlı 5 dk mumlar da referans (günün en yüksek/düşüğü DEĞİL:
    # saatler önceki dip/tepe yanlış alarm veriyordu — SANFM 21.12: 15:00 dibi 6,01'e göre 16:15'te "yukarı devre kesti" sanıldı)
    if h[0][0] > t - 900:
        for b_, v_ in (LIVE_BARS.get(sym) or {}).items():
            if t - b_ <= 1200:
                fiyatlar = fiyatlar + [v_[1], v_[2]]
    yuk, dus = (g["c"] / min(fiyatlar) - 1) * 100, (g["c"] / max(fiyatlar) - 1) * 100
    tepede = g["c"] >= max(fiyatlar) * 0.998            # devre kesici harekette son fiyat, hareketin ucunda donar
    dipte = g["c"] <= min(fiyatlar) * 1.002
    if yuk >= DK_ESIK and tepede:
        yon, ref = "yukari", min(fiyatlar)
    elif dus <= -DK_ESIK and dipte:
        yon, ref = "asagi", max(fiyatlar)
    else:
        return None
    # durmadan önce işlem canlı mıydı? (sığ hissede 1–2 dk işlem olmaması normaldir: son 5 dk'da en az 3 hacim değişimi aranır)
    once = [x for x in h if son_degisim - 300 <= x[0] <= son_degisim]
    if sum(1 for x, y in zip(once[1:], once[:-1]) if x[2] != y[2]) < 3:
        return None
    # ⏱ süre: bütün pazarlarda 10 dk emir toplama + 2 dk eşleştirme. Gerçek bitiş: hacim yeniden akınca.
    t_bas = t - DK_DONMA                                       # durma, hacim donmadan ~1 dk önce başladı
    DK[sym] = {"aktif": True, "yon": yon, "ref": ref, "tef": g["c"], "t0": t_bas, "p0": g["c"], "tef_var": False,
               "toplama_bit": t_bas + devre.TOPLAMA, "bitis": t_bas + devre.TOPLAMA + devre.ESLESME}
    return {"olay": "basladi", "tef": g["c"], "yon": yon, "ref": ref, "durdu": True}


def canli_mum(q, iz=True):
    """Sürekli izlemede gelen gerçek zamanlı fiyatlardan 5 dk mum kur."""
    b = int(time.time() // 300 * 300)
    for sym, g in q.items():
        d = LIVE_BARS.setdefault(sym, {})
        if g.get("o"):
            ACILIS[sym] = (str(now().date()), g["o"])     # 09:55 teorik eşleşmeyle belirlenen açılış fiyatı
        cum = g.get("v") or 0                       # günün toplam hacmi (TradingView): mum hacmi = farkı
        vb = LIVE_VOL.setdefault(sym, {})
        if b not in vb:
            vb[b] = vb.get("son", cum)              # bu mumun başındaki toplam hacim
        vb["son"] = cum
        if b in d:
            o, h, l = d[b][0], d[b][1], d[b][2]
            d[b] = [o, max(h, g["c"]), min(l, g["c"]), g["c"]]
        else:
            d[b] = [g["c"]] * 4
        d[b] = d[b][:4] + [max(0, cum - vb[b])]
        if not iz:                                  # bütün hisseler: sadece 5 dk mum (saniyelik iz belleği doldurur)
            continue
        tk = LIVE_TIK.setdefault(sym, [])
        t_ = int(time.time())
        if not tk or tk[-1][1] != g["c"] or t_ - tk[-1][0] >= 30:
            tk.append([t_, round(g["c"], 4)])
            if len(tk) > 4000:
                del tk[:len(tk) - 4000]


_ALT = {"gun": None, "liste": []}


def alt_liste(data):
    """Sitedeki Alternatifler sırası (oneriler.sirali_adaylar), ilk ALT_N hisse; güne bir kez hesaplanır."""
    if _ALT["gun"] != data.get("referans_gun"):
        try:
            from oneriler import sirali_adaylar
            _ALT["liste"] = sirali_adaylar(data)[:ALT_N]
        except Exception as e:
            print("alternatifler okunamadı:", repr(e))
            _ALT["liste"] = []
        _ALT["gun"] = data.get("referans_gun")
    return _ALT["liste"]


_IZLE = {"t": 0, "liste": []}


def ozel_liste():
    """⭐ Özel takip (docs/ozel_takip.json): her zaman canlı, seviye/hacim bildirimleri."""
    try:
        return [x["s"] for x in json.load(open(os.path.join("docs", "ozel_takip.json"), encoding="utf-8")).get("liste", [])]
    except Exception:
        return []


_OZEL = {}


def ozel_kontrol(hold, data, q_all):
    """⭐ Sessiz özel takip (docs/ozel_takip.json): mesaj ATMAZ, Canlı'ya koymaz. Sadece ALIM için yeterli şart oluşunca bir kez önerir:
    (1) ana direnç (sitenin S/R'si) %0,5–4 üstünde kırıldı (testte direnç kırılımı +%0,6/3 gün, %43 sahte),
    (2) hacim temposu güçlü (son 20 dk, günün önceki ortalamasının ≥1,5×'i),
    (3) piyasadan güçlü (20 günlük değişim BIST 100'ün üstünde: testte işe yarayan tek alım kuralı),
    (4) kovalanmıyor (bugün < %7) ve saat 10:15–17:30. Günde en fazla bir öneri; karneye yazılır."""
    t_ = now(); mins = t_.hour * 60 + t_.minute; gun = str(t_.date())
    if not (10 * 60 + 15 <= mins <= 17 * 60 + 30) or hedef_sessiz(hold):
        return
    by = {x["s"]: x for x in data.get("stocks", [])}
    xu20 = (((data.get("piyasa") or {}).get("endeks") or {}).get("d20")) or 0
    for sym in list(dict.fromkeys(ozel_liste() + [k for k, v in (hold.get("takas") or {}).items() if v.get("kilit")])):
        g = q_all.get(sym) or {}
        p, chg, v = g.get("c"), g.get("chg"), g.get("v") or 0
        if not p or chg is None:
            continue
        O = _OZEL.setdefault(sym, {"gun": gun, "oneri": False, "iz": []})
        if O["gun"] != gun:
            O.update(gun=gun, oneri=False, iz=[])
        O["iz"] = [z for z in O["iz"] if time.time() - z[0] < 3 * 3600] + [(time.time(), p, v)]
        if O["oneri"] or any(h["sym"] == sym for h in hold.get("hisseler", [])):
            continue
        x = by.get(sym) or {}
        R = ((x.get("sr") or {}).get("R") or {}).get("f")
        if not R or not (R * 1.005 <= p <= R * 1.04) or chg >= 7:
            continue
        iz = O["iz"]; son = [z for z in iz if time.time() - z[0] <= 1200]; once = [z for z in iz if time.time() - z[0] > 1200]
        if len(son) < 3 or len(once) < 3:
            continue
        tempo_son = (son[-1][2] - son[0][2]) / max(1, son[-1][0] - son[0][0])
        tempo_once = (once[-1][2] - once[0][2]) / max(1, once[-1][0] - once[0][0])
        if tempo_once <= 0 or tempo_son < 1.5 * tempo_once:
            continue
        g20 = (x.get("d20") or 0) + chg
        if g20 <= xu20:
            continue
        O["oneri"] = True
        sr = x.get("sr") or {}
        R2 = (sr.get("R2") or {}).get("f")
        tk_ = (hold.get("takas") or {}).get(sym)
        say(f"⭐🟢 {sym} ALINABİLİR (sessiz takipteki hissen{', takası kilitli: ilk 5 kurum %' + str(tk_['top5']) if tk_ and tk_.get('kilit') else ''}): {p:.2f} TL (%{chg:+.1f})\n"
            f"• {R:.2f} direncini kırdı, hacim temposu {tempo_son / tempo_once:.1f}×\n"
            f"• piyasadan güçlü: 20 günde %{g20:+.1f} (BIST 100 %{xu20:+.1f})\n"
            f"Plan: stop {R * 0.98:.2f} (direncin %2 altı) · hedef {R2:.2f}" if R2 else "Plan: stop {:.2f}".format(R * 0.98))
        hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": gun, "sym": sym, "tur": "ozel", "karar": "al", "p": round(p, 4)})
        KIRLI[0] = True


def izle_listesi():
    """Sitede "📌 Canlı'ya ekle" ile eklenen hisseler (Supabase, sadece hisse kodları); 3 sn'de bir okunur.
    supabase_izle.sql bir kez çalıştırılmadıysa boş döner."""
    if time.time() - _IZLE["t"] >= 3 and KEY and SB_URL:      # 3 sn'de bir: seçtiğin hisse birkaç saniyede canlıya gelir
        _IZLE["t"] = time.time()
        try:
            secret = hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest()
            r = sb_rpc("bist_sunucu_izle", {"p_secret": secret, "p_u": SAHIP})
            _IZLE["liste"] = [str(x).upper()[:12] for x in (r or []) if isinstance(x, str)][:15]
        except Exception as e:
            if not _IZLE.get("uyar"):
                print("izleme listesi okunamadı (supabase_izle.sql çalıştırıldı mı?):", repr(e)[:150])
                _IZLE["uyar"] = True
    return _IZLE["liste"]


_ROBOT = {"t": 0, "liste": []}


def robot_semboller():
    """Site robotunun elindeki hisseler (docs/site_robot.json): sadece canlı fiyatları için izlenir (kart açılmaz)."""
    if time.time() - _ROBOT["t"] >= 300:
        _ROBOT["t"] = time.time()
        try:
            _ROBOT["liste"] = [p_["s"] for p_ in json.load(open(os.path.join("docs", "site_robot.json"), encoding="utf-8")).get("acik", [])]
        except Exception:
            _ROBOT["liste"] = []
    return _ROBOT["liste"]


_BY = {}                # data.json hisseleri (devre kesici süre tahmini için)
SON_FIYAT = {}          # son canlı fiyatlar {sym: [fiyat, gün %]} (site robotu kartı canlı değer için)


def alt_semboller(data):
    by = {x["s"] for x in data.get("stocks", [])}
    return list(dict.fromkeys([s_ for s_ in _SATILAN if s_ in by] + [a["s"] for a in alt_liste(data)] + [s_ for s_ in izle_listesi() if s_ in by]))


def canli_skor(p, d1, bars, seviye):
    """Alternatiflerin GÜN İÇİ sırası (test edilmedi, gösterim): endekse göre bugünkü performans, açılışa göre konum,
    alıcı baskısı; canlı karar ÇIK/DİKKAT ise geri düşer. Döner: (skor, etiket)."""
    xc = (XU_SON or {}).get("chg") or 0
    bug = [b for b in bars if b[0] >= int(datetime.fromisoformat(f"{now().date()}T00:00:00").replace(tzinfo=TZ).timestamp())]
    ao = (p / bug[0][1] - 1) * 100 if bug and bug[0][1] else 0
    gb = [b for b in bug if len(b) > 5 and b[5] > 0]
    al = sum(b[5] for b in gb if b[4] > b[1]); sa = sum(b[5] for b in gb if b[4] < b[1])
    ab = al / (al + sa) * 100 if al + sa else 50
    sk = ((d1 or 0) - xc) + 0.5 * ao + (ab - 50) / 25 + {"cik": -10, "dikkat": -3}.get(seviye, 0)
    et = "🔴 bugün zayıf" if (sk <= -1.5 or seviye == "cik") else "🟢 bugün güçlü" if sk >= 1 else "🟡 nötr"
    return round(sk, 2), et, round(ab)


def ajan_gorus(sym, p, stop, bars, base, onceki, yakin=True, seviye=None):
    """🤖 ÇIK'a yakınken "ben olsam ne yapardım": anlık duruma bakan kural tabanlı görüş.
    Test dayanağı: hisse endeks yükselirken stopa iniyorsa tek başına zayıf (iğne testi: ertesi gün ort. -%1,7);
    stopa yaklaşınca çıkmak ortalamada kalmaktan %0,3 iyi (uyarı testi) — ama bu ortalama; aşağıdaki işaretler tek tek test edilmedi."""
    if not stop or not p or p <= stop:
        return None
    eksi, arti = [], []
    uz = (p / stop - 1) * 100
    if uz < 1.0:
        eksi.append(f"stopa sadece %{uz:.1f} var")
    xu = XU_SON or {}
    xc = xu.get("chg")
    d1 = (p / onceki - 1) * 100 if onceki else None
    if xc is not None and d1 is not None:
        if xc > 0.3 and d1 < 0:
            eksi.append(f"piyasa yükselirken (BIST 100 %{xc:+.1f}) bu hisse düşüyor: tek başına zayıflık (testte en kötü durum)")
        elif xc < -0.5:
            arti.append(f"düşüş piyasa geneli (BIST 100 %{xc:+.1f}): hisseye özel bir sorun görünmüyor")
    gb = [b for b in (bars or []) if len(b) > 5 and b[5] > 0][-6:]
    al = sum(b[5] for b in gb if b[4] > b[1]); sa = sum(b[5] for b in gb if b[4] < b[1])
    if al + sa > 0:
        ab = al / (al + sa) * 100
        if ab <= 40:
            eksi.append(f"son 30 dk satıcılar baskın (alıcı %{ab:.0f})")
        elif ab >= 60:
            arti.append(f"son 30 dk alıcılar geri geliyor (alıcı %{ab:.0f})")
    if bars:
        dip = min(b[3] for b in bars)
        if p <= dip * 1.003:
            eksi.append("fiyat günün dibinde")
        elif p >= dip * 1.01:
            arti.append(f"günün dibinden (%{(p / dip - 1) * 100:.1f}) toparlanmış")
    for z in ((base or {}).get("sr") or {}).get("kisa") or []:
        if isinstance(z, dict) and z.get("f") and stop * 0.995 <= z["f"] < p:
            arti.append(f"stopun hemen üstünde/yakınında destek var ({z['f']:.2f})")
            break
    if not yakin:                       # stop uzakta: "tutar mıydım?"
        if seviye == "dikkat":          # resmi durumla çelişmesin: sistem DİKKAT diyorsa görüş de bunu söyler
            return {"karar": "kararsiz", "metin": "Tutardım ama dikkatli: sistem DİKKAT diyor, stopa sadık kal", "eksi": eksi[:4], "arti": arti[:4]}
        if len(eksi) >= 2 and len(eksi) > len(arti):
            return {"karar": "kararsiz", "metin": "Tutardım ama dikkatli izlerdim: zayıflama işaretleri var", "eksi": eksi[:4], "arti": arti[:4]}
        return {"karar": "bekle", "metin": "Ben olsam tutardım", "eksi": eksi[:4], "arti": arti[:4] or ["stop uzakta, durum TUT"]}
    if len(eksi) >= 2 and len(eksi) > len(arti):
        karar_ = "cik"
        metin = "Ben olsam çıkardım"
    elif len(arti) > len(eksi):
        karar_ = "bekle"
        metin = "Beklemeye değer: stop seni zaten koruyor"
    else:
        karar_ = "kararsiz"
        metin = "Kararsız: stopa güven, kendiliğinden çıkar"
    return {"karar": karar_, "metin": metin, "eksi": eksi[:4], "arti": arti[:4]}


def _guvenli(f, *a):
    try:
        return f(*a)
    except Exception as e:
        print("görüş hatası:", repr(e)[:120])
        return None


def alim_gorus(sym, p, stop, hedef, base, bars, onceki, k, cs_, piyasa, hold):
    """🛒 Elinde olmayan hisse için "bugün alır mıydım?": anlık duruma bakan kural tabanlı görüş.
    Testte işe yarayan tek alım kuralı piyasadan güçlü gitmek (+%2,7/işlem); diğer işaretler risk/zamanlama uyarısıdır, tek tek test edilmedi."""
    if not p or not base:
        return None
    arti, eksi = [], []
    puan = 0
    en = (piyasa or {}).get("endeks") or {}
    d20, xd20 = base.get("d20"), en.get("d20")
    if d20 is not None and xd20 is not None:
        fark = d20 - xd20
        if fark >= 5:
            arti.append(f"son 20 günde piyasadan %{fark:.0f} güçlü (testte işe yarayan tek alım kuralı)"); puan += 2
        elif fark < 0:
            eksi.append(f"son 20 günde piyasadan zayıf (%{fark:.0f})"); puan -= 2
    e20 = base.get("e20")
    if e20 and p > e20 * 1.25:
        eksi.append(f"20 günlük ortalamanın %{(p / e20 - 1) * 100:.0f} üstünde: çok ısınmış, geri çekilme riski"); puan -= 1
    d1 = (p / onceki - 1) * 100 if onceki else None
    if d1 is not None:
        if d1 >= 7:
            eksi.append(f"bugün zaten %{d1:.1f} yükselmiş: kovalamak riskli"); puan -= 1
        elif d1 <= -7:
            eksi.append(f"bugün %{d1:.1f} düşüyor: düşen bıçağı tutma"); puan -= 1
    if cs_:
        if cs_[2] is not None and cs_[2] >= 60:
            arti.append(f"gün içi alıcılar baskın (alıcı %{cs_[2]:.0f})"); puan += 1
        elif cs_[2] is not None and cs_[2] <= 40:
            eksi.append(f"gün içi satıcılar baskın (alıcı %{cs_[2]:.0f})"); puan -= 1
    gb = [b for b in (bars or []) if len(b) > 5]
    if gb:
        tepe, dip = max(b[2] for b in gb), min(b[3] for b in gb)
        if tepe > dip and (tepe - p) / (tepe - dip) > 0.7 and (d1 or 0) < 0:
            eksi.append("fiyat günün dibine yakın, toparlanma yok"); puan -= 1
    if k and k.get("seviye") in ("cik", "dikkat"):
        neden = (k.get("cik") or k.get("dikkat") or [""])[0]
        eksi.append(f"sistem şu an {'ÇIK' if k['seviye'] == 'cik' else 'DİKKAT'} diyor" + (f": {neden}" if neden else "")); puan -= 1
    if stop and p > stop:
        r = (p - stop) / p * 100
        if r > 12:
            eksi.append(f"stop %{r:.0f} aşağıda: tek hareketle büyük kayıp, lotu küçük tut")
    elif stop and p <= stop:
        eksi.append("fiyat plan stopunun altında"); puan -= 2
    if en.get("piyasa_ok") is False:
        eksi.append("piyasa zayıf (BIST 100 50 günlük ortalamanın altında): riski yarıya indir")
    m = now().hour * 60 + now().minute
    if 10 * 60 <= m < 10 * 60 + 15:
        eksi.append("açılışın ilk 15 dk'sı gürültülü: 10:15'i beklerdim")
    if puan >= 2:
        karar_, metin = "al", "Bugün alırdım"
    elif puan >= 0 and len(arti) >= 1:
        karar_, metin = "kararsiz", "Alırdım ama az lotla, stopu koyarak"
    elif puan >= 0:
        karar_, metin = "kararsiz", "Kararsız: güçlü bir neden yok, beklerdim"
    else:
        karar_, metin = "alma", "Bugün almazdım"
    plan = ""
    if stop and p > stop and karar_ != "alma":
        plan = f"Plan: stop {stop:.2f}" + (f" · hedef {hedef:.2f}" if hedef else "") + lot_text(hold, p, stop)
    return {"karar": karar_, "metin": metin, "eksi": eksi[:5], "arti": arti[:4], "plan": plan, "alim": True}


GUN_DETAY = []
_AY_CAPA = {}     # alım yeri çapası (gün içi): yükselişte yukarı taşınır, düşüşte sabit kalır
_SON_DURUM = {}   # sembol → sistemin o anki görüşü (seviye, alım görüşü): işlem anında karneye yazılır
KIRLI = [False]      # canli_yaz içinde hold değiştiyse (görüş kaydı, hedef bildirimi) izleme döngüsü kaydetsin


def gorus_analiz(hold):
    hold_ref[0] = hold
    """🧪 Ajan görüşlerinin sonucu: görüş anındaki fiyattan o günün kapanışına, 1 ve 5 işlem günü sonrasına getiri.
    "Ben olsam çıkardım" doğruysa sonrasında fiyat DÜŞMELİ; "beklemeye değer"/"alırdım" doğruysa YÜKSELMELİ.
    Karşılaştırma: aynı türdeki TÜM görüşlerin ortalaması (kontrol)."""
    import yfinance as yf
    L = [z for z in hold.get("gorus_log", []) if z.get("p")]
    if not L:
        return None
    syms = sorted({z["sym"] for z in L})
    kap = {}
    for s_ in syms:
        try:
            df = yf.Ticker(s_ + ".IS").history(period="3mo", interval="1d", auto_adjust=False)
            kap[s_] = [(str(i.date()), float(c)) for i, c in zip(df.index, df["Close"]) if c == c]
        except Exception:
            pass
    def ileri(sym, gun, n):
        seri = kap.get(sym) or []
        idx = next((i for i, (d, _) in enumerate(seri) if d >= gun), None)
        if idx is None or seri[idx][0] != gun or idx + n >= len(seri):
            return None
        return seri[idx + n][1]
    G = {}
    for z in L:
        for ad, n in (("gun", 0), ("g1", 1), ("g5", 5)):
            c = ileri(z["sym"], z["gun"], n)
            if c is None:
                continue
            r = (c / z["p"] - 1) * 100
            for k_ in ((z["tur"], z["karar"]), (z["tur"], "_tum")):
                g = G.setdefault(k_, {"tur": k_[0], "karar": k_[1], "n": 0})
                g.setdefault(ad, []).append(r)
    out = []
    for g in G.values():
        o = {"tur": g["tur"], "karar": g["karar"]}
        for ad in ("gun", "g1", "g5"):
            v = g.get(ad) or []
            o[ad] = {"n": len(v), "ort": round(sum(v) / len(v), 2) if v else None, "yukari": round(sum(r > 0 for r in v) / len(v) * 100) if v else None}
        out.append(o)
    return {"guncel": now().isoformat(timespec="minutes"), "kayit": len(L), "gruplar": out}


hold_ref = [None]


def gorus_ozet_metin(A):
    if not A:
        return ""
    ad = {("tut", "bekle"): "🟢 'Tutardım / beklemeye değer'", ("tut", "cik"): "🔴 'Ben olsam çıkardım'", ("tut", "kararsiz"): "🟡 'Kararsız/dikkatli'",
          ("alim", "al"): "🛒 'Bugün alırdım'", ("alim", "alma"): "🚫 'Bugün almazdım'", ("alim", "kararsiz"): "🤔 'Az lotla/beklerdim'",
          ("dip", "al"): "🎣 'Dipten dönüyor' (sattıkların)", ("dip_genel", "al"): "🎣 'Sert düşüşten dönüyor' (tüm hisseler)",
          ("zirve", "sat"): "🔺 'Zirveden dönüyor' (elindeki)", ("kalkis", "al"): "🚀 'Tabandan güçlü kalkış'",
          ("devre", "al"): "🟢⚡ 'Devre sonrası yukarı eşleşti'", ("sr", "kirilim"): "🧱🚀 'Direnci kırıyor'", ("sr", "destek"): "🧱🎯 'Desteğe çekildi'",
          ("seri", "aday"): "🔁 'Seri tavan adayı'", ("takas", "kilit"): "🔐 'Takas kilitleniyor'", ("takas", "yogun"): "🔐 'Takas yoğun'", ("takas", "dagnik"): "🔐 'Takas dağınık'", ("seri", "sabah"): "🚀🔁 'Dün tavan, bugün de güçlü açtı'"}
    by = {(g["tur"], g["karar"]): g for g in A["gruplar"]}
    sat = [f"🧪 AJAN GÖRÜŞLERİ KARNESİ ({A['kayit']} görüş kaydı)"]
    for tur in ("tut", "alim", "dip", "dip_genel", "zirve", "kalkis", "devre", "sr", "seri", "takas"):
        kon = by.get((tur, "_tum"))
        for k_, isim in ad.items():
            if k_[0] != tur or k_ not in by:
                continue
            g = by[k_]["g1"]
            if not g["n"]:
                continue
            ks = f" (tüm görüşler %{kon['g1']['ort']:+.2f})" if kon and kon["g1"]["ort"] is not None else ""
            sat.append(f"{isim}: n={g['n']} · 1 gün sonra ort. %{g['ort']:+.2f}{ks} · yükselen %{g['yukari']}")
    ay = [(k_, by[("alimyeri", k_)]) for k_ in ("hemen", "ideal", "derin") if ("alimyeri", k_) in by]
    if ay:
        sat.append("🎯 Alım yeri karnesi (alış fiyatından sonra, gün sonu / 1 gün / 5 gün):")
        for k_, g in ay:
            sat.append(f"  {k_}: n={g['gun']['n']} · gün sonu %{(g['gun']['ort'] or 0):+.2f} · 1g %{(g['g1']['ort'] or 0):+.2f} · 5g %{(g['g5']['ort'] or 0):+.2f}")
        n_h = by.get(("alimyeri", "hemen"), {}).get("gun", {}).get("n") or 0
        n_i = by.get(("alimyeri", "ideal"), {}).get("gun", {}).get("n") or 0
        if n_h:
            sat.append(f"  İdeal seviye gösterilen hisselerin %{n_i / n_h * 100:.0f}'inde geldi (gelmeyenlerde alım kaçtı).")
    GT = [z for z in (hold_ref[0] or {}).get("gece_takip", []) if "acilis" in z and z["tip"] == "aday"] if hold_ref[0] else []
    if GT:
        sat.append(f"🌙 Gece adayları: {len(GT)} tahmin · artı açılan %{sum(z['acilis'] > 0 for z in GT) / len(GT) * 100:.0f} · ort. açılış %{sum(z['acilis'] for z in GT) / len(GT):+.2f} (beklenen %{sum(z['tahmin'] for z in GT) / len(GT):+.2f})")
    sat.append("Çıkardım dediklerinde sonrası EKSİ ise zarardan kaçırıyor; beklemeye değer/alırdım dediklerinde ARTI ise haklı. "
               "30+ kayıt olmadan sonuç şans olabilir.")
    return "\n".join(sat)


def alim_yeri(p, bars, base, stop, hedef, onceki):
    """🎯 Alım yeri (profesyonel bakış): kovalamak yerine fiyatın geri çekileceği makul seviyeler.
    • VWAP (günün hacim ağırlıklı ortalama fiyatı): kurumsal alıcıların referansı; trend günlerinde geri çekilmeler genelde burada karşılanır
    • en yakın kısa vade destek (altta)  • açılış fiyatı / dünkü kapanış (yuvarlak referanslar)
    Seviyeler fiyatın en fazla 1 ATR altında ve plan stopunun üstünde olmalı. Döner: ideal, aralık, agresif, gerekçe, risk/ödül. SINANMADI."""
    if not p:
        return None
    atr = (base or {}).get("atrp") or 3
    bug = [b for b in (bars or []) if len(b) > 5]
    adaylar = []
    vol = sum(b[5] for b in bug)
    if vol > 0:
        vwap = sum((b[2] + b[3] + b[4]) / 3 * b[5] for b in bug) / vol
        adaylar.append((vwap, "günün ortalama fiyatı (VWAP)"))
    for z in ((base or {}).get("sr") or {}).get("kisa") or []:
        if isinstance(z, dict) and z.get("f") and z["f"] < p:
            adaylar.append((z["f"] * 1.003, f"destek {z['f']:.2f} (hemen üstü)"))
    if bug and bug[0][1]:
        adaylar.append((bug[0][1], "bugünkü açılış"))
    if onceki:
        adaylar.append((onceki * 1.002, "dünkü kapanış"))
    alt_sinir = max(p * (1 - atr / 100), (stop or 0) * 1.01)
    uygun = sorted([(f, n) for f, n in adaylar if alt_sinir <= f <= p * 0.998], key=lambda z: -z[0])
    if uygun:
        ideal, neden = uygun[0]
        derin = uygun[1][0] if len(uygun) > 1 else max(alt_sinir, ideal * (1 - atr / 300))
    else:
        ideal, neden = p * (1 - atr / 400), "yakında destek yok: günlük oynaklığın çeyreği kadar geri çekilme"
        derin = p * (1 - atr / 200)
    ideal, derin = round(ideal, 2), round(min(derin, ideal), 2)
    rr = round((hedef - ideal) / (ideal - stop), 1) if hedef and stop and ideal > stop else None
    rr_simdi = round((hedef - p) / (p - stop), 1) if hedef and stop and p > stop else None
    return {"ideal": ideal, "derin": derin, "agresif": round(p, 2), "neden": neden, "rr": rr, "rr_simdi": rr_simdi,
            "uzak": round((ideal / p - 1) * 100, 1)}


def gun_satis_bolgesi(h, x, base, plan=None):
    """🎯 Bugünün çıkış fiyatı (elindeki hisse): günde BİR KEZ hesaplanır, fiyat yükseldikçe yukarı kaçmaz (plan: günün kaydı).
    Açılıştan tipik gün içi yükseliş (0,6 × ATR) ile üstteki en yakın kısa vade direncin KÜÇÜĞÜ; maliyetin en az %1 üstü.
    Hesap o anki fiyata değil güne sabitlenmiş fiyata bakar: açılış (bugün aldıysan alış fiyatın). SINANMADI: karnesi ölçülür."""
    p, atr, gun, cost = x.get("p"), base.get("atrp") or 0, x.get("gun"), h.get("cost")
    if not p or not atr or not gun:
        return None
    if not plan or plan.get("gun") != gun or plan.get("cost") != cost:      # yeni gün ya da maliyet değişti (yeni alış / düzeltme)
        ac = gun_acilis(x) or x.get("onceki") or p
        ref = cost if h.get("date") == gun and cost else ac
        tipik = ac * (1 + 0.6 * atr / 100)
        direncler = sorted(z["f"] for z in ((base.get("sr") or {}).get("kisa") or []) if isinstance(z, dict) and z.get("f") and z["f"] > ref * 1.005)
        aday, neden = tipik, f"açılıştan ({ac:.2f}) tipik gün içi yükseliş (0,6×ATR %{atr:.1f})"
        if direncler and direncler[0] < tipik:
            aday, neden = direncler[0] * 0.997, f"üstteki ilk direncin ({direncler[0]:.2f}) hemen altı: satıcılar orada birikir"
        if cost and aday < cost * 1.01:
            aday, neden = cost * 1.01, "maliyetin %1 üstü (masraf + küçük kâr)"
        aday = min(aday, (x.get("onceki") or p) * 1.0995)
        plan = {"gun": gun, "cost": cost, "fiyat": round(aday, 2), "neden": neden}
    return dict(plan, kar_tl=round((plan["fiyat"] - cost) * h["lot"]) if h.get("lot") and cost else None)


def gun_acilis(x):
    """Kartın gösterdiği günün açılışı: resmi açılış; yoksa 10:00'dan sonraki ilk mum."""
    t10 = int(datetime.fromisoformat(f"{x['gun']}T10:00:00").replace(tzinfo=TZ).timestamp())
    return x.get("acilis") or next((b[1] for b in (x.get("bars") or []) if b[0] >= t10), None)


_GECE = {"t": 0, "j": None}


def gece_tablo():
    if time.time() - _GECE["t"] > 3600:
        _GECE["t"] = time.time()
        _GECE["j"] = load_json(os.path.join("docs", "gece.json"), None)
    return _GECE["j"]


def gece_tahmin(G, likit, chg, kc, hc):
    """Gece tablosundan en özel güvenilir kova (n≥100, iki yılda da aynı yön); yoksa daha kaba kova."""
    def kv(v, S):
        for i in range(len(S) - 1):
            if S[i] <= v < S[i + 1]:
                return i
        return 0 if v < S[0] else len(S) - 2
    by = {(r["likit"], r["c"], r["k"], r["h"]): r for r in G["tablo"]}
    c_, k_, h_ = kv(chg, G["chg"]), kv(kc, G["kc"]), kv(hc, G["hc"])
    for key in ((likit, c_, k_, h_), (likit, c_, k_, -1), (likit, c_, -1, -1)):
        r = by.get(key)
        if r and r["gece"]["n"] >= 100:
            y1, y2 = r.get("gece_y1"), r.get("gece_y2")
            tutarli = bool(y1 and y2 and y1["ort"] * y2["ort"] > 0)
            return dict(r, tutarli=tutarli, anahtar=list(key))
    return None


def gece_karar(hold, data, out, mins, today):
    """🌙 17:40–18:00: elindekiler için "yarın iyi açılır mı?" (kal/çık) ve yarın yükselişle açılması beklenen adaylar.
    Dayanak: gece_test (2 yıl, tüm BIST): bugünkü değişim + kapanışın gün aralığındaki yeri + hacim → ertesi gün açılış boşluğu."""
    G = gece_tabla = gece_tablo()
    if not G or not G.get("tablo"):
        return None
    q = _HIZLI.get("tum") or {}
    by = {x["s"]: x for x in data.get("stocks", [])}
    def ozellik(sym, x=None):
        g = q.get(sym) or {}
        p = (x or {}).get("p") or g.get("c")
        chg = (x or {}).get("d1") if x else g.get("chg")
        h_, l_ = g.get("h"), g.get("l")
        if not p or chg is None or not h_ or not l_:
            return None
        kc = (p - l_) / (h_ - l_) if h_ > l_ else 0.5
        hac = (by.get(sym) or {}).get("hacim") or 0
        hc = (g.get("v") or 0) * p / (hac * 1e6) if hac else 1
        return {"p": p, "chg": chg, "kc": round(kc, 2), "hc": round(hc, 2), "likit": hac >= 20}
    elde = []
    for h in hold.get("hisseler", []):
        x = next((z for z in out if z["sym"] == h["sym"]), None)
        f = ozellik(h["sym"], x)
        if not f:
            continue
        t = gece_tahmin(G, f["likit"], f["chg"], f["kc"], f["hc"])
        if not t:
            continue
        gm, gt = t["gece"]["ort"], t["gece"]["t"]
        seviye = (x or {}).get("seviye")
        if gm >= 0.3 and gt >= 2 and t["tutarli"] and seviye != "cik":
            k_ = "kal"; m_ = f"Yarın iyi açılması bekleniyor: geçmişte benzer {t['gece']['n']} günde ertesi açılış ort. %{gm:+.2f} (%{t['gece']['yuk']:.0f}'i artıda)"
        elif (gm <= -0.2 and gt <= -2) or seviye == "cik":
            k_ = "cik"; m_ = (f"Yarın zayıf açılış bekleniyor: benzer {t['gece']['n']} günde ertesi açılış ort. %{gm:+.2f}" if gm <= -0.2 else "Sistem ÇIK diyor")
        else:
            k_ = "notr"; m_ = f"Belirgin bir beklenti yok: benzer {t['gece']['n']} günde ertesi açılış ort. %{gm:+.2f}" + (" (iki yılda tutarsız)" if not t["tutarli"] else "")
        elde.append({"sym": h["sym"], "karar": k_, "metin": m_, "gece": t["gece"], "gun2": t["gun2"], "oz": f})
        hold.setdefault("gece_oz", {})[h["sym"]] = dict(f, gun=today, gun2=t["gun2"]["ort"])
    aday = []
    tb = {(r["likit"], r["k"]): r for r in G["tablo"] if r.get("c") == "tavan_bozan"}
    for sym, g in q.items():
        f = ozellik(sym)
        if not f or not f["likit"]:
            continue
        hi_ = ((g.get("h") or 0) / (f["p"] / (1 + f["chg"] / 100)) - 1) * 100 if f["chg"] > -99 else 0
        tav_al = False
        if devre.kilit(f["p"], f["chg"]) == "tavan":      # tavanda kilitli (satıcı yok) → listeye girmez; tavanda SATICI varsa tavandan alınabilir: en güçlü gece kovası
            W_ = _WS.get(sym) or {}
            if not (W_.get("ask") and W_.get("bid") and W_.get("ask_size") and W_["ask"] <= W_["bid"] * 1.001 and time.time() - W_.get("t", 0) < 300):
                continue
            tav_al = True
        bozan = devre.kilit(g.get("h"), hi_) == "tavan"
        t = gece_tahmin(G, True, f["chg"], f["kc"], f["hc"])
        if bozan and tb.get((True, -1)) and tb[(True, -1)]["gece"]["n"] >= 50:
            t = dict(tb[(True, -1)], tutarli=bool(tb[(True, -1)].get("gece_y1") and tb[(True, -1)].get("gece_y2") and tb[(True, -1)]["gece_y1"]["ort"] * tb[(True, -1)]["gece_y2"]["ort"] > 0))
        if not t or not t["tutarli"] or t["gece"]["t"] < 2 or t["gece"]["ort"] < 0.15:
            continue
        x_ = by.get(sym) or {}
        # ✅ GÜVENDİĞİM: masrafı net geçen (ort > %0,4), çoğu artı açılan (≥%60), istatistik güçlü (t≥3), iki yılda da aynı yön,
        #    ve sitenin kendi görüşü ters değil (düşüş listesinde değil, 20 günde çökmemiş)
        guven = (t["gece"]["ort"] > G.get("masraf", 0.4) and t["gece"].get("yuk", 0) >= 60 and t["gece"]["t"] >= 3 and t["tutarli"]
                 and not x_.get("dus") and (x_.get("d20") or 0) > -15)
        aday.append({"sym": sym, "p": f["p"], "chg": f["chg"], "kc": f["kc"], "hc": f["hc"], "gece": t["gece"], "gun2": t["gun2"], "bozan": bozan, "tavan_al": tav_al,
                     "satici": (_WS.get(sym) or {}).get("ask_size") if tav_al else None,
                     "masraf_gecer": t["gece"]["ort"] > G.get("masraf", 0.4), "guven": guven})
    aday.sort(key=lambda z: (not z.get("guven"), -z["gece"]["ort"], -z["hc"]))
    return {"zaman": now().strftime("%H:%M"), "elde": elde, "aday": aday[:6], "masraf": G.get("masraf", 0.4)}


def gece_mesaj(R):
    tl = []
    tl.append("🌙 KAPANIŞA 5 DK: YARIN İÇİN KARAR")
    for e in R["elde"]:
        ik = {"kal": "🟢 KAL", "cik": "🔴 ÇIK", "notr": "🟡 NÖTR"}[e["karar"]]
        tl.append(f"\n{ik} — {e['sym']} {e['oz']['p']:.2f} (bugün %{e['oz']['chg']:+.1f}): {e['metin']}")
    gv = [a for a in R["aday"] if a.get("guven")][:2]
    if gv:
        tl.append("\n✅ GÜVENDİĞİM ADAY" + ("LAR" if len(gv) > 1 else "") + " (kapanışa 2-3 dk kala al → yarın açılış tepkisinde sat):")
        for a in gv:
            tl.append(f"⭐ {a['sym']} {a['p']:.2f}: benzer {a['gece']['n']} günün %{a['gece']['yuk']:.0f}'inde ertesi gün artı açıldı, ort. %{a['gece']['ort']:+.2f} "
                      f"(masrafı geçiyor, iki yılda da aynı yön)" + (f" · TAVANDA, tavanda {a['satici']:,.0f} lot satıcı var: tavandan emir gir".replace(",", ".") if a.get("tavan_al") and a.get("satici") else "") + (f"; açılıştan sonra ort. %{a['gun2']['ort']:+.2f} → açılışta sat" if a['gun2']['ort'] < 0 else ""))
    else:
        tl.append("\n✋ Bu akşam GÜVENDİĞİM aday yok: girme, nakitte kal; yarın sabah açılışta bakarız.")
    sr_ = (_HIZLI.get("seri") or [])[:5]
    if sr_:
        tl.append("\n🔁 BUGÜN TAVAN KAPATANLAR (momentum; yarın tavan/tavana yakın açarsa haber veririm):")
        for z in sr_:
            W_ = _WS.get(z[0]) or {}
            sat = W_.get("ask_size") if W_.get("ask") and W_.get("bid") and W_["ask"] <= W_["bid"] * 1.001 else 0
            tl.append(f"• {z[0]} {z[6]:.2f}: {z[1]}. gün tavan · {'kilitli' if z[2] else 'açıldı'} · hacim {z[3]} → testte ertesi gün tavan %{z[4]:.0f}, açılış ort. %{(z[5] or 0):+.1f}"
                      + (f" · tavanda {sat:,.0f} lot satıcı var".replace(",", ".") if sat else " · satıcı yok (alım zor)"))
    tl.append("Dayanak: 2 yıllık gece testi (bugünkü değişim + kapanışın gün içindeki yeri + hacim). Yatırım tavsiyesi değil, karar senin.")
    return "\n".join(tl)


def hafta_bas(d=None):
    d = d or now().date()
    return str(d - timedelta(days=d.weekday()))


def para_fiyat(x):
    """Para hesabında kullanılan fiyat: hızlı döngünün fiyatı 60 sn'den tazeyse o, değilse karttaki (mumlardan gelen) fiyat.
    5 dk'lık Yahoo mumları gecikebildiği için bakiye ve günlük kazanç geride kalmasın."""
    q_ = (_HIZLI.get("q") or {}).get(x["sym"]) or {}
    if q_.get("c") and time.time() - (_HIZLI.get("t") or 0) < 60 and x.get("gun") == str(now().date()):
        return float(q_["c"])
    return x["p"]


def hafta_devret(hold):
    """Cuma 18:05 karnesi hiç yazılamadıysa (iş kapandı, tatil) biten hafta son bilinen haliyle kaydedilir;
    yoksa o haftanın kazancı toplam bakiyeden silinirdi."""
    s_, hb = hold.get("hafta_son") or {}, hafta_bas()
    if not s_.get("hafta") or s_["hafta"] >= hb or any(z.get("hafta") == s_["hafta"] for z in hold.get("hafta_kayit") or []):
        return
    hold.setdefault("hafta_kayit", []).append({k_: s_.get(k_) for k_ in ("hafta", "kz", "det", "islem")} | {"neden": []})
    hold["hafta_kayit"] = hold["hafta_kayit"][-104:]
    if (hold.get("hafta_ref") or {}).get("hafta") != hb:
        hold["hafta_ref"] = {"hafta": hb, "fiyat": s_.get("fiyat") or {}}
    KIRLI[0] = True


def haftalik_kz(hold, out):
    """📅 Bu haftanın TL kazancı: bu hafta kapattığın işlemler (geçen cuma elindeyse o kapanıştan, değilse alış maliyetinden)
    + elindekilerin bu haftaki değişimi (bu hafta aldıysan maliyetten, değilse geçen cuma kapanışından). Çift sayım olmaz."""
    hb = hafta_bas()
    ref = (hold.get("hafta_ref") or {}).get("fiyat", {}) if (hold.get("hafta_ref") or {}).get("hafta") == hb else {}
    kz, det = 0.0, []
    for t in hold.get("islemler", []):
        if (t.get("satis_tarih") or "") >= hb and t.get("lot") and t.get("alis"):
            r = ref.get(t["sym"]) if (t.get("alis_tarih") or "") < hb and ref.get(t["sym"]) else t["alis"]
            v = t["lot"] * (t["satis"] - r); kz += v
            det.append(f"{t['sym']} satış {'+' if v >= 0 else '−'}{abs(v):,.0f}".replace(",", "."))
    for h in hold.get("hisseler", []):
        x = next((z for z in out if z["sym"] == h["sym"]), None)
        if not x or not h.get("lot"):
            continue
        r = h["cost"] if (h.get("date") or "") >= hb or not ref.get(h["sym"]) else ref[h["sym"]]
        v = h["lot"] * (para_fiyat(x) - r); kz += v
        det.append(f"{h['sym']} elinde {'+' if v >= 0 else '−'}{abs(v):,.0f}".replace(",", "."))
    return round(kz), det


def hafta_neden():
    """Bu hafta sitede/sistemde neler değişti: commit başlıklarından kısa özet (bot kayıtları hariç)."""
    try:
        subprocess.run(["git", "fetch", "-q", f"--shallow-since={hafta_bas()}", "origin", "main"], timeout=60)   # Actions sığ klon: haftanın geçmişini getir
        r = subprocess.run(["git", "log", "origin/main", f"--since={hafta_bas()} 00:00", "--format=%an|%s"], capture_output=True, text=True, timeout=20).stdout
        L = []
        for ln in r.splitlines():
            ad, _, sb = ln.partition("|")
            if ad == "bist-bot" or not sb:
                continue
            bas = sb.split(":")[0].strip()[:70]
            if bas and bas not in L:
                L.append(bas)
        return L[:10]
    except Exception:
        return []


def gun_hedef_tl(hold, out, gun_kz=None):
    """Günlük hedef (TL). Zorluk sabit kalsın diye yüzde: günün başındaki paranın %'si (para büyüdükçe TL hedef de büyür).
    21.12: 2.500 TL ÷ günün başındaki para. /gunhedef 3000 yazılırsa sabit TL'ye döner."""
    if not hold.get("hedef_tl_v3"):                    # 21.12 21:30: kullanıcı kararı: hedef hep sabit 2.500 TL
        hold["hedef_tl_v3"] = True
        hold.pop("gun_hedef_yuzde", None)
        hold["gun_hedef"] = 2500
        KIRLI[0] = True
    y = hold.get("gun_hedef_yuzde")
    if y:
        deger = sum((h.get("lot") or 0) * next((z["p"] for z in out if z["sym"] == h["sym"]), h["cost"]) for h in hold.get("hisseler", []))
        bas = deger - (gun_kz or 0) if deger else 0
        bas = bas or hold.get("sermaye") or 0
        if bas > 0:
            return round(bas * y / 100)
    # kilometre taşına göre: 100 bine kadar 2.500, 100 bin geçilince 5.000, 250 bin 10.000, 500 bin 20.000, 1 M 30.000 TL
    deger = sum((h.get("lot") or 0) * next((z["p"] for z in out if z["sym"] == h["sym"]), h["cost"]) for h in hold.get("hisseler", []))
    deger += max(0, nakit_hesap(hold))                 # toplam para (hisse + nakit): satınca hedef 2.500'e geri düşmesin
    bas = (deger - (gun_kz or 0)) if deger else 0
    if bas >= 100000:
        return 30000 if bas >= 1000000 else 20000 if bas >= 500000 else 10000 if bas >= 250000 else 5000
    return hold.get("gun_hedef") or 2500


def gunluk_kz(hold, data, out, today):
    """Bugünkü TL kazanç: elindekiler (bugün aldıysan maliyetinden, değilse dünkü kapanıştan) + bugün KAPATTIĞIN işlemlerin
    tamamının kârı (alış maliyetine göre; satış günü kazanılmış sayılır)."""
    global GUN_DETAY
    by = {x["s"]: x for x in data.get("stocks", [])}
    kz, var, det = 0.0, False, []
    for h in hold.get("hisseler", []):
        x = next((z for z in out if z["sym"] == h["sym"]), None)
        if not x or not h.get("lot"):
            continue
        ref = h["cost"] if h.get("date") == today else (x.get("onceki") or (by.get(h["sym"]) or {}).get("p"))
        if ref and h.get("date") != today and x.get("gun") != today:      # bugünün ilk işlemi gelmedi: kart hâlâ dünkü günü gösteriyor, dünkü hareket bugünün kazancı değildir
            ref = para_fiyat(x)
        if ref:
            v = h["lot"] * (para_fiyat(x) - ref); kz += v; var = True
            det.append([h["sym"], round(v), "elinde" + (" (bugün aldın, maliyetten)" if h.get("date") == today else " (dünkü kapanıştan)"), h["lot"], ref])
    for t in hold.get("islemler", []):
        if t.get("satis_tarih") == today and t.get("lot") and t.get("alis"):
            v = t["lot"] * (t["satis"] - t["alis"]); kz += v; var = True
            det.append([t["sym"], round(v), f"satış {t['satis']:.2f} (alış {t['alis']:.2f})"])
    GUN_DETAY = det
    return round(kz) if var else None


def gun_hedef_mesaj(hold, out, kz, hedef_g):
    tl = lambda v: f"{v:,.0f}".replace(",", ".")
    m = [f"🎯💵 GÜNLÜK HEDEFE GELDİN: bugün +{tl(kz)} TL (hedef {tl(hedef_g)} TL)"]
    h = (hold.get("hisseler") or [None])[0]
    x = next((z for z in out if h and z["sym"] == h["sym"]), None)
    if h and x and h.get("lot"):
        ref = h["cost"] if h.get("date") == str(now().date()) else (x.get("onceki") or h["cost"])
        kilit = round(max(stop0(h) or 0, ref + (x["p"] - ref) / 2), 2)
        if kilit < x["p"] * 0.995:
            m.append(f"\n🔒 Bugünkü kazancın yarısını kilitle: stopu {kilit:.2f}'e çek → dokun: https://t.me/{BOT_ADI}?start=stop_{h['sym']}_{round(kilit * 100)}")
        if x.get("seviye") in ("kar", "dikkat", "cik"):
            alt = [z for z in out if not z["tutulan"] and (z.get("alim") or {}).get("karar") == "al"]
            alt.sort(key=lambda z: -(z.get("canli_skor") or 0))
            if alt:
                a = alt[0]
                m.append(f"\n🔁 {h['sym']} zayıflıyor ({ {'kar': 'KÂR AL', 'dikkat': 'DİKKAT', 'cik': 'ÇIK'}[x['seviye']] }). Kârı alıp geçmek istersen en iyi aday: "
                         f"{a['sym']} {a['p']:.2f} TL — " + "; ".join((a['alim'].get('arti') or [])[:2]))
        else:
            m.append(f"\n✅ {h['sym']} durumu {('TUT' if x.get('seviye') == 'tut' else x.get('seviye'))}: testte güçlü trendde satmak kalmaktan kötüydü (ort. −%1,5). Satma; stopu yukarı çekip kârı koru.")
    m.append("\nHedefe gelince durmak da bir strateji: bugünkü kârı zarara çevirme.")
    return "\n".join(m)


def hedef_tarihi(hold, h, sym, p, base, today):
    """📅 Hedefe tahmini tarih; ilk tahmin kayda geçer (karnesi aylık raporda)."""
    import hedef_tarih
    is_gunu()                                                  # tatil listesi yüklensin
    T = hedef_tarih.tahmin(p, h.get("target"), base.get("atrp"), today, _TATIL["gun"], base.get("d5"))
    L = hold.setdefault("hedef_log", [])
    if T and h.get("lot") and hedef_tarih.kaydet(L, today, sym, p, h["target"], T, h.get("date")):
        KIRLI[0] = True
    ilk = next((z for z in reversed(L) if z["sym"] == sym and z["durum"] in ("bekliyor", "geldi") and z.get("alis") == h.get("date")), None)
    return dict(T or {}, ilk=ilk and ilk["gun"], durum=ilk and ilk["durum"]) if T or ilk else None


def hedef_karne_(hold, today):
    import hedef_tarih
    L = hold.get("hedef_log") or []
    return dict(hedef_tarih.karne(L, today, tatil=_TATIL["gun"]), son=[{k_: z.get(k_) for k_ in ("sym", "t0", "hedef", "gun", "durum", "gelis")} for z in L if z["durum"] != "degisti"][-8:])


def hedef_izle(hold, today, mins):
    """Her gün: hedefi gelen tahminler işaretlenir. Ayın son iş günü kapanıştan sonra aylık rapor (kaçarsa ertesi ayın ilk çalışmasında)."""
    import hedef_tarih
    L, tum = hold.get("hedef_log") or [], _HIZLI.get("tum") or {}
    if is_gunu() and 10 * 60 <= mins <= 18 * 60 + 30 and hedef_tarih.izle(L, today, lambda s_: (tum.get(s_) or {}).get("h"), _TATIL["gun"]):
        KIRLI[0] = True
    son_gun = is_gunu() and mins >= 18 * 60 + 12 and hedef_tarih.is_gunu_ekle(today, 1, _TATIL["gun"])[:7] != today[:7]
    ay = today[:7] if son_gun else str(now().date().replace(day=1) - timedelta(days=1))[:7]
    if any(k["ay"] == ay for k in hold.get("aylik_kayit", [])) or not any((t.get("satis_tarih") or "")[:7] == ay for t in hold.get("islemler", [])):
        return
    R = hedef_tarih.aylik(hold, ay, today, _TATIL["gun"])
    hold["aylik_kayit"] = (hold.get("aylik_kayit", []) + [R])[-36:]
    KIRLI[0] = True
    K, yz = R["hedef"], lambda v: "–" if v is None else f"%{abs(v):.1f}".replace(".", ",")
    say(f"🗓 AYLIK RAPOR ({ay[5:]}.{ay[:4]}): {R['tl']:+,.0f} TL\n".replace(",", ".") + f"{R['islem']} kapanan işlem, {R['kazanan']} tanesi kârlı · ortalama kazanç {yz(R['ort_kazanc'])}, ortalama kayıp {yz(R['ort_kayip'])}\n"
        + (f"📅 Hedef tarihleri: günü dolan {K['olculen']} tahminden {K['vaktinde']} tanesi zamanında geldi, {K['gec']} tanesi geç geldi" + (f", ortalama sapma {K['sapma']} iş günü".replace(".", ",") if K["sapma"] is not None else "")
           + ". İyi ayarlı bir tahminde yaklaşık yarısı zamanında gelir." if K["olculen"] else f"📅 Hedef tarihleri: {K['n']} tahmin kayıtta, günü dolan henüz yok."))


def canli_yaz(hold, data):
    """Elindeki hisseler + ilk 3 geçiş adayı için bugünün 5 dk mumlarını ve kararı Supabase'e (sadece senin hesabına) yazar.
    Seans içinde her çalışmada; seans dışında günde bir kez (son seansın grafiği kalsın diye)."""
    if not KEY or not data:
        return False
    today = str(now().date())
    mins = now().hour * 60 + now().minute
    seans = is_gunu() and 9 * 60 + 38 <= mins <= 18 * 60 + 30     # 09:40 açılış emir toplaması dahil
    iz_ = sorted(izle_listesi())
    if not seans and hold.get("canli_gun") == today and hold.get("canli_v") == CANLI_V and hold.get("canli_izle") == iz_:
        return False
    by = {x["s"]: x for x in data["stocks"]}
    held = {h["sym"]: h for h in hold["hisseler"]}
    syms = list(held) + [a for a in alt_semboller(data) if a not in held]
    import pandas as pd
    import yfinance as yf
    global _YF
    try:
        if not syms:
            _YF = (time.time(), syms, None)
        elif not _YF or time.time() - _YF[0] > 300 or _YF[1] != syms:
            _YF = (time.time(), syms, yf.download([x + ".IS" for x in syms], period="5d", interval="5m", group_by="ticker", auto_adjust=True, progress=False, threads=True))
        df = _YF[2]
    except Exception as e:
        print("canlı mum alınamadı:", repr(e))
        return False
    out = []
    TVK = {}
    if not seans:      # seans dışı: Yahoo 5 dk mumları kapanış seansını kaçırabiliyor (SANFM 6,29 yerine 6,21): resmi kapanışı TradingView'dan al
        try:
            TVK = {k_: v_["c"] for k_, v_ in (quotes_tv(syms, timeout=15, mod_guncelle=False) or {}).items() if v_.get("c")}
        except Exception as e:
            print("kapanış (TV) alınamadı:", repr(e)[:120])
    for sym in syms:
        try:
            d = df[sym + ".IS"] if isinstance(df.columns, pd.MultiIndex) else df
            d = d.dropna(subset=["Close"])
            prof = None
            if not d.empty:     # önceki günlerin aynı saate kadarki ortalama hacmi (hacmin "normal"i)
                ix_ = (d.index if d.index.tz is not None else d.index.tz_localize("UTC")).tz_convert(TZ)
                dk_ = now().hour * 60 + now().minute
                oncekiler = [g_ for g_ in sorted(set(ix_.date)) if g_ < max(ix_.date)]
                v_ = [float(d["Volume"][(ix_.date == g_) & ((ix_.hour * 60 + ix_.minute) < dk_)].sum()) for g_ in oncekiler]
                v_ = [x_ for x_ in v_ if x_ > 0]
                prof = round(sum(v_) / len(v_)) if v_ else None
            if not d.empty:     # sadece en son günün mumları (bugün henüz mum yoksa, ör. 09:40 açılış emir toplamasında: dünkü grafik)
                gun_ = (d.index if d.index.tz is not None else d.index.tz_localize("UTC")).tz_convert(TZ).date
                d = d[gun_ == max(gun_)]
        except Exception:
            continue
        base = by.get(sym)
        if base is None or d.empty:
            continue
        idx = d.index if d.index.tz is not None else d.index.tz_localize("UTC")
        bars = [[int(t.timestamp()), round(float(o), 4), round(float(hh), 4), round(float(lo), 4), round(float(c), 4), int(v or 0)]
                for t, o, hh, lo, c, v in zip(idx, d["Open"], d["High"], d["Low"], d["Close"], d["Volume"].fillna(0))]
        # Yahoo mumları ~15 dk geride: sonrasını sürekli izlemenin kurduğu gerçek zamanlı mumlarla tamamla
        lb = LIVE_BARS.get(sym) or {}
        bugun_ts = int(datetime.fromisoformat(f"{today}T00:00:00").replace(tzinfo=TZ).timestamp())
        if lb and any(t >= bugun_ts for t in lb) and (not bars or bars[-1][0] < bugun_ts):
            # seans başladı ama Yahoo'da bugünün mumu henüz yok (~15 dk gecikme): grafik bugünün gerçek zamanlı mumlarından kurulur
            bars, idx = [], pd.DatetimeIndex([pd.Timestamp(max(lb), unit="s", tz="UTC")])
        if lb:
            son = bars[-1][0] if bars else bugun_ts - 1
            bars += [[t, *[round(v, 4) for v in lb[t][:4]], int(lb[t][4]) if len(lb[t]) > 4 else 0] for t in sorted(lb) if t > son]
        # 🌅 09:55: teorik kart kalkar, bugünün boş grafiği açılış fiyatıyla başlar (sürekli işlem 10:00'da)
        ac_yok = False
        if seans and is_gunu() and mins >= 9 * 60 + 55 and (not bars or bars[-1][0] < bugun_ts):
            a_ = ACILIS[sym][1] if (ACILIS.get(sym) or (None,))[0] == today else None
            ac_yok, f_ = a_ is None, a_ or base["p"]
            bars, idx = [[bugun_ts + 36000, f_, f_, f_, f_, 0]], pd.DatetimeIndex([pd.Timestamp(bugun_ts + 36000, unit="s", tz="UTC")])
        s_ = copy.deepcopy(base)
        bar_day = str(idx[-1].tz_convert(TZ).date())
        # seans kapandıysa resmi kapanışı kullan (5 dk mumlar bazen son dakikaları eksik veriyor: SANFM 6,22 yerine 6,11 gibi)
        last = base["p"] if bar_day <= data.get("referans_gun", "") else bars[-1][4]
        if TVK.get(sym) and bar_day == today:      # bugünün resmi kapanışı (Yahoo eksik bıraktıysa)
            last = float(TVK[sym])
        # seans kapandıysa ve 5 dk mumlar kapanışa varmadan bittiyse: kapanış seansını (18:00-18:10) resmi kapanışla ekle,
        # yoksa grafik 6,11'de biter ama kapanış 6,22'dir
        if bars and (bar_day <= data.get("referans_gun", "") or (TVK.get(sym) and bar_day == today)) and abs(bars[-1][4] - last) > 1e-9:
            t_kap = int(datetime.fromisoformat(f"{bar_day}T18:05:00").replace(tzinfo=TZ).timestamp())
            if t_kap > bars[-1][0]:
                bars.append([t_kap, bars[-1][4], max(bars[-1][4], last), min(bars[-1][4], last), last, 0])
            else:
                bars[-1] = [bars[-1][0], bars[-1][1], max(bars[-1][2], last), min(bars[-1][3], last), last, bars[-1][5]]
        prev = base["p"] if data.get("referans_gun", "") < bar_day else (base.get("spark") or [None, base["p"]])[-2]
        s_["p"] = last
        s_["d1"] = round((last / prev - 1) * 100, 2) if prev else base.get("d1")
        s_["canli"] = bar_day == today and bar_day > data.get("referans_gun", "")   # gün içi: zirve/stop kapanışlarla
        if bars and bar_day > data.get("referans_gun", ""):
            s_["dh"] = max(b_[2] for b_ in bars if b_[0] >= bars[0][0])     # bugünün en yükseği (canlı mumlardan)
        ac_ = gun_acilis({"gun": bar_day, "bars": bars, "acilis": (ACILIS.get(sym) or (None, None))[1] if (ACILIS.get(sym) or (None,))[0] == bar_day else None}) or bars[0][1]
        h = held.get(sym)
        cand = next((a for a in alt_liste(data) if a["s"] == sym), None) or next((a for a in data.get("adaylar", []) if a["s"] == sym), None)
        if not h and not cand:           # 📌 izleme listesinden: plan stopu (2×ATR) ve hedefi (2R)
            from oneriler import plan_stop
            st0 = plan_stop(base["p"], base.get("atrp"))
            cand = {"s": sym, "stop": st0, "hedef": base["p"] + 2 * (base["p"] - st0), "guven": "izle"}
        try:
            if h:
                k = karar(s_, h["cost"], stop0(h), data["ayar"]["risk_min"], days_held=bd_held(h), target=h.get("target"),
                          peak=h.get("peak"), acilis=ac_, peak_canli=h.get("zirve_canli"))
                bd_ = bd_held(h) or 0                         # Telegram'daki süre kuralı kartta da geçerli
                if bd_ >= SURE_GUN and not (h.get("target") and last >= h["target"]) and KURAL_ACIK("sure_cik"):
                    k["cik"].append(f"süre doldu: {SURE_GUN} işlem gününde hedef 1 ({h.get('target') or 0:.2f}) gelmedi, para boşta beklemesin")
                    k["seviye"] = "cik"
            else:   # aday: "bugün alsaydım" gözüyle; plan güne sabit: seansta bugünkü açılıştan, seans dışında son fiyattan.
                    # Bot'un gerçekten koyacağı stop (plan_for + izleyen); kartta, grafikte ve alım görüşünde AYNI sayı
                ref_ = ac_ if seans and bar_day == today else last
                st_p, hd_p = plan_for(base, ref_)
                k = karar(s_, ref_, st_p, data["ayar"]["risk_min"], days_held=0, target=hd_p, peak=ref_)
                k["stop_neden"] = f"alırsan; {'bugünkü açılışa' if ref_ == ac_ else 'son fiyata'} ({ref_:.2f}) göre"
                cand = dict(cand or {}, stop=k["stop"], hedef=hd_p)
        except Exception:
            k = {"seviye": None, "stop": None, "stop_neden": "", "cik": [], "kar": [], "dikkat": [], "iyi": []}
        if h and sym in SINIR and k["seviye"] == "cik":       # Telegram'la aynı: mum kapanışı beklenirken ÇIK değil
            k["seviye"] = "dikkat"
            k["dikkat"] = ["⏳ ÇIK sınırında: 5 dk mum stopun altında kapanırsa ÇIK"] + k.get("dikkat", [])
        cs_ = None if h else canli_skor(last, s_["d1"], bars, k["seviye"])
        ht_ = _guvenli(hedef_tarihi, hold, h, sym, last, base, today) if h else None
        out.append({"sym": sym, "tutulan": bool(h), "hedef_tarih": ht_, "canli_skor": cs_ and cs_[0], "canli_etiket": cs_ and cs_[1], "alici": cs_ and cs_[2],
                    "guven": (cand or {}).get("guven"), "bars": bars, "acilis_bekle": ac_yok, "kapanis": last if bar_day == today and mins >= 18 * 60 + 8 else None, "gun": bar_day, "p": last, "d1": s_["d1"], "onceki": prev, "sr": sr_canli(base.get("sr"), last, bars), "devre": ({k_: DK[sym].get(k_) for k_ in ("yon", "ref", "tef", "t0", "tef_var", "toplama_bit", "bitis")} if DK.get(sym, {}).get("aktif") else DEVRE.aktif(sym)), "muzayede": ({k_: MZ[sym].get(k_) for k_ in ("evre", "asama", "ref", "tef", "stop", "t0", "kaynak")} if MZ.get(sym) and MZ[sym].get("evre") == muzayede_evre()[0] and MZ[sym].get("gun") == str(now().date()) else None),
                    "hacim_normal": prof, "acilis": (ACILIS.get(sym) or (None, None))[1] if (ACILIS.get(sym) or (None,))[0] == bar_day else None, "tik": [z for z in LIVE_TIK.get(sym, []) if z[0] >= bugun_ts][-1500:] if (bar_day == today and h) else [], "seviye": k["seviye"], "stop": k.get("bugun_stop") or k["stop"], "kademeli": k["stop"],
                    "stop_neden": ("bugünkü seviye: açılış - günlük hareket payı" if k.get("gunluk_stop") and k["gunluk_stop"] > k["stop"] else k["stop_neden"]), "cik": k["cik"][:3], "kar": k["kar"][:3],
                    "dikkat": k["dikkat"][:3], "iyi": k["iyi"][:2], "yakin": k.get("yakin", [])[:4], "gorus": (ajan_gorus(sym, last, k.get("bugun_stop") or k["stop"], [b_ for b_ in bars if b_[0] >= bugun_ts], base, prev, yakin=bool(k.get("yakin")), seviye=k["seviye"]) if h and k["seviye"] != "cik" else None), "cost": h.get("cost") if h else None,
                    "lot": h.get("lot") if h else None, "target": h.get("target") if h else None, "plan_hedef": None if h else (cand or {}).get("hedef"),
                    "isaret": [[int(datetime.fromisoformat(f"{z['gun']}T{z['saat']}:00").replace(tzinfo=TZ).timestamp()), z["tip"], z["p"], z.get("lot")]
                               for z in hold.get("isaret", []) if z["sym"] == sym and z["gun"] == bar_day],
                    "alim_yeri": None if h else _guvenli(alim_yeri, last, [b_ for b_ in bars if b_[0] >= bugun_ts], base, (cand or {}).get("stop"), (cand or {}).get("hedef"), prev),
                    "alim": None if h else _guvenli(alim_gorus, sym, last, (cand or {}).get("stop"), (cand or {}).get("hedef"), base,
                                                       [b_ for b_ in bars if b_[0] >= bugun_ts], prev, k, cs_, data.get("piyasa"), hold)})
    # 🌙✔ dünkü gece tahminleri tuttu mu? (10:02 sonrası, bir kez): açılış / dünkü kapanış
    if seans and 10 * 60 + 2 <= mins <= 10 * 60 + 30 and hold.get("gece_kontrol") != today:
        try:
            q_ = _HIZLI.get("tum") or {}
            gs_ = hold.get("gece_son") or {}
            if gs_.get("gun") and gs_["gun"] < today and not any(z["gun"] == gs_["gun"] for z in hold.get("gece_takip", [])):
                for a_ in gs_.get("aday", []):          # bildirim kaydı yoksa (ilk gün) son paneldeki adaylar
                    hold.setdefault("gece_takip", []).append({"gun": gs_["gun"], "sym": a_["sym"], "tip": "aday", "p": round(a_["p"], 4), "tahmin": a_["gece"]["ort"], "yuk": a_["gece"]["yuk"]})
            bek = [z for z in hold.get("gece_takip", []) if z["gun"] < today and "acilis" not in z]
            if bek and q_:
                for z in bek:
                    g_ = q_.get(z["sym"]) or {}
                    if g_.get("o") and g_.get("c") and g_.get("chg") is not None:
                        onc = g_["c"] / (1 + g_["chg"] / 100)
                        z["acilis"] = round((g_["o"] / onc - 1) * 100, 2)
                        z["kap_fark"] = round((onc / z["p"] - 1) * 100, 2)      # 17:55 fiyatı ile gerçek kapanış farkı
                dun = [z for z in bek if "acilis" in z]
                if dun:
                    hold["gece_kontrol"] = today
                    KIRLI[0] = True
                    ad_ = [z for z in dun if z["tip"] == "aday"]
                    tut_ = sum(z["acilis"] > 0 for z in ad_)
                    tum_ = [z for z in hold["gece_takip"] if z["tip"] == "aday" and "acilis" in z]
                    oran = sum(z["acilis"] > 0 for z in tum_) / len(tum_) * 100 if tum_ else 0
                    say("🌙✔ DÜNKÜ GECE TAHMİNLERİ — AÇILIŞ\n"
                        + "\n".join(f"{'✅' if z['acilis'] > 0 else '❌'} {z['sym']}: açılış %{z['acilis']:+.2f} (beklenen %{z['tahmin']:+.2f})"
                                     + ("" if z["tip"] == "aday" else f" · elindeki, karar {z['tip'].upper()}") for z in dun)
                        + (f"\nBugün: {tut_}/{len(ad_)} aday artı açıldı · şimdiye kadar {len(tum_)} adayda %{oran:.0f}" if ad_ else "")
                        + "\n(Test beklentisi: bu adaylarda ~%53–59 artı açılış; tek gün şans, haftalar sonra anlamlı.)")
        except Exception as e:
            print("gece kontrol:", repr(e)[:150])
    # 🌅 sabah açılış tepkisi: dün akşam gece kararı verilen elindeki hisseler için "açılışta sat mı, tut mu?" (10:01–10:15, bir kez)
    if seans and 10 * 60 + 1 <= mins <= 10 * 60 + 15 and hold.get("sabah_haber") != today:
        try:
            msj = []
            for h in hold.get("hisseler", []):
                oz = (hold.get("gece_oz") or {}).get(h["sym"])
                x = next((z for z in out if z["sym"] == h["sym"]), None)
                if not oz or oz.get("gun") == today or not x or not x.get("onceki") or not x.get("acilis"):
                    continue
                gap = (x["acilis"] / x["onceki"] - 1) * 100
                g2 = oz.get("gun2")
                kz = (x["p"] / h["cost"] - 1) * 100
                if g2 is not None and g2 < -0.2 and gap > 0:
                    msj.append(f"🌅 {h['sym']} açılış %{gap:+.1f}, şimdi {x['p']:.2f} (maliyete %{kz:+.1f}). Geçmişte bu tip geceden sonra açılıştan kapanışa ort. %{g2:+.2f}: "
                               f"AÇILIŞ TEPKİSİNDE SATMAK daha iyiydi.\nSattıysan dokun: https://t.me/{BOT_ADI}?start=isl_s_{h['sym']}_{round(x['p'] * 100)}_{h.get('lot') or 0}_{now().strftime('%H%M')}")
                elif g2 is not None:
                    msj.append(f"🌅 {h['sym']} açılış %{gap:+.1f}, şimdi {x['p']:.2f} (maliyete %{kz:+.1f}). Geçmişte bu tip geceden sonra açılıştan kapanışa ort. %{g2:+.2f}: "
                               + ("tutmak satmaktan kötü değildi." if g2 >= -0.2 else "açılış eksi geldi; stop seni korur."))
            if msj:
                hold["sabah_haber"] = today
                KIRLI[0] = True
                say("\n\n".join(msj) + "\nOrtalamaya dayalı; karar senin.")
        except Exception as e:
            print("sabah tepkisi:", repr(e)[:150])
    # 🌙 kapanışa 20 dk: yarın için kal/çık + gece adayları (sitede 17:40'tan itibaren; Telegram 17:45'te bir kez)
    gece_ = None
    if seans and 17 * 60 + 40 <= mins <= 18 * 60 + 10 and time.time() - (_HIZLI.get("tum_t") or 0) < 120:
        try:
            gece_ = gece_karar(hold, data, out, mins, today)
            if gece_ and mins >= 17 * 60 + 55 and hold.get("gece_haber") != today:
                hold["gece_haber"] = today
                KIRLI[0] = True
                GT = hold.setdefault("gece_takip", [])
                for a_ in gece_["aday"]:
                    GT.append({"gun": today, "sym": a_["sym"], "tip": "aday", "p": round(a_["p"], 4), "tahmin": a_["gece"]["ort"], "yuk": a_["gece"]["yuk"]})
                for e_ in gece_["elde"]:
                    GT.append({"gun": today, "sym": e_["sym"], "tip": e_["karar"], "p": round(e_["oz"]["p"], 4), "tahmin": e_["gece"]["ort"], "yuk": e_["gece"]["yuk"]})
                hold["gece_takip"] = GT[-600:]
                say(("🛑 Bugün zarar sınırına geldin: bu akşam GİRİŞ ÖNERMİYORUM, aşağıdakiler sadece bilgi.\n\n" if hold.get("gun_zarar_haber") == today else "") + gece_mesaj(gece_))
            if gece_:
                hold["gece_son"] = dict(gece_, gun=today)
        except Exception as e:
            print("gece kararı:", repr(e)[:150])
    # 🎯 günlük satış bölgesi (elindekiler): kartta ve grafikte; fiyat gelince Telegram'da "şimdi sat" (günde bir kez)
    held_by = {h["sym"]: h for h in hold.get("hisseler", [])}
    by_ = {z["s"]: z for z in data.get("stocks", [])}
    for x in out:
        h = held_by.get(x["sym"])
        if not h or not x["tutulan"]:
            continue
        try:
            GP = hold.setdefault("gun_sat_plan", {})
            gs = gun_satis_bolgesi(h, x, by_.get(x["sym"]) or {}, GP.get(x["sym"]))
            pl_ = gs and {k_: gs[k_] for k_ in ("gun", "cost", "fiyat", "neden")}
            if pl_ and GP.get(x["sym"]) != pl_ and (x["gun"] < today or mins >= 10 * 60 + 1):     # açılış belli olunca günün planı kilitlenir
                GP[x["sym"]] = pl_
                KIRLI[0] = True
        except Exception as e:
            print("satış bölgesi:", repr(e)[:120]); gs = None
        x["gun_sat"] = gs
        if gs and seans and 10 * 60 + 5 <= mins <= 17 * 60 + 55 and x["p"] >= gs["fiyat"] and hold.get("gun_sat_haber", {}).get(x["sym"]) != today:
            hold.setdefault("gun_sat_haber", {})[x["sym"]] = today
            KIRLI[0] = True
            lot_ = h.get("lot") or 0
            say(f"🎯🔔 {x['sym']} GÜNLÜK SATIŞ BÖLGESİNDE: {x['p']:.2f} TL (bölge {gs['fiyat']:.2f})\n"
                f"Neden: {gs['neden']}\nŞimdi satarsan maliyete göre %{(x['p'] / h['cost'] - 1) * 100:+.1f}"
                + (f" · ≈ {lot_ * (x['p'] - h['cost']):+,.0f} TL".replace(",", ".") if lot_ else "")
                + f"\nSattıysan dokun: https://t.me/{BOT_ADI}?start=isl_s_{x['sym']}_{round(x['p'] * 100)}_{lot_}_{now().strftime('%H%M')}"
                + "\nKural sınanmadı; trend güçlüyse (TUT) kalmak geçmişte ort. daha iyiydi. Karar senin.")
    # 🎯 alım yeri takibi: gösterildiği an "hemen" fiyatı, sonra fiyat ideal/derin seviyeye inerse o an kaydedilir;
    # akşam karnesi: üç alım şeklinin sonrası (gün/1g/5g) ve ideal seviyenin ne sıklıkla geldiği (kaçırma oranı)
    if seans and 10 * 60 + 5 <= mins <= 17 * 60 + 55:
        try:
            AT = hold.setdefault("ay_takip", {})
            for x in out:
                Y = x.get("alim_yeri")
                if x["tutulan"] or not Y or (x.get("alim") or {}).get("karar") == "alma":
                    continue
                z = AT.get(x["sym"])
                if not z or z.get("gun") != today:
                    z = AT[x["sym"]] = {"gun": today, "ideal": Y["ideal"], "derin": Y["derin"], "hemen": Y["agresif"], "t": int(time.time()), "i": False, "d": False}
                    hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": today, "sym": x["sym"], "tur": "alimyeri", "karar": "hemen", "p": Y["agresif"]})
                    KIRLI[0] = True
                for k_, ad_ in (("i", "ideal"), ("d", "derin")):
                    if not z[k_] and x["p"] <= z[ad_]:
                        z[k_] = True
                        hold["gorus_log"].append({"t": int(time.time()), "gun": today, "sym": x["sym"], "tur": "alimyeri", "karar": ad_, "p": z[ad_]})
                        KIRLI[0] = True
            for k_ in [k_ for k_, z in AT.items() if z.get("gun") != today and z.get("gun", "") < str(now().date() - timedelta(days=20))]:
                AT.pop(k_)
        except Exception as e:
            print("alım yeri takibi:", repr(e)[:120])
    # 🧪 ajan görüşü kaydı: her hissede görüş DEĞİŞTİĞİNDE (ve günün ilk görüşü) fiyatıyla birlikte; sonuçlar gün sonu ölçülür
    if seans and 10 * 60 + 5 <= mins <= 17 * 60 + 55:
        try:
            son_ = hold.setdefault("gorus_son", {})
            for x in out:
                g_ = x.get("gorus") if x["tutulan"] else x.get("alim")
                if not g_ or not g_.get("karar") or not x.get("p"):
                    continue
                tur_ = "tut" if x["tutulan"] else "alim"
                anahtar_ = f"{x['sym']}:{tur_}"
                if son_.get(anahtar_) != f"{today}:{g_['karar']}":
                    son_[anahtar_] = f"{today}:{g_['karar']}"
                    KIRLI[0] = True
                    hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": today, "sym": x["sym"], "tur": tur_,
                                                             "karar": g_["karar"], "p": round(x["p"], 4), "seviye": x.get("seviye")})
            hold["gorus_log"] = hold.get("gorus_log", [])[-4000:]
        except Exception as e:
            print("görüş kaydı:", repr(e)[:120])
    _guvenli(hedef_izle, hold, today, mins)
    # 📅 haftalık kazanç: canlı hesap; cuma kapanıştan sonra (18:05+) haftanın kaydı düşülür, Telegram'a özet
    hafta_ = None
    try:
        hafta_devret(hold)
        hk_, hdet_ = haftalik_kz(hold, out)
        hafta_ = {"hafta": hafta_bas(), "kz": hk_, "det": hdet_}
        fiy_ = {x["sym"]: para_fiyat(x) for x in out if x["tutulan"]}
        hafta_["hisse"] = round(sum((h.get("lot") or 0) * fiy_.get(h["sym"], h.get("cost") or 0) for h in hold.get("hisseler", [])))
        hafta_["nakit"] = round(nakit_hesap(hold))
        hafta_["saat"] = now().strftime("%H:%M:%S")
        if (hold.get("hafta_son") or {}).get("gun") != today or (mins >= 18 * 60 and not hold["hafta_son"].get("kapanis")):
            KIRLI[0] = True                                  # günde iki kez diske: açılışta ve kapanışta
        hold["hafta_son"] = {"hafta": hafta_bas(), "gun": today, "kapanis": mins >= 18 * 60, "kz": hk_, "det": hdet_, "fiyat": fiy_,
                             "islem": len([t for t in hold.get("islemler", []) if (t.get("satis_tarih") or "") >= hafta_bas()])}
        if now().weekday() == 4 and mins >= 18 * 60 + 5 and (hold.get("hafta_kayit") or [{}])[-1].get("hafta") != hafta_bas():
            neden = hafta_neden()
            islem = [t for t in hold.get("islemler", []) if (t.get("satis_tarih") or "") >= hafta_bas()]
            kayit = {"hafta": hafta_bas(), "kz": hk_, "det": hdet_, "islem": len(islem), "neden": neden}
            hold.setdefault("hafta_kayit", []).append(kayit)
            hold["hafta_kayit"] = hold["hafta_kayit"][-104:]
            sonraki = str(now().date() + timedelta(days=3))
            hold["hafta_ref"] = {"hafta": hafta_bas(now().date() + timedelta(days=3)),
                                 "fiyat": {h["sym"]: next((z["p"] for z in out if z["sym"] == h["sym"]), h["cost"]) for h in hold.get("hisseler", [])}}
            KIRLI[0] = True
            onceki = hold["hafta_kayit"][-2]["kz"] if len(hold["hafta_kayit"]) > 1 else None
            tl = lambda v: f"{v:+,.0f}".replace(",", ".")
            say(f"📅 HAFTALIK KARNE ({hafta_bas()} haftası): {tl(hk_)} TL" + (f" (geçen hafta {tl(onceki)} TL)" if onceki is not None else "")
                + f"\n{len(islem)} kapanan işlem · " + " · ".join(hdet_)
                + ("\n\nBu hafta sistemde değişenler:\n" + "\n".join("• " + n for n in neden) if neden else "")
                + "\n\nNot: kazancın nedeni piyasa da olabilir; değişikliklerin etkisi birkaç haftalık karşılaştırmayla anlaşılır.")
    except Exception as e:
        print("haftalık kazanç:", repr(e)[:150])
    # 💵 günlük kazanç hedefi: bugünkü kâr/zarar (elindeki + bugün kapattıkların); hedefe gelince bir kez Telegram
    gun_kz = None
    try:
        gun_kz = gunluk_kz(hold, data, out, today)
        acildi = 10 * 60 + 5 <= mins <= 18 * 60 + 15       # hedef / zarar uyarıları ancak sürekli işlem başladıktan sonra
        for k_, s_ in (("gun_hedef_haber", "gun_hedef_t"), ("gun_zarar_haber", "gun_zarar_t")):
            if hold.get(k_) == today and hold.get(s_) != today:      # seans açılmadan atılmış yanlış uyarı (25.12.2026): geri al, susturma kalksın
                hold[k_] = None; KIRLI[0] = True
                if k_ == "gun_hedef_haber":
                    hold.pop("hedef_gece", None)
        hedef_g = gun_hedef_tl(hold, out, gun_kz)
        top_, es_ = satis_parasi(hold), takvim_esik(hold, today)      # sitedeki tiklerle aynı: sadece satışla dolar
        if seans and mins >= 10 * 60 + 5 and es_ and top_ >= es_ and hold.get("takvim_haber") != today:
            hold["takvim_haber"] = today
            KIRLI[0] = True
            tl_ = lambda v: f"{v:,.0f}".replace(",", ".")
            if not hedef_sessiz({**hold, "takvim_haber": None}):
                say(f"🏁✅ BUGÜNÜN KUTUSU SATIŞLARINLA DOLDU ({tl_(top_)} / {tl_(es_)} TL).\n17:50'ye kadar sadece elindeki hisselerin uyarıları gelecek"
                    + (": " + ", ".join(h["sym"] for h in hold["hisseler"]) if hold.get("hisseler") else "") + ".\nYeni alım uyarılarını bugün yine de istersen: /sesac")
        if hold.get("gun_zarar_haber") == today and gun_kz is not None and gun_kz > -hedef_g and any(t.get("satis_tarih") == today and t.get("satis") == t.get("alis") for t in hold.get("islemler", [])):
            hold["gun_zarar_haber"] = None              # zarar sınırı yanlış girilmiş (sonra düzeltilmiş) bir alıştan tetiklenmişti
            KIRLI[0] = True
        zl_ = -hedef_g                                  # 🛑 günlük zarar sınırı = günlük hedef kadar (şimdi 2.500 TL)
        if seans and acildi and gun_kz is not None and gun_kz <= zl_ and hold.get("gun_zarar_haber") != today:
            hold["gun_zarar_haber"] = hold["gun_zarar_t"] = today
            KIRLI[0] = True
            el_ = [x for x in out if x["tutulan"]]
            say(f"🛑🛑 BUGÜN SENİN GÜNÜN DEĞİL: {gun_kz:,.0f} TL (sınır −{hedef_g:,.0f})\n".replace(",", ".")
                + "Bugün YENİ İŞLEM YOK. Kaybı kovalamak için alım yapma, stopları gevşetme, lot büyütme.\n"
                + ("Elindekiler: " + " · ".join(f"{x['sym']} (stop {x.get('stop') or 0:.2f}, durum {x.get('seviye') or '–'})" for x in el_)
                   + "\nSistem ÇIK diyorsa çık; TUT diyorsa stopla bırak. Yarın sıfırdan başlıyoruz." if el_ else "Elinde hisse yok: bugün bitti.")
                + "\nAlım uyarıları bugün kapanışa kadar susturuldu. Kötü gün olur; önemli olan büyütmemek.")
        if seans and acildi and gun_kz is not None and gun_kz >= hedef_g and hold.get("gun_hedef_haber") != today:
            hold["gun_hedef_haber"] = hold["gun_hedef_t"] = today
            KIRLI[0] = True
            ek = ""
            try:                                             # 🌙 hedefe gelindiği an: elindekiler yarına taşınmalı mı?
                R = gece_karar(hold, data, out, mins, today)
                if R and R["elde"]:
                    ik = {"kal": "🟢 YARINA KAL", "cik": "🔴 BUGÜN ÇIK", "notr": "🟡 NÖTR"}
                    ek = "\n\n🌙 Şu anki duruma göre yarın için:\n" + "\n".join(
                        f"{ik[e['karar']]} — {e['sym']}: {e['metin']}" + (" → kârı alıp bugünü kapatmak mantıklı" if e["karar"] != "kal" else " → kârı stopla koru, yarına taşı")
                        for e in R["elde"]) + "\n(17:55'te son karar tekrar gelecek: gün içinde durum değişebilir.)"
                    hold["hedef_gece"] = {"gun": today, "elde": [{k_: e[k_] for k_ in ("sym", "karar", "metin")} for e in R["elde"]]}
            except Exception as e:
                print("hedef gece:", repr(e)[:120])
            el_ = [x for x in out if x["tutulan"]]
            link_ = "https://t.me/BistIstanbulSinyal_bot?start=hs_" + "_".join(f"{x['sym']}{round(x['p'] * 100)}" for x in el_) + "_" + now().strftime("%H%M") if el_ else ""
            say(f"🏁✅✅ GÜNLÜK HEDEF TAMAM: +{gun_kz:,.0f} TL (hedef {hedef_g:,.0f})\n".replace(",", ".")
                + ("👉 HEPSİNİ SAT, bugün başka işlem yok:\n" + "\n".join(f"   • {x['sym']} {x.get('lot') or ''} lot ≈ {x['p']:.2f}" for x in el_)
                   + ("\nSadece birini sattıysan:\n" + "\n".join(f"   • {x['sym']}: https://t.me/{BOT_ADI}?start=ds_{x['sym']}_{round(x['p'] * 100)}_{x.get('lot') or 0}_{now().strftime('%H%M')}" for x in el_) if len(el_) > 1 else "")
                   + f"\n{'HEPSİNİ sattıysan' if len(el_) > 1 else 'Sattıysan tek dokunuş'}: {link_}" if el_ else "Elinde hisse yok: bugün bitti, başka işlem yok.")
                + "\n\nBugün yeni alım uyarısı susturuldu. 17:50'den sonra, kapanışa 2-3 dk kala, yarına girmeye değer adaylar gelecek."
                + "\n\n" + gun_hedef_mesaj(hold, out, gun_kz, hedef_g) + ek)
    except Exception as e:
        print("günlük hedef:", repr(e)[:150])
    # 🎯 alım yeri çapası: fiyat YÜKSELİRKEN seviyeler yukarı taşınır (VWAP/destekler yükselir); DÜŞERKEN aşağı kovalanmaz:
    #   ideal'e gelirse "alım bölgesinde", derinin %1 altına inerse "geçersiz: düşüş sürüyor, bekle"; fiyat tekrar derinin üstüne çıkınca yeniden kurulur.
    for x in out:
        Y = x.get("alim_yeri")
        if x["tutulan"] or not Y:
            continue
        A_ = _AY_CAPA.get(x["sym"])
        if not A_ or A_["gun"] != today or (A_["durum"] == "gecersiz" and x["p"] > A_["derin"]):
            A_ = _AY_CAPA[x["sym"]] = {"gun": today, "ideal": Y["ideal"], "derin": Y["derin"], "durum": "bekle"}
        if Y["ideal"] > A_["ideal"] and A_["durum"] != "gecersiz":
            A_["ideal"], A_["derin"] = Y["ideal"], max(A_["derin"], Y["derin"])
        if x["p"] < A_["derin"] * 0.99:
            A_["durum"] = "gecersiz"
        elif x["p"] <= A_["ideal"] * 1.002:
            if A_["durum"] != "bolgede" and seans and 10 * 60 + 15 <= mins <= 17 * 60 + 50 and not A_.get("haber") \
                    and (x.get("alim") or {}).get("karar") in ("al", "kararsiz"):
                A_["haber"] = True                         # 🎯 alternatif ideal alım yerine geldi: günde bir kez
                G_ = x.get("alim") or {}
                stop_ = next((c_.get("stop") for c_ in alt_liste(data) if c_.get("s") == x["sym"]), None)
                if not hedef_sessiz(hold): say(f"🎯🟢 {x['sym']} İDEAL ALIM YERİNE GELDİ: {x['p']:.2f} TL (ideal {A_['ideal']:.2f} · {Y.get('neden', '')})\n"
                    f"Görüş: {G_.get('metin', '')}" + (f" · {(G_.get('arti') or [''])[0]}" if G_.get("arti") else "")
                    + f"\nDerin seviye {A_['derin']:.2f}: bunun %1 altı kırılırsa alım geçersiz" + (f" · plan stopu {stop_:.2f}" if stop_ else "")
                    + (f" · risk/ödül 1:{Y['rr']}" if Y.get("rr") else "")
                    + "\nAlım yeri sınanmadı (karnesi tutuluyor). Karar senin.")
                hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": today, "sym": x["sym"], "tur": "alimyeri", "karar": "alarm", "p": round(x["p"], 4)})
                KIRLI[0] = True
            A_["durum"] = "bolgede"
        elif A_["durum"] != "gecersiz":
            A_["durum"] = "bekle"
        Y["ideal"], Y["derin"], Y["durum"] = A_["ideal"], A_["derin"], A_["durum"]
        Y["uzak"] = round((A_["ideal"] / x["p"] - 1) * 100, 1)
    for x in out:
        _SON_DURUM[x["sym"]] = {"seviye": x.get("seviye"), "alim": (x.get("alim") or {}).get("karar"), "gorus": (x.get("gorus") or {}).get("karar")}
    # 🔁 sattığın hisseler: kart işareti + yeniden alım koşulu oluşunca bildirim (gün içinde en fazla 2 kez, 30 dk arayla)
    sat_by = {z["sym"]: z for z in hold.get("satilan", [])}
    for x in out:
        z = sat_by.get(x["sym"])
        if not z or x["tutulan"]:
            continue
        x["satilan"] = {"fiyat": z["fiyat"], "tarih": z["tarih"], "fark": round((x["p"] / z["fiyat"] - 1) * 100, 2) if z["fiyat"] else None}
        a_ = x.get("alim") or {}
        dur = hold.setdefault("satilan_durum", {})
        onceki = dur.get(x["sym"]) or {}
        if seans and 10 * 60 + 15 <= mins <= 17 * 60 + 50 and a_.get("karar") == "al":
            gun_say = onceki.get("say", 0) if onceki.get("gun") == today else 0
            if onceki.get("karar") != "al" and gun_say < 2 and time.time() - onceki.get("t", 0) > 1800:
                fark = x["satilan"]["fark"]
                if not hedef_sessiz(hold): say(f"🔁 {x['sym']} — sattığın hisse için YENİDEN ALIM koşulları oluştu\n"
                    f"Şimdi {x['p']:.2f} TL · sen {z['fiyat']:.2f}'den sattın ({'%' + format(fark, '+.1f') + ' ' + ('altında' if fark < 0 else 'üstünde') if fark is not None else ''})\n"
                    + "\n".join("➕ " + w for w in a_.get("arti", [])) + ("\n" if a_.get("eksi") else "")
                    + "\n".join("➖ " + w for w in a_.get("eksi", []))
                    + (f"\n{a_['plan']}" if a_.get("plan") else "")
                    + (lambda Y: f"\n🎯 Alım yeri: ideal {Y['ideal']:.2f} ({Y['neden']}) · derin {Y['derin']:.2f} · hemen almak istersen {Y['agresif']:.2f}"
                       + (f" · risk/ödül idealde 1:{Y['rr']} (şu an 1:{Y['rr_simdi']})" if Y.get('rr') and Y.get('rr_simdi') else "") if Y else "")(x.get("alim_yeri"))
                    + "\nSitede Canlı sekmesinde kartı var. Karar senin, yatırım tavsiyesi değil.")
                onceki = {"karar": "al", "gun": today, "say": gun_say + 1, "t": time.time()}
            else:
                onceki = dict(onceki, karar="al")
        elif a_.get("karar"):
            onceki = dict(onceki, karar=a_["karar"])
        dur[x["sym"]] = onceki
    firsat = []
    if seans and 10 * 60 + 15 <= mins <= 17 * 60 + 45:      # açılışın ilk 15 dk gürültüsünde ve kapanışa yakın öneri yok
        try:
            firsat = firsat_tara(data, held)
        except Exception as e:
            print("fırsat taraması hatası:", repr(e)[:200])
    if not out and not firsat and not seans:
        return False
    secret = hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest()
    try:
        _HIZLI["kart"] = (time.time(), {z_["sym"]: {k_: z_.get(k_) for k_ in ("p", "stop", "tutulan", "cost", "devre", "onceki", "gun")} | {"mum": len(z_.get("bars") or [])} for z_ in out})
        ok = sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "canli",
                                        "p_veri": {"zaman": now().isoformat(timespec="minutes"), "seans": seans, "dk": {"gun": DEVRE.gun, **DEVRE.paket()}, "gun_kz": gun_kz, "gun_detay": GUN_DETAY, "gorus_analiz": hold.get("gorus_analiz"), "hafta": hafta_, "hedef_karne": _guvenli(hedef_karne_, hold, today), "aylik_kayit": (hold.get("aylik_kayit") or [])[-12:], "hafta_kayit": (hold.get("hafta_kayit") or [])[-12:], "gece": (hold.get("gece_son") if (hold.get("gece_son") or {}).get("gun") == today else None),
                                                  "hedef_gece": (hold.get("hedef_gece") if (hold.get("hedef_gece") or {}).get("gun") == today else None),
                                                  "gun_hedef": gun_hedef_tl(hold, out, gun_kz), "gun_zarar": hold.get("gun_zarar_haber") == today, "takas": {k: {z: v.get(z) for z in ("top1", "top5", "en_toplayan", "en_fark", "toplama_%", "kilit", "gun")} for k, v in (hold.get("takas") or {}).items()}, "kuyruk_son": hold.get("kuyruk_son"), "gun_hedef_yuzde": hold.get("gun_hedef_yuzde"), "gecikme_dk": DELAY_MIN, "hisseler": out, "firsat": firsat,
                                                  "fiyatlar": {k_: v_ for k_, v_ in SON_FIYAT.items() if k_ in robot_semboller() and seans}}})
    except Exception as e:
        print("canlı yazılamadı:", repr(e)[:200])
        return False
    if ok and not seans:
        hold["canli_gun"], hold["canli_v"], hold["canli_izle"] = today, CANLI_V, sorted(izle_listesi())
        return True
    return False


def main():
    calisan_sakla()
    data = load_json(os.path.join("docs", "data.json"), None)
    hold = load_hold()
    first = not os.path.exists(FILE)
    state = load_json(STATE, {})
    c1 = handle_commands(hold, data, state)
    c2 = check_alerts(hold, data, state)
    try:
        c3 = gecikme_olc(hold)
    except Exception as e:
        print("gecikme ölçümü hatası:", repr(e))
        c3 = False
    # cuma akşamı haftalık gecikme özeti (haftada bir kez)
    hafta = now().strftime("%G-%V")
    if False and now().weekday() == 4 and now().hour >= 20 and hold.get("rapor_hafta") != hafta and any(g.get("kayip") is not None for g in hold.get("gecikme", [])):
        say(gecikme_rapor(hold, 7))
        hold["rapor_hafta"] = hafta
        c3 = True
    hold["gecikme"] = hold.get("gecikme", [])[-300:]
    c4 = site_yaz(hold, data, state)
    try:
        c5 = canli_yaz(hold, data)
    except Exception as e:
        print("canlı hata:", repr(e))
        c5 = False
    c2 = c2 or c3 or c4 or c5
    if first or c1 or c2:
        save_hold(hold)
    if c1 or c2:
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f, separators=(",", ":"))
    print("izlenen:", len(hold["hisseler"]), "| komut:", c1, "| durum değişti:", c2)
    # 🤖 canlı ajanlar: veri yenilenince gün sonu işlemleri (seans dışında, günde bir kez)
    if not seans_mi() and now().hour >= 18 and now().weekday() < 5 and hold.get("gorus_analiz_gun") != str(now().date()) and hold.get("gorus_log"):
        try:
            A = gorus_analiz(hold)
            hold["gorus_analiz"], hold["gorus_analiz_gun"] = A, str(now().date())
            if now().weekday() == 4 and A:
                say(gorus_ozet_metin(A))
            save_hold(hold)
        except Exception as e:
            print("görüş analizi hatası:", repr(e)[:200])
    if data and not seans_mi():
        try:
            import ajanlar
            if ajanlar.gun_sonu(data, karar, data["ayar"]["risk_min"], bd_held, ajan_indir):
                print("ajanlar: gün sonu yapıldı")
        except Exception as e:
            print("ajan gün sonu hatası:", repr(e)[:300])
    if os.environ.get("IZLE") == "1":
        izle(hold, data, state)


def ajan_indir(syms):
    """Ajanların sinyal hesabı için 1 yıllık günlük mumlar + BIST 100."""
    import pandas as pd
    import yfinance as yf
    out = {}
    for i in range(0, len(syms), 60):
        ch = syms[i:i + 60]
        try:
            df = yf.download([x + ".IS" for x in ch], period="14mo", interval="1d", group_by="ticker", auto_adjust=True, progress=False, threads=True)
        except Exception:
            continue
        for s_ in ch:
            try:
                x = df[s_ + ".IS"].dropna(subset=["Close"])
                x.index = pd.to_datetime(x.index).tz_localize(None).normalize()
                if len(x) > 200:
                    out[s_] = x
            except Exception:
                pass
    xu = yf.download("XU100.IS", period="14mo", interval="1d", auto_adjust=True, progress=False)
    if isinstance(xu.columns, pd.MultiIndex):
        xu.columns = xu.columns.get_level_values(0)
    xu.index = pd.to_datetime(xu.index).tz_localize(None).normalize()
    return out, (xu["Close"] if len(xu) else None)


def ajan_seans():
    """Seans içinde ajanların bekleyen alımları ve stopları (gerçek zamanlı fiyat); canlı değerler sadece sahibe."""
    import ajanlar
    syms = ajanlar.semboller()
    if not syms:
        return False
    q = quotes(syms)
    if DELAY_MIN:
        return False
    degisti, canli = ajanlar.seans(q, str(now().date()))
    try:
        secret = hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest()
        sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "ajan_canli",
                                   "p_veri": {"zaman": now().isoformat(timespec="minutes"), "ajanlar": canli}})
    except Exception as e:
        print("ajan canlı yazılamadı:", repr(e)[:150])
    return degisti


def seans_mi(pay=0):
    m = now().hour * 60 + now().minute
    return is_gunu() and 9 * 60 + 38 - pay <= m <= 18 * 60 + 20


def sakla(hold, state):
    save_hold(hold)
    with open(STATE, "w", encoding="utf-8") as f:
        json.dump(state, f, separators=(",", ":"))
    oldu = False
    try:
        subprocess.run(["git", "add", FILE, STATE], check=False)
        for ad_ in ("ajanlar.json", "gelistirme.json", "test_raporu.json"):
            if os.path.exists(os.path.join("docs", ad_)):
                subprocess.run(["git", "add", os.path.join("docs", ad_)], check=False)
        if subprocess.run(["git", "diff", "--staged", "--quiet"]).returncode != 0:
            subprocess.run(["git", "commit", "-qm", "hisse alarmı [skip ci]"], check=False)
            for _ in range(3):
                if subprocess.run(["git", "pull", "-q", "--rebase"], timeout=45).returncode != 0:
                    rebase_birak()                          # yarım kalan rebase sonraki bütün kayıtları engeller
                elif subprocess.run(["git", "push", "-q"], timeout=45).returncode == 0:
                    oldu = True
                    break
                time.sleep(5)
        else:
            oldu = True
    except Exception as e:
        print("saklanamadı:", repr(e))
        rebase_birak()
    _KOD["sakla_hata"] = 0 if oldu else _KOD["sakla_hata"] + 1
    if _KOD["sakla_hata"] >= 3 and state.get("sakla_uyari") != str(now().date()):
        state["sakla_uyari"] = str(now().date())
        say("⚠️ Portföy kaydı üst üste 3 kez GitHub'a yazılamadı. İzleme sürüyor; ama iş yeniden başlarsa son değişikliklerin (alım/satım) kaybolabilir. "
            "/durum ile kontrol et.")
    return oldu


def rebase_birak():
    try:
        subprocess.run(["git", "rebase", "--abort"], capture_output=True, timeout=20)       # yarım rebase yoksa zararsız
    except Exception:
        pass


HAFIZA = "/tmp/izle_hafiza.pkl"


def hafiza_yaz(bas):
    import pickle
    with open(HAFIZA, "wb") as f:
        pickle.dump({"gun": str(now().date()), "bas": bas, "LIVE_BARS": LIVE_BARS, "LIVE_TIK": LIVE_TIK, "LIVE_VOL": LIVE_VOL,
                     "ACILIS": ACILIS, "MZ": MZ, "MZ_REF": MZ_REF, "DK": DK, "PX": PX, "devre": {"gun": DEVRE.gun, **DEVRE.paket()}}, f)


def hafiza_oku():
    """Yeniden başlamada bugünkü canlı hafızayı geri yükler: önce aynı makinedeki dosyadan (kod güncellemesi),
    yoksa sunucunun Supabase'e yazdığı son canlı kayıttan (yeni iş). Döner: önceki başlangıç zamanı ya da None."""
    import pickle
    try:
        with open(HAFIZA, "rb") as f:
            h = pickle.load(f)
        if h.get("gun") == str(now().date()):
            for ad in ("LIVE_BARS", "LIVE_TIK", "LIVE_VOL", "ACILIS", "MZ", "MZ_REF", "DK", "PX"):
                globals()[ad].update(h.get(ad) or {})
            DEVRE.yukle(h["gun"], h.get("devre"))
            print("canlı hafıza dosyadan geri yüklendi:", {k: len(v) for k, v in LIVE_TIK.items()})
            return h.get("bas")
    except FileNotFoundError:
        pass
    except Exception as e:
        print("hafıza dosyası okunamadı:", repr(e)[:150])
    try:
        secret = hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest()
        v = sb_rpc("bist_sunucu_kendi", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "canli"}) or {}
        bugun_ts = int(datetime.fromisoformat(f"{now().date()}T00:00:00").replace(tzinfo=TZ).timestamp())
        DEVRE.yukle(str(now().date()), v.get("dk"))
        for x in v.get("hisseler") or []:
            sym = x.get("sym")
            tk = [z for z in (x.get("tik") or []) if z[0] >= bugun_ts]
            if tk and not LIVE_TIK.get(sym):
                LIVE_TIK[sym] = tk
            if x.get("acilis") and x.get("gun") == str(now().date()):
                ACILIS[sym] = (str(now().date()), x["acilis"])
            for b_ in x.get("bars") or []:
                if b_[0] >= bugun_ts and len(b_) >= 6:
                    LIVE_BARS.setdefault(sym, {}).setdefault(b_[0], [b_[1], b_[2], b_[3], b_[4], b_[5]])
        if LIVE_TIK:
            print("canlı hafıza Supabase'ten geri yüklendi:", {k: len(v_) for k, v_ in LIVE_TIK.items()})
    except Exception as e:
        print("canlı hafıza Supabase'ten okunamadı (supabase_izle.sql çalıştırıldı mı?):", repr(e)[:150])
    return None


HIZLI_SN = 1.0            # ⚡ anlık fiyat: saniyede bir


_DIP = {}        # sembol → {"iz": [(t, p)], "son": t, "say": n, "gun": d, "dusus": t}


_SERI_T = {}


def seri_tablo():
    if not _SERI_T.get("t") or time.time() - _SERI_T["t"] > 3600:
        try:
            _SERI_T["d"] = json.load(open(os.path.join("docs", "tavan_seri.json"), encoding="utf-8"))
        except Exception:
            _SERI_T["d"] = None
        _SERI_T["t"] = time.time()
    return _SERI_T.get("d")


def seri_tavan_kontrol(hold, data, q_all):
    """🔁 Seri tavan: tavan_seri_test (2 yıl, 7.433 tavan günü): tavan kapanışın ertesi günü %28 yine tavan, açılış ort. +%2,9 (%79 artı).
    Kilitli (gün dibi tavanın ≤%1,5 altı) + düşük hacimli ("çaktırmadan") tavanlarda ertesi gün tavan %47–87 (seri uzadıkça artar).
    1) Gün içi (15:00–17:58): tavandaki her hisse için seri/kilit/hacim → ertesi gün tavan ihtimali (sitede liste, ≥%45'e 16:30 sonrası bildirim).
    2) Sabah (10:00–10:45): DÜN TAVAN kapatan hisse bugün tavan ya da tavana yakın (≥ %7) açtı/gidiyorsa → "momentum sürüyor" bildirimi."""
    S = seri_tablo()
    if not S:
        return
    t_ = now(); mins = t_.hour * 60 + t_.minute; today = str(t_.date())
    by = {x["s"]: x for x in data.get("stocks", [])}
    tv_ = 9.4
    def seri_once(x):
        sp = [v for v in (x.get("spark") or []) if v]
        n = 0
        for i in range(len(sp) - 1, 0, -1):
            if sp[i] / sp[i - 1] * 100 - 100 >= tv_:
                n += 1
            else:
                break
        return n
    TB = {(r["seri"], r["kilit"], r["hacim"]): r for r in S.get("tablo", [])}
    SR = {r["seri"]: r for r in S.get("seri", [])}
    durum = hold.setdefault("seri_haber", {})
    if durum.get("gun") != today:
        durum.clear(); durum["gun"] = today
    if hedef_sessiz(hold):
        return
    # 2) sabah: dün tavan kapatanlar
    if 10 * 60 <= mins <= 10 * 60 + 45:
        for sym, x in by.items():
            if (x.get("d1") or 0) < tv_ or ("s_" + sym) in durum:
                continue
            g = q_all.get(sym) or {}
            if (g.get("chg") or 0) >= 7:
                durum["s_" + sym] = 1
                sn = seri_once(x)
                r = SR.get(min(sn + 1, 4)) or {}
                say(f"🚀🔁 {sym} DÜN TAVANDI, BUGÜN DE {'TAVANDA' if devre.kilit(g['c'], g['chg']) == 'tavan' else 'TAVANA YAKIN'}: %{g['chg']:+.1f} · {g['c']:.2f} TL\n"
                    f"Momentum sürüyor: {sn} gündür tavan serisi. Testte {sn}. tavandan sonra ertesi gün tekrar tavan oranı %{(SR.get(min(sn, 4)) or {}).get('ert_tavan_%', '–')}.\n"
                    + ("⚠️ Tavanda: satıcı yoksa alım zor; tavanı bozarsa dikkat. " if devre.kilit(g["c"], g["chg"]) == "tavan" else "Tavana yakın: tavanı kilitlerse seri sürer; tavandan uzaklaşırsa momentum zayıflıyor. ")
                    + "Açılıştan sonra kovalamak riskli (testte tavan sonrası günlerde açılıştan kapanışa ort. geri verme var). Yatırım tavsiyesi değil.")
                hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": today, "sym": sym, "tur": "seri", "karar": "sabah", "p": round(g["c"], 4)})
                KIRLI[0] = True
    # 1) gün içi: tavandakiler
    if 15 * 60 <= mins <= 17 * 60 + 58:
        L = []
        for sym, g in q_all.items():
            if devre.kilit(g.get("c"), g.get("chg")) != "tavan":
                continue
            x = by.get(sym) or {}
            sn = seri_once(x) + 1
            c0 = g["c"] / (1 + g["chg"] / 100)
            kilit = bool(g.get("l") and g["l"] / c0 >= 1.0835)
            hac = x.get("hacim") or 0
            hr = (g.get("v") or 0) * g["c"] / (hac * 1e6) if hac else 1
            hk = "dusuk" if hr < 0.7 else "normal" if hr < 2 else "yuksek"
            r = TB.get((min(sn, 4), kilit, hk)) or SR.get(min(sn, 4)) or {}
            P = r.get("ert_tavan_%")
            if P is None:
                continue
            L.append([sym, sn, kilit, hk, P, r.get("acilis_%"), round(g["c"], 2)])
            if P >= 45 and mins >= 16 * 60 + 30 and ("g_" + sym) not in durum:
                durum["g_" + sym] = 1
                W_ = _WS.get(sym) or {}
                sat = W_.get("ask_size") if W_.get("ask") and W_.get("bid") and W_["ask"] <= W_["bid"] * 1.001 else 0
                say(f"🔁🔒 SERİ TAVAN ADAYI: {sym} {g['c']:.2f} — {sn}. gün tavan · {'tahta KİLİTLİ (satıcı gelmedi)' if kilit else 'gün içinde açıldı'} · hacim {hk}\n"
                    f"Testte bu tipte tavanların %{P:.0f}'i ertesi gün de tavan oldu (ertesi açılış ort. %{r.get('acilis_%', 0):+.1f}).\n"
                    + (f"Tavanda {sat:,.0f} lot satıcı var: tavandan emir girilebilir.".replace(",", ".") if sat else "Tavanda satıcı yok: alım zor, kuyruğa girmek gerekir.")
                    + "\nYarın açılışta tavan/tavana yakın açarsa haber vereceğim. Yatırım tavsiyesi değil.")
                hold.setdefault("gorus_log", []).append({"t": int(time.time()), "gun": today, "sym": sym, "tur": "seri", "karar": "aday", "p": round(g["c"], 4)})
                KIRLI[0] = True
        L.sort(key=lambda z: -z[4])
        _HIZLI["seri"] = L[:15]


def takvim_esik(hold, gun):
    """🏁 Sitedeki 100 bin takvimiyle AYNI hesap (docs/index.html HK): bugünün kutusunun dolması için gereken toplam para; takvim dışıysa None."""
    BAS, ILK, HEDEF, TATIL = hold.get("hk_bas"), datetime(2026, 12, 21), 100000, {"2027-01-01"}
    if not BAS:                                            # başlangıç parası açık kodda yazmaz; /baslangic ile şifreli kayda girer
        return None
    ay = ILK.month - 1 + int(hold.get("takvim_ay") or 1)
    bit = ILK.replace(year=ILK.year + ay // 12, month=ay % 12 + 1)
    G = [str((ILK + timedelta(days=i)).date()) for i in range((bit - ILK).days + 1)]
    G = [g for g in G if datetime.fromisoformat(g).weekday() < 5 and g not in TATIL]
    return BAS * (HEDEF / BAS) ** ((G.index(gun) + 1) / len(G)) if gun in G else None


def hedef_sessiz(hold):
    """Bugünün hedefi tamamsa (2.500 TL ya da takvimdeki kutu) 17:50'ye kadar SADECE elindeki hisselerin uyarıları gelir.
    /sus: bugün tamamen; /sesac: bugün susturma (zarar sınırı hariç)."""
    t_ = now()
    if hold.get("sus_gun") == str(t_.date()):
        return True
    if hold.get("ses_gun") == str(t_.date()) and hold.get("gun_zarar_haber") != str(t_.date()):
        return False
    if hold.get("takvim_haber") == str(t_.date()) and t_.hour * 60 + t_.minute < 17 * 60 + 50:
        return True
    if hold.get("gun_zarar_haber") == str(t_.date()):
        return True                                       # zarar sınırı: gün boyu (akşam adayı da yok)
    return hold.get("gun_hedef_haber") == str(t_.date()) and t_.hour * 60 + t_.minute < 17 * 60 + 50


def dip_kontrol(hold, q):
    """🎣 Sattığın hisselerde ani düşüş + ilk dönüş: saniyelik fiyatla. Dibi önceden bilmek mümkün değil; en erken güvenli an
    "sert düştü, dipten dönmeye başladı" anıdır. 1) son 15 dk tepesinden ≥ %1,5 düşüş olunca "sert düşüyor, hazır ol";
    2) dipten ≥ %0,5 ve ≥ 2 fiyat adımı dönünce, fiyat hâlâ satış fiyatının altındaysa "DİPTEN DÖNÜYOR: geri alım" (45 dk arayla,
    günde en fazla 3). SINANMADI: her bildirim görüş karnesine 'dip' olarak yazılır, sonucu ölçülür."""
    if hedef_sessiz(hold):
        return
    t_ = time.time()
    gun_ = str(now().date())
    sat_by = {z["sym"]: z for z in hold.get("satilan", [])}
    for sym, z in sat_by.items():
        g = q.get(sym)
        if not g or not g.get("c"):
            continue
        p = g["c"]
        D = _DIP.setdefault(sym, {"iz": [], "son": 0, "say": 0, "gun": gun_, "dusus": 0})
        if D["gun"] != gun_:
            D.update({"iz": [], "son": 0, "say": 0, "gun": gun_, "dusus": 0})
        D["iz"].append((t_, p))
        D["iz"] = [x for x in D["iz"] if t_ - x[0] <= 1800]
        son15 = [x for x in D["iz"] if t_ - x[0] <= 900]
        if len(son15) < 20:
            continue
        i_tepe = max(range(len(son15)), key=lambda i: son15[i][1])
        tepe = son15[i_tepe][1]
        sonra = son15[i_tepe:]
        i_dip = min(range(len(sonra)), key=lambda i: sonra[i][1])
        dip, t_dip = sonra[i_dip][1], sonra[i_dip][0]
        dus = (dip / tepe - 1) * 100
        adim = 0.01 if p < 20 else 0.02 if p < 50 else 0.05 if p < 100 else 0.1
        lot_ = next((x.get("lot") for x in reversed(hold.get("islemler", [])) if x["sym"] == sym and x.get("lot")), None)
        if dus <= -1.5 and p <= dip * 1.001 and t_ - D["dusus"] > 900:
            D["dusus"] = t_
            say(f"⚡ {sym} SERT DÜŞÜYOR: {p:.2f} TL (15 dk tepesi {tepe:.2f}, %{dus:.1f}) · sen {z['fiyat']:.2f}'den sattın.\n"
                f"Dibi kimse bilemez: dönüş başlarsa ANINDA yazacağım, hazır ol.")
        don = (p / dip - 1) * 100
        if (dus <= -1.5 and don >= 0.5 and p - dip >= 2 * adim - 1e-9 and t_ - t_dip <= 600 and p < tepe * 0.995
                and p <= z["fiyat"] * 1.003 and t_ - D["son"] > 2700 and D["say"] < 3):
            D["son"], D["say"] = t_, D["say"] + 1
            stop_ = round(dip - 2 * adim, 2)
            say(f"🎣🟢 {sym} DİPTEN DÖNÜYOR: şimdi {p:.2f} TL\n"
                f"Dip {dip:.2f} ({tepe:.2f}'den %{dus:.1f} düştü), dipten %{don:+.1f} döndü · sen {z['fiyat']:.2f}'den sattın (%{(p / z['fiyat'] - 1) * 100:+.1f})\n"
                f"Geri alım fırsatı olabilir. Plan: stop {stop_:.2f} (dibin altı; kırılırsa çık) · hedef {tepe:.2f} (düşüş öncesi tepe)"
                + (f" · {lot_} lotla stopta ≈ {lot_ * (p - stop_):,.0f} TL risk".replace(",", ".") if lot_ else "")
                + (f"\nAldıysan dokun: https://t.me/{BOT_ADI}?start=isl_a_{sym}_{round(p * 100)}_{lot_}_{now().strftime('%H%M')}" if lot_ else "")
                + "\nKural sınanmadı (karnesi tutuluyor). Dönüş sahte olabilir: stop şart. Karar senin.")
            hold.setdefault("gorus_log", []).append({"t": int(t_), "gun": gun_, "sym": sym, "tur": "dip", "karar": "al", "p": round(p, 4)})
            KIRLI[0] = True


_GENEL = {}       # tüm likit hisseler: sembol → [(t, p)] son 30 dk (bant döngüsünden, ~20 sn'de bir)
_GENEL_HABER = {"gun": "", "sym": {}, "saat": []}


def genel_dip_kontrol(hold, data, q_all):
    """🎣 TÜM likit hisselerde SANFM tipi hareket: ≤12 dk içinde 20 dk tepesinden ≥ %2,5 sert düşüş, sonra dipten ≥ %0,6 dönüş
    (fiyat hâlâ tepenin %1+ altında, tabana yapışık değil). Elindeki hissede tersi: ≤12 dk'da ≥ %2,5 sert yükseliş ve tepeden
    ≥ %0,6 geri dönüş → "zirveden dönüyor". Telegram: hisse başına günde 1, toplam saatte en fazla 4; sitede liste. SINANMADI: karneye yazılır."""
    if hedef_sessiz(hold):
        return
    t_, gun_ = time.time(), str(now().date())
    H = _GENEL_HABER
    if H["gun"] != gun_:
        H.update({"gun": gun_, "sym": {}, "saat": []})
    likit = {x["s"]: x for x in data.get("stocks", []) if (x.get("hacim") or 0) >= 20}
    elde = {h["sym"]: h for h in hold.get("hisseler", [])}
    liste = []
    for sym, g in q_all.items():
        if sym not in likit or not g.get("c"):
            continue
        iz = _GENEL.setdefault(sym, [])
        iz.append((t_, g["c"], g.get("chg") or 0, g.get("v") or 0))
        while iz and t_ - iz[0][0] > 1800:
            iz.pop(0)
        son = [x for x in iz if t_ - x[0] <= 1200]
        if len(son) < 8:
            continue
        p, chg = g["c"], g.get("chg") or 0
        adim = 0.01 if p < 20 else 0.02 if p < 50 else 0.05 if p < 100 else 0.1 if p < 250 else 0.25
        # dip → dönüş
        it = max(range(len(son)), key=lambda i: son[i][1]); tepe, tt = son[it][1], son[it][0]
        sonra = son[it:]; idp = min(range(len(sonra)), key=lambda i: sonra[i][1]); dip, td = sonra[idp][1], sonra[idp][0]
        dus, don = (dip / tepe - 1) * 100, (p / dip - 1) * 100
        tip = None
        # 🚀 tabandan / derin düşüşten güçlü kalkış: gün içi en düşük ≤ −%6, son 30 dk'da dipten ≥ %2,5 toparlanma, hacim temposu ≥ 2×
        l_gun = g.get("l") or min(x[1] for x in iz)
        c0_ = p / (1 + chg / 100) if chg > -99 else None
        if c0_ and (l_gun / c0_ - 1) * 100 <= -6 and chg < -1:
            son30 = [x for x in iz if t_ - x[0] <= 1800]
            dip30 = min(x[1] for x in son30)
            kalk = (p / dip30 - 1) * 100
            dakika = max(30, (now().hour * 60 + now().minute) - 600)
            on_ = [x for x in iz if t_ - x[0] <= 600]
            tempo = ((on_[-1][3] - on_[0][3]) / max(1, (on_[-1][0] - on_[0][0]) / 60)) / max(1, (g.get("v") or 0) / dakika) if len(on_) > 3 else 0
            if dip30 <= l_gun * 1.01 and kalk >= 2.5 and tempo >= 2:
                tip, tepe, dip, dus, don = "kalkis", c0_, dip30, (l_gun / c0_ - 1) * 100, kalk
        if (not tip and dus <= -2.5 and td - tt <= 720 and don >= 0.6 and p - dip >= 2 * adim - 1e-9 and t_ - td <= 600
                and p <= tepe * 0.99 and chg > -4):     # gün genelinde sert düşen (MAGEN −%7, haberli) hissede küçük dönüşler sayılmaz
            tip = "dip"
        # elindeki hissede: sert yükseliş → tepeden dönüş (artık saniyelik zirve_kontrol yapıyor; burada kapalı)
        elif False and sym in elde:
            idb = min(range(len(son)), key=lambda i: son[i][1]); taban_, tb = son[idb][1], son[idb][0]
            sonra2 = son[idb:]; itp = max(range(len(sonra2)), key=lambda i: sonra2[i][1]); zirve, tz = sonra2[itp][1], sonra2[itp][0]
            yuk, geri = (zirve / taban_ - 1) * 100, (p / zirve - 1) * 100
            if yuk >= 2.5 and tz - tb <= 720 and geri <= -0.6 and zirve - p >= 2 * adim - 1e-9 and t_ - tz <= 600 and chg < 9.3:
                tip, tepe, dip, dus, don = "zirve", zirve, taban_, yuk, geri
        if not tip:
            continue
        liste.append({"sym": sym, "tip": tip, "p": p, "tepe": tepe, "dip": dip, "dus": round(dus, 1), "don": round(don, 1), "t": int(t_)})
        if H["sym"].get(sym + tip):
            continue
        H["saat"] = [x for x in H["saat"] if t_ - x < 3600]
        if tip == "dip" and len(H["saat"]) >= 4 and sym not in elde and sym not in _SATILAN:
            continue
        H["sym"][sym + tip] = t_
        H["saat"].append(t_)
        if tip == "kalkis":
            K = (load_json(os.path.join("docs", "kalkis.json"), {}) or {}).get("sonuc", {}).get("d6_k2.5_h2") or {}
            stop_ = round(dip - 2 * adim, 2)
            say(f"🚀🟢 {sym} TABANDAN/DERİN DÜŞÜŞTEN GÜÇLÜ KALKIŞ: şimdi {p:.2f} TL (gün %{chg:+.1f})\n"
                f"Gün içi en düşük %{dus:.1f}, dipten %+{don:.1f} toparladı, hacim temposu güçlü\n"
                f"Hedef: nötr (dünkü kapanış {tepe:.2f}, %{(tepe / p - 1) * 100:+.1f}) · stop {stop_:.2f} (dibin altı, risk %{(p / stop_ - 1) * 100:.1f})"
                + (f"\nTest (son 60 gün, n={K.get('n')}): nötre ulaşan %{K.get('notr_%')}, dibe geri dönen %{K.get('stop_%')}, kapanışa ort. %{K.get('kapanis_ort'):+.2f}" if K.get("n") else "")
                + "\nTedbirli / haberli hisselerde dikkat: haber sistemde görünmüyor. Karar senin.")
        elif tip == "dip":
            stop_ = round(dip - 2 * adim, 2)
            say(f"🎣🟢 {sym} SERT DÜŞÜŞTEN DÖNÜYOR: şimdi {p:.2f} TL (gün %{chg:+.1f})\n"
                f"{tepe:.2f} → {dip:.2f} (%{dus:.1f}, birkaç dakikada) → dipten %{don:+.1f} döndü\n"
                f"Plan: stop {stop_:.2f} (dibin altı) · hedef {tepe:.2f} (düşüş öncesi) → kazanç payı %{(tepe / p - 1) * 100:.1f}, risk %{(p / stop_ - 1) * 100:.1f}\n"
                "SANFM tipi hareket; kural sınanmadı (karnesi tutuluyor). Dönüş sahte olabilir: stop şart.")
        else:
            h = elde[sym]
            say(f"🔺🟠 {sym} (elindeki) SERT YÜKSELİŞTEN DÖNÜYOR: şimdi {p:.2f} TL\n"
                f"{dip:.2f} → {tepe:.2f} (%{dus:+.1f}, birkaç dakikada) → tepeden %{don:.1f} geri geldi\n"
                f"Maliyete göre %{(p / h['cost'] - 1) * 100:+.1f}. Ani çıkışların bir kısmı geri verilir: kârın bir kısmını almayı düşünebilirsin."
                + (f"\nSattıysan dokun: https://t.me/{BOT_ADI}?start=isl_s_{sym}_{round(p * 100)}_{h.get('lot') or 0}_{now().strftime('%H%M')}" if h.get("lot") else "")
                + "\nKural sınanmadı. Trend güçlüyse (TUT) kalmak geçmişte ortalamada daha iyiydi. Karar senin.")
        hold.setdefault("gorus_log", []).append({"t": int(t_), "gun": gun_, "sym": sym, "tur": {"dip": "dip_genel", "kalkis": "kalkis"}.get(tip, "zirve"),
                                                 "karar": "sat" if tip == "zirve" else "al", "p": round(p, 4)})
        KIRLI[0] = True
    _HIZLI["dip"] = sorted(liste, key=lambda z: z["dus"])[:8]


_ZRV = {}
ZIRVE_YUK, ZIRVE_HAC, ZIRVE_GERI = 3.0, 3.0, 0.7     # zirve_test (60 gün, n≈7 bin): yüklü hacimle ≥%3 fırlayıp tepeden geri gelince o an satmak kapanışa tutmaktan ort. %0,45–0,5 iyi (t≈−10); hacimsiz fırlamada fark yok


def zirve_kontrol(hold, q):
    """🔺 Elindeki hissede: yüklü alımla fırlama (≤ 15 dk'da ≥ %3, hacim temposu ≥ 3×) → tepede satış gelip ≥ %0,7 geri çekilme.
    "Yeterli seviye, satışı düşünebilirsin" bildirimi (saniyelik). Saatte en fazla bir kez; zirve_test sonuçlarıyla."""
    t_ = time.time()
    dk_ = max(30, now().hour * 60 + now().minute - 600)
    for h in hold.get("hisseler", []):
        g = q.get(h["sym"])
        if not g or not g.get("c"):
            continue
        Z = _ZRV.setdefault(h["sym"], {"iz": [], "son": 0})
        Z["iz"].append((t_, g["c"], g.get("v") or 0))
        Z["iz"] = [x for x in Z["iz"] if t_ - x[0] <= 1800]
        iz = [x for x in Z["iz"] if t_ - x[0] <= 1500]
        if len(iz) < 60:
            continue
        it = max(range(len(iz)), key=lambda i: iz[i][1]); tepe, tt = iz[it][1], iz[it][0]
        once = [x for x in iz[:it + 1] if tt - x[0] <= 900]
        ib = min(range(len(once)), key=lambda i: once[i][1]); dip, td = once[ib][1], once[ib][0]
        yuk = (tepe / dip - 1) * 100
        geri = (g["c"] / tepe - 1) * 100
        sure = max(60, tt - td)
        tempo = ((once[-1][2] - once[ib][2]) / (sure / 60)) / max(1, (g.get("v") or 0) / dk_)
        if yuk >= ZIRVE_YUK and tempo >= ZIRVE_HAC and geri <= -ZIRVE_GERI and t_ - tt <= 900 and t_ - Z["son"] > 3600 and (g.get("chg") or 0) < 9.3:
            Z["son"] = t_
            T = (load_json(os.path.join("docs", "zirve.json"), {}) or {}).get("sonuc", {}).get("y3_h3_g1.0") or {}
            kz = (g["c"] / h["cost"] - 1) * 100
            say(f"🔺💰 {h['sym']} YÜKLÜ ALIMLA FIRLADI, TEPEDE SATIŞ GELDİ: şimdi {g['c']:.2f}\n"
                f"{dip:.2f} → {tepe:.2f} (%+{yuk:.1f}, {int(sure // 60)} dk, hacim temposu {tempo:.1f}×) → tepeden %{geri:.1f} geri\n"
                f"Maliyete göre %{kz:+.1f}" + (f" · ≈ {h['lot'] * (g['c'] - h['cost']):+,.0f} TL".replace(",", ".") if h.get("lot") else "")
                + "\nYeterli seviye olabilir: satışı (ya da yarısını) düşünebilirsin."
                + (f"\nTest (son 60 gün, n={T.get('n')}): sonra tepe tekrar aşılan %{T.get('tepe_asildi_%')}, kapanışa ort. %{T.get('kapanisa_ort'):+.2f} (eksi kapanan %{T.get('kapanis_eksi_%')})" if T.get("n") else "")
                + (f"\nSattıysan dokun: https://t.me/{BOT_ADI}?start=isl_s_{h['sym']}_{round(g['c'] * 100)}_{h.get('lot') or 0}_{now().strftime('%H%M')}" if h.get("lot") else "")
                + "\nKarar senin.")
            hold.setdefault("gorus_log", []).append({"t": int(t_), "gun": str(now().date()), "sym": h["sym"], "tur": "zirve", "karar": "sat", "p": round(g["c"], 4)})
            _HIZLI["zirve"] = {"sym": h["sym"], "p": g["c"], "dip": dip, "tepe": tepe, "yuk": round(yuk, 1), "geri": round(geri, 1), "t": int(t_)}
            KIRLI[0] = True


_DV = {}          # tüm hisseler: sembol → [(t, fiyat, hacim)] son 25 dk (bant döngüsü, ~20 sn)
_DVA = {}         # aktif aşağı devre: sembol → {t0, p0 (durma fiyatı), tepe, dus, yuk_haber}
DV_SAAT = (10 * 60, 11 * 60)       # "devre kesti" ön uyarısı bu saatlerde (kullanıcı isteği); eşleşme uyarısı her saatte


def devre_besle(q, kaynak_t):
    """Her yeni fiyat paketi devre motoruna: saniyelik izlenenler + 20 sn'de bir BÜTÜN hisseler. Sınıra yaklaşan hisse saniyelik izlemeye alınır."""
    if DELAY_MIN or muzayede_evre()[0] or not (10 * 60 <= now().hour * 60 + now().minute < 18 * 60):
        return
    with DEVRE_KILIT:
        DEVRE.yeni_gun(str(now().date()))
        for sym, g in q.items():
            if sym == "XU100":
                continue
            r = DEVRE.besle(kaynak_t, sym, g)
            if r:
                devre_haber(sym, r)
            ref_ = DEVRE.ref(sym)
            if DEVRE.aktif(sym) or (ref_ and abs(g.get("c", ref_) / ref_ - 1) >= 0.038):
                _ISTENEN[sym] = time.time()
        _HIZLI["dk"] = DEVRE.paket()


def devre_ws(sym, z, yeni):
    """Canlı bağlantıdan gelen her işlem ve teklif anında devre motoruna gider (saniyelik taramayı beklemez)."""
    if DELAY_MIN or sym == "XU100" or muzayede_evre()[0] or not DEVRE.S.get(sym):
        return
    t = time.time()
    with DEVRE_KILIT:
        r = None
        if ("volume" in yeni or "lp" in yeni) and z.get("lp") and z.get("volume"):
            r = DEVRE.besle(t, sym, {"c": float(z["lp"]), "v": float(z["volume"]), "chg": DEVRE.S[sym].get("chg")})
        r = DEVRE.yokla(t, sym, (z.get("bid"), z.get("ask"))) or r
    if r:
        devre_haber(sym, r)


def devre_haber(sym, r):
    print("devre:", sym, r[0], r[1]["yon"], flush=True)
    _HIZLI["dk"] = DEVRE.paket()
    _HIZLI["acele"].set()                                        # siteye hemen yaz (1 sn'lik turu bekleme)


def devre_saat(dur):
    """Saniyede 4 kez: sınıra yakın hisselerde işlemler kesildi mi? (işlem kesilince yeni veri de gelmez, saat tutmak gerekir)"""
    while not dur.wait(0.25):
        try:
            if DELAY_MIN or muzayede_evre()[0]:
                continue
            t, olay = time.time(), []
            taze = t - max(_HIZLI["t"], max((z.get("t") or 0 for z in list(_WS.values())), default=0)) < 3      # veri akışı kesildiyse suskunluk devre değildir
            if not taze:
                continue
            with DEVRE_KILIT:
                for sym, z in list(DEVRE.S.items()):
                    if z["A"] or (z.get("lp") and z["ref"] and abs(z["lp"] / z["ref"] - 1) >= 0.035):
                        W_ = _WS.get(sym) or {}
                        r = DEVRE.yokla(t, sym, (W_.get("bid"), W_.get("ask")) if t - W_.get("t", 0) < 60 else None)
                        if r:
                            olay.append((sym, r))
            for sym, r in olay:
                devre_haber(sym, r)
        except Exception as e:
            print("devre saati:", repr(e)[:120])
            dur.wait(2)


def genel_devre(hold, q_all):
    """⚡🔻 Tüm hisselerde AŞAĞI devre kesici: 20 dk içinde ≥ %4,6 düşüş, son fiyat dipte ve hacim ≥ 60 sn donmuş (önce işlem canlıydı).
    1) 10:00–11:00'de "devre kesti, izliyorum" ön uyarısı.  2) Durma sırasında fiyat durma fiyatının üstüne çıkarsa (teorik eşleşme yükseliyor)
    "toparlanmaya çalışıyor".  3) Durma bitip ilk eşleşme durma fiyatının ≥ %0,5 üstünde gelirse "YUKARI EŞLEŞTİ: toparlanma işareti".
    Not: TradingView durma sırasında teorik fiyatı çoğu zaman göndermiyor; en güvenilir an eşleşmenin kendisi. SINANMADI: karneye 'devre' yazılır."""
    if hedef_sessiz(hold):
        return
    t_ = time.time()
    dk_ = now().hour * 60 + now().minute
    for sym, g in q_all.items():
        if not g.get("c") or g.get("v") is None:
            continue
        iz = _DV.setdefault(sym, [])
        iz.append((t_, g["c"], g["v"]))
        while iz and t_ - iz[0][0] > 1500:
            iz.pop(0)
        if len(iz) < 6:
            continue
        son_deg = max((x[0] for x, y in zip(iz[1:], iz[:-1]) if x[2] != y[2]), default=iz[0][0])
        durdu = t_ - son_deg >= 60
        A = _DVA.get(sym)
        if A:
            if not durdu:                                   # hacim yeniden akıyor: eşleşme oldu
                _DVA.pop(sym, None)
                fark = (g["c"] / A["p0"] - 1) * 100
                if fark >= 0.5:
                    stop_ = round(min(A["p0"], g.get("l") or A["p0"]) * 0.99, 2)
                    say(f"🟢⚡ {sym} DEVRE SONRASI YUKARI EŞLEŞTİ: {g['c']:.2f} (durma fiyatı {A['p0']:.2f}, %+{fark:.1f})\n"
                        f"Önce {A['tepe']:.2f}'den %{A['dus']:.1f} sert düşüp devre kesmişti; eşleşmede alıcı ağır bastı → toparlanma işareti\n"
                        f"Plan: stop {stop_:.2f} (durma fiyatının altı) · hedef {A['tepe']:.2f} (düşüş öncesi, %{(A['tepe'] / g['c'] - 1) * 100:+.1f})\n"
                        "Kural sınanmadı (karnesi tutuluyor). Haber kaynaklı düşüşlerde toparlanma gelmeyebilir. Karar senin.")
                    hold.setdefault("gorus_log", []).append({"t": int(t_), "gun": str(now().date()), "sym": sym, "tur": "devre", "karar": "al", "p": round(g["c"], 4)})
                    KIRLI[0] = True
                continue
            W = _WS.get(sym) or {}
            bid, ask = W.get("bid"), W.get("ask")
            if bid and time.time() - W.get("t", 0) < 120 and bid > A["p0"] * 1.003 and not A.get("yuk_haber"):
                A["yuk_haber"] = True                      # canlı bağlantı: en iyi alış teklifi durma fiyatının üstünde
                say(f"📈⚡ {sym} devre kesicide ALICILAR YUKARIDA: en iyi alış teklifi {bid:.2f}" + (f" / satış {ask:.2f}" if ask else "")
                    + f" (durma fiyatı {A['p0']:.2f}, %+{(bid / A['p0'] - 1) * 100:.1f})\n"
                    "Emir toplamada alıcılar durma fiyatının üstünden teklif veriyor → eşleşme yukarıda gelebilir. Eşleşince ayrıca yazacağım.")
            if g["c"] > A["p0"] * 1.003 and not A.get("yuk_haber"):     # durma sırasında fiyat yukarı (teorik eşleşme yükseliyor)
                A["yuk_haber"] = True
                say(f"📈⚡ {sym} devre kesicide TEORİK EŞLEŞME YÜKSELİYOR: {g['c']:.2f} (durma fiyatı {A['p0']:.2f}, %+{(g['c'] / A['p0'] - 1) * 100:.1f})\n"
                    "Toplama devam ediyor; eşleşme yukarıda gelirse ayrıca yazacağım.")
            if t_ - A["t0"] > 1500:
                _DVA.pop(sym, None)
            continue
        if not durdu:
            continue
        fiy = [x[1] for x in iz if t_ - x[0] <= 1200]
        tepe = max(fiy)
        dus = (g["c"] / tepe - 1) * 100
        if dus > -4.6 or g["c"] > min(fiy) * 1.002:
            continue
        once = [x for x in iz if son_deg - 300 <= x[0] <= son_deg]
        if sum(1 for x, y in zip(once[1:], once[:-1]) if x[2] != y[2]) < 2:
            continue
        _DVA[sym] = {"t0": t_, "p0": g["c"], "tepe": tepe, "dus": round(dus, 1)}
        if DV_SAAT[0] <= dk_ <= DV_SAAT[1]:
            say(f"⚡🔻 {sym} AŞAĞI DEVRE KESTİ ({now().strftime('%H:%M')}): son işlem {g['c']:.2f} · 20 dk'da {tepe:.2f}'den %{dus:.1f}\n"
                f"İzliyorum: teorik eşleşme durma fiyatının üstüne tırmanırsa ve eşleşme yukarıda gelirse ANINDA yazacağım.")
    _HIZLI["devre"] = [{"sym": k, **{kk: v for kk, v in A.items() if kk != "yuk_haber"}} for k, A in _DVA.items()]


_SR_HABER = {"gun": "", "k": set(), "saat": []}


def sr_kontrol(hold, data, q_all):
    """🧱 Tüm likit hisselerde çok kez test edilmiş DİRENCİN kırılması (fiyat direncin ≥ %0,5 üstünde, en fazla %4) ve çok kez test
    edilmiş DESTEĞE yukarıdan çekilme. Hisse başına günde bir kez, toplam saatte en fazla 8 bildirim. sr_test (177 hisse, 3 yıl):
    direnç kapanışla kırılınca sonraki 3 gün piyasadan ort. %0,6 iyi (t 7,6) ama kırılımların ~%43'ü sahte; destekte tutunma zayıf etki."""
    if hedef_sessiz(hold):
        return
    t_, gun_ = time.time(), str(now().date())
    H = _SR_HABER
    if H["gun"] != gun_:
        H.update({"gun": gun_, "k": set(), "saat": []})
    dk_ = now().hour * 60 + now().minute
    if not (10 * 60 + 15 <= dk_ <= 17 * 60 + 50):
        return
    elde = {h_["sym"] for h_ in hold.get("hisseler", [])}
    for x in data.get("stocks", []):
        sym = x["s"]
        g = q_all.get(sym)
        sr = x.get("sr") or {}
        if not g or not g.get("c") or (x.get("hacim") or 0) < 10 or not isinstance(sr, dict):
            continue
        p, c0 = g["c"], x.get("p")
        H["saat"] = [z for z in H["saat"] if t_ - z < 3600]
        R, S = sr.get("R"), sr.get("S")
        tip = None
        if R and R.get("g", 0) >= 2 and c0 and c0 < R["f"] and R["f"] * 1.005 <= p <= R["f"] * 1.04 and (sym, "R") not in H["k"]:
            tip, lev = "R", R
        elif S and S.get("g", 0) >= 2 and c0 and c0 > S["f"] * 1.02 and S["f"] <= p <= S["f"] * 1.01 and (sym, "S") not in H["k"] and (g.get("chg") or 0) > -6:
            tip, lev = "S", S
        if not tip or (len(H["saat"]) >= 8 and sym not in elde):
            continue
        H["k"].add((sym, tip)); H["saat"].append(t_)
        ust = [z["f"] for z in (sr.get("kisa") or []) if isinstance(z, dict) and z.get("f", 0) > p * 1.01] + ([sr["R2"]["f"]] if sr.get("R2") and sr["R2"]["f"] > p else [])
        alt = [z["f"] for z in (sr.get("kisa") or []) if isinstance(z, dict) and 0 < z.get("f", 0) < p * 0.99] + ([sr["S2"]["f"]] if sr.get("S2") and sr["S2"]["f"] < p else [])
        if tip == "R":
            hedef = min(ust) if ust else None
            say(f"🧱🚀 {sym} DİRENCİ KIRIYOR: {p:.2f} TL (gün %{(g.get('chg') or 0):+.1f}) · direnç {R['f']:.2f} ({R['g']} kez test edildi)\n"
                f"Teyit: KAPANIŞ {R['f']:.2f} üstünde olmalı (kırılımların ~%43'ü sahte çıkıyor)\n"
                f"Plan: stop {R['f'] * 0.98:.2f} (direncin %2 altı)" + (f" · ilk hedef {hedef:.2f} (%{(hedef / p - 1) * 100:+.1f})" if hedef else "")
                + "\nTest (3 yıl): kapanışla kırılınca sonraki 3 gün piyasadan ort. %0,6 iyi. Karar senin.")
        else:
            hedef = R["f"] if R and R["f"] > p else (min(ust) if ust else None)
            say(f"🧱🎯 {sym} DESTEĞE ÇEKİLDİ: {p:.2f} TL · destek {S['f']:.2f} ({S['g']} kez test edildi)\n"
                f"Plan: alım bölgesi {S['f']:.2f}–{S['f'] * 1.01:.2f} · stop {S['f'] * 0.97:.2f} (desteğin %3 altı; altında kapanış ÇIK sinyali)"
                + (f" · hedef {hedef:.2f} (%{(hedef / p - 1) * 100:+.1f})" if hedef else "")
                + "\nTest (3 yıl): destekte tutunma etkisi zayıf (+%0,2); kırılırsa sonraki 3 gün ort. −%0,6. Karar senin.")
        hold.setdefault("gorus_log", []).append({"t": int(t_), "gun": gun_, "sym": sym, "tur": "sr", "karar": "kirilim" if tip == "R" else "destek", "p": round(p, 4)})
        KIRLI[0] = True


def bant_dongu(data, dur, hold=None):
    """Ayrı iş parçacığı: kayan bant + yükselen/düşen için TÜM hisseler, 30 sn'de bir AYRI istekle (sık büyük istek kaynağı yavaşlatıyor).
    Büyük istek yavaşlar ya da reddedilirse elindeki hissenin hızlı fiyatını asla bekletmez; hata olursa seyrekleşir."""
    bekle = 20
    while not dur.is_set():
        try:
            open_now = is_gunu() and 10 * 60 <= now().hour * 60 + now().minute <= 18 * 60 + 15
            if open_now and not muzayede_evre()[0] and data:
                bant_ = [x["s"] for x in data.get("stocks", [])]
                likit_ = {x["s"] for x in data.get("stocks", []) if (x.get("hacim") or 0) >= 20}
                q_all = quotes_tv(bant_, timeout=8, mod_guncelle=False)
                if q_all:
                    _HIZLI["tum"], _HIZLI["tum_t"] = q_all, time.time()
                    hizda = set(_HIZLI.get("q") or {}) if time.time() - _HIZLI["t"] < 10 else set()
                    kalan_ = {k_: v_ for k_, v_ in q_all.items() if k_ not in hizda}
                    try:
                        devre_besle(kalan_, _HIZLI["tum_t"])
                        if not DELAY_MIN:                          # Canlı'ya sonradan eklenen hissenin bugünkü grafiği baştan hazır olsun
                            canli_mum(kalan_, iz=False)
                    except Exception as e:
                        print("devre motoru (genel):", repr(e)[:120])
                    _HIZLI["b"] = [[k_, round(q_all[k_]["c"], 2), round(q_all[k_]["chg"], 2)] for k_ in
                                   sorted((k_ for k_ in q_all if k_ in likit_), key=lambda k_: -abs(q_all[k_]["chg"]))[:30]]
                    ch_ = [v_["chg"] for v_ in q_all.values()]
                    kl_ = [devre.kilit(v_["c"], v_["chg"]) for v_ in q_all.values()]
                    _HIZLI["g"] = [sum(c > 0 for c in ch_), sum(c < 0 for c in ch_), kl_.count("tavan"), kl_.count("taban"), len(ch_)]
                    bekle = 20
                    if hold is not None:
                        try:
                            sr_kontrol(hold, data, q_all)
                        except Exception as e:
                            print("sr kontrol:", repr(e)[:120])
                        try:
                            genel_devre(hold, q_all)
                        except Exception as e:
                            print("genel devre:", repr(e)[:120])
                        try:
                            genel_dip_kontrol(hold, data, q_all)
                        except Exception as e:
                            print("genel dip:", repr(e)[:120])
                        try:
                            ozel_kontrol(hold, data, q_all)
                        except Exception as e:
                            print("özel takip:", repr(e)[:120])
                        try:
                            seri_tavan_kontrol(hold, data, q_all)
                        except Exception as e:
                            print("seri tavan:", repr(e)[:120])
                else:
                    bekle = min(120, bekle * 2)
        except Exception as e:
            print("bant döngüsü:", repr(e)[:120])
            bekle = min(120, bekle * 2)
        dur.wait(bekle)


def devre_yakin(hold):
    """Sitedeki izleme saniyede ikiye çıksın mı: izlenen bir hisse devreye yakın ya da devrede."""
    ilgi = {h["sym"] for h in hold["hisseler"]} | set(izle_listesi())
    return int(any(DEVRE.aktif(s_) or ((DEVRE.S.get(s_) or {}).get("lp") and abs(DEVRE.S[s_]["lp"] / DEVRE.S[s_]["ref"] - 1) >= 0.035) for s_ in ilgi))


def tef_bul(sym, g, ref):
    """Emir toplamada teorik eşleşme: (fiyat, kaynak) ya da (None, None). TradingView tarayıcısı çoğu zaman eski fiyatta donar (21 ve 22.12 açılışı);
    sıra: tarayıcı değiştiyse o · canlı bağlantının son fiyatı · kesişen defterin (alış ≥ satış) ortası (yaklaşık)."""
    if g and g.get("c") and abs(g["c"] - ref) > 1e-9:
        return g["c"], "fiyat"
    W_ = _WS.get(sym) or {}
    if time.time() - W_.get("t", 0) < 60:
        if W_.get("lp") and abs(W_["lp"] - ref) > 1e-9:
            return float(W_["lp"]), "fiyat"
        if W_.get("bid") and W_.get("ask") and W_["bid"] >= W_["ask"]:
            return devre.yuvarla((W_["bid"] + W_["ask"]) / 2, round), "teklif"
    return None, None


MZ0 = {}          # sabah emir toplama başındaki (açılış, hacim): 09:55'te bunlar değişince bugünün açılışı gelmiş demektir


def muzayede_izle(hold, data, q):
    """🌅🌇 Canlı'daki BÜTÜN hisselerin açılış / kapanış seansı (saniyede bir). Elindekilerin stop mesajları check_alerts'te kalır."""
    evre, asama = muzayede_evre()
    by, gun, elde = {x["s"]: x for x in data["stocks"]}, str(now().date()), {h["sym"] for h in hold["hisseler"]}
    out = {}
    for sym, g in q.items():
        if sym == "XU100" or sym not in by or not g.get("c"):
            continue
        if evre == "acilis":
            z0 = MZ0.get(sym)
            if not z0 or z0[0] != gun:
                z0 = MZ0[sym] = (gun, g.get("o"), g.get("v"))
            if asama == "eslesti" and g.get("o") and (g["o"], g.get("v")) != z0[1:]:
                ACILIS[sym] = (gun, g["o"])
        ref = by[sym]["p"] if evre == "acilis" else MZ_REF.get(sym) or g["c"]
        m = MZ.get(sym)
        if not m or m.get("evre") != evre or m.get("gun") != gun:
            m = MZ[sym] = {"evre": evre, "gun": gun, "t0": time.time(), "ref": ref, "taraf": None, "stop": None, "tef": None}
        tef, kay = tef_bul(sym, g, ref)
        if tef:
            m["tef"], m["kaynak"] = tef, kay
        m["asama"] = asama
        out[sym] = {k_: m.get(k_) for k_ in ("evre", "asama", "ref", "tef", "stop", "t0", "kaynak")}
        if evre == "acilis" and (ACILIS.get(sym) or (None,))[0] == gun:
            out[sym]["acilis"] = ACILIS[sym][1]
        if evre == "kapanis" and asama == "eslesti" and (tef or now().minute >= 7):     # 18:07'ye kadar değişmediyse kapanış = 18:00 fiyatı
            out[sym]["kapanis"] = out[sym]["tef"] = g["c"] if not tef or kay == "teklif" and now().minute >= 7 else tef
    return out


def hizli_dongu(hold, data, dur):
    """Ayrı iş parçacığı: saniyede bir TradingView'den fiyat alır, 5 dk mumları/fiyat izini besler ve Supabase'e küçük
    'anlik' kaydını yazar (site saniyede bir okur). Takılmaya karşı: kısa zaman aşımı (4 sn), hata olursa kısa bekleme,
    her durumda "kalp atışı" yazılır (site verinin kaç sn eski olduğunu ve nedenini gösterir)."""
    secret = hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest() if KEY else None
    hata_n, son_kalp = 0, 0
    while not dur.is_set():
        t0 = time.time()
        _HIZLI["nabiz"] = t0                   # izleyici (bekçi) bu iş parçacığının yaşadığını buradan anlar
        try:
            open_now = is_gunu() and 10 * 60 <= now().hour * 60 + now().minute <= 18 * 60 + 15
            if open_now and not muzayede_evre()[0]:      # gecikme durumu da olsa yaz: kaynak düzelince kendiliğinden toparlanır
                held_ = [h["sym"] for h in hold["hisseler"]]
                t_ = time.time()
                ist_ = [k_ for k_, z_ in list(_ISTENEN.items()) if t_ - z_ < 90]
                syms = list(dict.fromkeys(held_ + alt_semboller(data) + robot_semboller() + ["XU100"] + ist_))[:150]
                q = quotes_tv(syms, timeout=8)
                if q:
                    hata_n = 0
                    _HIZLI["t"], _HIZLI["q"] = time.time(), q
                    canli_mum({k_: v_ for k_, v_ in q.items() if k_ != "XU100"})
                    try:
                        devre_besle(q, _HIZLI["t"])
                    except Exception as e:
                        print("devre motoru:", repr(e)[:120])
                    try:
                        zirve_kontrol(hold, q)
                    except Exception as e:
                        print("zirve kontrol:", repr(e)[:120])
                    try:
                        dip_kontrol(hold, q)
                    except Exception as e:
                        print("dip kontrol:", repr(e)[:120])
                    for k_, v_ in q.items():
                        SON_FIYAT[k_] = [v_.get("c"), v_.get("chg")]
                        if now().hour < 18:
                            MZ_REF[k_] = v_["c"]                 # kapanış seansının referansı: son sürekli işlem fiyatı
                    if secret:
                        _HIZLI["acele"].clear()
                        sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "anlik",
                                                   "p_veri": {"t": time.time(), "yk": devre_yakin(hold), "b": _HIZLI.get("b"), "g": _HIZLI.get("g"), "dip": _HIZLI.get("dip"), "devre": _HIZLI.get("devre"), "dk": _HIZLI.get("dk"), "kuyruk": (lambda Q_: (kuyruk_kontrol_g(hold, Q_), Q_)[1])(kuyruk_ozet()), "tt": _HIZLI.get("tt") or {}, "seri": _HIZLI.get("seri") or [],
                                                              "f": {k_: [v_.get("c"), v_.get("chg"), v_.get("v")] for k_, v_ in q.items()}}}, timeout=4)
                else:
                    hata_n += 1
                    if secret and time.time() - son_kalp > 5:        # veri yok ama sistem ayakta: site nedenini göstersin
                        son_kalp = time.time()
                        sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "anlik",
                                                   "p_veri": {"t": time.time(), "hata": f"fiyat kaynağı yanıt vermiyor ({hata_n}. deneme; {_HIZLI.get('son_hata') or 'boş yanıt'})", "son_ok": _HIZLI.get("t")}}, timeout=4)
                    dur.wait(min(10, 1.0 * hata_n))      # kaynak zorlanıyorsa üstüne gitme: giderek seyrekleş
            elif data and muzayede_evre()[0]:            # 🌅🌇 09:40–10:00 ve 18:00–18:10: Canlı'daki bütün hisselerin teorik eşleşmesi
                syms = list(dict.fromkeys([h["sym"] for h in hold["hisseler"]] + alt_semboller(data)))[:60]
                q = quotes_tv(syms, timeout=8) if syms else {}
                if q and not DELAY_MIN:
                    _HIZLI["t"], _HIZLI["mz"] = time.time(), muzayede_izle(hold, data, q)
                    if secret:
                        sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": SAHIP, "p_anahtar": "anlik", "p_veri": {
                            "t": time.time(), "mz": _HIZLI["mz"], "g": _HIZLI.get("g"), "kuyruk": kuyruk_ozet(), "tt": _HIZLI.get("tt") or {}, "dk": _HIZLI.get("dk"),
                            "f": {k_: [v_.get("c"), v_.get("chg"), v_.get("v")] for k_, v_ in q.items()}}}, timeout=4)
        except Exception as e:
            print("hızlı döngü:", repr(e)[:150])
            dur.wait(2)
        _HIZLI["acele"].wait(max(0.1, HIZLI_SN - (time.time() - t0)))      # devre olayında tur beklenmez


_WS = {}          # TradingView canlı bağlantıdan: sembol → {lp, bid, ask, bid_size, ask_size, t}


def tt_guncel(tum, q):
    """Tavanda/tabanda olanlar: 20 sn'lik tüm-hisse taraması + saniyelik fiyatlar (izlenen hissede saniyelik olan geçerli)."""
    kilitli = lambda L: {k_: v_.get("chg") or 0 for k_, v_ in (L or {}).items() if k_ != "XU100" and devre.kilit(v_.get("c"), v_.get("chg"))}
    taze = kilitli(q)
    hepsi = {**{k_: c_ for k_, c_ in kilitli(tum).items() if k_ not in (q or {})}, **taze}
    return dict(sorted(hepsi.items(), key=lambda z: (z[0] not in taze, -abs(z[1])))[:60])


def ws_dongu(hold, data, dur):
    """📡 TradingView canlı bağlantı (websocket): en iyi alış/satış (bid/ask) ve son fiyat. Tarayıcı (scanner) bid/ask vermiyor;
    durma/emir toplama sırasında alıcıların durma fiyatının üstünde teklif verip vermediği buradan anlaşılır.
    İzlenen: elindekiler + alternatifler + şu an devre kesicide olanlar. Kopunca kendiliğinden yeniden bağlanır. Veri sadece sahibe."""
    import random, string
    try:
        import websocket
    except Exception:
        print("websocket-client yok: canlı bağlantı kapalı"); return
    bekle = 5
    while not dur.is_set():
        try:
            sess = os.environ.get("TV_SESSION", "").strip()
            tok = "unauthorized_user_token"
            if sess:
                h = requests.get("https://www.tradingview.com/chart/", timeout=20,
                                 headers={"Cookie": f"sessionid={sess}", "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36"}).text
                m = re.search(r'"auth_token"\s*:\s*"([^"]+)"', h)
                tok = m.group(1) if m else tok
            ws = websocket.create_connection("wss://data.tradingview.com/socket.io/websocket", header=["Origin: https://www.tradingview.com"], timeout=5)
            pk = lambda m_, p_: (lambda j: f"~m~{len(j)}~m~{j}")(json.dumps({"m": m_, "p": p_}, separators=(",", ":")))
            qs = "qs_" + "".join(random.choice(string.ascii_lowercase) for _ in range(12))
            ws.send(pk("set_auth_token", [tok])); ws.send(pk("quote_create_session", [qs]))
            ws.send(pk("quote_set_fields", [qs, "lp", "bid", "ask", "bid_size", "ask_size", "volume", "current_session"]))
            abone, son_kontrol = set(), 0
            bekle = 5
            while not dur.is_set():
                if time.time() - son_kontrol > 5:
                    son_kontrol = time.time()
                    _HIZLI["tt"] = tt_guncel(_HIZLI.get("tum"), _HIZLI.get("q") if time.time() - (_HIZLI.get("t") or 0) < 30 else {})
                    ist = {h_["sym"] for h_ in hold.get("hisseler", [])} | set(_DVA) | set(alt_semboller(data)[:10]) | set(_SATILAN) | set(_HIZLI["tt"]) | set(izle_listesi()) | set(ozel_liste()) | {k_ for k_, t_i in list(_ISTENEN.items()) if time.time() - t_i < 60} | {k for k, v in (hold.get("takas") or {}).items() if v.get("kilit")}
                    yeni = [s_ for s_ in ist if s_ not in abone]
                    if yeni:
                        ws.send(pk("quote_add_symbols", [qs] + ["BIST:" + s_ for s_ in yeni]))
                        abone |= set(yeni)
                try:
                    ham = ws.recv()
                except websocket.WebSocketTimeoutException:
                    continue
                for par in re.split(r"~m~\d+~m~", ham):
                    if not par:
                        continue
                    if par.startswith("~h~"):
                        ws.send(f"~m~{len(par)}~m~{par}"); continue
                    try:
                        j = json.loads(par)
                    except Exception:
                        continue
                    if j.get("m") == "qsd":
                        d = j["p"][1]
                        s_ = (d.get("n") or "").replace("BIST:", "")
                        z = _WS.setdefault(s_, {})
                        z.update({k: v for k, v in d.get("v", {}).items() if k in ("lp", "bid", "ask", "bid_size", "ask_size", "volume", "current_session")})
                        z["t"] = time.time()
                        try:
                            devre_ws(s_, z, d.get("v", {}))
                        except Exception as e:
                            print("devre (canlı bağlantı):", repr(e)[:100])
        except Exception as e:
            print("canlı bağlantı:", type(e).__name__, str(e)[:80])
            dur.wait(bekle)
            bekle = min(120, bekle * 2)


_KQ = {}


def kuyruk_kontrol(hold, Q):
    """🔒 Elindeki / sattığın / seri adayı hisse TAVANDA iken bekleyen alıcı lotu 2 dk içinde ≥ %40 erirse: "tavan çözülüyor" (hisse başına 15 dk'da bir).
    Elindeki hisse TABANDA iken bekleyen satıcı lotu ≥ %40 erirse: "taban çözülüyor, alıcı geliyor"."""
    t_ = time.time()
    ilgi = {h["sym"] for h in hold.get("hisseler", [])} | set(_SATILAN) | set(ozel_liste()) | {z[0] for z in (_HIZLI.get("seri") or [])[:8]}
    for sym, q in Q.items():
        lot = q[2]
        if not lot or sym not in ilgi:
            continue
        iz = _KQ.setdefault(sym, {"iz": [], "son": 0})
        iz["iz"] = [z for z in iz["iz"] if t_ - z[0] < 120] + [(t_, lot, q[0])]
        tepe = max((z[1] for z in iz["iz"] if z[2] == q[0]), default=lot)
        if tepe and lot <= tepe * 0.6 and t_ - iz["son"] > 900 and tepe * q[1] >= 2e5:
            iz["son"] = t_
            el = any(h["sym"] == sym for h in hold.get("hisseler", []))
            if not el and hedef_sessiz(hold):
                continue
            if q[0] == "tavan":
                say(f"⚠️🔓 {sym} TAVAN ÇÖZÜLÜYOR: tavanda bekleyen alıcı 2 dk'da {tepe:,.0f} → {lot:,.0f} lot (%{(lot / tepe - 1) * 100:.0f})\n".replace(",", ".")
                    + ("Elindeyse: tavan bozulursa kâr hızla erir; satışı düşün ya da stopu yukarı çek." if el else "Seri tavan ihtimali zayıflıyor; tavanı bozarsa girme.") + " Karar senin.")
            else:
                say(f"🟢🔓 {sym} TABAN ÇÖZÜLÜYOR: tabanda bekleyen satıcı 2 dk'da {tepe:,.0f} → {lot:,.0f} lot (%{(lot / tepe - 1) * 100:.0f}): alıcı geliyor.".replace(",", "."))


def kuyruk_kontrol_g(hold, Q):
    try:
        if hold is not None:
            kuyruk_kontrol(hold, Q)
            t_ = now()
            if Q and 17 * 60 + 50 <= t_.hour * 60 + t_.minute <= 18 * 60 + 15 and time.time() - (hold.get("kuyruk_son") or {}).get("t", 0) > 30:
                hold["kuyruk_son"] = {"gun": str(t_.date()), "t": time.time(), "q": Q}     # kapanıştaki kuyruk: seans dışında sitede görünsün
                KIRLI[0] = True
    except Exception as e:
        print("kuyruk kontrol:", repr(e)[:100])


_KI = {}      # tavan/tabandaki hisse → {tip, lot, t (lotun en son değiştiği an), v (o andaki hacim), iz [(t, hacim)…]}


def kuyruk_iz(sym, tip, lot, hacim, t):
    """Kaynak, hisse kilitliyken bekleyen lotu çoğu zaman güncellemiyor (28.12.2026 ölçümü: 4 dk'da 51 işlem, lotta 0 değişim).
    Bu yüzden lotun ne zamandan beri aynı olduğu ve o zamandan beri / son 1 dk'da sınırdan kaç lot işlem gördüğü de verilir. → [t, toplam, son1dk]"""
    z = _KI.get(sym)
    if not z or z["tip"] != tip or t - z["gor"] > 120:
        z = _KI[sym] = {"tip": tip, "lot": lot, "t": t, "v": hacim, "iz": []}
    elif z["lot"] != lot:
        z.update(lot=lot, t=t, v=hacim)
    z["gor"] = t
    if not hacim:
        return [round(z["t"]), None, None]
    if z["v"] is None or hacim < z["v"]:
        z["v"] = hacim
    z["iz"] = [a for a in z["iz"] if t - a[0] <= 60 and a[1] <= hacim] + [(t, hacim)]
    return [round(z["t"]), round(hacim - z["v"]), round(hacim - z["iz"][0][1])]


def kuyruk_ozet():
    """🔒 Tavandaki hissede tavanda bekleyen ALIŞ lotu (en iyi alış kademesi), tabandakinde tabanda bekleyen SATIŞ lotu (canlı bağlantıdan)."""
    out = {}
    for k_, chg in (_HIZLI.get("tt") or {}).items():
        W = _WS.get(k_) or {}
        if time.time() - W.get("t", 0) > 300:
            continue
        hv = ((_HIZLI.get("q") or {}).get(k_) or {}).get("v") or W.get("volume")
        if chg > 0 and W.get("bid"):
            out[k_] = ["tavan", W["bid"], W.get("bid_size"), W.get("ask_size")] + kuyruk_iz(k_, "tavan", W.get("bid_size"), hv, time.time())
        elif chg < 0 and W.get("ask"):
            out[k_] = ["taban", W["ask"], W.get("ask_size"), W.get("bid_size")] + kuyruk_iz(k_, "taban", W.get("ask_size"), hv, time.time())
    return out


def muhendis_karar(id_, evet):
    """🧪 Test mühendisinin önerisine onay / ret (docs/gelistirme.json; kişisel bilgi içermez)."""
    yol = os.path.join("docs", "gelistirme.json")
    try:
        G = json.load(open(yol, encoding="utf-8"))
        o = next(z for z in G["oneriler"] if z["id"] == id_)
    except Exception:
        return "❓ Bu öneri bulunamadı (listeden çıkmış olabilir)."
    o["durum"], o["karar_t"] = "onaylandı" if evet else "reddedildi", now().strftime("%Y-%m-%d %H:%M")
    json.dump(G, open(yol, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    return f"{'✅ Onayladın' if evet else '🚫 Reddettin'}: {o['baslik']}\n" + ("Sıradaki sürüme alınacak." if evet else "Listeye bir daha gelmeyecek.")


def vurkac_baslat(data, dur):
    """⚡ Vur-Kaç: sanal gün içi robotu ayrı iş parçacığında; hata verirse sadece kendisi durur. Kaydı Supabase'de (sadece sahibe)."""
    if not KEY or not is_gunu():
        return
    try:
        import vurkac_robot
        ort_ = {"p_secret": hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest(), "p_u": SAHIP, "p_anahtar": "vurkac"}
        threading.Thread(target=vurkac_robot.dongu, daemon=True, args=(
            _HIZLI, _ISTENEN, data, dur, lambda: sb_rpc("bist_sunucu_kendi", ort_), lambda v: sb_rpc("bist_sunucu_yaz", {**ort_, "p_veri": v}, timeout=4),
            now, lambda: DELAY_MIN, muzayede_evre)).start()
    except Exception as e:
        print("vur-kaç başlatılamadı:", repr(e)[:200])


def _bofa_yol():
    ort_ = {"p_secret": hmac.new(KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest(), "p_u": SAHIP, "p_anahtar": "bofa"}
    return (lambda: sb_rpc("bist_sunucu_kendi", ort_), lambda v: sb_rpc("bist_sunucu_yaz", {**ort_, "p_veri": v}, timeout=6))


def _istek_metin(url):
    r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 (kisisel BIST takip botu)"})
    r.raise_for_status()
    return r.text


def bofa_baslat(data, dur):
    """🏦 BofA izi ajanı: seansta 5 dakikada bir; akşam listesini gece döngüsü alır (bofa_aksam). Kaydı sadece sahibe."""
    if not KEY or not is_gunu():
        return
    try:
        import bofa_ajan
        import vurkac_robot
        threading.Thread(target=bofa_ajan.dongu, daemon=True, args=(lambda: vurkac_robot.MOTOR[0], data, dur, *_bofa_yol(), now, _istek_metin, is_gunu)).start()
    except Exception as e:
        print("bofa başlatılamadı:", repr(e)[:150])


_BOFA = {"t": 0}


def bofa_aksam(data):
    """Akşam: o günün gerçek BofA listesi (haber beslemesi), 40 dakikada bir, gelince durur."""
    if not KEY or time.time() - _BOFA["t"] < 300:
        return
    _BOFA["t"] = time.time()
    try:
        import bofa_ajan
        oku, yaz = _bofa_yol()
        A = bofa_ajan.Ajan((oku() or {}).get("durum"))
        if bofa_ajan.liste_al(A, str(now().date()), now().hour * 60 + now().minute, is_gunu(), _istek_metin, {x["s"] for x in data["stocks"]}):
            yaz(A.paket(time.time()))
    except Exception as e:
        print("bofa akşam:", repr(e)[:150])


def hizli_baslat(hold, data):
    dur = threading.Event()
    threading.Thread(target=hizli_dongu, args=(hold, data, dur), daemon=True).start()
    threading.Thread(target=bant_dongu, args=(data, dur, hold), daemon=True).start()
    threading.Thread(target=ws_dongu, args=(hold, data, dur), daemon=True).start()
    threading.Thread(target=devre_saat, args=(dur,), daemon=True).start()
    vurkac_baslat(data, dur)
    bofa_baslat(data, dur)
    try:
        import test_muhendisi
        threading.Thread(target=test_muhendisi.dongu, args=(sys.modules[__name__], hold, data, dur), daemon=True).start()
    except Exception as e:
        print("test mühendisi başlatılamadı:", repr(e)[:150])
    _HIZLI["nabiz"] = time.time()
    return dur


CALISAN = "/tmp/calisan"      # çalışan kodun kopyası: depodaki kod bozulursa bekçi bununla başlatır
ADAY = "/tmp/aday"            # main'deki yeni kod, geçmeden önce burada denetlenir
_KOD = {"sha": "", "iyi": None, "bozuk": None, "sakla_hata": 0}


def calisan_sakla():
    """Başlangıçta: çalışan sürümü not et (sakla()'nın pull'u HEAD'i ilerletir, HEAD'e bakan güncellemeyi kaçırır) ve kodu kopyala."""
    try:
        _KOD["sha"] = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=20).stdout.strip()
        kok = os.path.dirname(os.path.abspath(__file__))
        if os.path.realpath(kok) == os.path.realpath(CALISAN):       # zaten kopyadan çalışıyor
            return
        shutil.rmtree(CALISAN, ignore_errors=True)
        os.makedirs(os.path.join(CALISAN, "docs"))
        kural = os.path.join(kok, "docs", "kurallar.json")           # tut_karar.py kendi klasörünün yanından okuyor
        if os.path.exists(kural):
            shutil.copy(kural, os.path.join(CALISAN, "docs"))
        for ad in sorted(os.listdir(kok), key=lambda a: a == "hisse_alarm.py"):      # hisse_alarm.py en son: o varsa kopya tamdır
            if ad.endswith(".py"):
                shutil.copy(os.path.join(kok, ad), CALISAN)
    except Exception as e:
        print("çalışan kod kopyalanamadı:", repr(e)[:150])


def kod_saglam(klasor):
    """kod_denetim.py ile (çalışan sürümünkiyle) klasördeki kodu dener. Denetim dosyası yoksa eskisi gibi denetimsiz geçilir."""
    kd = next((d for d in (os.path.join(CALISAN, "kod_denetim.py"), os.path.join(os.path.dirname(os.path.abspath(__file__)), "kod_denetim.py")) if os.path.exists(d)), None)
    if not kd:
        return True
    try:
        r = subprocess.run([sys.executable, kd, klasor], capture_output=True, text=True, timeout=75)
        print(r.stdout.strip()[:300], flush=True)
        return r.returncode == 0
    except Exception as e:
        print("kod denetlenemedi:", type(e).__name__)
        return False


def kod_izi(surum):
    """Sürümdeki .py dosyalarının parmak izi: veri kayıtları yeni SHA üretse de kod aynıysa iz aynıdır."""
    r = subprocess.run(["git", "ls-tree", "-r", surum], capture_output=True, text=True, timeout=30)
    s = [x for x in r.stdout.splitlines() if x.endswith(".py")]
    return hashlib.sha256("\n".join(s).encode()).hexdigest()[:16] if r.returncode == 0 and s else None


def baslat(klasor=None):
    """Kendini yeniden başlatır: depodaki kodla ya da verilen klasördeki kopyayla (çalışma klasörü hep depo)."""
    os.execv(sys.executable, [sys.executable, os.path.join(klasor or os.getcwd(), "hisse_alarm.py")] + sys.argv[1:])


def koda_gec(hold, state, bas):
    """Yeni kodu önce /tmp/aday'da dener; sağlamsa kaydeder, çeker, hafızayı koruyarak yeniden başlar.
    Bozuksa ya da bir adım tutmazsa hiçbir şey yapmadan döner: eski kod izlemeye devam eder."""
    try:
        iz = kod_izi("origin/main")
        if not iz or iz in (_KOD["bozuk"], state.get("kod_bozuk")):
            return
        if iz != _KOD["iyi"]:
            shutil.rmtree(ADAY, ignore_errors=True)
            os.makedirs(ADAY)
            subprocess.run(["git", "archive", "-o", ADAY + "/a.tar", "origin/main", "--", "*.py"], check=True, timeout=30)
            with tarfile.open(ADAY + "/a.tar") as a:
                a.extractall(ADAY, filter="data")
            if not kod_saglam(ADAY):
                _KOD["bozuk"] = state["kod_bozuk"] = iz
                KIRLI[0] = True
                print("yeni kod bozuk: eski kodla devam", flush=True)
                say("🧯 GitHub'a yüklenen yeni bot kodu denetimden geçmedi, ona GEÇMEDİM. Eski kodla izlemeye devam ediyorum; "
                    "düzeltilmiş kod gelince kendiliğinden geçerim.")
                return
            _KOD["iyi"] = iz
        print("kod güncellendi: izleme yeni kodla yeniden başlıyor (hafıza korunuyor)", flush=True)
        _HIZLI["ana"] = time.time()                 # denetim süresi "ana döngü takıldı" sayılmasın
        sakla(hold, state)
        if subprocess.run(["git", "pull", "-q", "--rebase", "origin", "main"], timeout=60).returncode != 0:
            rebase_birak()
        if kod_izi("HEAD") != iz:                   # çekilemedi ya da arada başka kod geldi: denetlenmemiş koda geçme, 1 dk sonra yeniden bak
            print("yeni kod çekilemedi: eski kodla devam", flush=True)
            return
        hafiza_yaz(bas)
        baslat()
    except Exception as e:
        print("yeniden başlatılamadı:", repr(e)[:200])
        rebase_birak()


def kod_guncel_mi():
    """main dalında .py dosyaları ÇALIŞAN sürüme göre değiştiyse True (izleme kendini yeni kodla yeniden başlatır, hafıza korunur)."""
    try:
        if subprocess.run(["git", "fetch", "-q", "origin", "main"], timeout=30).returncode != 0:
            return False
        d = subprocess.run(["git", "diff", "--name-only", _KOD["sha"] or "HEAD", "origin/main", "--", "*.py"], capture_output=True, text=True, timeout=30).stdout.strip()
        return bool(d)
    except Exception:
        return False


def izle(hold, data, state):
    """Seans boyunca sürekli izleme: ~15 sn'de bir fiyat + Telegram komutları; anında uyarı.
    Bir GitHub işi en çok 6 saat sürebildiği için ~5,5 saatte çıkar; sıradaki zamanlanmış iş devralır."""
    bas, son_kayit, son_canli, son_site, kirli = time.time(), time.time(), time.time(), time.time(), False
    onceki_bas = hafiza_oku()
    if onceki_bas:
        bas = onceki_bas                 # GitHub işinin 6 saat sınırı: süre ilk başlangıçtan sayılır
    son_ajan, son_kod = 0, time.time()
    print("sürekli izleme başladı, veri:", VERI_MODU or "?", "gecikme:", DELAY_MIN)
    while not seans_mi() and seans_mi(pay=90):        # erken başladıysa 09:38'i bekle: GitHub zamanlanmış işleri bazen hiç başlatmıyor,
                                                       # bu yüzden 08:17 / 09:17 saatlik işler de bekleyip seansa girer
        time.sleep(15)
    dur = hizli_baslat(hold, data)

    def ana_bekci():                 # 🐕 ana döngü 5 dk'dır tur atmıyorsa (bir istek takıldı) işi aynı yerde yeniden başlat
        while True:
            time.sleep(15)
            if time.time() - (_HIZLI.get("ana") or time.time()) > 300:
                print("bekçi: ana döngü takıldı, yeniden başlatılıyor (hafıza korunuyor)", flush=True)
                try:
                    hafiza_yaz(bas)
                except Exception:
                    pass
                kopya = os.path.exists(os.path.join(CALISAN, "hisse_alarm.py")) and not kod_saglam(os.getcwd())
                baslat(CALISAN if kopya else None)          # depodaki kod bozuksa çalışan kodun kopyasıyla
    _HIZLI["ana"] = _HIZLI["izle_bas"] = time.time()
    threading.Thread(target=ana_bekci, daemon=True).start()
    global HIZLI_ACIK
    HIZLI_ACIK = True
    tur_bas, son_komut = time.time(), 0
    while seans_mi() and time.time() - bas < 5.5 * 3600:
        time.sleep(max(0.2, IZLE_SN - (time.time() - tur_bas)))     # tur 2 sn'de bir başlar (işin süresi düşülür)
        tur_bas = time.time()
        _HIZLI["ana"] = tur_bas
        try:
            c1 = False
            if time.time() - son_komut >= 10:                        # Telegram komutları (geçtim/sattım) 10 sn'de bir yeter
                c1 = handle_commands(hold, data, state)
                son_komut = time.time()
            c2 = check_alerts(hold, data, state)
        except Exception as e:
            print("izleme hatası:", repr(e)[:300])
            time.sleep(8)                                            # veri kaynağı yavaşlattıysa geri çekil
            continue
        kirli = kirli or c1 or c2
        try:
            if time.time() - son_canli >= 3:                # büyük canlı kayıt (grafik, karar) 3 sn'de bir; anlık fiyat hızlı döngüde
                canli_yaz(hold, data)
                son_canli = time.time()
                if KIRLI[0]:
                    kirli, KIRLI[0] = True, False
            if c1 or time.time() - son_site >= 300:
                site_yaz(hold, data, state)
                son_site = time.time()
            if time.time() - son_ajan >= 60 and now().hour * 60 + now().minute >= 10 * 60 + 1:
                son_ajan = time.time()
                kirli = ajan_seans() or kirli
        except Exception as e:
            print("canlı/site hatası:", repr(e)[:200])
        if kirli and (c1 or time.time() - son_kayit >= 600):
            sakla(hold, state)
            son_kayit, kirli = time.time(), False
        # 🐕 bekçi: hızlı fiyat iş parçacığı 30 sn'dir nefes almıyorsa (takıldı/öldü) yenisini başlat
        if time.time() - (_HIZLI.get("nabiz") or time.time()) > 30:
            print("bekçi: hızlı döngü takıldı, yeniden başlatılıyor", flush=True)
            dur.set()
            dur = hizli_baslat(hold, data)
        # 🔄 kod güncellendiyse: kaydet, yeni kodu çek, hafızayı koruyarak kendini yeniden başlat (grafik izi silinmez)
        if time.time() - son_kod >= 60:
            son_kod = time.time()
            if kod_guncel_mi():
                koda_gec(hold, state, bas)
    if kirli:
        sakla(hold, state)
    print("sürekli izleme bitti")
    gece_izle(hold, data, state, bas)


GECE_BITIS = 23 * 60 + 45
GECE_SN = 50 * 60         # her iş en çok 50 dk; zincir adımı devamını başlatır (site verisi kontrolü de iş aralarında yapılır)


def gece_izle(hold, data, state, bas):
    """🌙 Seans bitince 23:45'e kadar: Telegram komutları ~10 sn'de cevaplanır, Canlı'ya yeni eklenen hissenin bugünkü grafiği ve
    ajan görüşü birkaç saniyede yazılır. Kod değişirse yeniden başlar; akşam verisi gelirse biter (yeni iş taze veriyle açılır)."""
    acik_mi = lambda: is_gunu() and 18 * 60 + 20 <= now().hour * 60 + now().minute < GECE_BITIS
    veri_iz = lambda: subprocess.run(["git", "rev-parse", "origin/main:docs/data.json"], capture_output=True, text=True, timeout=30).stdout.strip()
    if not acik_mi():
        return
    t0, son_komut, son_kod, ilk = time.time(), 0, time.time(), veri_iz()
    print("gece izleme başladı", flush=True)
    while acik_mi() and time.time() - t0 < GECE_SN and time.time() - bas < 5.5 * 3600:      # işin 6 saat sınırı
        time.sleep(4)
        _HIZLI["ana"] = time.time()
        try:
            c1 = False
            if time.time() - son_komut >= 10:
                son_komut = time.time()
                c1 = handle_commands(hold, data, state)
                if c1:
                    check_alerts(hold, data, state)
                    hold["canli_v"] = None                      # portföy değişti: kartlar yeniden yazılsın
            c2 = canli_yaz(hold, data)
            bofa_aksam(data)
            if c1 or KIRLI[0] or c2:
                KIRLI[0] = False
                site_yaz(hold, data, state)
                sakla(hold, state)
            if time.time() - son_kod >= 60:
                son_kod = time.time()
                if kod_guncel_mi():
                    koda_gec(hold, state, bas)
                if veri_iz() != ilk:
                    print("akşam verisi geldi: yeni iş taze veriyle başlayacak", flush=True)
                    break
        except Exception as e:
            print("gece izleme hatası:", repr(e)[:200])
            time.sleep(10)
    print("gece izleme bitti")


if __name__ == "__main__":
    main()
