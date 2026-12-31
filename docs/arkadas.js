// 👥 Arkadaş hesapları: kendi portföyü + ilk girişte tanıtım turu. Site sahibinin hesabında bunların hiçbiri çalışmaz.
// Veri sadece o hesabın kendi kaydındadır (tarayıcı + buluttaki kendi satırı); başka kullanıcı okuyamaz.
let ARK = {h:[], s:[], tur:false, hd:null}, ARK_F = null, ARK_SAT = null, ARK_H = false;
const arkK = () => "bist_ark_v1:" + USER;
function arkYukle(){
  ARK = {h:[], s:[], tur:false, hd:null}; ARK_F = ARK_SAT = null; ARK_H = false;
  try { const v = JSON.parse(localStorage.getItem(arkK())||"null"); if (v) arkAl(v, true); } catch(_){}
  // aynı cihazda önce başka hesap açıldıysa onun izleme listesi, hedefi ve notları bu hesaba görünmesin
  try { if (localStorage.getItem("bist_son_u") !== USER) Object.keys(localStorage).filter(k=>k.startsWith("bist_") && !k.includes(":") && !["bist_session","bist_tok","bist_users_v1"].includes(k)).forEach(k=>localStorage.removeItem(k)); localStorage.setItem("bist_son_u", USER); } catch(_){}
  if (typeof IZLE !== "undefined"){ IZLE = []; CLL = null; }
}
function arkAl(v, yerel){ ARK = {h:Array.isArray(v.h)?v.h:[], s:Array.isArray(v.s)?v.s:[], tur:!!v.tur || (!yerel && ARK.tur), hd:v.hd && v.hd.hedef > 0 && v.hd.bas > 0 ? v.hd : null}; }
function arkYaz(){ try { localStorage.setItem(arkK(), JSON.stringify(ARK)); } catch(_){} syncDirty(); }
const arkTL = v => `${v>=0?"+":"−"}${fmt(Math.abs(v),0)} TL`;
const arkSayi = t => { t = String(t||"").trim().replace(/\s/g,""); const v = t.includes(",") ? nz(t.replace(/\./g,"").replace(",",".")) : +t; return v > 0 && isFinite(v) ? Math.round(v*1e4)/1e4 : 0; };
const arkLot = t => { t = String(t||"").trim().replace(/[\s.]/g,""); return /^\d{1,9}$/.test(t) ? +t : 0; };
// her hisse için sitenin aynı TUT / ÇIK kuralları (holdVerdict), bu hissenin maliyetiyle
function arkDurum(x){
  const base = DATA.stocks.find(z=>z.s===x.sym); if (!base) return null;
  const g = GI && DATA.referans_gun < GI.gun ? (GI.hisseler||{})[x.sym] : null, s = g ? Object.assign({}, base, {p:g.c, d1:g.chg}) : base;
  const c = {sym:x.sym, cost:x.cost, stop:null, date:x.date, plan:x.plan||null, peak:x.peak||null, maxStop:x.maxStop||null};
  let d = false; if (!c.plan){ c.plan = x.plan = withCtx(c, ()=>makePlan(base)); d = !!c.plan; }
  const v = withCtx(c, ()=>holdVerdict(s));
  if (v.peak && v.peak !== x.peak){ x.peak = v.peak; d = true; } if (v.stop && v.stop > (x.maxStop||0)){ x.maxStop = v.stop; d = true; }
  return {p:s.p, d1:s.d1, v, d};
}
// ---- 🏁 arkadaşın kendi hedefi: başlangıç parası + hedef + son gün. Şu anki para = başlangıç + o günden beri kâr/zarar (satılan ve elindeki)
function arkKz(){ return ARK.s.reduce((a,t)=>a+(t.satis-t.alis)*t.lot,0) + ARK.h.reduce((a,x)=>{ const p = livePrice(x.sym); return a + (p ? (p-x.cost)*x.lot : 0); },0); }
function arkHedef(){
  const H = ARK.hd, inp = "width:100%;box-sizing:border-box;margin-top:2px", kutu = "padding:12px;margin:8px 0;border-radius:12px;background:#0d1622;border:1px solid #1f2d3d";
  if (ARK_H){ const v = H ? Math.round(H.bas + arkKz() - H.kz0) : Math.round(ARK.h.reduce((a,x)=>a+(livePrice(x.sym)||x.cost)*x.lot,0)), d = new Date(todayTR()+"T12:00:00"); d.setMonth(d.getMonth()+6);
    return `<div id="arkHF" style="${kutu};border-color:#22c7ff66"><b>🏁 Hedefini yaz</b><div style="display:grid;gap:8px;margin-top:6px;font-size:12px"><label>Şu an toplam paran (hisse + nakit, TL)<input id="ahB" inputmode="numeric" value="${v>0?fmt(v,0):""}" placeholder="ör. 20.000" style="${inp}"></label>
      <label>Hedefin (TL)<input id="ahH" inputmode="numeric" value="${H?fmt(H.hedef,0):""}" placeholder="ör. 30.000" style="${inp}"></label><label>Ne zamana kadar?<input id="ahT" type="date" min="${todayTR()}" value="${esc(H?H.son:d.toISOString().slice(0,10))}" style="${inp}"></label></div>
      <div class="ahU" style="color:#ff4d6a;font-size:12px;min-height:16px;margin-top:4px"></div><div style="display:flex;gap:6px"><button id="ahOk" style="flex:1">Kaydet</button>${H?`<button class="ghost" id="ahS">Hedefi sil</button>`:""}<button class="ghost" id="ahX">Vazgeç</button></div></div>`; }
  if (!H) return `<button class="ghost" id="ahE" style="width:100%;margin:8px 0;padding:10px">🏁 Hedefini yaz, takip et</button>`;
  const para = Math.max(0, H.bas + arkKz() - H.kz0), bg = todayTR(), oran = Math.max(0, Math.min(100, (para-H.bas)/(H.hedef-H.bas)*100)), G = isGunler(H.basT, H.son), N = Math.max(1, G.length), gecen = G.filter(k=>k<=bg).length, kalan = N - gecen;
  const r = Math.pow(H.hedef/H.bas, 1/N) - 1, plan = H.bas*Math.pow(1+r, Math.min(N, gecen)), bitti = para >= H.hedef, gerek = kalan > 0 && para > 0 ? (Math.pow(H.hedef/para, 1/kalan)-1)*100 : null, il = para > 0 ? Math.log(para/H.bas)/Math.log(1+r) : 0;
  const kut = N <= 45 ? `<div class="ahK" style="display:flex;flex-wrap:wrap;gap:4px;margin-top:8px">${G.map((k,i)=>{ const d = Math.round(Math.max(0, Math.min(1, il-i))*100); return `<div title="${k.slice(8)}.${k.slice(5,7)}: %${d} doldu" style="width:20px;height:20px;border-radius:5px;border:1.5px solid ${d===100?"#19e68c":k===bg?"#4ad9ff":k<bg?"#ffb547":"#25384d"};background:linear-gradient(0deg,#19e68c55 ${d}%,transparent ${d}%);font-size:11px;line-height:17px;text-align:center;color:#19e68c">${d===100?"✓":""}</div>`; }).join("")}</div>` : "";
  return `<div id="arkHK" style="${kutu}"><div style="display:flex;justify-content:space-between;gap:6px"><b>🏁 Hedefim</b><a href="#" id="ahE" class="sub" style="font-size:12px">Değiştir</a></div>
    <div style="margin-top:4px"><b style="font-size:20px">${fmt(para,0)}</b> <span class="sub">/ ${fmt(H.hedef,0)} TL</span></div>
    <div role="progressbar" aria-valuenow="${Math.round(oran)}" aria-valuemin="0" aria-valuemax="100" aria-label="Hedefe ilerleme" style="height:9px;border-radius:6px;background:#1b2838;margin:7px 0 5px;overflow:hidden"><div class="ahC" style="height:100%;width:${oran.toFixed(1)}%;background:linear-gradient(90deg,#22c7ff,#19e68c)"></div></div>
    <div class="sub" style="font-size:12px">${bitti?`🎉 <b class="up">Hedefine ulaştın!</b> Yenisini yazabilirsin.`:`Yolun %${fmt(oran,0)}'i · kalan <b>${fmt(H.hedef-para,0)} TL</b> · son gün ${H.son.split("-").reverse().join(".")}<br>${gecen?`Bugüne kadar olması gereken: ${fmt(plan,0)} TL (${para>=plan?`<b class="up">öndesin</b>`:`<b class="down">${fmt(plan-para,0)} TL geridesin</b>`})<br>`:""}${kalan>0?`Kalan ${kalan} iş gününde günde ortalama <b>%${fmt(gerek,2)}</b> gerekiyor.`:"Süre doldu; yeni bir tarih yazabilirsin."}`}</div>
    ${!bitti && gerek > .5 ? `<div style="font-size:12px;color:#ffb547;margin-top:4px">⚠️ Günde %${fmt(gerek,1)} çok yüksek bir hız. Yetişmek için risk büyütme; tarihi uzatmak daha güvenli.</div>` : ""}${bitti?"":kut}${tavanKutu(H.bas, para, H.hedef)}</div>`;
}
function arkHedefBag(el){
  const Q = s => el.querySelector(s); if (Q("#ahE")) Q("#ahE").onclick = e=>{ e.preventDefault(); ARK_H = true; ARK_F = ARK_SAT = null; arkCizZ(); };
  if (Q("#ahX")) Q("#ahX").onclick = ()=>{ ARK_H = false; arkCizZ(); };
  if (Q("#ahS")) Q("#ahS").onclick = ()=>{ ARK.hd = null; ARK_H = false; arkYaz(); arkCizZ(); };
  if (Q("#ahOk")) Q("#ahOk").onclick = ()=>{ const b = arkLot(Q("#ahB").value), h = arkLot(Q("#ahH").value), t = Q("#ahT").value, U = m => { Q(".ahU").textContent = m; };
    if (!b) return U("Şu anki paranı tam sayı yaz, ör. 20.000."); if (!h) return U("Hedefini tam sayı yaz, ör. 30.000."); if (h <= b) return U("Hedefin şu anki parandan büyük olmalı."); if (!t || !isGunler(todayTR(), t).length) return U("İleri bir tarih seç.");
    ARK.hd = {bas:b, hedef:h, basT:todayTR(), son:t, kz0:Math.round(arkKz()*100)/100}; ARK_H = false; arkYaz(); arkCizZ(); };
}
function arkCiz(){
  const el = $("hold"); if (!el || !DATA) return;
  if (el.querySelector("#arkF,#arkHF,#arkSf") && el.contains(document.activeElement) && document.activeElement.tagName === "INPUT") return;      // yazarken yenileme silmesin
  let top = 0, mal = 0, d = false;
  const lab = {tut:["✅ TUT","#19e68c"], dikkat:["⚠️ DİKKAT","#ffb547"], kar:["💰 KÂR AL","#ffb547"], degistir:["🚨 ÇIK","#ff4d6a"], cik:["🚨 ÇIK","#ff4d6a"]};
  const kart = ARK.h.map((x,i)=>{
    const D = arkDurum(x), p = D ? D.p : null, kz = p ? (p-x.cost)*x.lot : 0; if (p){ top += p*x.lot; mal += x.cost*x.lot; } if (D && D.d) d = true;
    const L = D && lab[D.v.level], ned = D ? (D.v.bad[0]||D.v.kar[0]||D.v.warn[0]||D.v.good[0]||"") : "", P = x.plan;
    return `<div class="pfKart arkKart" style="padding:10px;margin:8px 0;border-radius:12px;background:#0d1622;border:1px solid #1f2d3d">
      <div style="display:flex;justify-content:space-between;gap:6px"><div><b style="font-size:16px">${symLink(x.sym)}</b> ${L?`<span style="color:${L[1]};font-size:12px;font-weight:700">${L[0]}</span>`:""}<div class="sub" style="font-size:12px">${fmt(x.lot,0)} lot · maliyet ${fmt(x.cost)}</div></div>
        <div style="text-align:right"><div style="font-size:18px;font-weight:800">${p?fmt(p):"–"}</div>${p?`<div style="font-size:12px" class="${kz>=0?"up":"down"}">${pct((p/x.cost-1)*100,1)} · ${arkTL(kz)}</div>`:`<div class="sub" style="font-size:11px">fiyat yok</div>`}</div></div>
      ${D&&D.v.stop?`<div class="sub" style="font-size:12px;margin-top:6px">🛑 stop <b>${fmt(D.v.stop)}</b>${P?` · 🎯 hedef <b>${fmt(P.t1)}</b>`:""}</div>`:""}${ned?`<div class="sub" style="font-size:12px;margin-top:3px">${esc(ned)}</div>`:""}
      ${ARK_SAT===i?`<div style="margin-top:8px"><label class="sub" for="arkSf" style="font-size:12px">Satış fiyatı</label><div style="display:flex;gap:6px;margin-top:3px"><input id="arkSf" inputmode="decimal" value="${p?fmt(p):""}" style="flex:1;min-width:0"><input id="arkSl" inputmode="numeric" aria-label="Lot" value="${x.lot}" style="width:80px"><button data-asok="${i}">Kaydet</button><button class="ghost" data-asx>✕</button></div><div class="sub arkH" style="color:#ff4d6a;font-size:12px"></div></div>`
        :`<div style="display:flex;gap:6px;margin-top:8px"><button data-as="${i}" style="flex:1">Sattım</button><button class="ghost" data-ad="${i}" title="Düzelt" aria-label="${esc(x.sym)} düzelt">✏️</button><button class="ghost" data-ag="${esc(x.sym)}" title="Grafik" aria-label="${esc(x.sym)} grafik">📈</button><button class="ghost" data-ax="${i}" title="Sil" aria-label="${esc(x.sym)} sil">🗑</button></div>`}</div>`; }).join("");
  const S = ARK.s, sk = S.reduce((a,t)=>a+(t.satis-t.alis)*t.lot,0), F = ARK_F, inp = "width:100%;box-sizing:border-box;margin-top:2px";
  const form = !F ? `<button id="arkE" style="width:100%;margin-top:4px;padding:10px">➕ Hisse ekle</button>` : `<div id="arkF" style="padding:10px;margin-top:6px;border:1px solid #22c7ff66;border-radius:12px">
      <b>${F.i!=null?`✏️ ${esc(F.sym)} düzelt`:"➕ Hisse ekle"}</b><div style="display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1fr);gap:8px;margin-top:6px;font-size:12px">
      <label>Hisse kodu<input id="arkS" list="arkL" autocapitalize="characters" autocomplete="off" value="${esc(F.sym||"")}" ${F.i!=null?"readonly":""} placeholder="ör. ASELS" style="${inp};text-transform:uppercase"></label><label>Alış tarihi<input id="arkT" type="date" max="${todayTR()}" value="${esc(F.date||todayTR())}" style="${inp}"></label>
      <label>Maliyet (hisse başı TL)<input id="arkM" inputmode="decimal" value="${F.cost?String(F.cost).replace(".",","):""}" placeholder="ör. 64,10" style="${inp}"></label><label>Lot<input id="arkA" inputmode="numeric" value="${F.lot||""}" placeholder="ör. 100" style="${inp}"></label></div>
      <datalist id="arkL">${DATA.stocks.map(z=>`<option value="${esc(z.s)}">`).join("")}</datalist><div class="arkH" style="color:#ff4d6a;font-size:12px;min-height:16px;margin-top:4px"></div>
      <div style="display:flex;gap:6px"><button id="arkOk" style="flex:1">Kaydet</button><button class="ghost" id="arkX">Vazgeç</button></div></div>`;
  const ac = [...el.querySelectorAll("details")].map(z=>z.open);
  el.innerHTML = `<div class="row2"><h3>💼 Portföyüm</h3>${ARK.h.length?`<span class="sub"><b style="color:#e6edf6">${fmt(top,0)} TL</b> · <b class="${top>=mal?"up":"down"}">${arkTL(top-mal)}</b></span>`:""}</div>
    ${arkHedef()}
    ${ARK.h.length?kart:`<div class="sub" style="margin:8px 0">Elindeki hisseyi ekle: kâr/zararını, stopunu, hedefini ve sitenin <b>TUT</b> ya da <b>ÇIK</b> görüşünü burada gör.</div>`}${form}
    ${S.length?`<details style="margin-top:10px"><summary>📒 Sattıklarım (${S.length}) · <b class="${sk>=0?"up":"down"}">${arkTL(sk)}</b></summary>${S.slice().reverse().map(t=>`<div style="display:flex;justify-content:space-between;font-size:12.5px;padding:4px 0;border-top:1px solid #16263a"><span><b>${esc(t.sym)}</b> <span class="sub">${fmt(t.lot,0)} lot · ${fmt(t.alis)} → ${fmt(t.satis)}</span></span><b class="${t.satis>=t.alis?"up":"down"}">${arkTL((t.satis-t.alis)*t.lot)}</b></div>`).join("")}</details>`:""}
    <div class="sub" style="font-size:11px;margin-top:8px">Fiyatlar yaklaşık 15 dk gecikmeli. Portföyünü diğer kullanıcılar göremez. Yatırım tavsiyesi değildir.</div>`;
  el.querySelectorAll("details").forEach((z,i)=>{ if (ac[i]) z.open = true; });
  const Q = s => el.querySelector(s), H = m => { Q(".arkH").textContent = m; };
  arkHedefBag(el);
  if (Q("#arkE")) Q("#arkE").onclick = ()=>{ ARK_F = {}; ARK_SAT = null; ARK_H = false; arkCiz(); Q("#arkS").focus(); };
  if (Q("#arkX")) Q("#arkX").onclick = ()=>{ ARK_F = null; arkCizZ(); };
  if (Q("#arkOk")) Q("#arkOk").onclick = ()=>{
    const sym = Q("#arkS").value.trim().toUpperCase().replace(/İ/g,"I"), cost = arkSayi(Q("#arkM").value), lot = arkLot(Q("#arkA").value), date = Q("#arkT").value || todayTR(), base = DATA.stocks.find(z=>z.s===sym);
    if (!base && F.i==null) return H("Bu kodu bulamadım. Listeden seç, ör. ASELS."); if (!cost) return H("Maliyeti yaz, ör. 64,10."); if (!lot) return H("Lotu tam sayı yaz, ör. 100."); if (date > todayTR()) return H("Alış tarihi ileri bir gün olamaz.");
    const y = {sym, cost, lot, date, plan:null, peak:null, maxStop:null}, e = ARK.h.findIndex(z=>z.sym===sym);
    if (F.i != null) ARK.h[F.i] = y;
    else if (e >= 0){ const z = ARK.h[e], L = z.lot+lot; ARK.h[e] = Object.assign(y, {lot:L, cost:Math.round((z.cost*z.lot+cost*lot)/L*1e4)/1e4, date:z.date}); }      // aynı hisse yeniden alındı: ortalama maliyet
    else ARK.h.push(y);
    ARK_F = null; arkYaz(); arkCizZ(); };
  el.querySelectorAll("[data-as]").forEach(b=>b.onclick=()=>{ ARK_SAT = +b.dataset.as; ARK_F = null; arkCizZ(); });
  if (Q("[data-asx]")) Q("[data-asx]").onclick = ()=>{ ARK_SAT = null; arkCizZ(); };
  if (Q("[data-asok]")) Q("[data-asok]").onclick = ()=>{ const i = ARK_SAT, x = ARK.h[i], f = arkSayi(Q("#arkSf").value), l = arkLot(Q("#arkSl").value);
    if (!f) return H("Satış fiyatını yaz."); if (!l || l > x.lot) return H(`Lot 1 ile ${fmt(x.lot,0)} arasında olmalı.`);
    ARK.s.push({sym:x.sym, alis:x.cost, satis:f, lot:l, a:x.date, b:todayTR()}); ARK.s = ARK.s.slice(-300); if (l === x.lot) ARK.h.splice(i,1); else x.lot -= l; ARK_SAT = null; arkYaz(); arkCizZ(); };
  el.querySelectorAll("[data-ad]").forEach(b=>b.onclick=()=>{ const i = +b.dataset.ad; ARK_F = Object.assign({i}, ARK.h[i]); ARK_SAT = null; arkCizZ(); });
  el.querySelectorAll("[data-ag]").forEach(b=>b.onclick=()=>openChart(b.dataset.ag));
  el.querySelectorAll("[data-ax]").forEach(b=>b.onclick=()=>{ const x = ARK.h[+b.dataset.ax]; if (confirm(`${x.sym} portföyünden silinsin mi? Satış olarak kaydedilmez.`)){ ARK.h.splice(+b.dataset.ax,1); ARK_F = ARK_SAT = null; arkYaz(); arkCizZ(); } });
  if (d) arkYaz();      // plan/stop kaydı güncellendi
}
function arkCizZ(){ if (document.activeElement) document.activeElement.blur(); arkCiz(); }
// ---- 👋 tanıtım turu: ilk girişte kendiliğinden, sonra üstteki "Tanıtım" bağlantısından
const TUR = [
  [null, "👋 Hoş geldin", "Bu site her akşam bütün Borsa İstanbul hisselerini tarar ve öne çıkanları listeler. Bir dakikada gösterelim."],
  ["#tabs [data-t=trader]", "📋 Öneri listeleri", "Her düğme ayrı bir liste. <b>Trader</b>, alım öncesi kontrol listesini geçenleri; <b>Tut listesi</b>, trendi sağlam olanları gösterir."],
  ["#tablebox thead, #tablebox", "📈 Hisseye dokun", "Tabloda giriş, stop ve hedef yazar. Hissenin adına dokununca grafiği açılır.", "trader"],
  ["#q", "🔎 Hisse ara", "Merak ettiğin hissenin kodunu yaz, açık olan listede bulunur. Bütün hisseler <b>Tümü</b> listesinde."],
  ["#tabs [data-t=traderobot]", "🤖 Trade robotu", "Seans içinde sanal parayla alıp satar. Neyi kaçtan aldığını, stopunu, hedefini ve senin paranla kaç lot alınabileceğini yazar. Yeni başladı, kazandırdığı henüz kanıtlanmadı."],
  ["#tabs [data-t=ajanlar]", "🧪 Diğer robotlar", "Sanal parayla alıp satan robotlar. Hangi yöntemin kazandığını, hangisinin kaybettiğini buradan izlersin."],
  ["#rejim", "🚦 Piyasa ışığı", "Hisselerin çoğu düşüşteyken kırmızı yanar. Kırmızıyken yeni alımda daha dikkatli ol."],
  ["#hold", "💼 Senin portföyün", "Hisseni, maliyetini ve lotunu ekle. Site sana kâr/zararını, stopunu ve <b>TUT</b> ya da <b>ÇIK</b> görüşünü gösterir. <b>Hedefini</b> de yazabilir, ne kadar kaldığını izleyebilirsin. Diğer kullanıcılar bunları göremez."],
  ["#who", "📅 Rapor ve hesap", "Haftalık rapor, ABD robotları ve çıkış burada. Bu tanıtımı da <b>Tanıtım</b>'dan yeniden açabilirsin."],
  [null, "⚠️ Son bir şey", "Listeler geçmiş veriye dayanan fikirdir, yatırım tavsiyesi değildir. Fiyatlar yaklaşık 15 dk gecikmeli; işlem yapmadan önce aracı kurumundaki fiyata bak."]];
function turAc(){
  turKapat(); if (typeof closeChart === "function") try { closeChart(); } catch(_){}
  const o = document.createElement("div"); o.id = "turO"; o.innerHTML = `<div id="turD"></div><div id="turK" role="dialog" aria-modal="true" aria-live="polite"></div>`; document.body.appendChild(o);
  let i = 0; const gor = s => s && s.split(", ").map(z=>document.querySelector(z)).find(e=>e && e.getClientRects().length && e.getBoundingClientRect().height > 4);
  const L = TUR.filter(t=>!t[0] || gor(t[0])), bit = ekle => { turKapat(); if (!ARK.tur){ ARK.tur = true; arkYaz(); } window.scrollTo({top:0}); if (ekle){ ARK_F = {}; arkCiz(); const e = $("arkF"); if (e) e.scrollIntoView({block:"center"}); } };
  const yer = () => { const t = L[i], e = gor(t[0]), D = $("turD"), K = $("turK"); if (!D) return; K.style.transform = "";
    if (!e){ D.style.cssText = "left:50%;top:50%;width:0;height:0;border:0"; K.style.left = Math.max(10,(innerWidth-K.offsetWidth)/2)+"px"; K.style.top = Math.max(10,(innerHeight-K.offsetHeight)/2)+"px"; return; }
    const r = e.getBoundingClientRect(), a = Math.max(4,r.top-6), b = Math.min(innerHeight-4, r.bottom+6, a+innerHeight*.42), l = Math.max(4,r.left-6), s = Math.min(innerWidth-4,r.right+6);
    D.style.cssText = `left:${l}px;top:${a}px;width:${s-l}px;height:${Math.max(20,b-a)}px`;
    const kh = K.offsetHeight, kw = K.offsetWidth; K.style.left = Math.min(Math.max(10, l), innerWidth-kw-10)+"px"; K.style.top = (b+12+kh < innerHeight ? b+12 : a-12-kh > 0 ? a-12-kh : innerHeight-kh-10)+"px"; };
  const git = n => { i = n; const t = L[i], son = i === L.length-1; if (t[3] && tab !== t[3]) goTab(t[3]);
    $("turK").innerHTML = `<div class="sub" style="font-size:12px">${i+1} / ${L.length}</div><b style="font-size:17px">${t[1]}</b><p style="margin:6px 0 12px;font-size:14px;line-height:1.5">${t[2]}</p>
      <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">${son?"":`<a href="#" id="turA" class="sub" style="margin-right:auto;padding:6px 0">Atla</a>`}${i?`<button class="ghost" id="turG">Geri</button>`:""}${son?`<button class="ghost" id="turB">Kapat</button><button id="turI">➕ İlk hissemi ekle</button>`:`<button id="turI">${i?"İleri":"Başla"}</button>`}</div>`;
    const e = gor(t[0]); if (e) e.scrollIntoView({block: e.getBoundingClientRect().height > innerHeight*.5 ? "start" : "center"}); if (e && e.getBoundingClientRect().top < 60) window.scrollBy(0,-60);
    yer(); $("turI").onclick = ()=> son ? bit(true) : git(i+1); if ($("turG")) $("turG").onclick = ()=>git(i-1); if ($("turB")) $("turB").onclick = ()=>bit(); if ($("turA")) $("turA").onclick = z=>{ z.preventDefault(); bit(); }; $("turI").focus({preventScroll:true}); };
  o._y = yer; o._k = z => { if (z.key === "Escape") bit(); else if (z.key === "ArrowRight" && i < L.length-1) git(i+1); else if (z.key === "ArrowLeft" && i) git(i-1); };
  addEventListener("resize", yer); addEventListener("scroll", yer, true); addEventListener("keydown", o._k); git(0);
}
function turKapat(){ const o = document.getElementById("turO"); if (!o) return; removeEventListener("resize", o._y); removeEventListener("scroll", o._y, true); removeEventListener("keydown", o._k); o.remove(); }
function turOto(){ if (isOwner() || ARK.tur || document.getElementById("turO")) return; turAc(); }
(()=>{ const s = document.createElement("style"); s.textContent = `#turO{position:fixed;inset:0;z-index:190}#turD{position:fixed;border:2px solid #22c7ff;border-radius:14px;box-shadow:0 0 0 9999px rgba(3,8,15,.78),0 0 26px #22c7ff88;pointer-events:none;transition:left .2s,top .2s,width .2s,height .2s}
  #turK{position:fixed;width:min(340px,calc(100vw - 20px));box-sizing:border-box;background:#0d1622;border:1px solid #22c7ff66;border-radius:16px;padding:14px 16px;box-shadow:0 12px 50px #000c;color:#e6edf6}#turK button{padding:9px 16px;border-radius:10px;border:0;font-weight:700;font-size:14px;cursor:pointer;background:#22c7ff;color:#04121c}#turK button.ghost{background:#1a2738;color:#e6edf6}@media(prefers-reduced-motion:reduce){#turD{transition:none}}`; document.head.appendChild(s); })();
