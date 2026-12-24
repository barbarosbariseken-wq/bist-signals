"""🧪 Kod denetimi: canlı bot yeni koda geçmeden önce dosyalar derleniyor ve içe aktarılabiliyor mu?
Ayrı süreçte, gizli anahtarlar OLMADAN, en çok 60 sn. Ağa istek atmaz, bot başlatmaz; mantık hatasını yakalamaz.

  python kod_denetim.py KLASÖR   → çıkış 0 sağlam, 1 bozuk"""
import os
import subprocess
import sys

AKTAR = ("devre", "test_muhendisi", "tut_karar", "portfoy", "ajanlar", "vurkac_robot", "hisse_alarm")
DERLE = AKTAR + ("hareket",)          # hareket sadece derlenir
SURE = 60
ORTAM = ("PATH", "HOME", "LANG", "LC_ALL", "LD_LIBRARY_PATH", "TMPDIR", "SYSTEMROOT")     # başka hiçbir değişken (anahtar) geçmez
KOD = f"""
import importlib
for ad in {DERLE!r}:
    compile(open(ad + ".py", encoding="utf-8").read(), ad + ".py", "exec")
M = {{ad: importlib.import_module(ad) for ad in {AKTAR!r}}}
assert callable(M["hisse_alarm"].main) and callable(M["tut_karar"].karar), "main/karar yok"      # yarım kalmış dosya da derlenebilir
"""


def denetle(klasor):
    """(sağlam mı, son hata satırı)"""
    ortam = {k: os.environ[k] for k in ORTAM if k in os.environ}
    ortam["PYTHONDONTWRITEBYTECODE"] = "1"
    try:
        r = subprocess.run([sys.executable, "-c", KOD], cwd=klasor, env=ortam, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                           stderr=subprocess.PIPE, timeout=SURE)
        return r.returncode == 0, (r.stderr.decode("utf-8", "replace").strip().splitlines() or [""])[-1][:200]
    except subprocess.TimeoutExpired:
        return False, f"{SURE} sn'de bitmedi"
    except Exception as e:
        return False, type(e).__name__


if __name__ == "__main__":
    ok, hata = denetle(sys.argv[1] if len(sys.argv) > 1 else ".")
    print("kod denetimi:", "sağlam" if ok else "BOZUK · " + hata)
    sys.exit(0 if ok else 1)
