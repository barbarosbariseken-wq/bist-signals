"""🧪 Test mühendisi: seans boyunca canlı veriyi kullanıcının gözüyle izler, dakikada bir denetler, sorunu ne zaman başladığıyla yazar.

Bakar: fiyat akıyor mu · bütün hisseler taranıyor mu · Canlı'ya eklenen hisse kartta mı ve fiyatı aynı mı · devre kesen hisse yakalanıyor ve kartta görünüyor mu ·
tavan/taban etiketi tam fiyatta mı · stop tutarlı mı · Vur-Kaç yaşıyor mu · dosyalar güncel mi.
Kayıt: Supabase 'test' (sadece sahibe, 20 sn'de bir). Gün sonunda docs/test_raporu.json: kişisel bilgi ve fiyat içermeyen özet.
Kendisi hiçbir şeyi değiştirmez; Telegram'a yazmaz."""
import json
import os
import time

import devre


def denetle(H, hold, t, S):
    """Döner: [(kod, ad, sorun|None, ayrıntı)]. H: hisse_alarm modülü. S: denetimin kendi hafızası."""
    R, hz = [], H._HIZLI
    ekle = lambda kod, ad, sorun, ay="": R.append((kod, ad, sorun, ay))
    yas = t - (hz.get("t") or 0)
    ekle("fiyat", "Saniyelik fiyat", f"{yas:.0f} sn'dir yeni fiyat yok" if yas > 15 else None, f"{yas:.0f} sn önce")
    if H.DELAY_MIN:
        ekle("gecikme", "Gerçek zamanlı veri", f"veri {H.DELAY_MIN} dk gecikmeli geliyor (TradingView oturumu)")
    tum, ty = hz.get("tum") or {}, t - (hz.get("tum_t") or 0)
    ekle("tarama", "Bütün hisselerin taranması", f"{ty:.0f} sn'dir tarama yok" if ty > 90 else f"sadece {len(tum)} hisse geldi" if len(tum) < 400 else None, f"{len(tum)} hisse · {ty:.0f} sn önce")
    kt, K = hz.get("kart") or (0, {})
    ekle("kart", "Canlı kartlar", f"{t - kt:.0f} sn'dir yenilenmedi" if t - kt > 45 else None, f"{len(K)} kart · {t - kt:.0f} sn önce")
    # Canlı'ya eklenen hisse karta geldi mi (60 sn hoşgörü)
    by = getattr(H, "_BY", {}) or {}
    eksik = [s for s in H.izle_listesi() if s not in K and (not by or s in by)]
    for s in eksik:
        S["eksik"].setdefault(s, t)
    S["eksik"] = {s: b for s, b in S["eksik"].items() if s in eksik}
    gec = [s for s, b in S["eksik"].items() if t - b > 60]
    ekle("ekle", "Eklediğin hisseler kartta", f"{', '.join(gec[:4])} eklendi ama 1 dk'dır kartı yok" if gec else None, f"{len(H.izle_listesi())} hisse izleniyor")
    q = hz.get("q") or {}
    fark = [s for s, x in K.items() if q.get(s, {}).get("c") and x.get("p") and abs(x["p"] / q[s]["c"] - 1) > 0.012 and t - kt < 15]
    S["fark"] = {s: S["fark"].get(s, 0) + 1 for s in fark}
    kalici = [s for s, n in S["fark"].items() if n >= 2]
    ekle("uyum", "Kart fiyatı = canlı fiyat", f"{', '.join(kalici[:4])} kartında fiyat eski" if kalici else None)
    # ⚡ devre: motorun gördüğü kartta da var mı, ne kadar sürede görüldü
    A = H.DEVRE.aktif()
    yok = [a["sym"] for a in A if a["sym"] in K and not K[a["sym"]].get("devre") and t - a["gor"] > 20]
    G = [d for d in H.DEVRE.kayit if not d.get("belirsiz")]
    kacan = [d["sym"] for d in G if d.get("sonradan")]
    sure = sorted(d["gor"] - d["t0"] for d in G if not d.get("sonradan"))
    ekle("devre", "Devre kesici kartta görünüyor", f"{', '.join(yok)} devrede ama kartında yazmıyor" if yok else None, f"şu an {len(A)} · bugün {len(G)}")
    ekle("devre_kacan", "Devre anında yakalanıyor", f"{', '.join(kacan[:5])} devresi sonradan anlaşıldı" if kacan else None, f"ortanca {sure[len(sure) // 2]} sn" if sure else "bugün devre yok")
    # 🔒 tavan/taban: etiket listesi tam fiyatla aynı mı
    yanlis = [s for s in (hz.get("tt") or {}) if tum.get(s) and abs(tum[s].get("chg") or 0) < 9 and ty < 40]
    ekle("tavan", "Tavan / taban etiketi", f"{', '.join(yanlis[:4])} sınırda değil ama listede" if yanlis else None, f"{len(hz.get('tt') or {})} hisse sınırda")
    # 🛑 stop: aynı alışta aşağı inmemeli
    for h in hold.get("hisseler", []):
        x, an = K.get(h["sym"]) or {}, f"{h['sym']}@{h.get('cost')}@{h.get('date')}"
        if x.get("stop"):
            en = S["stop"].get(an, 0)
            ekle("stop:" + h["sym"], f"{h['sym']} stopu", "stop aşağı indi" if x["stop"] < en * 0.997 else "stop hiç yok" if not x["stop"] else None)
            S["stop"][an] = max(en, x["stop"])
    try:
        import vurkac_robot as V
        M = V.MOTOR[0]
        dk = H.now().hour * 60 + H.now().minute
        ekle("vurkac", "Vur-Kaç robotu", "robot başlamadı" if M is None else "gün açılmadı" if dk > 610 and M.S["gun"] != str(H.now().date()) else None, f"bugün {M.S['gun_n']} işlem" if M else "")
    except Exception as e:
        ekle("vurkac", "Vur-Kaç robotu", type(e).__name__)
    return R


class Defter:
    """Sorunları başlangıç / bitiş ve tekrar sayısıyla tutar."""
    def __init__(self):
        self.acik, self.kapali, self.son, self.tur, self.S = {}, [], [], 0, {"eksik": {}, "fark": {}, "stop": {}}

    def isle(self, t, R):
        self.tur += 1
        self.son = [{"kod": k, "ad": a, "sorun": s, "ay": y} for k, a, s, y in R]
        for k, a, s, _ in R:
            if s:
                z = self.acik.setdefault(k, {"kod": k, "ad": a, "t0": int(t), "n": 0})
                z.update(m=s, n=z["n"] + 1)
            elif k in self.acik:
                self.kapali = (self.kapali + [{**self.acik.pop(k), "t1": int(t)}])[-60:]

    def ozet(self):
        """Herkese açık günlük özet: sayılar ve denetim adları; hisse adı, fiyat, portföy yok."""
        L, ad = self.kapali + list(self.acik.values()), {}
        for z in L:
            k = z["kod"].split(":")[0]
            y = ad.setdefault(k, {"kod": k, "ad": z["ad"] if ":" not in z["kod"] else "Stop tutarlılığı", "kez": 0, "dk": 0})
            y["kez"] += 1; y["dk"] = round(y["dk"] + ((z.get("t1") or time.time()) - z["t0"]) / 60, 1)
        return sorted(ad.values(), key=lambda z: -z["dk"])


D = [None, None]          # gün, Defter


def muzayede_denetle(H):
    """Açılış / kapanış seansı: Canlı'daki hisselerin kaçında teorik fiyat geliyor, hangi yoldan?"""
    mz, evre = H._HIZLI.get("mz") or {}, H.muzayede_evre()
    if not evre[0] or not mz:
        return None
    kay = [z.get("kaynak") for z in mz.values() if z.get("tef")]
    ad = "Açılış seansı teorik fiyatı" if evre[0] == "acilis" else "Kapanış seansı teorik fiyatı"
    return [("tef_" + evre[0], ad, f"{len(mz)} hissenin {len(mz) - len(kay)} tanesinde kaynak teorik fiyat göndermiyor" if len(kay) < len(mz) else None,
             f"{len(kay)}/{len(mz)} hissede var ({kay.count('teklif')} tanesi tekliflerden yaklaşık)")]


def dongu(H, hold, data, dur):
    import hashlib
    import hmac
    sir = {"p_secret": hmac.new(H.KEY.encode(), b"supabase-sunucu", hashlib.sha256).hexdigest(), "p_u": H.SAHIP, "p_anahtar": "test"} if H.KEY else None
    dur.wait(40)                                      # açılış ısınması
    son = 0
    while not dur.is_set():
        try:
            n, t = H.now(), time.time()
            dk, gun = n.hour * 60 + n.minute, str(n.date())
            if D[0] != gun:
                D[0], D[1] = gun, Defter()
            seans = H.is_gunu() and 602 <= dk < 1080 and not H.muzayede_evre()[0]
            if seans:
                D[1].isle(t, denetle(H, hold, t, D[1].S))
            mz = muzayede_denetle(H) if H.is_gunu() and H.muzayede_evre()[1] == "toplama" else None
            if mz:
                D[1].isle(t, mz)
            if (seans or mz) and sir and t - son >= 20:
                son = t
                H.sb_rpc("bist_sunucu_yaz", {**sir, "p_veri": {"t": round(t), "tur": D[1].tur, "son": D[1].son, "acik": list(D[1].acik.values()), "kapali": D[1].kapali[-25:]}}, timeout=5)
            if H.is_gunu() and dk >= 1088 and D[1].tur > 30:
                yaz_rapor(H, gun)
                D[1].tur = 0
        except Exception as e:
            print("test mühendisi:", repr(e)[:150])
        dur.wait(20)


def yaz_rapor(H, gun, yol=os.path.join("docs", "test_raporu.json")):
    try:
        E = json.load(open(yol, encoding="utf-8"))
    except Exception:
        E = {"gunler": []}
    G = [d for d in H.DEVRE.kayit if not d.get("belirsiz")]
    sure = sorted(d["gor"] - d["t0"] for d in G if not d.get("sonradan"))
    r = {"gun": gun, "denetim": D[1].tur, "sorun": D[1].ozet(), "devre": len(G), "yukari": sum(d["yon"] == "yukari" for d in G), "sonradan": sum(bool(d.get("sonradan")) for d in G),
         "yakalama_sn": sure[len(sure) // 2] if sure else None}
    E["gunler"] = ([z for z in E["gunler"] if z["gun"] != gun] + [r])[-60:]
    json.dump(E, open(yol, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
    H.KIRLI[0] = True
