const $ = s => document.querySelector(s), $$ = s => [...document.querySelectorAll(s)];
const FILTERS = [["all","全部"],["repaired","修过乱码"],["inferred","从路径推断"],["low","把握不高"],["none","未识别"],["exact","完全相同"],["similar","同名同歌手"],["online","联网补过"],["wma","非 mp3"],["poor","音质差（≤64k）"]];
const HINT = {
  repaired:"对比改前和改后，看还原出的字对不对。", inferred:"标签是空的，歌名或歌手来自文件名和目录名。",
  none:"缺歌名或歌手。可以点播放听一下再手动填，或用声音指纹识别。", low:"需要逐条看，不能批量通过。",
  exact:"去掉标签后音频完全相同，输出时每组只会输出一份。“合并重复的歌”会按声音把同一段录音并成一首。", similar:"歌名歌手相同，可能是现场、翻唱或不同码率。只作提示，由你决定跳过哪一首。",
  poor:"码率很低，音质差，可以另找好的版本。", wma:"输出时转成 mp3，码率略高于原文件。", online:"按歌名、歌手和时长在公开曲库里查到的。"};
const LV = {high:"高",mid:"中",low:"低",none:"未识别"}, NAME = {title:"歌名",artist:"歌手",album:"专辑",albumartist:"专辑歌手",track:"序号",year:"年份",cover:"封面"};
const S = {filter:"all", offset:0, limit:50, rows:[], cur:0, total:0, picked:new Map(), last:null};
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const time = s => s ? `${Math.floor(s/60)}:${String(Math.floor(s%60)).padStart(2,"0")}` : "";
const gb = b => b >= 1e9 ? (b/1e9).toFixed(1)+" GB" : b >= 1e6 ? (b/1e6).toFixed(1)+" MB" : Math.round(b/1e3)+" KB";

async function api(path, body) {
  const r = await fetch("/api/"+path, body === undefined ? {} : {method:"POST", headers:{"Content-Type":"application/json"}, body:JSON.stringify(body)});
  const d = await r.json();
  if (!r.ok) { toast(d.error || "出错了"); throw new Error(d.error); }
  return d;
}
let tt; function toast(m) { const t=$("#toast"); t.textContent=m; t.classList.add("on"); clearTimeout(tt); tt=setTimeout(()=>t.classList.remove("on"),4000); }
function ask(title, text, yes) {
  const d=$("#ask"); d.querySelector("h2").textContent=title; d.querySelector("p").textContent=text; d.querySelector(".main").textContent=yes; d.returnValue=""; d.showModal();
  return new Promise(r => d.addEventListener("close", () => r(d.returnValue==="yes"), {once:true}));
}
const query = () => ({filter:S.filter, status:$("#status").value, level:$("#level").value, q:$("#q").value.trim()});

async function summary() {
  const s = S.sum = await api("summary"), all = s.counts.all, ok = s.status.approved||0;
  $("#n-ok").textContent=ok; $("#n-all").textContent=all; $(".meter i").style.width=(all?ok/all*100:0)+"%";
  $("#filters").innerHTML = FILTERS.map(([k,n]) => `<button data-f="${k}" class="${k===S.filter?"on":""}">${n}<span>${s.counts[k]}</span></button>`).join("");
  $("#o-n").textContent=s.waiting?`还有 ${s.waiting} 首没输出`:ok?"通过的歌都输出了":"还没有通过的歌"; $("#o-go").textContent=s.waiting?`输出 ${s.waiting} 首`:"没有要输出的"; $("#o-go").disabled=!s.waiting; if(!$("#o-dir").value) $("#o-dir").value=s.out||""; if(!$("#s-dir").value) $("#s-dir").value=s.root||"";
  $("#k-ok").textContent = s.own_key ? "已保存" : s.has_key ? "用程序自带的" : "还没有填"; $("#k-no").hidden = !s.own_key; $("#k-own").textContent = s.has_key && !s.own_key ? "程序已自带 key，可以直接用。想用自己的：" : "需要一个 key：";
  $("#h-n").textContent = s.waiting_here ? `会处理 ${s.waiting_here} 首已通过的歌` : "没有要处理的歌"; $("#h-dir").textContent = s.root||"还没有扫描"; $("#h-go").textContent = s.waiting_here ? `处理 ${s.waiting_here} 首` : "没有要处理的"; $("#h-go").disabled = !s.waiting_here || !$("#h-ok").checked;
  $("#tools").innerHTML = `ffmpeg（转换 wma）：${s.tools.ffmpeg?"可用":"没找到"}<br>fpcalc（计算声音指纹）：${s.tools.fpcalc?"可用":"没找到"}`;
  const o = Object.entries(s.others).sort((a,b)=>b[1]-a[1]).map(([e,n])=>`${esc(e)} ${n}`).join("、");
  $("#s-info").innerHTML = all ? `<p style="margin:14px 0 0">现有 ${all} 首，共 ${gb(s.size)}。${o?`其他文件只列出、不处理：${o}。`:""}</p>` : "";
  $("#runs").innerHTML = s.runs.length ? `<table>${s.runs.map(r=>`<tr><td>${esc(r.run)}</td><td>${r.here?"原文件夹 · ":""}成功 ${r.ok}${r.failed?`，<a href="#" data-failed="${esc(r.run)}">失败 ${r.failed}</a>`:""}${r.undone?`，已撤销 ${r.undone}`:""}</td><td style="text-align:right">${r.ok>r.undone?`<button data-undo="${esc(r.run)}" data-n="${r.ok-r.undone}" ${r.here?"data-here=1":""}>撤销</button>`:""}</td></tr>`).join("")}</table>` : `<p>还没有输出过。</p>`;
}
async function load() {
  const d = await api("tracks?"+new URLSearchParams({...query(), offset:S.offset, limit:S.limit}));
  S.rows=d.rows; S.total=d.total; S.batch=d.batch; S.cur=Math.min(S.cur, Math.max(0,d.rows.length-1)); draw();
}
function draw() {
  $("#hint").textContent = HINT[S.filter]||""; $("#hint").hidden=!HINT[S.filter];
  $("#batch").textContent=`通过把握高的 ${S.batch} 首`; $("#batch").disabled=!S.batch;
  $("#page").textContent = S.total ? `${S.offset+1}–${S.offset+S.rows.length}，共 ${S.total} 首` : "";
  $("#prev").disabled=!S.offset; $("#next").disabled=S.offset+S.limit>=S.total;
  let g; const key={exact:"dup_exact",similar:"dup_similar"}[S.filter];
  $("#rows").innerHTML = S.rows.map((r,i) => {
    const p=r.proposal, v=k=>p[k]?.value, t=r.tags, i0=r.path.lastIndexOf("/");
    const old=[t.title,t.artist,t.album].filter(Boolean).map(esc).join(" · ");
    const why={}; for(const k of ["title","artist","album","track","year","cover"]) if(p[k] && p[k].basis!=="原标签") (why[p[k].basis]??=[]).push(NAME[k]);
    const first = key && r[key]!==g && i; g=r[key];
    return `<tr data-i="${i}" class="${i===S.cur?"cur":""} ${first?"group":""}">
      <td class="pick"><input type="checkbox" data-pick aria-label="选中" ${S.picked.has(r.id)?"checked":""}><button class="play" data-a="play" aria-label="试听">${S.playing===r.id?"❚❚":"▶"}</button></td>
      <td><div class="old">${old||"<em>标签是空的</em>"}</div><div class="path">${esc(r.path.slice(0,i0+1))}<b>${esc(r.path.slice(i0+1))}</b></div></td>
      <td class="new"><b>${v("title")?esc(v("title")):'<span class="miss">缺歌名</span>'}</b><div>${v("artist")?esc(v("artist")):'<span class="miss">缺歌手</span>'}</div><small>${[v("album"),v("year")].filter(Boolean).map(esc).join(" · ")}</small></td>
      <td class="why">${Object.entries(why).map(([b,k])=>`<div>${k.join("、")}：${esc(b)}</div>`).join("")||"<div>原标签</div>"}<div>${[time(r.duration), r.bitrate&&r.bitrate+"k", r.size&&gb(r.size), r.dup_exact&&S.filter!=="exact"&&"有相同文件", r.dup_similar&&S.filter!=="similar"&&"有同名歌", r.error&&"读取出错"].filter(Boolean).map(x=>`<span class="tag">${esc(x)}</span>`).join("")}</div></td>
      <td><span class="lv ${r.level}">${LV[r.level]||""}</span></td>
      <td><div class="act">${r.status==="pending"?`<button data-a="edit">改</button><button data-a="skip">跳过</button><button data-a="del">删除</button><button data-a="ok" ${r.level==="none"?"disabled":""}>通过</button>`:`<span class="hint">${{approved:"已通过",skipped:"已跳过",merged:"已合并"}[r.status]}</span>${r.status==="skipped"?`<button data-a="del">删除</button>`:""}<button data-a="back">退回</button>`}</div></td></tr>`;
  }).join("") || `<tr><td colspan="6" class="empty">${S.sum?.counts.all?"这一组没有要处理的歌。":"还没有扫描。到“扫描与设置”里选音乐文件夹。"}</td></tr>`;
  bulk();
}
async function mark(r, status) { S.picked.delete(r.id); await api("status",{ids:[r.id],status}); await Promise.all([load(),summary()]); }
const A = $("#audio"), clock = s => time(s) || "0:00"; let dragging = false;
function play(r) {
  if (S.loaded !== r.id) {
    S.loaded = r.id; A.src = "/api/audio/" + r.id;
    $("#p-bar").value = 0; $("#p-bar").max = r.duration || 1; $("#p-now").textContent = "0:00"; $("#p-all").textContent = clock(r.duration);
    $("#p-name").textContent = [r.proposal.title?.value || r.path.split("/").pop(), r.proposal.artist?.value].filter(Boolean).join(" · ");
    $("#p-name").title = r.path; $("#player").hidden = false; document.body.classList.add("playing");
  } else if (!A.paused) return A.pause();
  A.play().catch(e => { if (e.name !== "AbortError") { toast("这首放不出来"); unload(); } });
}
function unload() { A.pause(); A.removeAttribute("src"); S.loaded = S.playing = null; $("#player").hidden = true; document.body.classList.remove("playing"); marks(); }
function marks() {
  $$("#rows tr[data-i]").forEach(t => t.querySelector(".play").textContent = S.playing && S.rows[t.dataset.i]?.id === S.playing ? "❚❚" : "▶");
  $("#p-go").textContent = S.playing ? "❚❚" : "▶";
}
const seek = t => { if (S.loaded && isFinite(A.duration)) A.currentTime = Math.max(0, Math.min(A.duration - 0.5, t)); };
A.onplay = () => { S.playing = S.loaded; marks(); };
A.onpause = A.onended = () => { S.playing = null; marks(); };
A.ondurationchange = () => { if (isFinite(A.duration)) { $("#p-bar").max = A.duration; $("#p-all").textContent = clock(A.duration); } };
A.ontimeupdate = () => { if (!dragging) { $("#p-bar").value = A.currentTime; $("#p-now").textContent = clock(A.currentTime); } };
$("#p-bar").oninput = e => { dragging = true; $("#p-now").textContent = clock(+e.target.value); };
$("#p-bar").onchange = e => { dragging = false; seek(+e.target.value); e.target.blur(); };
$("#p-go").onclick = e => { A.paused ? A.play() : A.pause(); e.currentTarget.blur(); };
function edit(r) {
  const d=$("#edit"), f=d.querySelector("form"); $("#e-path").textContent=r.path;
  for(const k of ["title","artist","album","track","year"]) f[k].value=r.proposal[k]?.value??"";
  d.returnValue=""; d.showModal();
  d.addEventListener("close", async()=>{ if(!["save","ok"].includes(d.returnValue)) return;
    const fields={}; for(const k of ["title","artist","album","track","year"]) fields[k]=f[k].value;
    const x=await api("edit",{id:r.id,fields}); if(d.returnValue==="ok"&&x.level!=="none") await mark(r,"approved"); else {await load();summary()} },{once:true});
}
async function del(r) {
  const n=r.path.split("/").pop();
  if(!await ask("删除这首歌？",`把原文件“${n}”移到废纸篓${r.copies?`，连同并进来的 ${r.copies} 份重复`:""}。清空废纸篓之前可以放回。`,"删除")) return;
  if(S.loaded===r.id)unload();
  const x=await api("delete",{ids:[r.id],confirm:true}); S.picked.delete(r.id); toast(`移走了 ${x.moved} 个文件`); await Promise.all([load(),summary()]);
}
function act(a, r) { ({del:()=>del(r),play:()=>play(r),edit:()=>edit(r),ok:()=>r.level!=="none"&&mark(r,"approved"),skip:()=>mark(r,"skipped"),back:()=>mark(r,"pending")})[a](); }
// ---------- 多选 ----------
function bulk() {
  const n=S.picked.size, ps=[...S.picked.values()], has=(...s)=>ps.some(r=>s.includes(r.status));
  $("#bulk").hidden=!n; $("#b-n").textContent=`已选 ${n} 首`; $("#b-all").textContent=`选中这一组全部 ${S.total} 首`; $("#b-all").hidden=n>=S.total;
  const on={edit:has("pending"),skip:has("pending"),ok:has("pending"),back:has("approved","skipped","merged"),del:has("pending","skipped")};
  $$("#bulk [data-b]").forEach(b=>b.disabled=!on[b.dataset.b]);
  const here=S.rows.filter(r=>S.picked.has(r.id)).length, c=$("#pick-page"); c.checked=here>0&&here===S.rows.length; c.indeterminate=here>0&&here<S.rows.length;
  $$("#rows tr[data-i]").forEach(t=>t.querySelector("[data-pick]").checked=S.picked.has(S.rows[t.dataset.i].id));
}
function pick(i, on, range) {
  const [a,b]=range&&S.last!==null?[Math.min(i,S.last),Math.max(i,S.last)]:[i,i];
  for(let k=a;k<=b;k++) on?S.picked.set(S.rows[k].id,S.rows[k]):S.picked.delete(S.rows[k].id);
  S.last=i; bulk();
}
$("#pick-page").onclick=e=>{S.rows.forEach(r=>e.target.checked?S.picked.set(r.id,r):S.picked.delete(r.id));bulk();e.target.blur()};
$("#b-none").onclick=()=>{S.picked.clear();bulk()};
$("#b-all").onclick=async()=>{const q=query(),all=[]; for(let o=0;;o+=200){const d=await api("tracks?"+new URLSearchParams({...q,offset:o,limit:200}));all.push(...d.rows);if(!d.rows.length||all.length>=d.total)break} all.forEach(r=>S.picked.set(r.id,r));bulk()};
$("#bulk").onclick=async e=>{
  const a=e.target.dataset.b; if(!a)return;
  const want={edit:["pending"],skip:["pending"],ok:["pending"],back:["approved","skipped","merged"],del:["pending","skipped"]}[a];
  const rows=[...S.picked.values()].filter(r=>want.includes(r.status)), ids=rows.map(r=>r.id), n=ids.length, rest=S.picked.size-n, note=rest?`另外 ${rest} 首的状态不适用，不会动。`:"";
  const done=async m=>{toast(m);S.picked.clear();S.last=null;S.offset=0;await Promise.all([load(),summary()])};
  if(a==="edit"){
    const d=$("#many"), f=d.querySelector("form"); f.reset(); $("#m-text").textContent=`改选中的 ${n} 首，空着的不改。${note}`; d.returnValue=""; d.showModal();
    d.addEventListener("close",async()=>{ if(d.returnValue!=="save")return; const fields={}; for(const k of ["artist","album","year"]) if(f[k].value.trim()) fields[k]=f[k].value.trim();
      if(!Object.keys(fields).length) return toast("什么都没填，没有改动");
      await api("edit",{ids,fields}); toast(`改了 ${n} 首，还没有通过`); const keep=new Set(S.picked.keys()); await Promise.all([load(),summary()]); S.rows.forEach(r=>keep.has(r.id)&&S.picked.set(r.id,r)); bulk(); },{once:true});
    return;
  }
  if(a==="del"){
    const more=rows.reduce((s,r)=>s+(r.copies||0),0);
    if(!await ask(`删除这 ${n} 首歌？`,`把原文件移到废纸篓${more?`，连同并进来的 ${more} 份重复`:""}。清空废纸篓之前可以放回。${note}\n\n${rows.slice(0,12).map(r=>r.path.split("/").pop()).join("\n")}${n>12?`\n…… 共 ${n} 首`:""}`,"删除")) return;
    if(ids.includes(S.loaded))unload();
    return done(`移走了 ${(await api("delete",{ids,confirm:true})).moved} 个文件`);
  }
  if(a==="ok"&&!await ask(`通过这 ${n} 首？`,`会按“改后”显示的信息输出，通过后还能退回。缺歌名或歌手的会留下。${note}`,"通过")) return;
  const r=await api("status",{status:{ok:"approved",skip:"skipped",back:"pending"}[a],ids});
  done(`${{ok:"通过",skip:"跳过",back:"退回"}[a]}了 ${r.changed} 首${r.missing.length?`，${r.missing.length} 首缺歌名或歌手，没有通过`:""}`);
};
$("#rows").onclick=e=>{const tr=e.target.closest("tr[data-i]"); if(!tr)return; S.cur=+tr.dataset.i; if(e.target.matches("[data-pick]")){pick(S.cur,e.target.checked,e.shiftKey);e.target.blur()} const b=e.target.closest("[data-a]"); $$("#rows tr").forEach(x=>x.classList.toggle("cur",x===tr)); if(b) act(b.dataset.a,S.rows[S.cur])};
addEventListener("keydown",e=>{ if(e.target.closest("input,select,button,dialog")||$("#review").hidden||e.metaKey||e.ctrlKey||!S.rows.length)return;
  const r=S.rows[S.cur], k=e.key;
  if(k==="ArrowDown"||k==="ArrowUp"){S.cur=Math.max(0,Math.min(S.rows.length-1,S.cur+(k==="ArrowDown"?1:-1)));draw();$("tr.cur")?.scrollIntoView({block:"nearest"})}
  else if(k==="Enter"&&r.status==="pending")act("ok",r); else if(k==="s"&&r.status==="pending")act("skip",r); else if(k==="x")pick(S.cur,!S.picked.has(r.id)); else if(k==="Delete"||k==="Backspace"){if(r.status==="pending"||r.status==="skipped")del(r)} else if((k==="ArrowLeft"||k==="ArrowRight")&&S.loaded)seek(A.currentTime+(k==="ArrowLeft"?-10:10)); else if(k===" ")play(r); else return; e.preventDefault()});
const reset=()=>{S.offset=0;S.cur=0;S.last=null;S.picked.clear();load()};
$("#filters").onclick=e=>{const b=e.target.closest("[data-f]");if(b){S.filter=b.dataset.f;$$("#filters button").forEach(x=>x.classList.toggle("on",x===b));reset()}};
$("#status").onchange=$("#level").onchange=reset; let qt; $("#q").oninput=()=>{clearTimeout(qt);qt=setTimeout(reset,250)};
$("#prev").onclick=()=>{S.last=null;S.offset-=S.limit;S.cur=0;load()}; $("#next").onclick=()=>{S.last=null;S.offset+=S.limit;S.cur=0;load();scrollTo(0,0)};
$("#batch").onclick=async()=>{ if(await ask(`通过 ${S.batch} 首？`,"只包括当前这一组里把握高、还没处理的歌。通过后还能退回，也不会改动原文件。","通过")){const r=await api("status",{status:"approved",batch:query()});toast(`通过了 ${r.changed} 首`);S.offset=0;await Promise.all([load(),summary()])}};
$("#lookup").onclick=async()=>{ const n=Math.max(1,Math.round(S.total*4/60)); if(await ask("联网核实？",`对当前这一组里待确认的歌，按歌名、歌手查公开曲库，补专辑、年份和封面。只发送歌名、歌手${S.sum.has_key?"和声音指纹":""}，不上传音频。对方限速，${S.total} 首大约要 ${n} 分钟，可以随时停止。`,"开始")){await api("lookup",query());poll()}};
$("#merge").onclick=async()=>{ if(await ask("合并重复的歌？","按声音找出同一段录音，每组留音质最好的一首，其余标成“已合并”，不再输出，缺的信息互相补齐。选过输出文件夹的，也会和里面已有的歌比对。原文件不改动，可以逐首退回。歌名互相矛盾又判断不了的不合并。","合并")){await api("merge",{});poll()}};
$("#tabs").onclick=e=>{const t=e.target.dataset.tab;if(!t)return;$$("#tabs button").forEach(b=>b.classList.toggle("on",b===e.target));for(const m of["review","out","set"])$("#"+m).hidden=m!==t;if(t==="out")wma();if(t==="set")batches();summary()};
async function batches() {
  const l=await api("batches");
  $("#batches").innerHTML=l.length?`<table>${l.map(b=>`<tr><td style="white-space:nowrap">${b.name.replace(/^(\d{4})(\d\d)(\d\d)-(\d\d)(\d\d).*/,"$1-$2-$3 $4:$5")} 存档</td><td class="path">${b.count} 首 · ${esc(b.root||"")}</td><td style="text-align:right"><button data-name="${esc(b.name)}">切回来</button></td></tr>`).join("")}</table>`:"";
}
$("#n-go").onclick=async()=>{ if(await ask("开始新的一批？","现在的记录会存档，页面清空，再扫描新的文件夹就行。歌曲文件不受影响。\n\n输出到同一个文件夹时，会自动和里面已有的歌比对，重复的不再输出。要撤销以前的输出，切回那一批就可以。","开始")){await api("batch",{});location.reload()} };
$("#batches").onclick=async e=>{ const n=e.target.dataset.name; if(n&&await ask("切回这一批？","现在的记录会先存档，再换成这一批。歌曲文件不受影响。","切回来")){await api("batch",{name:n});location.reload()} };
$("#s-go").onclick=async()=>{await api("scan",{folder:$("#s-dir").value});poll()};
$("#k-go").onclick=async()=>{ const b=$("#k-go"); b.disabled=true; try{await api("settings",{acoustid_key:$("#k").value});$("#k").value="";summary();toast("验证通过，已保存在本机")}finally{b.disabled=false} };
$("#k-no").onclick=async()=>{ if(await ask("清除已保存的 key？","清除后不能再靠声音认歌，要用时得重新粘贴。已经整理好的歌不受影响。","清除")){await api("settings",{clear:true});summary();toast("已清除")} };
$("#o-go").onclick=async()=>{ if(!$("#o-dir").value.trim())return toast("先填输出文件夹"); await api("export",{folder:$("#o-dir").value.trim()});poll()};
$("#h-ok").onchange=()=>{$("#h-go").disabled=!S.sum.waiting_here||!$("#h-ok").checked};
$$("[name=mode]").forEach(x=>x.onchange=()=>{const h=$("[name=mode]:checked").value==="here"; $("#m-new").hidden=h; $("#m-here").hidden=!h});
$("#h-go").onclick=async()=>{ if(await ask(`直接改动 ${S.sum.waiting_here} 首原文件？`,`文件夹：${S.sum.root}\n\nmp3 换标签；其他格式转成 mp3，原文件移到废纸篓。`,"开始处理")){await api("here",{confirm:true});$("#h-ok").checked=false;poll()} };
$$(".pick-dir").forEach(b=>b.onclick=async()=>{ b.disabled=true; try{const r=await api("pick",{}); if(r.folder)$("#"+b.dataset.for).value=r.folder}finally{b.disabled=false} });
$("#z-go").onclick=async()=>{ if(!$("#s-dir").value.trim())return toast("先在上面选音乐文件夹"); await api("unpack",{folder:$("#s-dir").value.trim(),out:$("#z-dir").value.trim()});poll() };
$("#quit").hidden=location.search==="?window";       // 独立窗口直接关窗口
$("#quit").onclick=async()=>{ if(await ask("退出曲有名？","后台服务会停止，已保存的结果不受影响。下次重新打开程序就行。","退出")){A.pause();await api("quit",{});document.body.innerHTML='<p class="empty">已退出，可以关掉这个页面。</p>'} };
$("#runs").onclick=async e=>{ const u=e.target.dataset.undo,f=e.target.dataset.failed;
  if(u&&await ask(...e.target.dataset.here?["撤销这次处理？","把 mp3 原来的标签装回去。处理后你又改过的不动；转换过的歌，原文件在废纸篓里，要自己放回。","撤销"]:["撤销这次输出？",`把输出的 ${e.target.dataset.n} 个新文件移到废纸篓。原文件不受影响；输出后你又改过的文件会保留。`,"撤销"])){await api("undo",{run:u});poll()}
  if(f){e.preventDefault();const l=await api("failed?run="+f);ask("没有输出的歌",l.map(x=>x.src.split("/").pop()+"："+x.note).join("\n"),"知道了")}};
const tail = p => p.split("/").slice(-3).join("/");
async function changes() {
  const c=await api("changes"), u=c.update, d=c.drop, n=c.rename, el=$("#changes"); if(!u.length&&!d.length&&!n.length){el.innerHTML="<p>没有要更新的。</p>";return}
  el.innerHTML=`<div class="scroll"><table>${u.map(r=>`<tr><td style="white-space:nowrap">改信息</td><td class="path">${esc(r.old)}<br><b>${esc(r.new)}</b></td></tr>`).join("")}${d.map(r=>`<tr><td style="white-space:nowrap">重复</td><td class="path">${esc(tail(r.dst))}（${r.bitrate}k）<br><b>保留 ${esc(tail(r.keep))}（${r.keep_bitrate}k）</b></td></tr>`).join("")}${n.map(r=>`<tr><td style="white-space:nowrap">改文件名</td><td class="path">${esc(r.old)}<br><b>${esc(r.new)}</b></td></tr>`).join("")}</table></div><div class="row"><span>改信息 ${u.length} 首，去重复 ${d.length} 首，改文件名 ${n.length} 首</span><span class="grow"></span><button id="c-go">确认更新</button></div>`;
  $("#c-go").onclick=async()=>{if(await ask("更新已输出的文件？",`${u.length} 首按新信息重写，旧的一份移到废纸篓；${d.length} 首重复的移到废纸篓；${n.length} 首只改文件夹和文件的名字，标签不动。你在输出后自己改过的文件不动。`,"更新")){await api("changes",{confirm:true});poll()}};
}
async function wma() {
  changes();
  const l=await api("converted"), el=$("#wma"); if(!l.length){el.innerHTML="<p>还没有转换过的 wma。</p>";return}
  el.innerHTML=`<div class="scroll"><table>${l.map(r=>`<tr><td style="width:30px"><input type="checkbox" value="${r.id}" data-s="${r.size}"></td><td class="path">${esc(r.path)}</td><td>${r.bitrate}k</td><td>${gb(r.size)}</td></tr>`).join("")}</table></div><div class="row"><label><input type="checkbox" id="w-all"> 全选 ${l.length} 个，共 ${gb(l.reduce((a,r)=>a+r.size,0))}</label><span class="grow"></span><button id="w-go" disabled>移到废纸篓</button></div>`;
  const sel=()=>[...el.querySelectorAll("table input:checked")]; el.onchange=e=>{if(e.target.id==="w-all")el.querySelectorAll("table input").forEach(x=>x.checked=e.target.checked);$("#w-go").disabled=!sel().length};
  $("#w-go").onclick=async()=>{const s=sel();if(await ask(`把 ${s.length} 个原 wma 移到废纸篓？`,`共 ${gb(s.reduce((a,x)=>a+ +x.dataset.s,0))}。转换后的 mp3 会保留。需要时可以从废纸篓放回。`,"移到废纸篓")){const r=await api("trash",{ids:s.map(x=>+x.value),confirm:true});toast(`移走了 ${r.moved} 个`);wma()}};
}
let polling; async function poll() {
  if(polling)return; polling=true;
  for(let first=true;;first=false){ const j=await api("job"), el=$("#job");
    if(!j.running){el.hidden=true; polling=false; if(first&&!j.result&&!j.error)return;
      if(j.error)toast(`${j.name}没有完成：${j.error}`); else if(j.result){const r=j.result;toast({扫描:`扫描完成，${r.audio} 首`,联网识别:`联网核实完成：补全或核实 ${r.improved} 首，没查到 ${r.not_found} 首${r.failed?`，网络失败 ${r.failed} 首`:""}`,合并重复:`合并了 ${r.merged} 首${r.conflicts?`，${r.conflicts} 组歌名矛盾没有合并`:""}`,更新已输出:`改了 ${r.updated} 首，去掉重复 ${r.dropped} 首，改文件名 ${r.renamed} 首${r.kept?.length?`，${r.kept.length} 首没有动`:""}`,处理:`处理成功 ${r.ok} 首${r.failed?`，失败 ${r.failed} 首`:""}`,解压:`${r.zips} 个 zip，解出 ${r.audio} 首${r.audio?"。接着点“开始扫描”":""}`,输出:`输出成功 ${r.ok} 首${r.known?`，${r.known} 首输出文件夹里已经有了，没有重复输出`:""}${r.failed?`，失败 ${r.failed} 首`:""}`,撤销:`${r.restored?`还原了 ${r.restored} 首的标签`:`移走了 ${r.moved} 个文件`}${r.kept?.length?`，${r.kept.length} 个没有动`:""}`}[j.name]); if(j.name==="解压"){if(r.audio)$("#s-dir").value=r.out;if(r.notes.length)ask("解压结果",r.notes.join("\n")+(r.audio?"\n\n接着点“开始扫描”，扫描解压出来的文件夹。":""),"知道了")}}
      S.offset=0; await Promise.all([load(),summary()]); if(!$("#out").hidden)wma(); return}
    el.hidden=false; el.querySelector("span").textContent=`${j.name} ${j.done}/${j.total}`; const p=el.querySelector("progress"); p.max=j.total||1; p.value=j.done; $("#stop").hidden=j.name==="扫描"||j.name==="撤销"||j.name==="合并重复";
    await new Promise(r=>setTimeout(r,700)) }
}
$("#stop").onclick=()=>api("stop",{});
summary().then(load); api("job").then(j=>j.running&&poll());
