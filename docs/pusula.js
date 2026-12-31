// 🧭 Pusula: sitede gezen yol arkadaşı. Durumuna bakıp yorum yapar; söyledikleri gerçek sayılardan gelir, aynı şeyi tekrar etmez.
// Her şey tarayıcıda hesaplanır: portföy bilgisi hiçbir yere gönderilmez. Söylediklerinin hafızası localStorage "bist_pusula".
"use strict";
const PSL = {no:null, x:24, y:null, an:null, acikT:0, son:0, panel:false, isaret:null};
const pslHaf = () => { try { return Object.assign({g:{}, log:[], mod:"normal", gun:{}}, JSON.parse(localStorage.getItem("bist_pusula")||"{}")); } catch(_){ return {g:{}, log:[], mod:"normal", gun:{}}; } };
const pslYaz = h => { try { localStorage.setItem("bist_pusula", JSON.stringify(h)); } catch(_){} };
const pslTL = v => `${fmt(Math.abs(v),0)} TL`, pslIm = v => `${v>=0?"+":"−"}${fmt(Math.abs(v),0)} TL`, pslY = (v,d=1) => `%${fmt(Math.abs(v),d)}`;

// ---- durum: sitenin o anki verisinden tek fotoğraf
function pslDurum(){
  const cv = (typeof SV !== "undefined" && SV && SV.canli && SV.canli.veri) || {}, A = (typeof SV !== "undefined" && SV && SV.alarm && SV.alarm.veri) || {};
  const tr = new Date(Date.now()+3*36e5), bugun = tr.toISOString().slice(0,10), dk = tr.getUTCHours()*60 + tr.getUTCMinutes(), hg = tr.getUTCDay();
  const isg = hg > 0 && hg < 6 && !HK.tatil.includes(bugun), taze = String(cv.zaman||"").slice(0,10) === bugun, F = window.ANLIK_F || {};
  const hs = (cv.hisseler||[]).filter(x=>x.tutulan && x.lot).map(x=>{ const c = F[x.sym] && dk >= 600 && dk < 1080 ? F[x.sym] : null, p = (c && c[0]) || x.p, d1 = c && c[1] != null ? c[1] : x.d1;
    return {sym:x.sym, p, d1, stop:x.stop, cost:x.cost, lot:x.lot, seviye:x.seviye, hedef:x.target, sat:x.gun_sat && x.gun_sat.fiyat, neden:(x.cik||[])[0], mz:mzGecerli(x.muzayede) ? x.muzayede : null, devre:x.devre, tutar:p*x.lot, kz:x.cost ? (p/x.cost-1)*100 : null, stopa:x.stop ? (p/x.stop-1)*100 : null}; });
  const PD = portfoyDeger(), top = PD.toplam || 0, T = top > 0 && HK.bas ? hkTakvim(top) : null;
  let acik = null, gunluk = null, kalanGun = null, gerek = null, planTL = null;
  if (T && T.ti === 0){ const bi = T.G.findIndex(k=>k>=bugun), gec = bi < 0 ? T.N : bi + (T.G[bi] === bugun && dk >= 1090 ? 1 : 0);
    gunluk = T.r*100; acik = gec - Math.log(top/T.HB)/Math.log(1+T.r); kalanGun = Math.max(1, T.N - gec); gerek = (Math.pow(T.HH/top, 1/kalanGun)-1)*100; planTL = T.HB*Math.pow(1+T.r, gec); }
  const isl = (A.islemler||[]).filter(t=>t.net!=null), sonra = t => { const p = livePrice(t.sym); return p && t.satis ? (p/t.satis-1)*100 : null; };
  return {bugun, dk, isg, seans: isg && dk >= 600 && dk < 1080, taze, hs, top, T, acik, gunluk, kalanGun, gerek, planTL, gk: taze && typeof cv.gun_kz === "number" ? cv.gun_kz : null, gh: cv.gun_hedef || 2500,
    isl, sonra, bugunSat: isl.filter(t=>t.satis_tarih===bugun), bugunAl: hs.length ? (A.hisseler||[]).filter(h=>h.date===bugun).length : 0, xu: F.XU100 && F.XU100[1], zarar: !!cv.gun_zarar, elde:A.hisseler||[]};
}

// ---- yorumlar: k anahtar · o önem (90+ acil) · ara kaç dakika sonra tekrar edebilir · ton · m söyleyişler · git işaret edeceği yer
function pslYorumlar(D){
  const L = [], ek = (k, o, ara, ton, m, git) => L.push({k, o, ara, ton, m, git}), H = "#hedef", kart = s => `#clk_${s}`;
  const gun = 1440;
  // — hisselerin
  D.hs.forEach(h=>{ const s = `<b>${esc(h.sym)}</b>`, S = h.sym;
    if (h.devre && !h.devre.olasi) ek("dv"+S, 96, 6, "dikkat", [`${s} devre kesti, şu an işlem yok. Panik emri verme: teorik fiyatı izle, açılınca karar ver.`, `${s} için borsa mola verdi ⚡ Bu dakikaları stop planını okumak için kullan.`], kart(S));
    if (D.seans && h.stopa != null && h.stopa <= 0) ek("sa"+S, 98, 12, "kotu", [`${s} stopunun altında (${fmt(h.p)} / stop ${fmt(h.stop)}). Plan bunun için vardı: "belki döner" diye bekleme.`, `Zor kısım burası: ${s} stopu kırdı. Stopa uymak kaybetmek değil, kaybı küçük tutmak demek.`, `${s} ${fmt(h.stop)} stopunun altında. Kararı dün sakin kafayla vermiştin, bugün sadece uygula.`], kart(S));
    else if (h.seviye === "cik") ek("ck"+S, 92, 20, "kotu", [`${s} için sistem ÇIK diyor${h.neden?`: ${esc(h.neden)}`:""}. Kartına bir bak.`, `${s} ÇIK durumunda. Tutacaksan nedenini kendine bir cümleyle söyle; söyleyemiyorsan cevap belli.`], kart(S));
    else if (D.seans && h.stopa < 1.5) ek("sy"+S, 80, 25, "dikkat", [`${s} stopuna ${pslY(h.stopa)} kaldı. Emrin hazır mı?`, `${s} stopa çok yakın (${fmt(h.stop)}). Stopu aşağı çekmek yok, anlaştık mı?`, `Gözüm ${s} üzerinde: ${fmt(h.stop)} kırılırsa plan çalışır.`], kart(S));
    const tv = typeof sinirda === "function" && sinirda(h.p, h.d1);
    if (tv === "tavan") ek("tv"+S, 78, 45, "iyi", [`${s} tavanda! Kuyruğu izle: alıcı sırası hızla erirse kârı düşünme vakti.`, `${s} tavan yaptı 🎉 Tadını çıkar ama bunu plan sanma; aynısını yarın bekleme.`, `Tavandaki ${s} için tek soru: günlük hedefin dolduysa kuralın ne diyordu?`], kart(S));
    else if (tv === "taban") ek("tb"+S, 95, 30, "kotu", [`${s} tabanda. Satış sırasında bekliyorsan emrini iptal etme, sıranı kaybedersin.`, `${s} taban. Üstüne ekleyip maliyet düşürme; önce bu işin nasıl bittiğini görelim.`], kart(S));
    else if (D.seans && h.d1 >= 6) ek("hz"+S, 58, 90, "iyi", [`${s} bugün ${pslY(h.d1)} yukarıda. Güzel; stopunu da yukarı taşımış mı bak.`, `${s} hızlı gidiyor. Ekleme yapacaksan dur: hızlı yükselende sonradan girmek en pahalı bilet.`], kart(S));
    if (D.seans && h.sat && h.p < h.sat && h.p >= h.sat*0.99) ek("cs"+S, 70, 40, "iyi", [`${s} bugünkü çıkış fiyatına çok yakın: ${fmt(h.sat)}.`, `${fmt(h.sat)} gelirse ${s} için bugünün hedefi tamam. Hepsini değilse yarısını düşünebilirsin.`], kart(S));
    if (h.stop && h.cost && h.stop > h.cost) ek("kk"+S, 46, 4*60, "iyi", [`${s} için stopun maliyetinin üstünde: normal şartlarda buradan zararla çıkmazsın. Böyle devam.`, `${s} artık kendi kârıyla oynuyor (stop ${fmt(h.stop)}, maliyet ${fmt(h.cost)}). Tam böyle yapılır.`], kart(S));
    else if (h.kz != null && h.kz <= -4) ek("ze"+S, 60, 3*60, "dikkat", [`${s} maliyetinin ${pslY(h.kz)} altında. Yeni alım yapmadan önce bunun planını netleştir.`, `${s} seni üzüyor, biliyorum. Ama maliyetin piyasanın umurunda değil: bugün olsa alır mıydın?`], kart(S));
    else if (h.kz >= 5) ek("ka"+S, 44, 5*60, "iyi", [`${s} seni ${pslY(h.kz)} kâra taşıdı. Kazananı aceleyle satmamak da bir beceri.`, `${s} iyi gidiyor (+${pslY(h.kz)}). Stop yukarı gelsin, gerisini hisse halletsin.`], kart(S));
  });
  // — bugün
  if (D.gk != null && D.isg){ const o = D.gk/D.gh, g = pslHaf().gun, tepe = g.gun === D.bugun ? g.tp2||0 : 0;
    if (o >= 1) ek("hd", 86, 60, "iyi", [`Günlük hedef tamam: ${pslIm(D.gk)} 🏁 Kuralın belli: sat, bugün başka işlem yok.`, `${pslIm(D.gk)}! Bugünü kazandın. En zor işlem şimdi geliyor: hiçbir şey yapmamak.`, `Hedef doldu. Buradan sonrası açgözlülükle pazarlık; ben kapıyı kapatırdım.`], H);
    else if (o <= -1 || D.zarar) ek("zr", 91, 60, "kotu", [`Bugün ${pslIm(D.gk)}. Zarar sınırın doldu: yeni alım yok, yarın temiz kafayla.`, `Bugün senin günün değil, olur. Zararı aynı gün çıkarmaya çalışmak en pahalı alışkanlık.`], H);
    else if (tepe >= D.gh*.5 && D.gk < tepe*.4 && D.seans) ek("gv", 74, 75, "dikkat", [`Gün içinde ${pslIm(tepe)} görmüştün, şimdi ${pslIm(D.gk)}. Kârın geri gidiyor; stopları yukarı almayı düşün.`, `Tepeden ${pslTL(tepe-D.gk)} geri verdin. Bir dahaki sefere yarısını yukarıda satmak işe yarayabilir.`], H);
    else if (o >= .5) ek("yr", 62, 50, "iyi", [`Hedefin yarısını geçtin: ${pslIm(D.gk)}. Kalan ${pslTL(D.gh-D.gk)}. Bozmadan devam.`, `Bugün iyi gidiyorsun, ${pslIm(D.gk)}. Acele yok, yeni hisseye atlamaya da gerek yok.`, `${pslIm(D.gk)} ve gün ${D.dk<1080?"sürüyor":"bitti"}. Böyle günler toplanınca 100 bin oluyor.`], H);
    else if (o > .05) ek("az", 40, 80, "notr", [`Bugün ${pslIm(D.gk)}. Küçük ama artı; küçük artıları küçümseme.`, `Yavaş ve artıda: ${pslIm(D.gk)}. Hedefe ${pslTL(D.gh-D.gk)} var, kovalamana gerek yok.`], H);
    else if (o < -.3) ek("ek", 64, 60, "dikkat", [`Bugün ${pslIm(D.gk)}. Zarar sınırına ${pslTL(D.gh+D.gk)} kaldı. Yeni alım yerine eldekini yönet.`, `Eksideyiz (${pslIm(D.gk)}). Şimdi lot büyütmek yangına benzin; stoplar çalışsın yeter.`], H);
    if (D.xu != null && D.top > 0 && D.seans){ const b = D.gk/(D.top-D.gk)*100, f = b - D.xu;
      if (f >= 1) ek("xu+", 42, 120, "iyi", [`Borsa bugün ${D.xu>=0?"+":"−"}${pslY(D.xu)}, sen ${b>=0?"+":"−"}${pslY(b)}. Piyasayı geçiyorsun.`, `Endeksten ${fmt(f,1)} puan öndesin. Bugünkü seçimin çalışıyor.`], H);
      else if (f <= -1.5) ek("xu-", 42, 120, "dikkat", [`Borsa ${D.xu>=0?"+":"−"}${pslY(D.xu)}, sen ${b>=0?"+":"−"}${pslY(b)}. Sorun piyasada değil, hissede olabilir.`, `Endeksin ${fmt(-f,1)} puan gerisindesin. Hangi hisse çekiyor, Canlı'dan bak.`], H); }
  }
  // — 100 bin yolu
  if (D.acik != null){ const a = D.acik, tn = Math.log(1.1)/Math.log(1+D.gunluk/100), dun = pslHaf().gun.dunAcik;
    if (a > .3) ek("ac", 50, 5*60, "dikkat", [`100 bin planında ${fmt(a,1)} gün geridesin. Bugün ${pslTL(D.planTL)} olman gerekiyordu, ${pslTL(D.top)}'desin. Adım adım kapanır, tek vuruşla değil.`, `Açık ${fmt(a,1)} gün. Paranın tamamı tavan yapsa ${fmt(tn,1)} gün kapanır; bir taban da ${fmt(-Math.log(.9)/Math.log(1+D.gunluk/100),1)} gün geri atar. İki tarafı da düşün.`, `Bundan sonra günde ${pslY(D.gerek,2)} gerekiyor. ${D.gerek > 2 && D.T.ay === 1 ? "Kartta 2 ayı seçersen bu yük epey hafifler." : "Bunu her gün tutturmak zor, kötü günü küçük tutmak daha kolay."}`], H);
    else if (a < -.3) ek("on", 50, 5*60, "iyi", [`Planın ${fmt(-a,1)} gün önündesin. Önde olmak risk artırma izni değil, nefes alma payı.`, `100 bin yolunda ${fmt(-a,1)} gün öndesin. Aynen böyle.`], H);
    else ek("tp", 45, 6*60, "iyi", [`100 bin planında tam yerindesin: ${pslTL(D.top)}.`, `Plan neredeyse sen de oradasın. Sıkıcı görünür ama güzel olan bu.`], H);
    if (dun != null && dun - a >= .7) ek("kp", 56, gun, "iyi", [`Son güne göre açığı ${fmt(dun-a,1)} gün kapattın. İyi iş.`, `Dün ${fmt(dun,1)} gündü, şimdi ${fmt(a,1)}. Yön doğru.`], H);
    if (dun != null && a - dun >= 1.5) ek("by", 57, gun, "dikkat", [`Son güne göre ${fmt(a-dun,1)} gün daha geriye düştük. Kapatmak için lot büyütme; önce ne oldu ona bakalım.`], H); }
  if (D.hs.length){ const t = D.hs.reduce((q,h)=>q+h.tutar,0), b = D.hs.slice().sort((p,q)=>q.tutar-p.tutar)[0], pay = b.tutar/t*100;
    if (D.hs.length === 1 || pay >= 65) ek("tk", 48, 8*60, "dikkat", [`Hissedeki paranın %${fmt(pay,0)}'i ${esc(b.sym)} üzerinde. Taban olursa ${pslTL(b.tutar*.1)} gider; bunu kaldırabiliyorsan sorun yok.`, `Yumurtalar aynı sepette: ${esc(b.sym)} (%${fmt(pay,0)}). Sıradaki alımı başka hisseden yapmak seni rahatlatır.`], kart(b.sym));
    else if (D.hs.length >= 2) ek("dg", 34, 12*60, "iyi", [`Paran ${D.hs.length} hisseye dağılmış. Biri kötü gün geçirince öbürü seni tutabilir.`], "#hold"); }
  // — kendi düşüş frenin
  const FR = D.top > 0 && typeof frenDurum === "function" ? frenDurum(D.top) : null; if (FR){ const y = `%${fmt(-FR.dus,0)}`;
    if (FR.aktif) ek("fr", 76, 4*60, "dikkat", [`🧯 Toplam paran tepesinden ${y} aşağıda (${pslTL(FR.tepe)} idi). Fren zamanı: yeni alımlarda yarım lot. %5'e toparlayınca kaldırırız.`, `Fren açık (tepeden ${y}). Yarım lotla kaybetmek yavaş, toparlanmak kolay. Büyük lotla çıkarmaya çalışmak tam tersi.`, `Tepeden ${y} düştün. Testte bu noktada parayı yarıya indirmek, bir yılda büyük düşüş ihtimalini yarıdan aza indirdi.`]);
    else if (FR.dus <= -6) ek("fy", 47, 8*60, "notr", [`Toplam paran tepesinden ${y} aşağıda. %10'da yarım lot freni devreye girer; oraya varmadan stoplara sadık kalalım.`]); }
  // — piyasa ışığı (guc_sepeti.py)
  const IS = typeof GS !== "undefined" && GS && GS.isik; if (IS){ const g = `%${fmt(IS.genislik,0)}`;
    if (IS.renk === "kirmizi") ek("is1", 55, 8*60, "dikkat", [`Piyasa ışığı kırmızı: hisselerin yalnız ${g}'i yükselişte. 5 yıllık sınavı geçen tek sepetimiz şu an nakitte bekliyor.`, `Rüzgâr karşıdan esiyor (${g}). Böyle dönemde yeni alımı küçük tut, stopa sadık kal.`, `Bekleyen de kazanır: en sağlam yöntemimiz zamanın yarısını nakitte geçirdi ve düşüşleri böyle atlattı.`]);
    else if (IS.renk === "yesil") ek("is2", 52, 10*60, "iyi", [`Piyasa ışığı yeşil: hisselerin ${g}'i yükselişte. Güç sepetinin listesine Yönetici sekmesinden bakabilirsin.`, `Rüzgâr arkandan esiyor (${g}). Yine de stop aynı stop.`]);
    else ek("is3", 44, 10*60, "notr", [`Piyasa ışığı sarı (${g}). Yeşile dönmesi için hisselerin yarısı yükselişe geçmeli.`]); }
  // — BofA izi (bofa_ajan.py)
  const BF = typeof bofaVeri === "function" && bofaVeri(); if (BF){ const L = BF.son && BF.durum.liste[BF.son], iz = BF.durum.gun === D.bugun ? BF.durum.iz : [];
    D.hs.forEach(h=>{ const s = `<b>${esc(h.sym)}</b>`; if (iz.some(z=>z.s===h.sym)) ek("bi"+h.sym, 57, 6*60, "notr", [`${s} bugün BofA alışına benziyor. İpucu, kanıt değil; akşam gerçek listeyle karşılaştıracağım.`]);
      if (L && L.al[h.sym]) ek("ba"+h.sym+BF.son, 47, gun, "iyi", [`${s} son listede BofA'nın aldıkları arasında (${fmt(L.al[h.sym],0)} mn TL). Hoş, ama ertesi gün etkisi testte yazı tura çıktı.`]);
      if (L && L.sat[h.sym]) ek("bs_"+h.sym+BF.son, 47, gun, "dikkat", [`${s} son listede BofA'nın sattıkları arasında. Panik nedeni değil; stopun yerinde mi, ona bak.`]); }); }
  // — geçmiş işlemlerinden ders
  const I = D.isl; if (I.length){ const s = I[I.length-1], f = D.sonra(s), S = `<b>${esc(s.sym)}</b>`;
    if (f != null && f <= -4) ek("i+"+s.sym+s.satis_tarih, 54, 2*gun, "iyi", [`${S} satışın yerindeymiş: sen sattıktan sonra ${pslY(f)} düştü.`, `Hatırlıyor musun ${S}? Çıktın, sonra ${pslY(f)} düştü. O kararı tekrar et.`]);
    if (f != null && f >= 5 && s.net > 0) ek("i-"+s.sym+s.satis_tarih, 53, 2*gun, "dikkat", [`${S} sen sattıktan sonra ${pslY(f)} daha gitti. Bir dahakine yarısını sat, yarısı izleyen stopla kalsın.`, `${S} kârla çıktın, güzel; ama yolun kalanı ${pslY(f)} idi. Kısmi satış tam bunun için.`]);
    if (s.net <= -7) ek("bk"+s.sym+s.satis_tarih, 55, 2*gun, "kotu", [`${S} işleminde ${pslY(s.net)} kaybettin. Stop daha erken çalışsaydı bu yarısı olurdu.`]);
    if (s.net > 0 && s.satis_tarih === D.bugun) ek("bs"+s.sym, 61, gun, "iyi", [`${S} kârla kapandı (+${pslY(s.net)}). Hemen yenisini aramak zorunda değilsin.`, `${S} için +${pslY(s.net)} cebe girdi. Güzel kapanış.`]);
    if (s.alis_durum === "alma" && s.net < 0) ek("am"+s.sym+s.satis_tarih, 51, 3*gun, "dikkat", [`${S} için ben "almazdım" demiştim, ${pslY(s.net)} zararla bitti. Bir dahakine o uyarıda bir dakika dur.`]);
    const ort = v => v.reduce((a,b)=>a+b,0)/v.length, kz = I.filter(t=>t.net>0).map(t=>t.net), ky = I.filter(t=>t.net<=0).map(t=>-t.net);
    if (kz.length >= 2 && ky.length >= 2){ const a = ort(kz), b = ort(ky);
      if (b > a) ek("ob", 49, gun, "dikkat", [`${I.length} işlemde ortalama kazancın ${pslY(a)}, ortalama kaybın ${pslY(b)}. Kaybı küçültmek, yeni kazanan bulmaktan kolay.`, `Kayıpların kazançlarından büyük (${pslY(b)} / ${pslY(a)}). Tek bir alışkanlık değiştireceksen: stopa ilk dokunuşta çık.`]);
      else ek("oi", 43, gun, "iyi", [`Ortalama kazancın ${pslY(a)}, kaybın ${pslY(b)}. Kazançların daha büyük; sistemi ayakta tutan şey bu.`]); }
    let ust = 0; for (let i = I.length-1; i >= 0 && I[i].net <= 0; i--) ust++;
    if (ust >= 3) ek("us", 66, gun, "kotu", [`Son ${ust} işlemin zararla kapandı. Bir gün ara vermek de bir işlemdir. En azından lotu yarıya indir.`]); }
  if (D.bugunSat.length + D.bugunAl >= 4) ek("cok", 68, 3*60, "dikkat", [`Bugün ${D.bugunSat.length + D.bugunAl} işlem oldu. Her al-satta komisyon gidiyor; 60 günlük testte en çok işlem yapan robotumuz %31 kaybetti.`, `Biraz hızlandın sanki: bugün ${D.bugunSat.length + D.bugunAl} işlem. Sıradaki için iyi bir nedenin var mı?`]);
  // — saat
  if (D.isg){ const d = D.dk, e = D.hs.length;
    if (d >= 540 && d < 580) ek("s1", 52, gun, "notr", [`Günaydın! 09:40'ta teorik fiyatlar başlıyor. ${e?"Stoplarını şimdiden aklına yaz.":"Bugün acele yok, önce açılışı görelim."}`]);
    if (d >= 580 && d < 595) ek("s2", 72, gun, "notr", [`Emir toplama başladı. Teorik fiyat son dakikaya kadar oynar, ilk gördüğüne inanma.`], "#karne");
    if (d >= 600 && d < 620) ek("s3", 59, gun, "notr", [`İlk 15 dakika en gürültülü zaman. Ben olsam alım için biraz beklerdim.`]);
    if (d >= 1050 && d < 1080) ek("s4", 65, gun, "notr", [`Kapanışa yarım saatten az var. ${e?"Geceye hangi hisseyle gireceğine şimdi karar ver.":"Bugün boşta kapatmak da gayet iyi bir sonuç."}`]);
    if (d >= 1090 && D.gk != null) ek("s5", 63, gun, D.gk>=0?"iyi":"notr", [`Gün bitti: ${pslIm(D.gk)}. ${D.gk>=0?"Bugün doğru yaptığın bir şeyi yaz, yarın tekrar et.":"Kötü gün küçük kaldıysa iş yolunda demektir."}`, `Kapanış yapıldı, ${pslIm(D.gk)}. ${e?`Yarın ilk işin ${esc(D.hs[0].sym)} stopuna bakmak olsun.`:"Yarına nakitle, temiz başlıyorsun."}`], H);
  } else ek("tt", 47, gun, "notr", [`Borsa kapalı. İşlemlerim'e bakıp en iyi ve en kötü kararını bulmak için güzel gün.`, `Bugün işlem yok, dinlen. Fiyatlar senin bakmanla değişmiyor.`]);
  // — testlerimizden kısa bilgiler (boş anlarda)
  [`Testlerde yalnız bir alım yöntemi rastgele seçimi net geçti: piyasadan güçlü giden hisseler. Onda bile yolda büyük düşüşler vardı.`, `Düşeni "dipten" toplama yöntemlerinin beşi de 60 günlük testte rastgele alımdan kötü çıktı.`, `Geçen yılın en iyi ayarını seçmek ertesi yıl %43 kaybettirdi. "En çok kazanan"ın peşinden koşma.`,
   `%10 kaybı çıkarmak için %11, %50 kaybı çıkarmak için %100 kazanman gerekir. Önce kaybı küçük tut.`, `Almadan önce üç şey: neden alıyorum, nerede çıkarım, yanılırsam kaç TL gider?`, `Sert hareketin geleceği biraz tahmin ediliyor, yönü ise neredeyse yazı tura. Hareketli hisseye küçük gir.`,
   `Zarardayken lot büyütmek "ortalama düşürmek" değil, yanlış fikre daha çok para koymaktır.`, `Bir işlemi iyi yapan sonucu değil, planına uyup uymadığın. Kurallı kayıp, kuralsız kazançtan iyidir.`, `Kaçırdığın hisse sana para kaybettirmedi. Peşinden koşarsan kaybettirebilir.`,
   `Lotu kârdan değil zarardan hesapla: stop çalışırsa kaç TL gidecek?`, `Canı sıkılan yatırımcı işlem yapar, sabırlı olan bekler. Nakitte durmak da bir pozisyon.`, `Akşam tek cümle yaz: bugün neyi iyi yaptım? Bir ay sonra en değerli listen o olur.`,
   `Robotlar sekmesi sanal parayla çalışıyor: bir yöntemi önce orada izle, sonra kendi paranla düşün.`, `Haber çıktıktan sonra alan genelde sona kalandır. Fiyat haberi çoğu zaman önceden biliyor.`]
   .forEach((m,i)=>ek("b"+i, 20, 3*gun, "notr", [m]));
  return L;
}

// ---- seçim: önemli olan önce, son söylenen konular geride; aynı cümle arka arkaya gelmez
function pslSec(L, h, t, zorla){
  const A = L.map(y=>{ const z = h.g[y.k], dkG = z ? (t - z.t)/6e4 : 1e9; if (dkG < y.ara && !(zorla && dkG > 3)) return null;
    const son = h.log.slice(0,3), tek = son.filter(q=>q.ton === y.ton).length === 3 && y.o < 85 ? -12 : 0;      // üç kez üst üste aynı havada konuşma
    return {y, puan: y.o + tek - (z ? Math.min(20, z.n*4) : 0) - (dkG < y.ara ? 60 : 0) + Math.random()*10}; }).filter(Boolean).sort((a,b)=>b.puan-a.puan);
  if (!A.length) return null;
  const y = A[0].y, z = h.g[y.k] || {n:0, v:[]}; let bos = y.m.map((_,i)=>i).filter(i=>!z.v.includes(i)); if (!bos.length) bos = y.m.map((_,i)=>i).filter(i=>i !== z.v[z.v.length-1] || y.m.length === 1), z.v = [];
  return {y, v: bos[Math.floor(Math.random()*bos.length)], z};
}
function pslSoyle(zorla){
  if (!PSL.no) return false; const D = pslDurum(), h = pslHaf(), t = Date.now(), c = pslSec(pslYorumlar(D), h, t, zorla); if (!c) return false;
  c.z.v.push(c.v); h.g[c.y.k] = {t, n:c.z.n+1, v:c.z.v}; h.log.unshift({t, ton:c.y.ton, m:c.y.m[c.v]}); h.log = h.log.slice(0,25);
  Object.keys(h.g).forEach(k=>{ if (t - h.g[k].t > 9*864e5) delete h.g[k]; }); pslYaz(h);
  PSL.an = {k:c.y.k, v:c.v}; PSL.son = t; PSL.acikT = t + 9000 + c.y.m[c.v].length*75; pslBalon(c.y.m[c.v], c.y.ton); pslGit(c.y.git); return true;
}

// ---- görünüm
const PSL_TON = {iyi:["#19e68c",0,"M-7 5Q0 12 7 5"], notr:["#22c7ff",45,"M-6 7Q0 10 6 7"], dikkat:["#ffb547",90,"M-5 8L5 8"], kotu:["#ff4d6a",150,"M-6 10Q0 4 6 10"]};
function pslKur(){
  const st = document.createElement("style"); st.textContent = `
  #psl{position:fixed;left:0;top:0;width:58px;height:66px;z-index:45;cursor:pointer;background:none;border:0;padding:0;transition:transform 1s linear;touch-action:manipulation;filter:drop-shadow(0 6px 10px #000a)}
  #psl svg{width:58px;height:66px;overflow:visible;display:block} #psl .ig{transition:transform 1.1s cubic-bezier(.3,1.8,.5,1);transform-origin:32px 13px}
  #psl .gv{animation:pslNefes 3.2s ease-in-out infinite;transform-origin:32px 60px} #psl .gz{animation:pslKirp 4.6s infinite;transform-origin:32px 33px}
  #psl.yuru .gv{animation:pslSalla .42s ease-in-out infinite} #psl.yuru .a1{animation:pslAdim .42s linear infinite} #psl.yuru .a2{animation:pslAdim .42s linear -.21s infinite}
  #psl.konus .gv{animation:pslZipla .5s ease-out 2} #psl.sevin .gv{animation:pslZipla .45s ease-out 4}
  @keyframes pslNefes{50%{transform:scale(1.03,.97)}} @keyframes pslSalla{0%,100%{transform:rotate(-4deg)}50%{transform:rotate(4deg) translateY(-2px)}}
  @keyframes pslAdim{0%,100%{transform:translateY(0)}50%{transform:translateY(-5px)}} @keyframes pslZipla{40%{transform:translateY(-9px) scale(.97,1.04)}} @keyframes pslKirp{0%,94%,100%{transform:scaleY(1)}97%{transform:scaleY(.08)}}
  #pslB{position:fixed;z-index:45;max-width:min(310px,calc(100vw - 20px));box-sizing:border-box;background:rgba(11,18,32,.97);border:1px solid var(--ptk,#22c7ff);border-radius:14px;padding:10px 30px 10px 12px;font-size:13.5px;line-height:1.45;color:var(--ink);box-shadow:0 10px 30px #000a;opacity:0;transform:translateY(6px);transition:opacity .25s,transform .25s;pointer-events:none}
  #pslB.ac{opacity:1;transform:none;pointer-events:auto} #pslB .kp{position:absolute;right:4px;top:4px;width:26px;height:26px;padding:0;border:0;background:none;color:var(--mute);font-size:15px;cursor:pointer}
  #pslB .gc{max-height:min(46vh,340px);overflow:auto;margin-top:8px} #pslB .gc div{padding:7px 0;border-top:1px solid var(--line);font-size:12.5px} #pslB .dm{display:flex;gap:6px;flex-wrap:wrap;margin-top:9px} #pslB .dm button{font-size:12px;padding:6px 11px;border-radius:9px;border:1px solid var(--line);background:var(--chip);color:var(--ink);cursor:pointer} #pslB .dm #pslY{background:#22c7ff;border-color:#22c7ff;color:#04121d;font-weight:700}
  .pslIz{outline:2px solid var(--ptk,#22c7ff)!important;outline-offset:3px;border-radius:12px}
  #pslG{position:fixed;left:10px;bottom:10px;z-index:45;font-size:12px;padding:6px 11px;border-radius:9px;border:1px solid var(--line);background:var(--chip);color:var(--ink);cursor:pointer}`; document.head.appendChild(st);
  const b = document.createElement("button"); b.id = "psl"; b.type = "button"; b.setAttribute("aria-label","Pusula, yol arkadaşın: yorumlarını aç");
  b.innerHTML = `<svg viewBox="0 0 64 72" aria-hidden="true"><g class="a1"><rect x="19" y="57" width="10" height="9" rx="4.5" fill="#d98a2b"/></g><g class="a2"><rect x="35" y="57" width="10" height="9" rx="4.5" fill="#d98a2b"/></g>
    <g class="gv"><g class="ig"><path d="M32 -3L37 13L32 10.500L27 13Z" fill="var(--ptk,#22c7ff)"/><circle cx="32" cy="13" r="3" fill="#fff3d6"/></g>
    <rect x="9" y="14" width="46" height="46" rx="20" fill="#f3b04c"/><rect x="9" y="14" width="46" height="46" rx="20" fill="none" stroke="#b96f1c" stroke-width="2"/><rect x="15" y="21" width="34" height="27" rx="12" fill="#101a2b"/>
    <g class="gz"><ellipse cx="25.500" cy="32" rx="3.200" ry="4.200" fill="#eafcff"/><ellipse cx="38.500" cy="32" rx="3.200" ry="4.200" fill="#eafcff"/></g><path class="az" transform="translate(32 34)" d="M-6 7Q0 10 6 7" fill="none" stroke="#eafcff" stroke-width="2.200" stroke-linecap="round"/>
    <path d="M13 51Q32 60 51 51L49 56Q32 64 15 56Z" fill="#2a6fdb"/><path d="M44 55L50 66L43 64L40 57Z" fill="#1f56ad"/></g></svg>`;
  const k = document.createElement("div"); k.id = "pslB"; k.setAttribute("role","status"); document.body.append(b, k); PSL.no = b; PSL.b = k;
  b.onclick = () => PSL.panel ? pslKapat() : pslPanel(); addEventListener("resize", ()=>{ pslYer(PSL.x, null, 0); });
  pslYer(Math.min(24, innerWidth-70), null, 0); pslRuh("notr");
}
function pslRuh(ton){ const r = PSL_TON[ton] || PSL_TON.notr; [PSL.no, PSL.b, document.documentElement].forEach(e=>e.style.setProperty("--ptk", r[0])); PSL.no.querySelector(".ig").style.transform = `rotate(${r[1]}deg)`; PSL.no.querySelector(".az").setAttribute("d", r[2]);
  PSL.no.classList.remove("konus","sevin"); void PSL.no.offsetWidth; PSL.no.classList.add(ton === "iyi" ? "sevin" : "konus"); }
function pslYer(x, y, sn){ const taban = innerHeight - 74 - (innerWidth < 560 ? 44 : 6); x = Math.max(6, Math.min(innerWidth - 66, x)); y = y == null ? taban : Math.max(60, Math.min(taban, y));
  const m = Math.hypot(x-PSL.x, y-(PSL.y ?? y)), s = sn ?? Math.min(6, Math.max(.6, m/110)); PSL.x = x; PSL.y = y; PSL.no.style.transitionDuration = s+"s"; PSL.no.style.transform = `translate(${Math.round(x)}px,${Math.round(y)}px)`;
  clearTimeout(PSL.yt); PSL.no.classList.toggle("yuru", m > 8 && s > 0); PSL.yt = setTimeout(()=>{ PSL.no.classList.remove("yuru"); }, s*1000); pslBalonYer(); }
function pslBalonYer(){ const w = PSL.b.offsetWidth || 300, h = PSL.b.offsetHeight || 80, x = Math.max(10, Math.min(innerWidth - w - 10, PSL.x + 29 - w/2)), ust = PSL.y - h - 6; PSL.b.style.left = x+"px"; PSL.b.style.top = (ust > 50 ? ust : Math.min(innerHeight - h - 8, PSL.y + 72))+"px"; }
function pslGit(sec){       // söylediği şey ekranda görünüyorsa yanına yürür ve gösterir; görünmüyorsa sayfayı kaydırmaz
  if (PSL.isaret){ PSL.isaret.classList.remove("pslIz"); PSL.isaret = null; }
  const e = sec && document.querySelector(sec), r = e && e.getBoundingClientRect(); if (!r || r.width < 40 || r.bottom < 90 || r.top > innerHeight - 90 || innerWidth < 700) return pslYer(PSL.x, null);
  const sag = r.right + 70 < innerWidth; pslYer(sag ? r.right + 4 : r.left - 62 > 6 ? r.left - 62 : r.right - 62, Math.min(innerHeight - 80, Math.max(r.top + 6, 170)));
  e.classList.add("pslIz"); PSL.isaret = e; setTimeout(()=>{ e.classList.remove("pslIz"); }, 6000);
}
function pslBalon(m, ton){ pslRuh(ton); PSL.panel = false; PSL.b.innerHTML = `<button class="kp" aria-label="Kapat">✕</button><span class="mt">${m}</span>`; PSL.b.querySelector(".kp").onclick = pslKapat; PSL.b.classList.add("ac"); pslBalonYer(); }
function pslKapat(){ PSL.panel = false; PSL.an = null; PSL.b.classList.remove("ac"); if (PSL.isaret){ PSL.isaret.classList.remove("pslIz"); PSL.isaret = null; } }
function pslPanel(){
  const h = pslHaf(), D = pslDurum(); PSL.panel = true; PSL.an = null; PSL.acikT = Infinity;
  const oz = D.top > 0 ? `${pslTL(D.top)}${D.gk != null ? ` · bugün ${pslIm(D.gk)}` : ""}${D.acik != null ? ` · planın ${fmt(Math.abs(D.acik),1)} gün ${D.acik>0?"gerisinde":"önünde"}` : ""}` : "Henüz portföy bilgisi gelmedi.";
  PSL.b.innerHTML = `<button class="kp" aria-label="Kapat">✕</button><b>🧭 Pusula</b><div class="sub" style="font-size:12px;margin-top:2px">${oz}</div>
    <div class="dm"><button id="pslY">Başka ne dersin?</button><button id="pslM" class="ghost">${h.mod==="sakin"?"Normal konuş":"Daha az konuş"}</button><button id="pslS" class="ghost">Gizle</button></div>
    <div class="gc">${h.log.slice(0,12).map(q=>`<div><span class="sub">${new Date(q.t+3*36e5).toISOString().slice(11,16)}</span> <span style="color:${(PSL_TON[q.ton]||PSL_TON.notr)[0]}">●</span> ${q.m}</div>`).join("") || `<div class="sub">Birazdan ilk yorumumu yapacağım.</div>`}</div>
    <div class="sub" style="font-size:11px;margin-top:6px">Sayılar sitenin verisinden gelir; yatırım tavsiyesi değildir, karar senin.</div>`;
  PSL.b.querySelector(".kp").onclick = pslKapat; PSL.b.classList.add("ac"); pslBalonYer();
  PSL.b.querySelector("#pslY").onclick = ()=>{ if (!pslSoyle(true)) pslBalon("Şu an ekleyecek yeni bir şeyim yok. Değişiklik olunca haber veririm.", "notr"), PSL.acikT = Date.now()+8000; };
  PSL.b.querySelector("#pslM").onclick = ()=>{ const q = pslHaf(); q.mod = q.mod === "sakin" ? "normal" : "sakin"; pslYaz(q); pslPanel(); };
  PSL.b.querySelector("#pslS").onclick = ()=>{ const q = pslHaf(); q.mod = "gizli"; pslYaz(q); pslKapat(); pslGizle(); };
}
function pslGizle(){ PSL.no.style.display = "none"; if ($("pslG")) return; const g = document.createElement("button"); g.id = "pslG"; g.className = "ghost"; g.textContent = "🧭 Pusula"; g.onclick = ()=>{ const q = pslHaf(); q.mod = "normal"; pslYaz(q); g.remove(); PSL.no.style.display = ""; pslPanel(); }; document.body.appendChild(g); }

// ---- 2 saniyede bir: açık yorumdaki sayıları tazele, günün tepesini ve dünkü açığı hatırla, sırası gelince konuş
function pslTik(){
  try {
    if (document.hidden) return; const hazir = typeof DATA !== "undefined" && DATA && typeof SV !== "undefined" && SV && SV.canli && isOwner();
    if (!hazir){ if (PSL.no) PSL.no.style.display = "none", pslKapat(); return; }
    let h = pslHaf(); if (!PSL.no){ pslKur(); PSL.son = Date.now() - 1e9; PSL.ilk = Date.now() + 3500; }
    if (h.mod === "gizli") return pslGizle(); PSL.no.style.display = "";
    const D = pslDurum(), t = Date.now(), g = h.gun;
    if (g.gun !== D.bugun){ h.gun = {gun:D.bugun, tp2:Math.max(0, D.gk||0), dunAcik:g.sonAcik ?? null, sonAcik:D.acik}; pslYaz(h); }
    else if ((D.gk||0) > (g.tp2||0) || Math.abs((g.sonAcik??99) - (D.acik??99)) > .05){ g.tp2 = Math.max(g.tp2||0, D.gk||0); g.sonAcik = D.acik; pslYaz(h); }
    if (PSL.panel) return;
    const L = pslYorumlar(D);
    if (PSL.an){ const y = L.find(q=>q.k === PSL.an.k), e = PSL.b.querySelector(".mt"); if (y && e && y.m[PSL.an.v] && e.innerHTML !== y.m[PSL.an.v]) e.innerHTML = y.m[PSL.an.v]; }
    if (t > PSL.acikT && PSL.b.classList.contains("ac")) pslKapat();
    if (t < PSL.ilk || PSL.b.classList.contains("ac")) return;
    const ara = (D.seans ? 75e3 : 200e3) * (h.mod === "sakin" ? 5 : 1), acil = L.some(y=>y.o >= 90 && (!h.g[y.k] || (t - h.g[y.k].t)/6e4 >= y.ara));
    if ((t - PSL.son > ara || (acil && t - PSL.son > 8000)) && pslSoyle()) return;
    if (Math.random() < .09) pslYer(6 + Math.random()*(innerWidth - 76), null);      // boşta gezinir
  } catch(e){ if (!PSL.uyar){ PSL.uyar = 1; console.warn("Pusula:", e); } }
}
setInterval(pslTik, 2000);
