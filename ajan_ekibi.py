"""🧠 Ajan ekibi: her iş günü sabahı (seans öncesi) elindeki hisseler ve robotun ilk adayları için küçük bir analiz ekibi çalışır.

  1. Teknik analist   — sitenin verisinden (trend, RSI, ortalamalar, stop/hedef, karar) kısa durum
  2. Bilanço okuyucu  — Yahoo'nun çeyreklik gelir tablosundan son çeyrekler: satış, net kâr, büyüme
  3. Risk denetçisi   — "şeytanın avukatı": bu hisseyi neden ALMAMALIYIM / neden SATMALIYIM
  4. Editör           — hepsini tek bir sabah notunda birleştirir; karar vermez, karar senin

Not sadece sana özel yerlere gider: sitede (Supabase, senin hesabın) ve Telegram'da tek mesaj.
Gerekenler (GitHub secrets): ANTHROPIC_API_KEY, SNAPSHOT_KEY, TELEGRAM_TOKEN, TELEGRAM_CHAT_ID.
Model: AJAN_MODEL (varsayılan claude-sonnet-5-5). Yatırım tavsiyesi değildir."""
import hashlib
import hmac
import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import requests

import hisse_alarm as H

API_KEY = (os.environ.get("ANTHROPIC_API_KEY") or "").strip()
MODEL = os.environ.get("AJAN_MODEL", "claude-sonnet-5-5")
ADAY_N = 3

KURAL = ("Türkçe yaz. Kısa ve somut ol: sayılar, tarihler, seviyeler. Uydurma bilgi verme; verilen veride olmayan bir şeyi "
         "biliyormuş gibi yazma, eksikse 'veri yok' de. Al/sat emri verme ve kesin tahmin yapma; olasılık ve risk dili kullan. "
         "Yatırım tavsiyesi vermediğini unutma.")


def claude(system, user, max_tokens=700):
    r = requests.post("https://api.anthropic.com/v1/messages", timeout=120,
                      headers={"x-api-key": API_KEY, "anthropic-version": "2023-06-01", "content-type": "application/json"},
                      json={"model": MODEL, "max_tokens": max_tokens, "system": system,
                            "messages": [{"role": "user", "content": user}]})
    r.raise_for_status()
    return "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text").strip()


def teknik_ozet(s):
    keys = ["s", "p", "d1", "d5", "d20", "rsi", "rsi5", "e10", "e20", "atrp", "hacim", "hr", "lo52", "hi52", "dd", "tavanN", "cik_risk"]
    out = {k: s.get(k) for k in keys if s.get(k) is not None}
    if s.get("buy"):
        out["alinabilirlik"] = s["buy"].get("sc")
    if s.get("tut"):
        out["tut_listesinde"] = True
    return out


def bilanco(sym):
    """Yahoo çeyreklik gelir tablosu (varsa): son 4 çeyrek satış ve net kâr."""
    try:
        import yfinance as yf
        q = yf.Ticker(sym + ".IS").quarterly_income_stmt
        if q is None or q.empty:
            return None
        rows = {}
        for ad, aday in (("satis", ["Total Revenue", "Operating Revenue"]), ("net_kar", ["Net Income", "Net Income Common Stockholders"]),
                         ("faaliyet_kari", ["Operating Income", "EBIT"])):
            for a in aday:
                if a in q.index:
                    rows[ad] = {str(c.date()): (None if v != v else round(float(v) / 1e6, 1)) for c, v in q.loc[a].items()}
                    break
        return rows or None
    except Exception as e:
        print("bilanço alınamadı", sym, repr(e)[:120])
        return None


def hisse_ekibi(sym, s, rol, plan):
    """Bir hisse için 3 ajan: teknik, bilanço, risk denetçisi (paralel değil: risk denetçisi diğerlerini okur)."""
    tek = teknik_ozet(s)
    bil = bilanco(sym)
    t = claude(f"Sen BIST'te kısa vadeli işlem yapan deneyimli bir teknik analistsin. {KURAL}",
               f"{sym} ({'elimdeki hisse' if rol == 'elde' else 'alım adayı'}). Sitenin verisi (p=fiyat, d1/d5/d20=% değişim, e10/e20=ortalamalar, "
               f"atrp=günlük ortalama hareket %, hr=hacim oranı):\n{json.dumps(tek, ensure_ascii=False)}\n"
               f"Plan/karar: {json.dumps(plan, ensure_ascii=False)}\n"
               "En fazla 4 madde: trendin durumu, stopa/hedefe göre konum, dikkat edilecek seviye.", 400)
    b = ("Bilanço verisi yok." if not bil else
         claude(f"Sen şirket finansallarını okuyan bir analistsin. {KURAL}",
                f"{sym} çeyreklik gelir tablosu (milyon TL, Yahoo verisi; enflasyon muhasebesi etkisi olabilir):\n{json.dumps(bil, ensure_ascii=False)}\n"
                "En fazla 3 madde: satış ve kârın yönü, çeyrekten çeyreğe büyüme, dikkat çeken bir şey. Veri eksikse söyle.", 350))
    soru = "neden ŞİMDİ SATMALIYIM ya da riski azaltmalıyım" if rol == "elde" else "bu hisseyi neden ALMAMALIYIM"
    r = claude(f"Sen 'şeytanın avukatı' olan bir risk denetçisisin. Görevin karşı tarafı en güçlü haliyle savunmak. {KURAL}",
               f"{sym}: {soru}? Teknik analist dedi ki:\n{t}\n\nBilanço okuyucu dedi ki:\n{b}\n\nHam veri: {json.dumps(tek, ensure_ascii=False)}\n"
               "En güçlü 3 karşı argüman ve her biri için 'bu argümanı çürütecek / doğrulayacak işaret' (izlenecek seviye ya da olay).", 450)
    return {"sym": sym, "rol": rol, "teknik": t, "bilanco": b, "risk": r, "p": s.get("p")}


def main():
    if not API_KEY:
        print("ANTHROPIC_API_KEY yok: ajan ekibi çalışmadı (GitHub secret olarak eklenmeli).")
        return
    data = H.load_json(os.path.join("docs", "data.json"), None)
    if not data:
        print("data.json yok")
        return
    by = {x["s"]: x for x in data["stocks"]}
    hold = H.load_hold()
    isler = []
    for h in hold.get("hisseler", []):
        s = by.get(h["sym"])
        if s:
            try:
                k = H.karar(s, h["cost"], h["stop"], data["ayar"]["risk_min"], days_held=H.bd_held(h), target=h.get("target"),
                            peak=h.get("peak"), acilis=s.get("o"))
                plan = {"maliyet": h["cost"], "lot": h.get("lot"), "durum": k["seviye"], "bugunku_stop": k["bugun_stop"], "hedef": h.get("target"),
                        "cik_nedenleri": k["cik"][:3], "yakin": k.get("yakin", [])[:3]}
            except Exception:
                plan = {"maliyet": h.get("cost"), "hedef": h.get("target")}
            isler.append((h["sym"], s, "elde", plan))
    held = {h["sym"] for h in hold.get("hisseler", [])}
    for a in [a for a in data.get("adaylar", []) if a["s"] not in held][:ADAY_N]:
        if by.get(a["s"]):
            isler.append((a["s"], by[a["s"]], "aday", {"stop": a.get("stop"), "hedef": a.get("hedef"), "puan": a.get("alinabilirlik"),
                                                       "liste": a.get("kaynak"), "neden": (a.get("why") or [])[:3]}))
    if not isler:
        print("izlenecek hisse yok")
        return
    with ThreadPoolExecutor(max_workers=4) as ex:
        sonuc = [f.result() for f in [ex.submit(hisse_ekibi, *i) for i in isler]]
    e = (data.get("piyasa") or {}).get("endeks") or {}
    editor = claude(f"Sen bu ekibin editörüsün. Bir bireysel yatırımcıya seans öncesi okunacak sabah notu yazıyorsun. {KURAL} "
                    "Biçim: düz metin, başlık yok, en fazla 12 satır. Önce elindeki hisse (varsa) için tek cümlelik durum ve izlenecek seviye, "
                    "sonra adaylar için birer satır (en güçlü artı ve en güçlü risk), en sonda piyasa için bir satır.",
                    f"Piyasa: BIST 100 {e.get('deger')} (gün %{e.get('d1')}, 20 gün %{e.get('d20')}, 50 günlük ort. {e.get('sma50')}).\n\n"
                    + "\n\n".join(f"### {x['sym']} ({x['rol']})\nTeknik:\n{x['teknik']}\nBilanço:\n{x['bilanco']}\nRisk denetçisi:\n{x['risk']}" for x in sonuc), 700)
    not_ = {"zaman": H.now().isoformat(timespec="minutes"), "model": MODEL, "ozet": editor, "hisseler": sonuc}
    print(editor)
    # sitede (sadece senin hesabın)
    if H.KEY:
        try:
            secret = hmac.new(H.KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest()
            H.sb_rpc("bist_sunucu_yaz", {"p_secret": secret, "p_u": H.SAHIP, "p_anahtar": "ajan", "p_veri": not_})
        except Exception as ex:
            print("siteye yazılamadı:", repr(ex)[:200])
    # Telegram: tek mesaj
    H.say("🧠 Sabah notu (ajan ekibi)\n\n" + editor + "\n\nAyrıntı: sitede 🧠 Ajan ekibi kartı. Yatırım tavsiyesi değildir.")


if __name__ == "__main__":
    try:
        main()
    except requests.HTTPError as e:
        print("API hatası:", e.response.status_code, e.response.text[:300])
        sys.exit(1)
