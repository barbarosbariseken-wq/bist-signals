"""Bekçi: GitHub işleri düşünce Telegram'a haber verir (bekci.yml çalıştırır; ek paket gerekmez).
- Bir iş hata verince / süresi dolunca: o iş için günün ilk hatasında tek mesaj. İptal sayılmaz.
- 21:45 taraması: bildirilmemiş hatalar, site verisinin günü, hisse-alarm seansta çalışmış mı. Sorun yoksa susar.
- tatil.txt'teki günde susar. Telegram'a yazamazsa hata koduyla çıkar; o hata akşam taramasında yeniden denenir."""
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
KOK = os.path.dirname(os.path.abspath(__file__))
KOTU = {"failure": "hata verdi", "timed_out": "süresi doldu", "startup_failure": "hiç başlayamadı"}
ONEMLI = {".github/workflows/hisse-alarm.yml", ".github/workflows/bist-site.yml"}      # Telegram'a yalnız bunlar; diğerleri iş günlüğünde kalır
now = lambda: datetime.now(TZ)
an = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(TZ)
sira = lambda r: (an(r["updated_at"]), r["id"])


def istek(url, veri=None, baslik=None):
    r = urllib.request.Request(url, data=json.dumps(veri).encode() if veri else None, headers={"Content-Type": "application/json", **(baslik or {})})
    with urllib.request.urlopen(r, timeout=30) as c:
        return json.load(c)


def dene(f):
    """3 deneme. Hata yazısında adres geçmez: Telegram adresinin içinde token var, kayıtlar herkese açık."""
    for i in range(3):
        try:
            return f()
        except Exception as e:
            son = f"{type(e).__name__} {getattr(e, 'code', '')}".strip()
            print("istek olmadı:", son)
            time.sleep(3 * i)
    raise RuntimeError(son) from None


def kosular(bas, is_="", **suz):
    """`bas` anından beri oluşturulan çalışmalar; is_: iş dosyası ya da numarası (boşsa bütün işler)."""
    yol = f"actions/workflows/{is_}/runs" if is_ else "actions/runs"
    suz.update(created=">=" + bas.astimezone(ZoneInfo("UTC")).strftime("%Y-%m-%dT%H:%M:%SZ"), per_page=100)
    out = []
    for s in range(1, 11):          # GitHub en çok 1000 kayıt verir
        u = f"https://api.github.com/repos/{os.environ['GITHUB_REPOSITORY']}/{yol}?" + urllib.parse.urlencode(dict(suz, page=s))
        p = dene(lambda: istek(u, baslik={"Authorization": "Bearer " + os.environ["GH_TOKEN"], "Accept": "application/vnd.github+json"}))["workflow_runs"]
        out += p
        if len(p) < 100:
            break
    return out


def say(metin):
    c = dene(lambda: istek(f"https://api.telegram.org/bot{os.environ['TELEGRAM_TOKEN']}/sendMessage",
                           {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": metin, "disable_web_page_preview": True}))
    if not c.get("ok"):
        raise RuntimeError("Telegram kabul etmedi")


def tatil_mi(gun):
    try:
        with open(os.path.join(KOK, "tatil.txt"), encoding="utf-8") as f:
            return str(gun) in {(s.split("#")[0].split() or [""])[0] for s in f}
    except OSError:          # dosya yoksa / okunamazsa iş günü
        return False


def gun_basi(gun):
    return datetime(gun.year, gun.month, gun.day, tzinfo=TZ)


def hatalar(g0, is_=""):
    """g0'dan beri biten hatalı çalışmalar, eskiden yeniye (önceki gün başlayıp bugün düşen de sayılır)."""
    rs = [r for k in KOTU for r in kosular(g0 - timedelta(days=1), is_, status=k)]
    return sorted((r for r in rs if an(r["updated_at"]) >= g0 and r["event"] != "pull_request"), key=sira)


def olay(r):
    """Tek iş bitti. Günün ilk hatasıysa mesaj."""
    if r["conclusion"] not in KOTU or r["event"] == "pull_request" or tatil_mi(now().date()):
        return
    if r.get("run_attempt", 1) > 1:          # elle yeniden deneme: ilki zaten bildirildi
        return
    try:
        once = [x for x in hatalar(gun_basi(now().date()), r["workflow_id"]) if x["id"] != r["id"] and sira(x) < sira(r)]
    except RuntimeError:
        once = []          # sorulamadıysa hatayı yutma, bildir
    if once:
        return print(r["name"], "bugün önce de düştü, mesaj yok")
    say(f"⚠️ {r['name']} {KOTU[r['conclusion']]} ({an(r['updated_at']):%H:%M}). Bugün yine düşerse yazmam.\n{r['html_url']}")


def tarama():
    s = now()
    gun = (s - timedelta(hours=6)).date()          # GitHub işi gece yarısından sonraya sarkıtırsa yine aynı günü tara
    if tatil_mi(gun) or gun.weekday() > 4:
        return
    g0, sorun = gun_basi(gun), []
    try:
        # hata anında haberi gitmiş işler tekrar yazılmaz (bekci.yml'in run-name'i: "uyarı <çalışma no>")
        haber = {r["display_title"] for r in kosular(g0, "bekci.yml", status="success", event="workflow_run")}
        isler = {}
        for r in hatalar(g0):
            if r["path"].split("@")[0] in ONEMLI:
                isler.setdefault(r["workflow_id"], []).append(r)
            else:
                print("düşen iş (haber edilmez):", ad(r), r["html_url"])
        for rs in isler.values():
            if f"uyarı {rs[0]['id']}" not in haber:
                sorun.append(f"{ad(rs[0])}: {len(rs)} kez düştü, ilki {an(rs[0]['updated_at']):%H:%M} ({KOTU[rs[0]['conclusion']]})\n  {rs[0]['html_url']}")
        if s >= g0 + timedelta(hours=18) and not alarm_calisti(g0, s):
            sorun.append("hisse-alarm bugün seansta çalışmamış")
    except RuntimeError as e:
        sorun.append(f"GitHub iş listesi okunamadı ({e})")
    if s >= g0 + timedelta(hours=21):          # daha erken elle çalıştırılırsa akşam verisi zaten yoktur
        try:
            with open(os.path.join(KOK, "docs", "data.json"), encoding="utf-8") as f:
                ref = json.load(f)["referans_gun"]
        except Exception as e:
            ref = f"okunamadı: {type(e).__name__}"
        if ref != str(gun):
            sorun.append(f"site verisi bugünün değil ({ref})")
    if sorun:
        say(f"⚠️ Akşam denetimi {gun:%d.%m}\n" + "\n".join("• " + x for x in sorun))
    else:
        print("sorun yok")


def ad(r):
    return r["name"] or os.path.basename(r["path"])


def alarm_calisti(g0, s):
    """Seansla (10:00–18:00) en az 30 dk kesişen, iptal edilmemiş bir çalışma var mı."""
    a, b = g0 + timedelta(hours=10), g0 + timedelta(hours=18)
    for r in kosular(g0 - timedelta(days=1), "hisse-alarm.yml"):
        if r["status"] == "in_progress" or r["status"] == "completed" and r["conclusion"] not in ("cancelled", "skipped"):
            son = s if r["status"] == "in_progress" else an(r["updated_at"])
            if min(son, b) - max(an(r["run_started_at"]), a) >= timedelta(minutes=30):
                return True
    return False


if __name__ == "__main__":
    if os.environ.get("GITHUB_EVENT_NAME") == "workflow_run":
        with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as f:
            olay(json.load(f)["workflow_run"])
    else:
        tarama()
