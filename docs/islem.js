// 📒 İşlem günlüğü: tek adres. Sol üstte sadece BUGÜN akar; İşlemlerim'de grafikler + bütün geçmiş. Veri: SV.alarm.islemler (hesaba özel).
"use strict";
const ISL = {acik:null, ak:{}};
const islTL = v => `${v>=0?"+":"−"}${fmt(Math.abs(v),0)}`, islGun = g => g ? g.slice(8)+"."+g.slice(5,7) : "";
(()=>{ const st = document.createElement("style"); st.textContent = `
.isl{--n:#22c7ff;position:relative;border:1px solid #1c3046;border-radius:12px;background:linear-gradient(180deg,#0a1420,#070d16);overflow:hidden;margin-top:8px}
.isl .ibas{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:7px 10px;font-size:11px;letter-spacing:.06em;color:#8aa0b8;border-bottom:1px solid #16263a} .isl .ibas b{color:#e6edf6} .isl .ibas i{display:inline-block;width:7px;height:7px;border-radius:50%;background:#19e68c;margin-right:6px;animation:islN 1.8s infinite}
@keyframes islN{50%{opacity:.25}}
.isl .akis{overflow-y:auto;scrollbar-width:thin;scrollbar-color:#23405e transparent;overscroll-behavior:contain;position:relative}
.isl .st{display:grid;grid-template-columns:38px 14px 1fr auto;gap:0 7px;padding:7px 10px;font-size:12.5px;align-items:start;position:relative} .isl .st:hover{background:#0f1d2e}
.isl .st .sa{font-variant-numeric:tabular-nums;color:#6b8199;font-size:11px;padding-top:2px} .isl .st .no{position:relative;align-self:stretch} .isl .st .no:before{content:"";position:absolute;left:6px;top:-7px;bottom:-7px;width:1px;background:#1c3046}
.isl .st .no:after{content:"";position:absolute;left:2px;top:5px;width:9px;height:9px;border-radius:50%;background:var(--n);box-shadow:0 0 8px var(--n)} .isl .st .et{font-size:10px;font-weight:800;letter-spacing:.05em;color:var(--n);border:1px solid var(--n);border-radius:5px;padding:0 5px;margin-right:6px}
.isl .st .al{color:#8aa0b8;font-size:11.5px;margin-top:1px} .isl .st .tl{text-align:right;font-weight:800;font-variant-numeric:tabular-nums;white-space:nowrap} .isl .st .tl small{display:block;font-weight:600;font-size:11px}
.isl .gb{position:sticky;top:0;z-index:2;display:flex;justify-content:space-between;padding:4px 10px;font-size:11px;font-weight:700;color:#8aa0b8;background:#0d1a2a;border-bottom:1px solid #16263a}
.islG{display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:8px} .islG>div{border:1px solid #1c3046;border-radius:12px;background:#0a1420;padding:9px 10px;min-width:0} .islG h5{margin:0 0 5px;font-size:11px;font-weight:600;color:#8aa0b8}
.islC{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px} #hold .islC button{background:#0d1a2a;border:1px solid #1c3046;color:#c9d6e5;border-radius:999px;font-size:12px;padding:5px 10px} #hold .islC button b{font-size:13px} #hold .islC button.on{border-color:#22c7ff;box-shadow:0 0 0 1px #22c7ff55}
.islD{font-size:12.5px;line-height:1.45;margin-top:7px;padding:8px 10px;border-left:3px solid #22c7ff;background:#0a1420;border-radius:0 10px 10px 0}
.haf{display:flex;gap:5px;align-items:flex-end;height:62px;margin-top:6px} .haf>div{flex:1;text-align:center;font-size:10px;color:#8aa0b8;min-width:0} .haf .k{height:36px;display:flex;flex-direction:column;justify-content:flex-end} .haf .k i{display:block;border-radius:4px 4px 0 0;min-height:2px}`; document.head.appendChild(st); })();

// ---- akan liste: yavaşça kayar; üstüne gelince / dokununca durur, sayfa yenilenince kaldığı yerden sürer
function islAkis(id, baslik, sag, satir, h, bos){
  setTimeout(()=>islBagla(id), 0);
  return `<div class="isl"><div class="ibas"><span><i></i>${baslik}</span><span>${sag||""}</span></div><div class="akis" data-akis="${id}" tabindex="0" style="max-height:${h}px">${satir || `<div class="sub" style="padding:12px 10px;font-size:12.5px">${bos}</div>`}</div></div>`;
}
function islBagla(id){ const e = document.querySelector(`[data-akis="${id}"]`); if (!e || e.__b) return; e.__b = 1; const A = ISL.ak[id] = ISL.ak[id] || {y:0, dur:0, bek:Date.now()+2500}; e.scrollTop = A.y;
  const dur = sn => { A.dur = Date.now() + sn*1000; }; ["wheel","touchstart","touchmove","pointerdown","keydown","focus"].forEach(q=>e.addEventListener(q, ()=>dur(6), {passive:true}));
  e.addEventListener("pointermove", ()=>dur(2), {passive:true}); e.addEventListener("scroll", ()=>{ if (Date.now() < A.dur) A.y = e.scrollTop; }, {passive:true}); }
if (!matchMedia("(prefers-reduced-motion:reduce)").matches) setInterval(()=>{ if (document.hidden) return; const t = Date.now();
  document.querySelectorAll("[data-akis]").forEach(e=>{ const A = ISL.ak[e.dataset.akis]; if (!A || t < A.dur || t < A.bek) return; const son = e.scrollHeight - e.clientHeight; if (son < 6) return;
    if (A.geri){ A.y = Math.max(0, A.y - Math.max(4, A.y*.12)); if (A.y <= 0){ A.geri = 0; A.bek = t + 3500; } } else { A.y += .55; if (A.y >= son){ A.y = son; A.geri = 1; A.bek = t + 3000; } }
    e.scrollTop = A.y; }); }, 45);

const islSatir = (sa, et, renk, ust, alt, sag) => `<div class="st" style="--n:${renk}"><span class="sa">${sa||"–"}</span><span class="no"></span><div><div><span class="et">${et}</span>${ust}</div><div class="al">${alt}</div></div><div class="tl">${sag||""}</div></div>`;
const islKar = (v, n) => v == null && n == null ? "" : `<span class="${(v ?? n)>=0?"up":"down"}">${v!=null?islTL(v)+" TL":""}<small>${pct(n,1)}</small></span>`;
function islListe(){ const A = (SV && SV.alarm && SV.alarm.veri) || {}; return {T:A.islemler||[], H:A.hisseler||[], cv:(SV && SV.canli && SV.canli.veri) || {}}; }
const islTutar = t => t.lot && t.alis ? t.lot*(t.satis-t.alis) : null;

// ---- sol üst: sadece bugün
function bugunAkis(){
  const {T, H, cv} = islListe(), g = todayTR(), O = [], al = {};
  T.filter(t=>t.alis_tarih===g).forEach(t=>{ const k = t.sym+t.alis+(t.alis_saat||""); (al[k] = al[k] || {s:t.sym, p:t.alis, sa:t.alis_saat, lot:0}).lot += t.lot||0; });
  H.filter(h=>h.date===g).forEach(h=>{ const k = h.sym+h.cost+(h.saat||""); (al[k] = al[k] || {s:h.sym, p:h.cost, sa:h.saat, lot:0}).lot += h.lot||0; });
  Object.values(al).forEach(z=>O.push([z.sa||"", 0, islSatir(z.sa, "AL", "#22c7ff", `<b>${esc(z.s)}</b>`, `${z.lot?fmt(z.lot,0)+" lot · ":""}${fmt(z.p)}`)]));
  let kz = 0, n = 0; T.filter(t=>t.satis_tarih===g).forEach(t=>{ const v = islTutar(t); kz += v||0; n++; O.push([t.satis_saat||"", 1, islSatir(t.satis_saat, "SAT", t.net>=0?"#19e68c":"#ff4d6a", `<b>${esc(t.sym)}</b>`, `${t.lot?fmt(t.lot,0)+" lot · ":""}${fmt(t.alis)} → ${fmt(t.satis)}`, islKar(v, t.net))]); });
  O.sort((a,b)=>b[0].localeCompare(a[0]) || b[1]-a[1]);
  const elde = (cv.gun_detay||[]).filter(d=>d[3]).map(d=>islSatir("şimdi", "ELDE", "#ffb547", `<b>${esc(d[0])}</b>`, `${fmt(d[3],0)} lot · ${/bugün aldın/.test(d[2])?"bugün aldın":"dünkü kapanıştan"}`, islKar(d[1], livePrice(d[0]) && d[4] ? (livePrice(d[0])/d[4]-1)*100 : 0)));
  return islAkis("bugun", "BUGÜNKÜ İŞLEMLERİM", n ? `${n} satış · <b class="${kz>=0?"up":"down"}">${islTL(kz)} TL</b>` : `${islGun(g)}`, elde.join("") + O.map(z=>z[2]).join(""), 212, "Bugün henüz işlem yok. Aldığın ve sattığın anda burada akacak.");
}
// ---- bu hafta: toplam + gün gün çubuk (kapanan işlemler)
function haftaCubuk(cv){
  const {T} = islListe(), d = new Date(todayTR()+"T12:00:00"), pzt = new Date(d); pzt.setDate(d.getDate() - (d.getDay()+6)%7);
  const G = [0,1,2,3,4].map(i=>{ const q = new Date(pzt); q.setDate(pzt.getDate()+i); const k = q.toLocaleDateString("en-CA"), X = T.filter(t=>t.satis_tarih===k && islTutar(t)!=null); return {k, ad:["Pzt","Sal","Çar","Per","Cum"][i], v:X.reduce((a,t)=>a+islTutar(t),0), n:X.length}; });
  const mx = Math.max(1, ...G.map(z=>Math.abs(z.v))), bg = todayTR(), kapali = k => typeof HK !== "undefined" && (HK.tatil||[]).includes(k);
  const bos = k => { const y = kapali(k) ? "borsa<br>kapalı" : k < bg ? "satış<br>olmadı" : k === bg ? "henüz<br>satış yok" : ""; return y ? `<div class="sub" style="font-size:10px;line-height:1.2;margin-bottom:4px">${y}</div>` : ""; };      // satışsız gün boş kalmasın
  return `<div style="margin-top:8px;font-size:13px">📅 Bu hafta: <b class="${cv.hafta.kz>=0?"up":"down"}">${islTL(cv.hafta.kz)} TL</b> <span class="sub" style="font-size:11px">kapananlar + elindekiler</span></div>
    <div class="haf">${G.map(z=>`<div title="${islGun(z.k)}: ${z.n?`${z.n} satış`:kapali(z.k)?"borsa kapalı":"satış yok"}">${z.n?`<div class="${z.v>=0?"up":"down"}" style="font-weight:700;white-space:nowrap">${islTL(z.v)}</div>`:""}<div class="k">${z.n?"":bos(z.k)}<i style="height:${z.n?Math.max(3, Math.abs(z.v)/mx*36):2}px;background:${!z.n?"#1c3046":z.v>=0?"#19e68c":"#ff4d6a"}"></i></div>${z.ad}</div>`).join("")}</div>`;
}
// ---- İşlemlerim: grafikler, çıkarımlar, robotla kıyas, bütün geçmiş
function islemlerim(A){
  const ham = ((A && A.islemler) || []), T = ham.slice().reverse(); if (!T.length) return `<div class="sub" style="margin-top:10px;font-size:12px">📒 İşlemlerin burada listelenecek (Sattım/aldım kayıtları).</div>`;
  const sonra = t => { const p = livePrice(t.sym); return p && t.satis ? (p/t.satis-1)*100 : null; }, gun = t => t.alis_tarih && t.satis_tarih ? Math.max(0, Math.round((new Date(t.satis_tarih) - new Date(t.alis_tarih))/864e5)) : null;
  const ort = a => a.length ? a.reduce((x,y)=>x+y,0)/a.length : null, kaz = T.filter(t=>t.net>0), kay = T.filter(t=>t.net<=0), ok = ort(kaz.map(t=>t.net)), ky = ort(kay.map(t=>t.net)), top = T.reduce((x,t)=>x+(islTutar(t)||0),0);
  // birikimli kâr eğrisi
  let b = 0; const E = [0, ...ham.map(t=>b += islTutar(t)||0)], lo = Math.min(...E), hi = Math.max(...E), W = 300, Hh = 74, X = i => i/(E.length-1)*W, Y = v => 5 + (hi-v)/Math.max(1,hi-lo)*(Hh-10), r = top>=0?"#19e68c":"#ff4d6a", yol = E.map((v,i)=>`${i?"L":"M"}${X(i).toFixed(1)} ${Y(v).toFixed(1)}`).join("");
  const egri = `<svg viewBox="0 0 ${W} ${Hh}" preserveAspectRatio="none" style="width:100%;height:74px;display:block" role="img" aria-label="Birikimli kâr: ${islTL(top)} TL"><defs><linearGradient id="islg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="${r}" stop-opacity=".35"/><stop offset="1" stop-color="${r}" stop-opacity="0"/></linearGradient></defs>
    <path d="${yol}L${W} ${Hh}L0 ${Hh}Z" fill="url(#islg)"/><line x1="0" x2="${W}" y1="${Y(0)}" y2="${Y(0)}" stroke="#3a5068" stroke-dasharray="3 4" vector-effect="non-scaling-stroke"/><path d="${yol}" fill="none" stroke="${r}" stroke-width="2" stroke-linejoin="round" vector-effect="non-scaling-stroke"/></svg>`;
  const o = kaz.length/T.length, C = 2*Math.PI*26, mO = Math.max(Math.abs(ok||0), Math.abs(ky||0), .1), cub = (ad, v, c) => `<div style="font-size:11.5px;margin-top:5px;display:flex;justify-content:space-between"><span class="sub">${ad}</span><b style="color:${c}">${v==null?"–":pct(v,1).replace(/<[^>]+>/g,"")}</b></div><div style="height:7px;border-radius:4px;background:#15253a;overflow:hidden"><div style="height:100%;width:${Math.abs(v||0)/mO*100}%;background:${c};border-radius:4px"></div></div>`;
  const mN = Math.max(1, ...ham.map(t=>Math.abs(t.net||0))), son = ham.slice(-30);
  const mum = `<div style="display:flex;gap:2px;height:58px;align-items:center" role="img" aria-label="Son ${son.length} işlemin yüzde sonucu">${son.map(t=>`<div title="${esc(t.sym)} ${fmt(t.net,1)}%" style="flex:1;height:100%;position:relative"><i style="position:absolute;left:0;right:0;border-radius:2px;background:${t.net>=0?"#19e68c":"#ff4d6a"};height:${Math.max(2,Math.abs(t.net)/mN*28)}px;${t.net>=0?"bottom:50%":"top:50%"}"></i></div>`).join("")}</div>`;
  // çıkarımlar: düğmeye dokununca ayrıntı
  const ad = L => L.map(t=>`${esc(t.sym)}${sonra(t)!=null?` ${pct(sonra(t),1)}`:""}`).join(", "), Ç = [], ek = (k, i, n, a, m) => n && Ç.push({k, i, n, a, m});
  const iyi = kay.concat(kaz).filter(t=>(sonra(t)||0) <= -5), erk = kaz.filter(t=>(sonra(t)||0) >= 5), tut = T.filter(t=>t.satis_durum==="tut"), alma = T.filter(t=>t.alis_durum==="alma"), buy = kay.filter(t=>t.net <= -7), gK = ort(kaz.map(gun).filter(v=>v!=null)), gY = ort(kay.map(gun).filter(v=>v!=null));
  ek("iyi", "✅", iyi.length, "doğru satış", `Sattıktan sonra %5'ten fazla düşenler: ${ad(iyi)}.`);
  ek("erk", "⏩", erk.length, "erken satış", `Kârla sattın ama %5'ten fazla yükselmeye devam etti: ${ad(erk)}. Bir dahakine yarısını satıp kalanı izleyen stopla tutmayı dene.`);
  ek("tut", "✋", tut.length, "TUT derken satış", `Sistem TUT diyordu, sen sattın. Sonrası: ${ad(tut)}. Ortalama ${pct(ort(tut.map(sonra).filter(v=>v!=null)),1)}${(ort(tut.map(sonra).filter(v=>v!=null))||0) < 0 ? ": şimdiye kadar satman daha iyi olmuş." : ": tutmak daha iyi olurdu."}`);
  ek("alma", "🚫", alma.length, "uyarıya rağmen alım", `Sistem "almazdım" derken aldıkların: ${alma.map(t=>`${esc(t.sym)} ${pct(t.net,1)}`).join(", ")}. Ortalama ${pct(ort(alma.map(t=>t.net)),1)}.`);
  ek("buy", "🔻", buy.length, "büyük kayıp", `%7'den fazla kaybettirenler: ${buy.map(t=>`${esc(t.sym)} ${pct(t.net,1)}`).join(", ")}. Stopa ilk dokunuşta çıkmak bunları küçültür.`);
  if (gK!=null && gY!=null && gY > gK + .3) ek("sur", "⏳", fmt(gY,1), "gün zararda bekleme", `Kaybedenleri ortalama ${fmt(gY,1)} gün, kazananları ${fmt(gK,1)} gün tutuyorsun. Tersi daha iyi.`);
  const sec = Ç.find(z=>z.k===ISL.acik);
  // robotla kıyas (son 7 gün)
  const sn = new Date(Date.now()-7*864e5).toISOString().slice(0,10), oz = a => a.length ? {n:a.length, o:ort(a)} : null, B = oz(ham.filter(t=>(t.satis_tarih||"")>=sn).map(t=>t.net)), R = oz(((typeof SR !== "undefined" && SR && SR.son_islemler)||[]).filter(t=>(t.c||"")>=sn).map(t=>t.net));
  const HK_ = ((SV && SV.canli && SV.canli.veri)||{}).hedef_karne, AY = (((SV && SV.canli && SV.canli.veri)||{}).aylik_kayit||[]).slice().reverse();
  // bütün işlemler, gün gün
  const G = {}; T.slice(0,80).forEach((t,i)=>{ (G[t.satis_tarih||"?"] = G[t.satis_tarih||"?"] || []).push([t,i]); });
  const dur = d => ({tut:"TUT", dikkat:"DİKKAT", cik:"ÇIK", kar:"KÂR AL", al:"alırdım", alma:"almazdım", kararsiz:"kararsız"})[d] || "–";
  const liste = Object.entries(G).map(([g, L])=>{ const s = L.reduce((x,[t])=>x+(islTutar(t)||0),0); return `<div class="gb"><span>${g===todayTR()?"BUGÜN":esc(islGun(g))}</span><span class="${s>=0?"up":"down"}">${islTL(s)} TL</span></div>` + L.map(([t,i])=>{ const so = sonra(t), q = gun(t);
    return islSatir(t.satis_saat, "SAT", t.net>=0?"#19e68c":"#ff4d6a", `<b>${esc(t.sym)}</b>${t.nasil==="yarısı"?` <span class="sub">yarısı</span>`:""}`, `${t.lot?fmt(t.lot,0)+" lot · ":""}${fmt(t.alis)} → ${fmt(t.satis)}<br>alış ${esc(islGun(t.alis_tarih))}${t.alis_saat?" "+esc(t.alis_saat):""}${q!=null?` · ${q} gün`:""}<br>sistem: ${dur(t.alis_durum)} / ${dur(t.satis_durum)}${so!=null?` · sonra ${pct(so,1)}`:""}${T.findIndex(z=>z.sym===t.sym)===i && i<5?` · <a href="https://t.me/BistIstanbulSinyal_bot?start=satgeri_${esc(t.sym)}_${Math.round(t.satis*100)}" target="_blank" onclick="return confirm('${esc(t.sym)} satış kaydı silinip hisse eski haliyle elindekilere dönecek. Bu satış yanlış mı yazıldı?')" class="sub">↩️ geri al</a>`:""}`, islKar(islTutar(t), t.net)); }).join(""); }).join("");
  setTimeout(()=>document.querySelectorAll(".islC [data-isl]").forEach(e=>{ e.onclick = ()=>{ ISL.acik = ISL.acik===e.dataset.isl ? null : e.dataset.isl; if (typeof renderHold === "function") renderHold(); }; }), 0);
  return `<div style="margin-top:14px"><div class="row2"><h3 style="margin:0">📒 İşlemlerim</h3><span class="sub" style="font-size:12px">${T.length} işlem · <b class="${top>=0?"up":"down"}">${islTL(top)} TL</b></span></div>
    <div class="islG"><div style="grid-column:1/-1"><h5>TOPLAM KÂR / ZARAR, İŞLEM İŞLEM</h5>${egri}</div>
      <div><h5>KAZANAN İŞLEM</h5><div style="display:flex;align-items:center;gap:9px"><svg width="62" height="62" viewBox="0 0 62 62" aria-hidden="true"><circle cx="31" cy="31" r="26" fill="none" stroke="#ff4d6a" stroke-opacity=".5" stroke-width="7"/><circle cx="31" cy="31" r="26" fill="none" stroke="#19e68c" stroke-width="7" stroke-dasharray="${C*o} ${C}" transform="rotate(-90 31 31)"/><text x="31" y="35" text-anchor="middle" fill="#e6edf6" font-size="13" font-weight="800">%${fmt(o*100,0)}</text></svg><div style="font-size:12.5px"><b class="up">${kaz.length}</b> kârlı<br><b class="down">${kay.length}</b> zararlı</div></div></div>
      <div><h5>ORTALAMA SONUÇ</h5>${cub("kazanç", ok, "#19e68c")}${cub("kayıp", ky, "#ff4d6a")}</div>
      <div style="grid-column:1/-1"><h5>SON ${son.length} İŞLEM (%)</h5>${mum}</div></div>
    ${Ç.length?`<div class="islC">${Ç.map(z=>`<button type="button" data-isl="${z.k}" class="${z.k===ISL.acik?"on":""}" aria-expanded="${z.k===ISL.acik}">${z.i} <b>${z.n}</b> ${z.a}</button>`).join("")}</div>`:""}${sec?`<div class="islD">${sec.m}</div>`:""}
    ${B&&R?`<div class="sub" style="font-size:12px;margin-top:8px">🤖 Son 7 gün: sen işlem başına ${pct(B.o,1)} (${B.n}), site robotu ${pct(R.o,1)} (${R.n}). ${B.o>=R.o?"Öndesin.":"Robot önde."}</div>`:""}
    ${HK_&&HK_.n?`<div class="sub" style="font-size:12px;margin-top:4px">📅 Hedef tarihleri: ${HK_.olculen?`günü dolan ${HK_.olculen} tahminden ${HK_.vaktinde} tanesi zamanında, ${HK_.gec} tanesi geç geldi`:`${HK_.n} tahmin kayıtta, günü dolan henüz yok`}</div>`:""}
    ${AY.length?`<details style="margin-top:6px"><summary class="sub" style="font-size:12px">🗓 Aylık raporlar (${AY.length})</summary>${AY.map(a=>`<div style="font-size:12px;margin-top:4px"><b>${esc(a.ay.slice(5)+"."+a.ay.slice(0,4))}</b> · <b class="${a.tl>=0?"up":"down"}">${islTL(a.tl)} TL</b> · ${a.kazanan}/${a.islem} kârlı${a.hedef&&a.hedef.olculen?` · hedef tarihi ${a.hedef.vaktinde}/${a.hedef.olculen} zamanında`:""}</div>`).join("")}</details>`:""}
    ${islAkis("hepsi", "BÜTÜN İŞLEMLER", `${Math.min(80,T.length)} kayıt`, liste, 330, "")}</div>`;
}
// 📅 hedefe tahmini tarih yazısı
function hedefTarihi(T){ if (!T) return ""; if (T.durum === "geldi") return " · 📅 hedef geldi ✓"; const g = q => islGun(q);
  return ` · 📅 <span title="Hissenin günlük hareket hızından hesaplanır; %50 ihtimalle bu tarihe kadar gelir. Momentum: ${esc(T.hiz||"–")} (testte tahmini iyileştirmediği için hesaba girmiyor).">${T.gun?`tahmini <b>${g(T.gun)}</b>${T.erken?` (erken ${g(T.erken)})`:""}`:"yakın değil"}, 20 iş gününde %${T.iht20}</span>${T.ilk && T.gun && T.ilk !== T.gun ? ` · ilk tahmin ${g(T.ilk)}` : ""}`; }
