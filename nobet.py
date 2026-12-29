"""🛎 Nöbetçi: alarm botu seans günü 09:05–18:30 arasında çalışmıyorsa başlatır.
Neden: 29.12.2026 sabahı GitHub zamanlanmış işlerin hiçbirini başlatmadı, bot 10:13'e kadar kapalı kaldı. Nöbetçi zamanlamaya bağlı değildir:
5,5 saat bekler, bitmeden kendi devamını başlatır (hisse-alarm'dan ayrı iş olduğu için Telegram komutlarını da bekletmez).
Sadece GitHub'ın kendi 'gh' aracını kullanır; portföy ya da fiyat bilgisi görmez."""
import datetime as dt
import json
import subprocess
import sys
import time
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Istanbul")
BAS, SON = dt.time(9, 5), dt.time(18, 30)
SURE = 5.5 * 3600          # GitHub bir işi en çok 6 saat çalıştırır
ARA = 60                   # seansta kontrol aralığı (sn)
CANLI = {"in_progress", "queued", "pending", "waiting", "requested"}


def tatiller():
    try:
        return {s.split()[0] for s in open("tatil.txt", encoding="utf-8") if s[:2] == "20"}
    except OSError:
        return set()


def seans_gunu(g, tatil):
    return g.weekday() < 5 and str(g) not in tatil


def gerekli(t, kosular, son_baslatma):
    """Bot şimdi başlatılmalı mı? kosular: [{status}] (None = okunamadı → dokunma)."""
    if kosular is None or t.timestamp() - son_baslatma < 180:
        return False
    return not any(k["status"] in CANLI for k in kosular)


def seansta(t, tatil):
    return seans_gunu(t.date(), tatil) and BAS <= t.time() <= SON


def devam(t, tatil):
    """Nöbet sürsün mü: bugün seans bitmediyse ya da yarın seans varsa evet (hafta sonu/tatilde kendini kapatır)."""
    return (seans_gunu(t.date(), tatil) and t.time() <= SON) or seans_gunu(t.date() + dt.timedelta(days=1), tatil)


def bekle(t, tatil):
    """Bir sonraki bakışa kadar saniye: seansta ARA, dışında en çok 5 dk ama 09:05'i kaçırmaz."""
    if seansta(t, tatil):
        return ARA
    hedef = t.replace(hour=BAS.hour, minute=BAS.minute, second=0, microsecond=0)
    k = (hedef - t).total_seconds()
    return max(5, min(300, k)) if k > 0 else 300


def gh(*a):
    return subprocess.run(["gh", *a], capture_output=True, text=True, timeout=60)


def oku():
    try:
        r = gh("run", "list", "--workflow", "hisse-alarm.yml", "--limit", "5", "--json", "status")
        return json.loads(r.stdout) if r.returncode == 0 else None
    except Exception:
        return None


def main():
    tatil, bitis, son, simdi = tatiller(), time.time() + SURE, 0, lambda: dt.datetime.now(TZ)
    while time.time() < bitis:
        t = simdi()
        if not devam(t, tatil):
            print(t.strftime("%d.%m %H:%M"), "yarın seans yok, nöbet bitti"); return
        if seansta(t, tatil) and gerekli(t, oku(), son):
            r = gh("workflow", "run", "hisse-alarm.yml", "--ref", "main"); son = time.time()
            print(t.strftime("%d.%m %H:%M"), "alarm botu çalışmıyordu → başlatıldı" if r.returncode == 0 else "başlatılamadı: " + r.stderr[:200], flush=True)
        time.sleep(bekle(t, tatil))
    for _ in range(5):
        if gh("workflow", "run", "nobet.yml", "--ref", "main").returncode == 0:
            print("nöbet devrediliyor"); return
        time.sleep(20)
    sys.exit("nöbet devredilemedi")


if __name__ == "__main__":
    main()
