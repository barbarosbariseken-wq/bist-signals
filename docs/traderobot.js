// 🤖 Trade robotu: docs/trade_robot.json (herkese açık, ~15 dk gecikmeli veri). Site sahibinin hiçbir kaydını okumaz.
let TRB = null, TRB_T = 0;
async function trbYukle(){ TRB_T = Date.now(); try { const r = await fetch("trade_robot.json?t="+Date.now()); if (r.ok) TRB = await r.json(); } catch(_){} if (tab === "traderobot") trbCiz(); }
const trbPara = () => { let v = 0; try { v = +localStorage.getItem("bist_trb_para:"+USER) || 0; } catch(_){} return v > 0 ? v : !isOwner() && ARK.hd ? Math.max(0, Math.round(ARK.hd.bas + arkKz() - ARK.hd.kz0)) : 0; };
const trbLot = (para, p, stop) => p > stop ? Math.floor(Math.min(para*.01/(p-stop), para*.25/p)) : 0;
function showTradeRobot(){
  $("tools").style.display = "none"; $("tablebox").style.display = "none"; $("karne").style.display = "block"; trbCiz();
  if (Date.now() - TRB_T > 6e4) trbYukle();
  if (!window.TRB_TIMER) window.TRB_TIMER = setInterval(()=>{ if (tab === "traderobot" && !document.hidden) trbYukle(); }, 3e5);
}
function trbCiz(){
  const el = $("karne"); if (!el) return; if (document.activeElement && document.activeElement.id === "trbP") return;
  const kut = "border:1px solid #1c2738;border-radius:14px;background:#0a121d;padding:12px;margin-top:12px", R = TRB;
  const uyari = `<div style="padding:9px 12px;border-radius:12px;border:1px solid #ffb54755;background:#ffb54712;font-size:12.5px;line-height:1.5"><b>Sanal parayla oynar, kazandırdığı henüz kanıtlanmadı.</b> Fiyatlar yarım saatte bir yenilenir ve en az 15 dk geridir. Almadan önce aracı kurumundaki fiyata bak. Yatırım tavsiyesi değildir.</div>`;
  if (!R || !R.zaman){ el.innerHTML = `<div id="trb">${uyari}<div style="${kut}">Robot ilk seansını bekliyor. İşlemleri burada görünecek.</div></div>`; return; }
  const para = trbPara(), kz = R.deger - 1e5, kazanan = R.islem.filter(t=>t.tl>0).length, saat = R.zaman.slice(11,16), bugun = R.zaman.slice(0,10) === todayTR();
  const D = {uygun:["✅ alış aralığında","#19e68c"], bekle:["🕙 alış saati dışında","#8594a8"], kacti:["⬆️ fiyat kaçtı, kovalama","#ffb547"], bozuldu:["⬇️ düştü, alma","#ff4d6a"], tavan:["🔒 tavana yakın, alma","#ffb547"]};
  const N = {stop:"🛑 stop", hedef:"🎯 hedefe ulaştı", "süre":"⏳ 5 gün doldu"};
  const lotY = (p,st) => { const l = para ? trbLot(para, p, st) : 0; return !para ? "" : l ? `<div style="margin-top:4px">Senin paranla en çok <b>${fmt(l,0)} lot</b> <span class="sub">(${fmt(l*p,0)} TL · stop olursa yaklaşık ${fmt(l*(p-st),0)} TL kayıp)</span></div>` : `<div class="sub" style="margin-top:4px">Bu para 1 lota yetmiyor.</div>`; };
  const ekle = (s,p,st) => isOwner() ? "" : `<button class="ghost" data-trbe="${esc(s)}" data-p="${p}" data-l="${para?trbLot(para,p,st):""}" style="margin-top:6px">➕ Ben de aldım</button>`;
  const elde = R.acik.map(z=>{ const k = (z.son/z.g-1)*100; return `<div class="trbK" style="padding:10px;margin-top:8px;border-radius:12px;background:#0d1622;border:1px solid ${k>=0?"#19e68c55":"#ff4d6a55"};font-size:13px"><div style="display:flex;justify-content:space-between;gap:8px"><div><b style="font-size:16px">${symLink(z.s)}</b> <span class="sub">${fmt(z.lot,0)} lot · ${fd(z.a)} ${esc(z.saat)} · ${fmt(z.g)}'den aldı</span></div><div style="text-align:right"><b>${fmt(z.son)}</b><div class="${k>=0?"up":"down"}">${pct(k,2)}</div></div></div>
    <div class="sub">🛑 stop <b>${fmt(z.stop)}</b> · 🎯 hedef <b>${fmt(z.hedef)}</b> · ${z.gun}/5 gün</div><div class="sub" style="font-size:12px">${esc((z.neden||[]).join(" · "))}</div>${ekle(z.s,z.son,z.stop)}</div>`; }).join("");
  const aday = (R.aday||[]).map(a=>`<div style="padding:9px 0;border-top:1px solid #16263a;font-size:13px"><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap"><span><b>${symLink(a.s)}</b> ${fmt(a.p)}</span><span style="color:${D[a.durum][1]}">${D[a.durum][0]}</span></div>
    <div class="sub">alış aralığı <b>${fmt(a.alt)}–${fmt(a.ust)}</b> · 🛑 ${fmt(a.stop)} · 🎯 ${fmt(a.hedef)}</div>${a.durum==="uygun"?lotY(a.p,a.stop)+ekle(a.s,a.p,a.stop):""}</div>`).join("");
  el.innerHTML = `<div id="trb">${uyari}
    <div style="${kut}"><div style="display:flex;justify-content:space-between;flex-wrap:wrap;gap:8px"><div><b>🤖 Trade robotu</b><div style="font-size:28px;font-weight:900">${fmt(R.deger,0)} TL</div><div class="sub">100.000 TL ile ${fd(R.basla)} günü başladı · <b class="${kz>=0?"up":"down"}">${pct(kz/1e3,2)}</b></div></div>
      <div class="sub" style="text-align:right">son ölçüm ${bugun?"bugün":fd(R.zaman.slice(0,10))} ${saat}<br>nakit ${fmt(R.nakit,0)} TL<br>${R.islem.length?`${R.islem.length} satış, ${kazanan} kârlı`:"henüz satış yok"}</div></div></div>
    <div style="${kut}"><label style="font-size:13px"><b>Paran (TL)</b> <input id="trbP" inputmode="numeric" value="${para?fmt(para,0):""}" placeholder="ör. 20.000" style="width:130px;margin-left:6px"></label><div class="sub" style="font-size:12px;margin-top:5px">Yaz, sana uygun lotu hesaplasın: bir hissede en çok paranın %1'ini riske atar, dörtte birini kullanır. Sadece bu cihazda kalır.</div></div>
    <div style="${kut}"><b>📌 Şu an elinde</b> <span class="sub">${R.acik.length}/4</span>${elde||`<div class="sub" style="margin-top:6px">Elinde hisse yok, uygun fiyat bekliyor.</div>`}</div>
    <div style="${kut}"><b>👀 Takip ettikleri</b><div class="sub" style="font-size:12px;margin:3px 0 6px">10:15–17:00 arası alır, günde en çok 2 yeni hisse.</div>${aday||`<div class="sub">Şu an takip ettiği hisse yok. Liste her akşam yenilenir.</div>`}</div>
    <div style="${kut}"><b>📒 Sattıkları</b>${R.islem.slice().reverse().slice(0,30).map(t=>`<div style="display:flex;justify-content:space-between;gap:8px;padding:6px 0;border-top:1px solid #16263a;font-size:12.5px"><span><b>${esc(t.s)}</b> <span class="sub">${fmt(t.g)} → ${fmt(t.c)} · ${fd(t.b)} · ${N[t.neden]||""}</span></span><b class="${t.tl>=0?"up":"down"}">${arkTL(t.tl)} (${pct(t.net,1)})</b></div>`).join("")||`<div class="sub" style="margin-top:6px">Henüz satış yok.</div>`}</div></div>`;
  $("trbP").onchange = e => { const v = arkLot(e.target.value); try { v ? localStorage.setItem("bist_trb_para:"+USER, v) : localStorage.removeItem("bist_trb_para:"+USER); } catch(_){} e.target.blur(); trbCiz(); };
  el.querySelectorAll("[data-trbe]").forEach(b=>b.onclick = ()=>{ ARK_F = {sym:b.dataset.trbe, cost:+b.dataset.p, lot:+b.dataset.l||""}; ARK_SAT = null; ARK_H = false; arkCiz(); const f = $("arkF"); if (f) f.scrollIntoView({block:"center"}); });
}
