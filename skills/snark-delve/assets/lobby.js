/* The Delve — the front page: the bounty board, the training grounds (your own PRs), and the trophy wall.
 *
 * bounty.py decides what every PR needs from you. This only filters and draws.
 * What you filter by is a preference, so it stays in this browser, per repo.
 */
const esc=s=>String(s==null?'':s).replace(/[&<>"']/g,c=>'&#'+c.charCodeAt(0)+';');
const jsq=v=>esc(JSON.stringify(v));
const n=(k,one,many)=>k+' '+(k===1?one:many||one);
const $=id=>document.getElementById(id);
const get=async u=>{ const r=await fetch(u,{cache:'no-store'}); if(!r.ok) throw new Error('HTTP '+r.status); return r.json(); };
const post=async(u,b)=>(await fetch(u,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(b)})).json();
function ago(t){ const s=Date.now()/1000-t;
  for(const [z,u] of [[86400,'day'],[3600,'hour'],[60,'minute']]) if(s>=z) return n(Math.floor(s/z),u,u+'s')+' ago';
  return 'just now'; }

let L=[], D={repos:[],prs:[]}, W=[], H=[], F=null, tab={'#trophies':'wall','#training':'own'}[location.hash]||'board', digging=false, polling=null;

/* ===================== filters ===================== */
const NEEDS=/needs?[ -]?review/i, WIP=/\bwip\b|work in progress|do not merge/i;
const CI={SUCCESS:['🟢','passing'],FAILURE:['🔴','failing'],ERROR:['🔴','failing'],PENDING:['🟡','running'],EXPECTED:['🟡','running']};
const SAID={APPROVED:['✅','approved it','Approved'],CHANGES_REQUESTED:['🛑','asked for changes','Changes requested'],COMMENTED:['💬','commented','Commented'],DISMISSED:['↩️','had your review dismissed','Dismissed']};
const ciOf=p=>(CI[p.ci]||['','none'])[1];
const ours=()=>D.prs.filter(p=>p.mine===(tab==='own'));                  // the PRs this page is about
const allLabels=()=>{ const m=new Map(); ours().forEach(p=>p.labels.forEach(([l,c])=>m.set(l,{c,k:(m.get(l)||{k:0}).k+1}))); return [...m].sort((a,b)=>b[1].k-a[1].k); };
const fresh=()=>tab==='own'?{labels:[],author:'',ci:'',said:'',wip:true}:{labels:allLabels().map(x=>x[0]).filter(l=>NEEDS.test(l)).slice(0,1),author:'',ci:'',said:'',wip:false};
const key=()=>(tab==='own'?'delve_training_':'delve_bounty_')+D.repo;
function loadF(){ let s=null; try{ s=JSON.parse(localStorage.getItem(key())); }catch(e){} F=Object.assign(fresh(),s||{},{q:F?F.q:''}); }
function setF(o){ Object.assign(F,o); const {q,...keep}=F; localStorage.setItem(key(),JSON.stringify(keep)); bar(); draw(); }
function label(l){ setF({labels:F.labels.includes(l)?F.labels.filter(x=>x!==l):[...F.labels,l]}); }
const found=(q,...t)=>q.toLowerCase().split(/\s+/).every(w=>t.join(' ').toLowerCase().includes(w));
const passes=p=>F.labels.every(l=>p.labels.some(x=>x[0]===l)) && (!F.author||p.author===F.author) && (!F.ci||ciOf(p)===F.ci)
  && (!F.said||(F.said==='never'?!p.saw:(p.saw||{}).v===F.said)) && (F.wip||!p.draft&&!p.labels.some(x=>WIP.test(x[0])))
  && found(F.q||'','#'+p.number,p.title,p.author);
const hue=c=>/^[0-9a-f]{6}$/i.test(c)?'#'+c:'#9b90b4';
function bar(){
  if(!ours().length||tab==='wall'){ $('filters').innerHTML=''; return; }
  const sel=(k,all,opts)=>`<select aria-label="${all}" onchange="setF({${k}:this.value})"><option value="">${all}</option>${opts.map(([v,t])=>`<option value="${esc(v)}" ${F[k]===v?'selected':''}>${esc(t)}</option>`).join('')}</select>`;
  const who=[...new Set(ours().map(p=>p.author))].sort((a,b)=>a.localeCompare(b)), ls=allLabels().sort((a,b)=>F.labels.includes(b[0])-F.labels.includes(a[0])), more=bar.more?ls:ls.slice(0,Math.max(9,F.labels.length));
  $('filters').innerHTML=`<div class="row">${D.repos.length>1?`<select aria-label="Repo" onchange="pick(this.value)">${D.repos.map(r=>`<option ${r===D.repo?'selected':''}>${esc(r)}</option>`).join('')}</select>`:''}
    ${tab==='own'?'':sel('author','Anyone’s',who.map(a=>[a,a]))}${sel('ci','Any checks',[['passing','🟢 passing'],['failing','🔴 failing'],['running','🟡 running'],['none','no checks']])}
    ${tab==='own'?'':sel('said','Any verdict of yours',[['never','never reviewed'],...Object.entries(SAID).map(([k,v])=>[k,v[0]+' '+v[2]])])}
    <label><input type="checkbox" ${F.wip?'checked':''} onchange="setF({wip:this.checked})"> drafts and WIP</label></div>
    <div class="row chips">${more.map(([l,x])=>`<button class="chip ${F.labels.includes(l)?'on':''}" style="--c:${hue(x.c)}" aria-pressed="${F.labels.includes(l)}" onclick="label(${jsq(l)})">${esc(l)} <i>${x.k}</i></button>`).join('')}
    ${ls.length>more.length||bar.more?`<button class="chip more" onclick="bar.more=!bar.more;bar()">${bar.more?'fewer':`${ls.length-more.length} more`}</button>`:''}</div>`; }

/* ===================== the bounty board ===================== */
const GROUPS=[['moved','🔁','Reopened','They changed something since you looked, or asked you again.'],['new','🆕','New bounties','You have never reviewed these.'],['waiting','⏳','Waiting on them','You reviewed these, and nothing was pushed since.']];
const TRAINING=[['moved','🔁','Back for another round','You pushed since you last trained on these.'],['new','🥋','Not trained yet','Give them a beating before anybody else does.'],['waiting','😴','Resting','You trained on these, and nothing was pushed since.']];
function since(p){ const s=p.saw; if(!s) return '';
  if(p.mine) return `<div class="m">🥋 You trained on it ${ago(s.at)}${p.kept!=null?` · ${p.kept?`<b>${n(p.kept,'thing','things')} to fix</b>`:'nothing to fix'}`:''}${p.fix==='done'?', <b>🔧 fixed by SnarkGirl</b>':p.fix?', 🔧 SnarkGirl is on it':''}${p.pushed?` · ${p.files===0?'only rebased since':p.files?`${n(p.files,'file','files')} changed since`:'new commits since'}`:''}</div>`;
  const t=p.threads, did=[];
  if(p.asked) did.push('<b>they asked you again</b>');
  if(p.pushed) did.push(p.files===0?'only rebased, the PR itself is the same':p.files?`<b>${n(p.files,'file','files')} changed</b> since`:'<b>new commits</b> since');
  if(t&&t.all) did.push(`${t.resolved} of ${t.all} of your comments resolved${t.answered?`, ${t.answered} answered`:''}`);
  return `<div class="m">${s.v?`${SAID[s.v][0]} You ${SAID[s.v][1]}`:'📄 You delved it, and did not post'} ${ago(s.at)}${did.length?' · '+did.join(' · '):''}</div>`; }
function card(p){ const c=CI[p.ci];
  const go=p.kind==='waiting'?(p.sid?`<a href="/d/${esc(p.sid)}/">View</a>`:''):`<button class="go" ${digging?'disabled':''} onclick="take(this,${p.number})">${p.mine?(p.kind==='new'?'Train':'Train again'):p.kind==='new'?'Take it':p.sid?'Go back in':'Delve it'}</button>`;
  return `<div class="d ${p.kind}"><div class="b"><a class="n" href="${esc(p.url)}" target="_blank" rel="noopener">#${p.number} ${esc(p.title)}</a>
    <div class="m">${p.mine?'':esc(p.author)+' · '}<span class="add">+${p.adds}</span> <span class="del">−${p.dels}</span>${c?` · <span title="Checks are ${c[1]}">${c[0]} ${c[1]}</span>`:''}${p.draft?' · draft':''}${p.under.length?` · <span title="On top of ${p.under.map(x=>'#'+x).join(', ')}">🥞 on top of #${p.under.at(-1)}</span>`:''} · ${ago(p.at)}</div>
    ${since(p)}<div class="ls">${p.labels.filter(x=>!F.labels.includes(x[0])).map(([l,k])=>`<span class="lb" style="--c:${hue(k)}">${esc(l)}</span>`).join('')}</div></div><div class="a">${go}</div></div>`; }
/* New PRs that stand on each other go together, bottom first. In one unbroken line, they can be one campaign. */
function stacked(ps){ const by=new Map(); ps.forEach(p=>{ const r=p.under[0]||p.number; by.set(r,[...(by.get(r)||[]),p]); });
  return [...by.values()].map(g=>{ if(g.length<2) return card(g[0]);
    g.sort((a,b)=>a.under.length-b.under.length); const top=g.at(-1), line=g.slice(0,-1).every(p=>top.under.includes(p.number));
    const all=top.under.slice(top.under.indexOf(g[0].number)).length+1, free=line&&!D.prs.some(p=>p.campaign&&(p.number===top.number||top.under.includes(p.number)));
    return `<div class="stack"><div class="sh"><span>🥞 A stack of ${g.length}${all>g.length?`, and ${all-g.length} between them your filters hide`:''}</span>${free?`<button ${digging?'disabled':''} onclick="take(this,${g[0].number},${g[0].number},${top.number},${all})">${tab==='own'?'Train on':'Take'} all ${all} as a campaign</button>`:''}</div>${g.map(card).join('')}</div>`; }).join(''); }
const isOwn=(no,repo,own)=>own!=null?own:repo===D.repo&&D.prs.some(p=>p.mine&&p.number===no);
function underway(){
  const ic={done:'✅',skipped:'⏭️',open:'⚔️',ahead:'🌑'};
  $('camps').innerHTML=(tab==='wall'?C.filter(c=>c.over):C.filter(c=>!c.over&&isOwn(c.parts[0].number,c.repo)===(tab==='own'))).map(c=>{ const now=c.parts.find(p=>p.now), ps=c.parts.filter(p=>!p.finale);
    return `<details class="camp" ${c.over?'':'open'}><summary><b>Campaign: ${n(ps.length,'PR','PRs')}, from #${ps[0].number} to #${ps.at(-1).number}</b> <span class="m">${c.over?'finished':`${c.parts.filter(p=>p.state==='done').length} of ${c.parts.length} done`}</span>
      ${now?(now.link?`<span class="a"><a class="go" href="${esc(now.link)}">Go on</a></span>`:`<span class="a"><button class="go" onclick="event.preventDefault();onward(this,${jsq(c.id)})">Open #${now.number}</button></span>`):''}</summary>
      <ol>${c.parts.map(p=>`<li class="${p.now?'now':''}"><span>${ic[p.state]}</span><span class="t">${p.link?`<a href="${esc(p.link)}">`:''}${p.finale?'The finale: the whole stack at once':`#${p.number} ${esc(p.title)}`}${p.link?'</a>':''}</span>
        <span class="m">${p.state==='done'?`${p.slain} slain`:p.state==='skipped'?'skipped':''}${p.url?` · <a href="${esc(p.url)}" target="_blank" rel="noopener">review</a>`:''}</span></li>`).join('')}</ol></details>`; }).join('');
  const all=L.filter(s=>s.status!=='finished'), here=t=>all.filter(s=>isOwn(s.pr.number,s.pr.repo,s.pr.own)===(t==='own')), open=tab==='wall'?[]:here(tab);
  [['tb','board'],['to','own']].forEach(([i,t])=>{ $(i).dataset.n=here(t).length||''; $(i).title=here(t).length?n(here(t).length,'one','ones')+' underway':''; });
  $('open').innerHTML=open.length?`<h2>⚔️ Underway</h2>`+open.map(s=>`<div class="d open"><div class="b"><a class="n" href="/d/${esc(s.id)}/">#${s.pr.number} ${esc(s.pr.title)}</a>
      <div class="m">${s.stage==='tavern'?'still in the tavern':(s.place?s.place.ic+' '+esc(s.place.n)+', ':'')+(s.visit>1?'visit '+s.visit+', ':'')+'round '+s.round+', '+(s.turn==='hand'?'your turn':'party acting')} · ${ago(s.at)}
      · 💀 ${s.slain} slain · 👾 ${s.standing} standing · ${s.rooms-s.unexplored} of ${n(s.rooms,'file','files')} entered</div></div>
      <div class="a"><a class="go" href="/d/${esc(s.id)}/">Open</a><button class="rm" onclick="rm(${jsq(s.id)})">Remove</button></div></div>`).join(''):''; }
let C=[];
function news(){ $('news').innerHTML=!D.repo?'':`<span>${D.wrong?`<b class="bad">${esc(D.wrong)}</b> `:''}${D.at?`GitHub as of ${ago(D.at)}`:D.busy?'Reading every open PR…':'Nothing read from GitHub yet'}${D.busy&&D.at?', looking again…':''}</span>
  <button class="lk" ${D.busy?'disabled':''} onclick="look(true)">Look again</button>`; }
function draw(){ $('tb').setAttribute('aria-selected',tab==='board'); $('to').setAttribute('aria-selected',tab==='own'); $('tw').setAttribute('aria-selected',tab==='wall');
  document.body.classList.toggle('wall',tab==='wall'); underway(); if(tab==='wall') return wall();
  news();
  if(!D.repos.length){ $('main').innerHTML='<div class="empty">No bounties yet. Tell SnarkGirl <code>delve #1234</code> in one of your repos, and every open PR in that repo shows up here from then on.</div>'; return; }
  if(!D.at){ $('main').innerHTML=D.busy?'<div class="empty">Nailing the posters up…</div>':''; return; }
  const on=ours().filter(p=>p.kind!=='open'), ok=on.filter(passes);
  if(tab==='own'&&!ours().length){ $('main').innerHTML='<div class="empty">Your own open PRs show up here, so you can find what is wrong with them before anybody else does. You have none open.</div>'; return; }
  const rank=p=>(p.pushed&&p.files===0&&!p.asked?1:0);
  $('main').innerHTML=(tab==='own'?'<div class="m h" style="margin-top:16px">Your own PRs. Nothing you do here goes on GitHub.</div>':'')+(tab==='own'?TRAINING:GROUPS).map(([k,ic,t,h])=>{ const ps=ok.filter(p=>p.kind===k).sort((a,b)=>rank(a)-rank(b)||b.at-a.at); if(!ps.length) return k==='waiting'?'':`<h2>${ic} ${t} <i>0</i></h2><div class="none">${tab==='own'?(k==='moved'?'Nothing pushed since you last trained.':'You have trained on all of them.'):k==='moved'?'Nobody has touched anything you reviewed.':'Nothing here you have not seen.'}</div>`;
    const list=k==='new'?stacked(ps):ps.map(card).join('');
    return k==='waiting'?`<details class="wait" ${draw.wait?'open':''} ontoggle="draw.wait=this.open"><summary><h2>${ic} ${t} <i>${ps.length}</i></h2><span class="m">${h}</span></summary>${list}</details>`
      :`<h2>${ic} ${t} <i>${ps.length}</i></h2><div class="m h">${h}</div>${list}`; }).join('')
    +(on.length>ok.length?`<div class="hid">${n(on.length-ok.length,'more open PR is','more open PRs are')} hidden by your filters. <button class="lk" onclick="setF({labels:[],author:'',ci:'',said:'',wip:true});$('q').value=F.q='';draw()">Show everything</button></div>`:''); }
async function take(b,number,lo,hi,all){ if(digging||all>8&&!confirm(`That is ${all} PRs, one delve after another, from #${lo} up to #${hi}. You can stop or skip whenever you like.

Start the campaign?`)) return; digging=true; document.querySelectorAll('.go,.sh button').forEach(x=>{ if(x.tagName==='BUTTON') x.disabled=true; }); b.textContent='Digging the entrance…'; say('');
  let r; try{ r=await post('/bounty',{repo:D.repo,number,lo,hi}); }catch(e){ r={error:'That did not go through: '+e.message}; }
  digging=false;
  if(r.link&&!r.said){ location.href=r.link; return; }
  if(r.link) say(`<b>#${number} is dug out, but SnarkGirl is not in reach.</b> ${esc(r.said)} Or paste this into any chat with her:
    <span class="line"><code id="line">${esc(r.line)}</code><button onclick="copy(this)">Copy</button><a href="${esc(r.link)}">Open the board</a></span>`);
  else say(esc(r.refused||r.error||'That did not work.'),true);
  load(); }
function say(t,bad){ const e=$('say'); e.innerHTML=t; e.className=t?(bad?'bad':'ok'):''; if(t) e.scrollIntoView({block:'nearest'}); }
async function copy(b){ try{ await navigator.clipboard.writeText($('line').textContent); b.textContent='Copied'; }catch(e){ getSelection().selectAllChildren($('line')); b.textContent='Press Ctrl+C'; } }

/* ===================== the trophy wall ===================== */
function wall(){ news.innerHTML=''; const sum=f=>W.reduce((a,t)=>a+f(t),0), you=t=>t.xp.hand||0, crew=t=>Object.entries(t.xp).reduce((a,[k,v])=>a+(k==='hand'?0:v),0);
  const ts=W.filter(t=>found(F&&F.q||$('q').value,'#'+t.number,t.title,...t.party.map(p=>p.n),t.v?SAID[t.v][2]:'',t.own?'training':''));
  $('main').innerHTML=(H.length?`<h2>Who you travel with</h2><div id="heroes">${H.map(h=>`<div class="he" style="--c:${h.col}">${h.ic} <b>${esc(h.n)}</b> level ${h.lv}<i><u style="width:${(h.xp-h.floor)/(h.next-h.floor)*100}%"></u></i>
      <div class="m">${esc(h.rank)} · ${h.xp}/${h.next} EXP · ${n(h.delves,'delve','delves')}</div></div>`).join('')}</div>`:'')
    +(W.length?`<h2>🏆 Trophies <i>${W.length}</i></h2><div class="m h">${sum(t=>t.slain)} slain · ${sum(t=>t.fled)} fled · ${sum(you)} EXP for you, ${sum(crew)} for your party</div>
      <div id="wall">${ts.map(t=>{ const s=SAID[t.v], models=[...new Set(t.party.map(p=>p.model).filter(Boolean))];
        return `<article class="tr ${t.own?'':esc(t.v||'')}"><div class="tt"><span class="pl" title="${esc((t.place||{}).n||'')}">${t.finale?'🐲':esc((t.place||{}).ic||'🕯️')}</span><div><a class="n" href="${t.now?`/d/${esc(t.id)}/`:esc(t.url||'#')}">#${t.number} ${esc(t.title)}</a>
          <div class="m">${ago(t.at)}${t.visit>1?` · visit ${t.visit}`:''} · ${n(t.round,'round','rounds')}${t.state==='MERGED'?' · 🟣 merged':t.state==='CLOSED'?' · closed':''}</div></div></div>
        <div class="vd">${t.own?`🥋 Training${t.url?', posted as a comment':''}`:s?`${s[0]} ${s[2]}`:t.url?'💬 Posted':'📄 Saved, not posted'}</div>
        <div class="pt">${t.party.map(p=>`<span style="--c:${p.col}" title="${esc(p.n+(p.model?', '+p.model:''))}">${p.ic} ${esc(p.n.replace('The ',''))}${t.xp[p.id]?` <i>+${t.xp[p.id]}</i>`:''}</span>`).join('')}</div>
        ${models.length?`<div class="m">played by ${models.map(esc).join(', ')}</div>`:''}
        <div class="ft"><span>💀 ${t.slain} · 🌫️ ${t.fled}${t.banished?` · 🔥 ${t.banished}`:''}</span><b>${you(t)?`+${you(t)} EXP`:''}</b></div>
        <div class="a">${t.now?`<a href="/d/${esc(t.id)}/">View</a>`:''}${t.url?`<a href="${esc(t.url)}" target="_blank" rel="noopener">Review</a>`:''}${t.now?`<button class="rm" onclick="rm(${jsq(t.id)})">Remove</button>`:''}</div></article>`; }).join('')||'<div class="none">No trophy by that name.</div>'}</div>`
      :'<div class="empty">Nothing on the wall yet. Finish a delve and it goes up here.</div>'); }

/* ===================== loading ===================== */
async function look(now){ clearTimeout(polling);
  try{ const was=D.repo; D=await get('/bounty?repo='+encodeURIComponent(look.repo||'')+(now?'&now=1':'')); if(!F||was!==D.repo||!look.had&&D.prs.length) loadF(); look.had=D.prs.length>0; }
  catch(e){ return; }
  if(!$('filters').contains(document.activeElement)||document.activeElement.tagName!=='SELECT') bar();
  if(!digging) draw();
  if(D.busy) polling=setTimeout(async()=>{ await look(); if(!D.busy) try{ W=await get('/trophies'); if(tab==='wall') draw(); }catch(e){} },1500); }
function pick(r){ look.repo=r; localStorage.setItem('delve_bounty_repo',r); look(); }
async function load(){ try{ L=await get('/sessions'); }catch(e){ say('The table server is closed. Ask SnarkGirl to resume a delve.',true); return; }
  [C,W,H]=await Promise.all(['/campaigns','/trophies','/heroes'].map(u=>get(u).catch(()=>[]))); await look(); }
function go(t){ tab=t; history.replaceState(null,'',{wall:'#trophies',own:'#training'}[t]||'#'); if(D.repo) loadF(); bar(); draw(); }
async function onward(b,id){ b.disabled=true; b.textContent='Digging the way through…'; say('');
  try{ const r=await post('/next',{id}); if(r.link){ location.href=r.link; return; } say(esc(r.refused||r.error),true); }catch(e){ say('That did not go through: '+esc(e.message),true); }
  load(); }
async function rm(id){ const s=L.find(x=>x.id===id); if(!s) return;
  if(!confirm(`Remove the delve for #${s.pr.number}?\n\n`+(s.status!=='finished'?`It is not finished: ${s.slain} slain and ${s.standing} standing will be lost.\n`:'It comes off the trophy wall. The EXP stays.\n')
    +'This deletes its board and its worktree. Reviews you saved are kept.')) return;
  say(''); try{ const r=await post('/remove',{id,force:true}); if(r.refused||r.error) say(esc(r.refused||r.error),true); }catch(e){ say('That did not go through: '+esc(e.message),true); }
  load(); }
look.repo=localStorage.getItem('delve_bounty_repo')||'';
load(); addEventListener('focus',()=>{ if(!digging) load(); });
