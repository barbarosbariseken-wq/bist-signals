// 📅 Haftalık rapor penceresi: BIST, ABD ve karşılaştırma. Veri docs/haftalik_rapor.json (haftalik_rapor.py). Hafta sonu hazırsa haftada bir kez kendiliğinden açılır.
// "Senin haftan" bölümü sadece tarayıcıda, giriş yapan hesabın verisinden hesaplanır; hiçbir yere gönderilmez.
let HRP = null;
const hrpRenk = p => p == null ? "#5b6b80" : p >= 70 ? "#19e68c" : p >= 45 ? "#ffb547" : "#ff4d6a";
const hrpTar = s => s ? s.slice(0,10).split("-").reverse().slice(0,2).join(".") : "–";
const hrpYz = (v, d=1) => v == null ? "–" : `<span class="${v>0?"up":v<0?"down":""}">${v>0?"+":v<0?"−":""}%${fmt(Math.abs(v), d)}</span>`;
function hrpHalka(p, ad, once, buyuk){      // once === false: geçen haftayla kıyas yok (senin haftan)
  const f = p != null && once != null && once !== false ? p - once : null;
  return `<div class="hrpH${buyuk?" b":""}"><div class="hrpD" style="--p:${p||0};--c:${hrpRenk(p)}"><span>${p==null?"–":"%"+p}</span></div><div class="hrpA">${ad}</div>
    <div class="sub" style="font-size:11px">${p==null?"ölçülmedi":once===false?"":f==null?"ilk ölçüm":f===0?"geçen haftayla aynı":`<b class="${f>0?"up":"down"}">${f>0?"▲":"▼"} ${Math.abs(f)} puan</b>`}</div></div>`;
}
function hrpRobotlar(L){
  const c = L.filter(r=>r.calisti), b = L.filter(r=>!r.calisti);
  return `<div class="hrpT"><div class="r h"><span>Robot</span><span>Bu hafta</span><span>Başından beri</span><span>İşlem</span></div>
    ${c.map(r=>`<div class="r"><span>${esc(r.ad)}</span><b>${hrpYz(r.hafta,2)}</b><span>${hrpYz(r.toplam,2)}</span><span>${r.islem?`${r.islem} <span class="sub">(${r.kazanan} kârlı)</span>`:"–"}</span></div>`).join("")}</div>
    ${b.length?`<div class="sub" style="font-size:12px;margin-top:6px">Bu hafta işlem yapmayanlar: ${b.map(r=>esc(r.ad)).join(", ")}. Puana katılmadılar.</div>`:""}`;
}
function hrpYorum(x, ad, end){
  const P = x.puan, O = x.ozet, L = [];
  if (!O.calisan) return [`Bu hafta ${ad} robotlarının hiçbiri işlem yapmadı, puan verilmedi.`];
  L.push(`Çalışan ${O.calisan} robotun ortalaması ${hrpYz(O.getiri,2)}${O.endeks!=null?`, ${end} ${hrpYz(O.endeks,2)}: ${O.getiri>O.endeks?"robotlar endeksi geçti":"robotlar endeksin gerisinde kaldı"}.`:"."}`);
  if (O.islem) L.push(`Kapanan ${O.islem} işlemin ${O.kazanan} tanesi kârlı (%${Math.round(O.kazanan/O.islem*100)}).`);
  if (O.gun) L.push(`${O.gun} günün ${O.gun_gecen} gününde endeksten iyiydi.`);
  L.push(P.koruma >= 85 ? `Kazanç iyi korundu: robotlar tepeden ortalama %${fmt(Math.abs(O.dusus),1)} geri verdi.` : `Kazanç korumada zayıf: robotlar tepeden ortalama %${fmt(Math.abs(O.dusus),1)} geri verdi.`);
  const z = [["kazanc","kazanç"],["koruma","kazancı koruma"],["tutarlilik","tutarlılık"]].filter(k=>P[k[0]]!=null).sort((a,b)=>P[a[0]]-P[b[0]])[0];
  if (z) L.push(`En çok geliştirilmesi gereken: <b>${z[1]}</b> (%${P[z[0]]}).`);
  return L;
}
function hrpSen(R){
  const cv = SV && SV.canli && SV.canli.veri || {}, A = SV && SV.alarm && SV.alarm.veri || {}, son = new Date(R.hafta+"T12:00:00Z"); son.setUTCDate(son.getUTCDate()+6);
  const s = son.toISOString().slice(0,10), k = (cv.hafta_kayit||[]).find(z=>z.hafta===R.hafta) || (cv.hafta && cv.hafta.hafta===R.hafta ? cv.hafta : null);
  const T = (A.islemler||[]).filter(t=>(t.satis_tarih||"")>=R.hafta && t.satis_tarih<=s && t.alis && t.satis && t.lot).map(t=>({s:t.sym, tl:t.lot*(t.satis-t.alis)}));
  if (!isOwner() || (!k && !T.length)) return "";
  const kar = T.filter(t=>t.tl>0).reduce((a,t)=>a+t.tl,0), zar = -T.filter(t=>t.tl<0).reduce((a,t)=>a+t.tl,0), hes = cv.hafta && cv.hafta.hesap || 0, y = k && hes > k.kz ? k.kz/(hes-k.kz)*100 : null;
  const tl = v => `<b class="${v>=0?"up":"down"}">${v>=0?"+":"−"}${fmt(Math.abs(v),0)} TL</b>`, sn = v => Math.round(Math.max(0, Math.min(100, v)));
  const E = [...T].sort((a,b)=>b.tl-a.tl);
  return `<div class="hrpK"><h4>👤 Senin haftan <span class="sub" style="font-weight:400;font-size:11px">sadece sen görürsün</span></h4>
    <div class="hrpS">${hrpHalka(y==null?null:sn(50+10*y),"Kazanç",false)}${hrpHalka(kar+zar>0?sn(kar/(kar+zar)*100):null,"Kazancı koruma",false)}${hrpHalka(T.length?sn(T.filter(t=>t.tl>0).length/T.length*100):null,"Tutarlılık",false)}</div>
    <ul>${k?`<li>Haftalık kazancın ${tl(k.kz)}${y!=null?` (${hrpYz(y,1)})`:""}, elindekilerin değişimi dahil.</li>`:""}${T.length?`<li>${T.length} satış yaptın, ${T.filter(t=>t.tl>0).length} tanesi kârlı. Kârların ${fmt(kar,0)} TL, zararların ${fmt(zar,0)} TL.</li>
      <li>En iyi: ${esc(E[0].s)} ${tl(E[0].tl)}${E.length>1?` · en zayıf: ${esc(E[E.length-1].s)} ${tl(E[E.length-1].tl)}`:""}</li>`:"<li>Bu hafta satışın yok.</li>"}</ul>
    <div class="sub" style="font-size:11px">Kazancı koruma: kâr ve zararlarının toplamında kârın payı. Tutarlılık: kârlı satış oranı.</div></div>`;
}
function hrpTaraf(R, pz){
  const x = R[pz], o = (R.onceki||{})[pz] || {}, P = x.puan, b = pz==="bist", end = b?"BIST 100":"S&P 500";
  const oz = b && x.dogruluk_gun ? `${x.dogruluk_gun} gün ölçüldü` : "";
  return `<div class="hrpK"><h4>${b?"🇹🇷 BIST robotları":"🇺🇸 ABD robotları"} <span class="sub" style="font-weight:400;font-size:11px">sanal para · son veri ${hrpTar(x.son)}${b?"":" · dolar bazında"}</span></h4>
      <div class="hrpS">${hrpHalka(P.kazanc,"Kazanç",o.kazanc)}${hrpHalka(P.koruma,"Kazancı koruma",o.koruma)}${hrpHalka(P.tutarlilik,"Tutarlılık",o.tutarlilik)}${b?hrpHalka(P.dogruluk,"Sitenin doğruluğu",o.dogruluk):""}</div>
      <ul>${hrpYorum(x, b?"BIST":"ABD", end).map(z=>`<li>${z}</li>`).join("")}</ul></div>
    ${b?hrpSen(R):""}
    <div class="hrpK"><h4>🤖 Robot robot</h4>${hrpRobotlar(x.robot)}</div>
    ${b&&isOwner()?`<div class="hrpK"><h4>🛠 Site bu hafta ne kadar gelişti?</h4><ul>
      ${x.surum.length?`<li><b>${x.surum.length} yeni sürüm</b>, ${x.surum.reduce((a,s)=>a+s.yeni,0)} yenilik, ${x.surum.reduce((a,s)=>a+s.duzeltilen,0)} düzeltme: ${x.surum.map(s=>`v${esc(s.v)} ${esc(s.ad)}`).join(" · ")}</li>`:"<li>Bu hafta yeni sürüm yok.</li>"}
      <li>Test edilen ${x.kural.n} uyarı kuralının ${x.kural.acik} tanesi açık.</li>${x.isik!=null?`<li>Piyasa ışığı: hisselerin %${fmt(x.isik,0)}'i yükselişte (%50 üstü yeşil).</li>`:""}
      ${x.sorun.length?`<li>Canlı veride görülen sorunlar (${oz}): ${x.sorun.map(s=>`${esc(s.ad)} (${s.dk} dk)`).join(", ")}</li>`:oz?`<li>Canlı veride sorun görülmedi (${oz}).</li>`:""}</ul></div>`:""}
    <details class="hrpK"><summary>Puanlar nasıl hesaplanıyor?</summary><ul>${Object.entries({kazanc:"Kazanç",koruma:"Kazancı koruma",tutarlilik:"Tutarlılık",...(b?{dogruluk:"Sitenin doğruluğu"}:{})}).map(([k,a])=>`<li><b>${a}:</b> ${esc(R.formul[k])}</li>`).join("")}<li>Üç puan da sanal hesapların gerçek zamanlı haftasından gelir. Tek hafta az veridir; asıl bakılacak şey haftadan haftaya yönü.</li></ul></details>`;
}
const hrpAd = {bist:"🇹🇷 BIST", abd:"🇺🇸 ABD"};
function hrpCizgi(S){
  if (S.length < 4) return "";
  const W = 640, H = 190, yap = k => S.reduce((a,w)=>[...a, a[a.length-1]*(1+w[k]/100)], [1]), B = yap("bist_tl"), U = yap("abd_tl"), h = Math.max(...B,...U), l = Math.min(...B,...U), y = v => 12+(h-v)/((h-l)||1)*(H-34), x = i => 4+i/(B.length-1)*(W-92);
  const yol = A => A.map((v,i)=>`${i?"L":"M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(""); let yb = y(B[B.length-1])+4, yu = y(U[U.length-1])+4; if (Math.abs(yb-yu) < 14){ if (yb < yu) yu = yb+14; else yb = yu+14; }
  const et = (a, v, c, yy) => `<text x="${W-84}" y="${yy}" fill="${c}" font-size="12.5" font-weight="700">${a} ${v>=1?"+":"−"}%${fmt(Math.abs(v-1)*100,0)}</text>`;
  return `<svg viewBox="0 0 ${W} ${H}" style="width:100%;height:auto" role="img" aria-label="Son ${S.length} haftada BIST ve ABD robotlarının TL kazancı"><line x1="4" x2="${W-92}" y1="${y(1)}" y2="${y(1)}" stroke="#2a3a4a" stroke-dasharray="4 4"/><path d="${yol(B)}" fill="none" stroke="#ff7a59" stroke-width="2.5"/><path d="${yol(U)}" fill="none" stroke="#3fa7ff" stroke-width="2.5"/>
    ${et("BIST",B[B.length-1],"#ff7a59",yb)}${et("ABD",U[U.length-1],"#3fa7ff",yu)}<text x="4" y="${H-4}" fill="#8594a8" font-size="11">${hrpTar(S[0].h)}</text><text x="${W-92}" y="${H-4}" fill="#8594a8" font-size="11" text-anchor="end">${hrpTar(S[S.length-1].h)} haftası</text></svg>`;
}
function hrpKarsi(R){
  const K = R.karsi, P = K.pencere||[], O = {1:"Son hafta",4:"Son 4 hafta",13:"Son 3 ay",52:"Son 1 yıl",104:"Son 2 yıl"}, kaz = v => v ? `<span class="hrpW">${hrpAd[v]}</span>` : `<span class="sub">berabere</span>`;
  const canli = `<div class="hrpK"><h4>📍 Bu hafta canlı robotlar</h4><div class="hrpT k3"><div class="r h"><span></span><span>🇹🇷 BIST</span><span>🇺🇸 ABD</span></div>
    ${[["Haftalık kazanç", x=>hrpYz(x.ozet.calisan?x.ozet.getiri:null,2)],["Endeks", x=>hrpYz(x.ozet.endeks,2)],["Kazanç puanı", x=>x.puan.kazanc],["Kazancı koruma", x=>x.puan.koruma],["Tutarlılık", x=>x.puan.tutarlilik],["Genel puan", x=>x.genel]].map(([a,f],i)=>{ const q = z => { const v = f(z); return i<2 ? v : v==null ? "–" : `<b style="color:${hrpRenk(v)}">%${v}</b>`; }; return `<div class="r"><span>${a}</span><span>${q(R.bist)}</span><span>${q(R.abd)}</span></div>`; }).join("")}</div>
    <div class="sub" style="font-size:11.5px;margin-top:6px">BIST lira, ABD dolar bazında. İki tarafın robotları tam aynı değil; adil karşılaştırma aşağıda.</div></div>`;
  if (!P.length) return canli + `<div class="hrpK">Aynı kurallarla yapılan karşılaştırma henüz hazır değil. Hafta sonu işi bitince burada görünecek.</div>`;
  const uz = P.find(p=>p.n===52) || P[P.length-1], fark = P.filter(p=>p.n>=13 && p.kazancli !== uz.kazancli);
  return `<div class="hrpK hrpG"><h4>⚖️ Hangi sistem daha iyi?</h4><div class="hrpV"><div><span class="sub">Daha kazançlı</span>${kaz(uz.kazancli)}<span class="sub">${O[uz.n].toLowerCase()}, TL</span></div><div><span class="sub">Daha tutarlı</span>${kaz(uz.tutarli)}<span class="sub">${O[uz.n].toLowerCase()}</span></div><div><span class="sub">Kazancı daha iyi koruyan</span>${kaz(uz.koruyan)}<span class="sub">${O[uz.n].toLowerCase()}</span></div></div>
      ${fark.length?`<div style="margin-top:8px;font-size:12.5px">Dönem değişince sonuç da değişiyor: ${fark.map(p=>`${O[p.n].toLowerCase()} kazançta <b>${p.kazancli?hrpAd[p.kazancli]+" önde":"berabere"}</b>`).join(", ")}.</div>`:""}</div>
    ${canli}
    <div class="hrpK"><h4>🔁 Aynı 6 robot, aynı kurallar, iki piyasa</h4><div class="hrpT k5"><div class="r h"><span>Dönem</span><span>🇹🇷 kazanç</span><span>🇺🇸 kazanç</span><span>Tutarlılık 🇹🇷 / 🇺🇸</span><span>En büyük düşüş 🇹🇷 / 🇺🇸</span></div>
      ${P.map(p=>`<div class="r"><span>${O[p.n]}</span><span class="${p.kazancli==="bist"?"w":""}">${hrpYz(p.bist.tl)}</span><span class="${p.kazancli==="abd"?"w":""}">${hrpYz(p.abd.tl)}</span><span>${p.n<4?"–":`<b class="${p.tutarli==="bist"?"w":""}">%${p.bist.tutar}</b> / <b class="${p.tutarli==="abd"?"w":""}">%${p.abd.tutar}</b>`}</span><span>${p.n<4?"–":`%${fmt(Math.abs(p.bist.dusus),0)} / %${fmt(Math.abs(p.abd.dusus),0)}`}</span></div>`).join("")}</div>
      <div style="margin-top:10px">${hrpCizgi(K.seri||[])}</div>
      <ul><li>Hepsi <b>TL</b>. ABD kazancına dolar kurunun artışı da dahil; ${O[uz.n].toLowerCase()} dolar bazında BIST ${hrpYz(uz.bist.usd,0)}, ABD ${hrpYz(uz.abd.usd,0)}.</li><li>${O[uz.n]} endeksi alıp tutsaydın (TL): BIST 100 ${hrpYz(uz.bist.endeks_tl,0)}, S&P 500 ${hrpYz(uz.abd.endeks_tl,0)}.</li>
      <li>Tutarlılık: artıda biten haftaların oranı ile endeksi geçen haftaların oranının ortalaması.</li></ul></div>
    <div class="sub" style="font-size:11.5px;padding:0 4px">Geçmiş veride sanal denemedir. Bugün borsada olan hisselerle yapıldığı için sonuçlar gerçekte olacağından iyi görünür. Yatırım tavsiyesi değildir.</div>`;
}
function hrpAc(sekme){
  const R = HRP; document.getElementById("hrPen")?.remove();
  const m = document.createElement("div"); m.id = "hrPen";
  const kapat = () => { m.remove(); document.removeEventListener("keydown", esc_); }, esc_ = e => { if (e.key === "Escape") kapat(); };
  if (!R){ m.innerHTML = `<div class="kt"><button class="x" aria-label="Kapat">✕</button><b>📅 Haftalık rapor</b><p>İlk rapor henüz hazır değil. Hafta sonu hazırlanınca burada açılır.</p></div>`; }
  else {
    try { localStorage.setItem("bist_hr_gor", R.hafta); } catch(_){}
    const o = R.onceki || {}, g = R.bist.genel, a = R.abd.genel;
    m.innerHTML = `<div class="kt" role="dialog" aria-label="Haftalık rapor"><button class="x" aria-label="Kapat">✕</button>
      <div class="hrpB"><div><div class="sub" style="font-size:12px">${hrpTar(R.hafta)} – ${hrpTar(R.bitis)}.${R.bitis.slice(0,4)}</div><h2>📅 Haftalık rapor</h2></div><div class="hrpS">${hrpHalka(g,"🇹🇷 BIST",(o.bist||{}).genel,1)}${hrpHalka(a,"🇺🇸 ABD",(o.abd||{}).genel,1)}</div></div>
      <div class="hrpN">${[["bist","🇹🇷 BIST"],["abd","🇺🇸 ABD"],["karsi","⚖️ Karşılaştırma"]].map(([k,t])=>`<button data-k="${k}">${t}</button>`).join("")}</div><div class="hrpI"></div></div>`;
    const git = k => { m.querySelectorAll(".hrpN button").forEach(b=>b.classList.toggle("on", b.dataset.k===k)); m.querySelector(".hrpI").innerHTML = k==="karsi" ? hrpKarsi(R) : hrpTaraf(R, k); m.querySelector(".kt").scrollTop = 0; };
    m.querySelectorAll(".hrpN button").forEach(b=>b.onclick = ()=>git(b.dataset.k)); git(sekme || "bist");
  }
  m.querySelector(".x").onclick = kapat; m.onclick = e => { if (e.target === m) kapat(); }; document.addEventListener("keydown", esc_); document.body.appendChild(m);
}
// hafta sonu, bu haftanın raporu hazırsa ve bu cihazda görülmediyse kendiliğinden açılır
function hrpOto(){
  if (!HRP || (!isOwner() && (!ARK.tur || document.getElementById("turO")))) return false;      // önce tanıtım turu
  const b = new Date(todayTR()+"T12:00:00Z"), g = b.getUTCDay(); if (g !== 6 && g !== 0) return false;
  b.setUTCDate(b.getUTCDate() - (g+6)%7); if (HRP.hafta !== b.toISOString().slice(0,10)) return false;
  try { if (localStorage.getItem("bist_hr_gor") === HRP.hafta) return false; } catch(_){}
  hrpAc(); return true;
}
(()=>{
  const st = document.createElement("style"); st.textContent = `#hrPen{position:fixed;inset:0;z-index:170;background:rgba(3,8,15,.82);backdrop-filter:blur(6px);display:flex;align-items:center;justify-content:center;padding:12px}
  #hrPen .kt{position:relative;width:min(860px,100%);max-height:calc(100dvh - 24px);overflow:auto;border-radius:20px;background:#0a121d;border:1px solid #22c7ff55;box-shadow:0 0 50px #22c7ff2e;padding:18px;font-size:13.5px;line-height:1.5}
  #hrPen .x{position:sticky;float:right;top:0;z-index:3;width:34px;height:34px;padding:0;border-radius:50%;border:1px solid #2a3a4a;background:#0d1622;color:#e6edf6;font-size:15px;cursor:pointer}#hrPen h2{margin:2px 0 0;font-size:23px}#hrPen h4{margin:0 0 8px;font-size:14.5px}
  .hrpB{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}.hrpS{display:flex;flex-wrap:wrap;gap:10px 18px}.hrpH{text-align:center;min-width:86px}.hrpA{font-size:12px;font-weight:700;margin-top:5px}
  .hrpD{width:66px;height:66px;margin:0 auto;border-radius:50%;background:conic-gradient(var(--c) calc(var(--p)*1%),#1b2838 0);display:grid;place-items:center}.hrpD span{width:52px;height:52px;border-radius:50%;background:#0a121d;display:grid;place-items:center;font-weight:800;font-size:15px;color:var(--c)}.hrpH.b .hrpD{width:78px;height:78px}.hrpH.b .hrpD span{width:62px;height:62px;font-size:18px}
  .hrpN{display:flex;gap:6px;margin:14px 0 10px;flex-wrap:wrap}.hrpN button{flex:1;padding:9px 8px;border-radius:10px;border:1px solid #1f2d3d;background:#0d1622;color:#e6edf6;font-weight:700;font-size:13px;cursor:pointer;white-space:nowrap}.hrpN button.on{background:#22c7ff;color:#04121c;border-color:#22c7ff}
  .hrpK{border:1px solid #1c2f45;border-radius:14px;background:#0d1622;padding:12px;margin-bottom:10px}.hrpK ul{margin:10px 0 0;padding-left:18px}.hrpK li{margin:3px 0}.hrpK summary{cursor:pointer;font-weight:700}.hrpG{border-color:#22c7ff66}
  .hrpV{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:8px}.hrpV>div{display:flex;flex-direction:column;gap:2px;text-align:center;padding:8px 4px;border-radius:10px;background:#0a121d;font-size:12px}.hrpW{font-size:17px;font-weight:800;color:#19e68c}
  .hrpT .r{display:grid;grid-template-columns:minmax(0,2fr) 1fr 1.1fr 1.2fr;gap:8px;padding:6px 0;border-top:1px solid #16263a;font-size:12.5px;align-items:center}.hrpT .h{border:0;color:#8594a8;font-size:11.5px}.hrpT.k3 .r{grid-template-columns:1.4fr 1fr 1fr}.hrpT.k5 .r{grid-template-columns:1.1fr 1fr 1fr 1.3fr 1.4fr}.hrpT .w{font-weight:800;text-decoration:underline;text-decoration-color:#19e68c;text-underline-offset:3px}
  @media(max-width:560px){#hrPen{padding:6px}#hrPen .kt{padding:12px;border-radius:16px}.hrpB .hrpS{width:100%;justify-content:space-around}.hrpH{min-width:70px}.hrpS{gap:10px 8px;justify-content:space-around}.hrpT .r{font-size:11.5px;gap:5px}.hrpT .h{font-size:10px}.hrpW{font-size:14px}.hrpN button{font-size:12px}}`;
  document.head.appendChild(st);
  fetch("haftalik_rapor.json?t="+Date.now()).then(r=>r.ok?r.json():null).catch(()=>null).then(j=>{ HRP = j;
    let n = 0; const t = setInterval(()=>{ if (++n > 240) return clearInterval(t); const w = document.getElementById("who");       // giriş ve veriler yüklenince
      if (typeof USER === "undefined" || !USER || !DATA || !w || !w.querySelector("#logout")) return; if (isOwner() && !SV && n < 40) return; clearInterval(t);
      w.querySelector("#logout").insertAdjacentHTML("beforebegin", `<a href="#" id="hrBtn">📅 Haftalık rapor</a> · `); document.getElementById("hrBtn").onclick = e => { e.preventDefault(); hrpAc(); };
      setTimeout(hrpOto, 600); }, 500); });
})();
