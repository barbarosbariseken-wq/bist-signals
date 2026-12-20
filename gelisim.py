"""🧠 Sistem gelişim günlüğü: sistemin kendi kendine öğrendiklerini ve değiştirdiklerini tek yerde toplar.
Her çalıştığında bugünkü "durum fotoğrafını" çıkarır, bir önceki fotoğrafla karşılaştırır ve farkları günlüğe yazar:
  • kurallar (docs/kurallar.json): hangi kural açıldı / kapandı, neden (test sonucu)
  • ajanlar (docs/strateji_lab.json): hangi seçim kuralı testi geçti / düştü, canlı sonuçları
  • ⭐ puanı (docs/puan_ayar.json): hangi parçanın ağırlığı arttı / azaldı
  • öneri karnesi (docs/oneri_takip.json): gerçek önerilerin piyasaya göre sonucu, sıralama değişti mi
  • haftalık liste (docs/haftalik.json): durum
Çıktı: docs/gelisim.json {"foto": {...}, "gunluk": [{"tarih", "olay"}...], "ozet": [...]}. Site "🧠 Sistem ne öğrendi" kartında gösterir.
Cumartesi akşamı haftalık işlerden sonra ve her akşam site güncellemesinde çalışır (değişiklik yoksa günlüğe yazmaz)."""
import json
import os
from datetime import date

DOSYA = os.path.join("docs", "gelisim.json")


def oku(ad):
    try:
        return json.load(open(os.path.join("docs", ad), encoding="utf-8"))
    except Exception:
        return {}


def foto():
    k = oku("kurallar.json").get("kurallar", {})
    lab = oku("strateji_lab.json").get("stratejiler", [])
    pa = oku("puan_ayar.json")
    ot = oku("oneri_takip.json")
    hf = oku("haftalik.json")
    return {
        "kurallar": {a: {"ad": b.get("ad"), "acik": b.get("acik"), "test": (b.get("test") or {}).get("karar") or
                         ("var" if b.get("test") else None)} for a, b in k.items()},
        "ajanlar": {r["key"]: {"ad": r.get("ad"), "canli": r.get("canli"), "durum": r.get("durum"), "fark": r.get("fark"),
                               "gercek": r.get("gercek")} for r in lab},
        "puan": {"durum": pa.get("durum"), "agirlik": pa.get("agirlik") or {}},
        "oneri": {"oncelik": ot.get("oncelik", "ajan"), "canli_fazla": ot.get("canli_fazla"), "ogrenme": (ot.get("ogrenme") or {}).get("aktif"),
                  "n": (ot.get("ogrenme") or {}).get("n")},
        "haftalik": {"durum": hf.get("durum")},
    }


def farklar(eski, yeni):
    olay = []
    for a, b in yeni["kurallar"].items():
        o = (eski.get("kurallar") or {}).get(a)
        if o is None:
            olay.append(f"➕ yeni kural eklendi: {b['ad']} ({'açık' if b['acik'] else 'kapalı'})")
        elif o.get("acik") != b.get("acik"):
            olay.append(f"{'🟢 açıldı' if b['acik'] else '⛔ kapandı'}: {b['ad']} (test: {b.get('test') or '?'})")
    for a, b in yeni["ajanlar"].items():
        o = (eski.get("ajanlar") or {}).get(a)
        if o is None:
            continue
        if o.get("canli") != b.get("canli"):
            olay.append(f"{'✅ canlıya alındı' if b['canli'] else '⛔ canlıdan çıkarıldı'}: {b['ad']} ({b.get('durum')})")
    ea, ya = (eski.get("puan") or {}).get("agirlik") or {}, yeni["puan"]["agirlik"]
    for p_, v in ya.items():
        if p_ in ea and abs(v - ea[p_]) >= 0.15:
            olay.append(f"⭐ puanında '{p_}' ağırlığı {ea[p_]:.2f} → {v:.2f} ({'arttı: getiriyi tahmin ediyor' if v > ea[p_] else 'azaldı: tahmin etmiyor'})")
    eo, yo = eski.get("oneri") or {}, yeni["oneri"]
    if eo and eo.get("oncelik") != yo.get("oncelik"):
        olay.append(f"🔁 Alternatifler sırası değişti: önce {'⭐ puan listesi' if yo['oncelik'] == 'puan' else 'testi geçen ajanların seçimi'} (canlı sonuçlara göre)")
    if eo and eo.get("ogrenme") != yo.get("ogrenme"):
        olay.append(f"🧠 öneri karnesinden öğrenilen sıralama {'açıldı' if yo['ogrenme'] else 'kapandı'}")
    if (eski.get("haftalik") or {}).get("durum") not in (None, yeni["haftalik"]["durum"]):
        olay.append(f"📅 haftalık yükselebilecekler: {eski['haftalik']['durum']} → {yeni['haftalik']['durum']}")
    return olay


def ozet(f):
    """Şu anki durumun sade dille özeti (sitede her zaman görünür)."""
    k = f["kurallar"]
    acik = [b["ad"] for b in k.values() if b.get("acik")]
    kapali = [b["ad"] for b in k.values() if b.get("acik") is False]
    aj = [b for b in f["ajanlar"].values() if b.get("canli")]
    out = [f"Kurallar: {len(acik)} açık" + (f", {len(kapali)} kapalı (testte tutmadı)" if kapali else "") + " — her cumartesi yeniden sınanıyor."]
    out.append("Seçim kuralları: " + (", ".join(f"{b['ad']} canlıda" for b in aj) if aj else "testi geçen yok, ajanlar sadece izleniyor") +
               f"; {len(f['ajanlar']) - len(aj)} tanesi testte tutmadığı için sadece izleniyor.")
    cf = (f["oneri"] or {}).get("canli_fazla") or {}
    if cf.get("n_ajan") or cf.get("n_puan"):
        out.append(f"Gerçek öneriler (5 gün sonra, piyasaya göre): ajan seçimi {cf.get('ajan')}% ({cf.get('n_ajan')} sonuç), ⭐ listesi {cf.get('puan')}% ({cf.get('n_puan')} sonuç).")
    else:
        out.append("Gerçek önerilerin ilk sonuçları 5 işlem günü sonra gelecek.")
    out.append(f"⭐ puanı: {f['puan'].get('durum') or '?'} (parça ağırlıkları her cumartesi ileriye dönük testle ayarlanıyor).")
    return out


def main():
    try:
        G = json.load(open(DOSYA, encoding="utf-8"))
    except Exception:
        G = {"gunluk": []}
    yeni = foto()
    if G.get("foto"):
        for o in farklar(G["foto"], yeni):
            G["gunluk"].append({"tarih": str(date.today()), "olay": o})
    elif not G["gunluk"]:
        G["gunluk"].append({"tarih": str(date.today()), "olay": "🧠 gelişim günlüğü başladı: bundan sonra sistemin kendi yaptığı her değişiklik buraya yazılır"})
    G["gunluk"] = G["gunluk"][-200:]
    G["foto"], G["ozet"], G["guncel"] = yeni, ozet(yeni), str(date.today())
    json.dump(G, open(DOSYA, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    print("\n".join(G["ozet"]))
    print("günlük son:", G["gunluk"][-3:])


if __name__ == "__main__":
    main()
