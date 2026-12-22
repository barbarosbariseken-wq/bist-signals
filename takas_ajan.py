"""🔐 TAKAS AJANI — aracı kurumundaki "Takas Analizi" ekran görüntüsünden takas yoğunlaşmasını okur.
Takas verisi (MKK) lisanslı/ücretli; ücretsiz kaynağı yok. Bu yüzden kullanıcı ekran görüntüsünü Telegram botuna gönderir,
ajan OCR ile (tesseract, ücretsiz) okur:
  - hisse kodu, toplam takas, ilk kurumların payları (%), tablodaki Takas(Son) / Takas(İlk) / Adet Farkı
  - ilk 1 / ilk 5 kurum payı (yoğunlaşma), dönemde en çok toplayan kurum ve topladığı lot (toplam takasın %'si olarak)
  - KİLİTLENME skoru: ilk 5 ≥ %55 ve tek kurum dönemde takasın ≥ %8'ini topladıysa "kilitleniyor"
Okunan veri sadece şifreli portföy dosyasında ve sahibine özel canlı kayıtta tutulur (herkese açık dosyaya yazılmaz).
Takas kilitlenen hisse sessiz izlemeye alınır; alım şartları (direnç kırılımı + hacim + piyasadan güç) oluşunca önerilir,
her kayıt karnede ölçülür (kilitli takas gerçekten "yolu uzun" mu?)."""
import re
import shutil
import subprocess

KURUM_ESIK_TOP5 = 55.0
TOPLAMA_ESIK = 8.0


def _ocr(yol):
    if not shutil.which("tesseract"):
        subprocess.run("sudo apt-get install -y -q tesseract-ocr tesseract-ocr-tur >/dev/null 2>&1 || "
                       "(sudo apt-get update -q >/dev/null 2>&1 && sudo apt-get install -y -q tesseract-ocr tesseract-ocr-tur >/dev/null 2>&1)",
                       shell=True, timeout=240)
    try:
        from PIL import Image, ImageOps
    except ImportError:
        subprocess.run("pip install -q pillow", shell=True, timeout=180)
        from PIL import Image, ImageOps
    im = Image.open(yol).convert("L")
    if sum(im.resize((40, 40)).getdata()) / 1600 < 128:      # koyu tema → ters çevir
        im = ImageOps.invert(im)
    im = im.resize((im.width * 3, im.height * 3))
    p = yol + "_p.png"
    im.save(p)
    out = subprocess.run(["tesseract", p, "-", "-l", "tur+eng", "--psm", "6"], capture_output=True, text=True, timeout=120)
    return out.stdout


def _mn(s):
    """'38.35 Mn' / '366,471' / '1.2 Mr' → lot."""
    s = s.strip().replace(" ", "")
    m = re.match(r"^([\d.,]+)(Mn|Mr|Bn|K)?$", s, re.I)
    if not m:
        return None
    v, u = m.group(1), (m.group(2) or "").lower()
    if u:
        v = float(v.replace(",", ".")) if v.count(",") == 1 and "." not in v else float(v.replace(",", ""))
        return v * {"mn": 1e6, "mr": 1e9, "bn": 1e9, "k": 1e3}[u]
    return float(v.replace(",", "").replace(".", "")) if (v.count(",") + v.count(".")) >= 1 and len(v.split(",")[-1].split(".")[-1]) == 3 else float(v.replace(",", "."))


def oku(yol, semboller):
    """Ekran görüntüsünden takas özeti. semboller: bilinen BIST kodları (kod doğrulama)."""
    t = _ocr(yol)
    sym = None
    for tok in re.findall(r"\b[A-ZÇĞİÖŞÜ0-9]{4,6}\b", t):
        tok = tok.replace("İ", "I")
        if tok in semboller:
            sym = tok
            break
    toplam = None
    m = re.search(r"Toplam\s*Takas\s*([\d.,]+)", t, re.I)
    if m:
        toplam = float(re.sub(r"[.,]", "", m.group(1)))
    kurum = []
    for ln in t.splitlines():
        m = re.search(r"([A-Za-zÇĞİÖŞÜçğıöşü][A-Za-zÇĞİÖŞÜçğıöşü .&]{1,30}?)\s+([\d.,]+)\s*Mn\s+([\d.,]+)\s*$", ln.strip())
        if m and not re.search(r"toplam", m.group(1), re.I):
            ad = re.sub(r"^[^A-Za-zÇĞİÖŞÜçğıöşü]+", "", m.group(1)).strip()
            pay = float(m.group(3).replace(",", "."))
            if pay > 100:
                pay = pay / 10                     # OCR ondalık noktayı kaçırdı (178 → 17,8)
            kurum.append({"ad": ad, "mn": float(m.group(2).replace(",", ".")), "pay": round(pay, 1)})
    son_ilk = None
    m = re.search(r"Toplam\s+([\d.,]+)\s*Mn\s+([\d.,]+)\s*Mn", t)
    if m:
        son_ilk = (float(m.group(1).replace(",", ".")) * 1e6, float(m.group(2).replace(",", ".")) * 1e6)
    satir = []                                       # Kurum | Takas(Son) | Takas(İlk) | Adet Farkı
    for ln in t.splitlines():
        m = re.search(r"^\W*([A-Za-zÇĞİÖŞÜçğıöşü][A-Za-zÇĞİÖŞÜçğıöşü .&]{1,30}?)\s*\|?\s*([\d.,]+\s*(?:Mn|Mr|K)?)\s+([\d.,]+\s*(?:Mn|Mr|K)?)\s+(-?[\d.,]+\s*(?:Mn|Mr|K)?)\s*$", ln.strip())
        if m and not re.search(r"toplam", m.group(1), re.I):
            a, b, c = _mn(m.group(2)), _mn(m.group(3)), _mn(m.group(4).lstrip("-"))
            if a is not None and b is not None and c is not None:
                satir.append({"ad": m.group(1).strip(), "son": a, "ilk": b, "fark": (-c if m.group(4).strip().startswith("-") else c)})
    diger = [k for k in kurum if k["ad"].lower().startswith("di")]
    gercek = [k for k in kurum if not k["ad"].lower().startswith("di")]
    top1 = max((k["pay"] for k in gercek), default=None)
    top5 = round(sum(k["pay"] for k in sorted(gercek, key=lambda z: -z["pay"])[:5]), 1) if gercek else None
    if diger and diger[0]["pay"] < 100:
        top5 = round(100 - diger[0]["pay"], 1)        # ekran "ilk 5 + Diğer" gösterir: OCR bir kurumu kaçırsa da doğru kalır
    tp = toplam or (son_ilk[0] if son_ilk else None)
    en = max(satir, key=lambda z: z["fark"], default=None)
    toplama = round(en["fark"] / tp * 100, 1) if en and tp else None
    kilit = bool(top5 and top5 >= KURUM_ESIK_TOP5 and toplama and toplama >= TOPLAMA_ESIK)
    return {"sym": sym, "toplam": tp, "kurum": kurum[:6], "diger": diger[0]["pay"] if diger else None, "top1": top1, "top5": top5,
            "en_toplayan": en["ad"] if en else None, "en_fark": en["fark"] if en else None, "toplama_%": toplama,
            "toplam_degisim_%": round((son_ilk[0] / son_ilk[1] - 1) * 100, 1) if son_ilk and son_ilk[1] else None,
            "kilit": kilit, "ocr_ok": bool(sym and (kurum or satir))}


def mesaj(r, x=None):
    if not r["ocr_ok"]:
        return ("🔐 Takas görüntüsünü okuyamadım (hisse kodu ya da kurum tablosu seçilemedi). Aracı kurumunun 'Takas Analizi' ekranını "
                "kurum yüzdeleri ve Takas(Son)/(İlk)/Adet Farkı tablosu görünecek şekilde, tam ekran gönderir misin?")
    f = lambda v: f"{v / 1e6:,.2f} mn".replace(",", "X").replace(".", ",").replace("X", ".") if v else "–"
    l = [f"🔐 {r['sym']} TAKAS · ilk kurum %{r['top1']} · ilk 5 kurum %{r['top5']}" + (f" (diğer %{r['diger']})" if r.get("diger") is not None else "")]
    l.append(" · ".join(f"{k['ad']} %{k['pay']}" for k in r["kurum"][:6] if not k["ad"].lower().startswith("di")))
    if r.get("en_toplayan"):
        l.append(f"Dönemde en çok toplayan: {r['en_toplayan']} +{f(r['en_fark'])} lot (toplam takasın %{r['toplama_%']}'si kadar)")
    if r.get("toplam_degisim_%") is not None:
        l.append(f"Tablodaki kurumların takası dönemde %{r['toplam_degisim_%']:+.0f}")
    if r["kilit"]:
        l.append("🔒 TAKAS KİLİTLENİYOR: mal birkaç kurumda toplanıyor ve biri dönemde takasın büyük kısmını topladı. Satıcı azalır; bu tür hisselerin yolu genelde uzun olur (henüz ölçülmedi: karnede izliyorum).")
    elif r["top5"] and r["top5"] >= KURUM_ESIK_TOP5:
        l.append("Yoğunlaşma yüksek ama dönemde belirgin toplama yok: izlemeye değer, kilit değil.")
    else:
        l.append("Takas dağınık: kilitlenme yok.")
    if x:
        l.append(f"Sistem: {x.get('p', 0):.2f} TL · 20 gün %{x.get('d20') or 0:+.1f} · " + ("trend yukarı" if x.get("tut") or x.get("tir") else "düşüşte" if x.get("dus") else "yatay/karışık")
                 + (f" · direnç {(x.get('sr') or {}).get('R', {}).get('f', 0):.2f}" if (x.get("sr") or {}).get("R") else ""))
    l.append("Sessiz takibe aldım: alım şartı oluşursa (direnç kırılımı + hacim + piyasadan güç) yazacağım. Yatırım tavsiyesi değil.")
    return "\n".join(l)
