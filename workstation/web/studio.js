const $ = (id) => document.getElementById(id);
const audio = $("audio");
const names = {clean:"Clean melodic phrase",drone:"Melody with drone",meend:"Continuous glide · Meend",
  taan:"Rapid phrase · Taan-like","ambiguous-tonic":"Ambiguous Sa","missing-observation":"Missing observation",
  "incorrect-context":"Contradictory Raga clue",correction:"Corrected Sa"};
const swaras = ["S","r","R","g","G","m","M","P","d","D","n","N"];
const hindi = {S:"सा",r:"रे̲",R:"रे",g:"ग̲",G:"ग",m:"म",M:"म̍",P:"प",d:"ध̲",D:"ध",n:"नि̲",N:"नि"};
const paluskar = {...hindi,r:"र्",g:"ग्",M:"मा",d:"ध्",n:"न्"};
const state = {local:false,doc:null,evidence:null,project:null,items:[],mode:"demo",style:"bhatkhande",
  units:"hz",selected:null,activeFrame:null,window:null,loop:false,job:null,past:[],future:[],manuallyEdited:false,alternative:null};
const clamp=(v,a,b)=>Math.min(Math.max(v,a),b);
let fileUrl = null;
let messageTimer = null;

function text(tag,content,classes) {
  const el=document.createElement(tag);
  if(classes) el.className=classes;
  el.textContent=content;
  return el;
}
function button(label,action) {
  const b=text("button",label,"list-line");
  b.type="button"; b.addEventListener("click",action);
  return b;
}
function hint(id,value) { $(id).textContent=value; }
function displayTime(seconds) {
  if(!Number.isFinite(seconds)) return "0:00.00";
  return `${Math.floor(seconds/60)}:${(seconds%60).toFixed(2).padStart(5,"0")}`;
}
function notice(message,error=false,persistent=false) {
  clearTimeout(messageTimer);
  const element=$("studio-status");
  element.hidden=!message;
  element.classList.toggle("error",error);
  element.textContent=message??"";
  if(message&&!persistent) messageTimer=setTimeout(()=>{element.hidden=true},6500);
}
async function fetchJson(url,options={}) {
  const request={...options,headers:{...(options.method?{"X-SwaraLipi-Local":"1"}:{}),...options.headers}};
  const response=await fetch(url,request);
  if(!response.ok) {
    const result=await response.json().catch(()=>({}));
    throw new Error(result.error??("Request failed ("+response.status+")"));
  }
  return response.json();
}
const post=(url,data)=>fetchJson(url,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(data)});
function source() {return state.doc?.source ?? state.project?.metadata ?? null;}
function nativeSeconds(sample) {return sample/(source()?.sample_rate??1);}
function view() {return state.window??source()?.span??[0,1];}
function seekSample(sample) {
  const duration=audio.duration||nativeSeconds(source()?.sample_count??0);
  audio.currentTime=clamp(nativeSeconds(sample),0,duration);
  updateClock();
}
function closeAudio(){
  audio.pause();
  if(fileUrl){URL.revokeObjectURL(fileUrl);fileUrl=null}
}
function loadAudio(url){closeAudio();audio.src=url;audio.load();}

async function loadDemo(id) {
  const row=state.items.find((entry)=>entry.id===id);
  if(!row) return;
  const [doc,evidence]=await Promise.all([fetchJson("demos/"+row.analysis),fetchJson("demos/"+row.evidence)]);
  state.mode="demo";state.doc=doc;state.evidence=evidence;state.project=null;state.window=null;
  state.selected=null;state.activeFrame=null;state.past=[];state.future=[];state.manuallyEdited=false;
  state.alternative=null;
  try {
    const saved=JSON.parse(localStorage.getItem("swaralipi-review-"+id)??"null");
    if(saved?.origin_revision===doc.revision && Array.isArray(saved.analysis.notation?.roman)) {
      state.doc=saved.analysis;state.manuallyEdited=true;state.past=[doc]
    }
  } catch { /* A stale or unavailable browser cache does not block the demo. */ }
  $("demo").value=id;
  loadAudio("demos/"+row.wave);
  hint("recording-title",names[id]??id);
  render();
}
async function openProject(key,reloadAudio=true) {
  const project=await fetchJson("/api/projects/"+key);
  const evidence=project.evidence_ref?await fetchJson("/api/projects/"+key+"/evidence"):null;
  state.project=project;state.doc=project.analysis;state.evidence=evidence;state.mode="local";
  state.window=null;state.past=[];state.future=[];state.manuallyEdited=false;
  state.alternative=null;
  if(reloadAudio){loadAudio("/api/projects/"+key+"/audio");state.selected=null;state.activeFrame=null;state.previewWaveform=null}
  hint("recording-title",project.name);
  $("demo").value="";
  render();
}
function peakArray(fileBuffer) {
  const bytes=new DataView(fileBuffer);
  const word=(o)=>String.fromCharCode(...new Uint8Array(fileBuffer,o,4));
  if(bytes.byteLength<44||word(0)!=="RIFF"||word(8)!=="WAVE") throw Error("Select a PCM WAV.");
  let fmt,data;
  for(let off=12;off+8<=bytes.byteLength;) {
    const n=bytes.getUint32(off+4,true);
    if(off+8+n>bytes.byteLength) throw Error("WAV chunk extends beyond the file.");
    if(word(off)==="fmt "&&n>=16)fmt=off+8;
    if(word(off)==="data"){data=[off+8,n];break}
    off+=8+n+(n%2);
  }
  if(!fmt||!data||bytes.getUint16(fmt,true)!==1||bytes.getUint16(fmt+14,true)!==16)
    throw Error("Browser preview supports 16-bit PCM WAV. Use the local worker for other PCM widths.");
  const channels=bytes.getUint16(fmt+2,true), rate=bytes.getUint32(fmt+4,true);
  if(channels<1||channels>8||rate<8000||rate>96000) throw Error("Unsupported WAV clock or channel count.");
  const count=Math.floor(data[1]/(channels*2));
  if(!count) throw Error("The WAV contains no samples.");
  const step=Math.max(1,Math.ceil(count/480));
  const peaks=[];
  for(let a=0;a<count;a+=step){
    const b=Math.min(count,a+step);let low=1,high=-1;
    for(let i=a;i<b;i++){
      let sum=0;
      for(let c=0;c<channels;c++)sum+=bytes.getInt16(data[0]+(i*channels+c)*2,true)/32768;
      const v=sum/channels;low=Math.min(low,v);high=Math.max(high,v);
    }
    peaks.push([a,b,low,high]);
  }
  return {rate,count,peaks};
}
async function importAudio(file){
  if(!file)return;
  if(state.job){notice("Finish or cancel the current analysis before changing recordings.",true);return}
  notice("Reading the recording…",false,true);
  if(state.local) {
    const project=await fetchJson("/api/projects",{method:"POST",body:file,headers:{"X-Audio-Name":encodeURIComponent(file.name)}});
    await openProject(project.id);
    try {
      if(file.size<16_000_000){
        const parsed=peakArray(await file.arrayBuffer());
        state.previewWaveform=parsed.peaks;draw();
      }
    } catch { /* The local decoder will prepare the analysis waveform. */ }
    notice("Recording imported. Select Analyze view to start.");
  } else {
    if(file.size>32_000_000)throw Error("The browser-only recording limit is 32 MB.");
    const buffer=await file.arrayBuffer();
    const {rate,count,peaks}=peakArray(buffer);
    const hash=Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256",buffer)),n=>n.toString(16).padStart(2,"0")).join("");
    const url=URL.createObjectURL(file);
    loadAudio(url);fileUrl=url;
    state.mode="browser";state.project=null;state.evidence=null;state.manuallyEdited=false;state.past=[];state.future=[];
    state.selected=null;state.activeFrame=null;state.window=null;
    state.doc={source:{id:hash,sample_rate:rate,sample_count:count,span:[0,count]},waveform:peaks,
      contour:[],notation:{bhatkhande:[],roman:[],paluskar:[]},gestures:[],tone:null,correction_history:[]};
    hint("recording-title",file.name);$("demo").value="";render();
    notice("Browser preview only. Open the local workstation for acoustic analysis.");
  }
}

function render() {
  const s=source(),doc=state.doc;
  if(!s) return;
  hint("recording-kind",state.mode==="demo"?"Synthetic demonstration":state.mode==="browser"?"Browser audio preview":"Local recording");
  hint("recording-detail",`${(s.sample_rate/1000).toLocaleString()} kHz · ${displayTime(nativeSeconds(s.sample_count))} · Original sample clock`);
  hint("duration",displayTime(nativeSeconds(s.sample_count)));
  const [a,b]=view();
  hint("range-label",`${nativeSeconds(a).toFixed(2)}–${nativeSeconds(b).toFixed(2)} s`);
  $("analyse").disabled=state.mode!=="local";
  $("analysis-provider").hidden=state.mode!=="local";
  $("analysis-provider").disabled=Boolean(state.job);
  $("analyse").textContent=state.job?"Cancel analysis":"Analyze view";
  $("open-project").disabled=!state.local;
  $("backend-button").disabled=state.mode!=="local"||Boolean(state.job);
  $("inspector-state").textContent=state.mode==="demo"?"Synthetic":state.mode==="browser"?"Preview":"Experimental";
  $("sa-form").hidden=state.mode==="browser";
  $("sa-drift").hidden=state.mode!=="local"||!doc;
  $("sa-drift").disabled=Boolean(state.job);
  $("raga-button").disabled=state.mode!=="local"||!doc;
  $("rhythm-button").disabled=state.mode!=="local"||!doc;
  $("target-button").disabled=!doc||state.mode!=="local";
  const hs=doc?.tonic?.hypotheses??[];
  const confirmed=hs.find((h)=>h.octave_status==="user-confirmed");
  if(document.activeElement!==$("sa"))$("sa").value=confirmed?Number(confirmed.anchors[0][1].toFixed(3)):"";
  hint("tonic-status",(doc?.tonic?.status??"Awaiting analysis").replaceAll("-"," "));
  const tonicList=$("tonics");tonicList.replaceChildren();
  for(const h of hs.slice(0,5)){
    const hz=h.anchors[0][1];
    const last=h.anchors.at(-1)[1];
    const frequency=h.anchors.length>1?`${hz.toFixed(2)} → ${last.toFixed(2)} Hz`:`${hz.toFixed(2)} Hz`;
    tonicList.append(button(`${frequency} · ${h.octave_status==="user-confirmed"?"confirmed":"conditional"}`,()=>{
      $("sa").value=hz.toFixed(4);$("sa").focus();
    }));
  }
  if(!confirmed){
    for(const proposal of (doc?.backend?.tonic_alternatives??[]).slice(0,4)){
      if(!Number.isFinite(proposal.hz)||hs.some(h=>Math.abs(1200*Math.log2(h.anchors[0][1]/proposal.hz))<35))continue;
      tonicList.append(button(`${proposal.hz.toFixed(2)} Hz · ${proposal.condition}`,()=>{
        $("sa").value=proposal.hz.toFixed(4);$("sa").focus();
      }));
    }
  }
  const predicted=doc?.raga?.ranked_clues??[];
  hint("raga-info",predicted.length?predicted.map((r)=>`${r.id} · ${r.support} compatible / ${r.contradiction} contrary`).join(" | "):"Unknown. No verified Raga assignment.");
  const pulseList=$("pulse-candidates");pulseList.replaceChildren();
  for(const p of (doc?.rhythm?.pulse_candidates??[]).slice(0,3)){
    if(Number.isFinite(p.bpm))pulseList.append(button(`${p.bpm.toFixed(1)} BPM · onset spacing`,()=>openRhythm(p.bpm)));
  }
  hint("rhythm-info",doc?.rhythm?.status==="manual alignment"?
    `${doc.rhythm.cycle_length} Matra · Sam at ${nativeSeconds(doc.rhythm.sam_sample).toFixed(2)} s`:
    doc?.rhythm?.status==="user marked free rhythm"?"Free rhythm · user marked":"Unknown. Set tempo and Sam to align the score.");
  const target=doc?.target;
  hint("target",target?target.performer_or_instrument+(target.reference_phrase?" · phrase "+
    nativeSeconds(target.reference_phrase[0]).toFixed(2)+"–"+nativeSeconds(target.reference_phrase[1]).toFixed(2)+" s":""):
    "No performer or instrument reference selected.");
  hint("backend",state.evidence?.backend?.id??"No acoustic analysis available.");
  const phrases=$("phrases");phrases.replaceChildren();
  const spans=[...(doc?.structure?.candidate_phrase_groups??[]).map((x)=>({...x,title:"Repeated motif"})),
    ...(doc?.taans??[]).map((x)=>({...x,title:"Rapid phrase"})),
    ...(doc?.gestures??[]).map((x)=>({...x,title:x.label??x.kind.replaceAll("-"," ")}))];
  for(const span of spans.slice(0,12))phrases.append(button(`${span.title} · ${nativeSeconds(span.start).toFixed(2)} s`,()=>seekSample(span.start)));
  if(state.mode==="local")for(const g of (doc?.gestures??[]).slice(0,3))phrases.append(button("Label gesture at "+nativeSeconds(g.start).toFixed(2)+" s",()=>modal("Label gesture",
    [{key:"label",title:"Reviewed ornament name",value:g.label??"",required:true}],v=>
      apply([{op:"label_gesture",id:g.id,label:v.label}]))));
  if(!spans.length) phrases.append(text("div","No verified phrase boundaries."));
  const history=$("history"); history.replaceChildren();
  for(const row of [...(doc?.correction_history??[])].reverse().slice(0,18)){
    const command=row.command??{};
    history.append(text("div",command.op.replaceAll("_"," ")+(row.actor?" · "+row.actor:""),"list-line"));
  }
  if(!history.childElementCount)history.append(text("div","No corrections.","subtle"));
  hint("revision",doc?.revision?.slice(0,8)??"");
  $("undo").disabled=state.mode==="local"?!state.project?.can_undo:state.past.length===0;
  $("redo").disabled=state.mode==="local"?!state.project?.can_redo:state.future.length===0;
  $("export-button").disabled=!doc;
  renderNotation();renderCandidates();renderPaths();draw();updateClock();
}
function renderPaths(){
  const items=$("paths");items.replaceChildren();
  const paths=state.doc?.alternative_paths??[];
  if(!paths.length){items.append(text("div","No conditional alternatives in the current view."));return}
  items.append(button("Base trajectory",()=>{state.alternative=null;drawPitch()}));
  for(const p of paths.slice(0,6)){
    const t=state.doc.tonic.hypotheses.find((h)=>h.id===p.tonic);
    items.append(button((t?t.anchors[0][1].toFixed(2)+" Hz Sa · ":"")+p.id+" preview",()=>{
      state.alternative={path:p,tonic:t};state.units="cents";
      $("hz").setAttribute("aria-pressed","false");$("cents").setAttribute("aria-pressed","true");
      drawPitch();notice("Conditional path preview. Source evidence and notation are unchanged.");
    }));
  }
}
function scoreGlyph(row){
  const glyph=row.glyph||"?";
  if(state.style==="roman"||!row.swara)return text("span",glyph);
  const root=text("span","","devanagari-glyph");
  const letters=glyph.replace(/[\u0307\u030d\u0323\u0332]/g,"").replace(/ \[\?\]$/u,"");
  const core=text("span",letters,"devanagari-core");
  core.lang="hi";
  if(state.style==="bhatkhande"&&/[rgdn]/.test(row.swara))core.classList.add("komal");
  if(row.register>0||(state.style==="bhatkhande"&&row.swara==="M")){
    const signs="•".repeat(Math.min(4,Math.max(0,row.register??0)));
    root.append(text("span",signs+(state.style==="bhatkhande"&&row.swara==="M"?"│":""),"register-above"));
  }
  root.append(core);
  if(row.register<0)root.append(text("span","•".repeat(Math.min(4,-row.register)),"register-below"));
  if(row.register==null)root.append(text("span"," [?]","register-unknown"));
  return root;
}
function renderNotation() {
  const grid=$("notation-grid");grid.replaceChildren();
  const rows=state.doc?.notation?.[state.style]??[];
  if(state.selected&&!rows.some((r)=>r.id===state.selected))state.selected=null;
  for(const row of rows){
    const node=text("button","","score-note"+(row.confirmed?" confirmed":""));
    node.append(scoreGlyph(row));
    node.type="button";node.dataset.id=row.id;node.dataset.start=row.start;node.dataset.end=row.end;node.dataset.state=row.state;
    node.setAttribute("aria-pressed",String(row.id===state.selected));
    node.title=`${nativeSeconds(row.start).toFixed(3)}–${nativeSeconds(row.end).toFixed(3)} s`;
    if(row.swara)node.setAttribute("aria-label",`${row.swara}, ${row.register==null?"register unresolved":"register "+row.register}, ${node.title}`);
    const timing=row.rhythm?(row.rhythm.sam?"Sam":row.rhythm.khali?"Khali":row.rhythm.cycle_phase):nativeSeconds(row.start).toFixed(2)+" s";
    node.append(text("small",timing));
    node.addEventListener("click",()=>{state.selected=row.id;seekSample(row.start);renderNotation()});
    grid.append(node);
  }
  if(!rows.length)grid.append(text("p","No symbolic notes in this view. Acoustic evidence remains available when present.","subtle"));
  const chosen=rows.find((r)=>r.id===state.selected);
  const intonation=state.doc?.shruti?.find((row)=>row.event===state.selected);
  const delta=intonation?.median_deviation_cents;
  hint("note-detail",chosen?`${chosen.glyph} · ${nativeSeconds(chosen.start).toFixed(3)}–${nativeSeconds(chosen.end).toFixed(3)} s`+
    (chosen.confirmed?" · locked":"")+(Number.isFinite(delta)?` · ${delta.toFixed(1)}¢ from target`:""):"Select a note to inspect or edit it.");
  $("edit-note").disabled=!chosen;
}
function renderCandidates(){
  const list=$("candidates");list.replaceChildren();
  const frame=state.activeFrame;
  hint("frame-time",frame?displayTime(nativeSeconds(frame.sample)):"");
  if(!frame){list.append(text("div","Click the pitch view to inspect a frame.","subtle"));return}
  list.append(text("div",frame.status.replaceAll("-"," ")+" · raw estimator ordering","subtle"));
  for(const c of frame.candidates.slice(0,18)){
    const h=c.refinement_accepted?c.refined_hz:c.original_hz;
    const label=`#${c.rank}  ${h.toFixed(2)} Hz · ${c.role}`+(frame.selected===c.id?" · selected":"");
    const option=button(label,()=>apply([{op:"select_source_candidate",sample:frame.sample,candidate:c.id}]));
    option.disabled=state.mode!=="local";
    option.title=(c.refinement_accepted?`Original ${c.original_hz.toFixed(2)} Hz. `:"")+"Score is not a probability.";
    list.append(option);
  }
  if(!frame.candidates.length)list.append(text("div","No observed candidate in this frame.","subtle"));
  if(state.mode==="local")list.append(button("Enter a reviewed pitch…",()=>modal("Confirm pitch",
    [{key:"hz",title:"Frequency",type:"number",min:1,step:"any",required:true}],values=>
      apply([{op:"confirm_pitch",sample:frame.sample,hz:Number(values.hz)}]))));
}

function canvas(id) {
  const el=$(id), box=el.getBoundingClientRect(), d=Math.min(2,devicePixelRatio||1);
  const w=Math.max(10,box.width-2),h=Math.max(10,box.height-2);
  if(el.width!==Math.round(w*d)||el.height!==Math.round(h*d)){el.width=Math.round(w*d);el.height=Math.round(h*d)}
  const c=el.getContext("2d");c.setTransform(d,0,0,d,0,0);c.clearRect(0,0,w,h);
  return {c,w,h};
}
const graphLeft=48,graphRight=13;
function axes(id,isPitch){
  const {c,w,h}=canvas(id);
  const [a,b]=view(),left=graphLeft,inner=Math.max(1,w-left-graphRight);
  const plotEnd=isPitch?h-20:h-5;
  const x=(s)=>left+(s-a)*inner/Math.max(1,b-a);
  c.fillStyle="#fffaf3";c.fillRect(0,0,w,h);
  c.lineWidth=1;c.strokeStyle="#eee3d6";c.fillStyle="#8a7569";c.font="10px Segoe UI, sans-serif";
  const ticks=w<320?3:6;
  for(let i=0;i<=ticks;i++){const sample=a+(b-a)*i/ticks, at=x(sample);c.beginPath();c.moveTo(at,5);c.lineTo(at,plotEnd);c.stroke();
    if(isPitch){const label=nativeSeconds(sample).toFixed(2)+"s";c.fillText(label,i===ticks?at-c.measureText(label).width-2:at+3,h-5)}}
  return {c,w,h,x,a,b,left,inner,plotEnd};
}
function playhead(c,x,a,b,plotEnd){
  const rate=source()?.sample_rate??1,sample=(audio.currentTime||0)*rate;
  if(sample<a||sample>b)return;
  c.strokeStyle="#d15d42";c.lineWidth=1.2;c.beginPath();c.moveTo(x(sample),3);c.lineTo(x(sample),plotEnd);c.stroke();
}
function draw() {
  if(!source())return;
  const plot=axes("wave",false);
  const {c,h,x,a,b,plotEnd,w}=plot;
  const mid=h/2;
  c.strokeStyle="#ebe0d2";c.beginPath();c.moveTo(graphLeft,mid);c.lineTo(w-graphRight,mid);c.stroke();
  c.strokeStyle="#8d6d6f";c.lineWidth=1.1;c.beginPath();
  const peaks=state.doc?.waveform??state.previewWaveform??[];
  for(const [start,end,lo,hi] of peaks){
    const at=(start+end)/2;
    if(at<a||at>b) continue;
    c.moveTo(x(at),mid-hi*mid*.86);c.lineTo(x(at),mid-lo*mid*.86);
  }
  c.stroke();
  for(const m of state.doc?.rhythm?.markers??[]){
    if(m.sample<a||m.sample>b||!(m.sam||m.vibhag||m.khali))continue;
    c.strokeStyle=m.sam?"#a5422e":"#baa48f";c.beginPath();c.moveTo(x(m.sample),4);c.lineTo(x(m.sample),plotEnd);c.stroke();
    c.fillStyle="#79584e";c.font="10px Segoe UI, sans-serif";c.fillText(m.sam?"Sam":m.khali?"Khali":"Vibhag",x(m.sample)+4,13);
  }
  playhead(c,x,a,b,plotEnd);
  drawPitch();
}
function drawPitch(){
  const {c,x,a,b,plotEnd,left,inner}=axes("pitch",true);
  const key=state.units==="hz"?"conditional_f0_hz":"conditional_cents";
  const val=(row)=>row[key]??(state.units==="hz"?row.estimator_f0_hz:null);
  const all=state.doc?.contour??[];
  const points=(state.units==="cents"&&state.alternative?all.map((p,i)=>({...p,
    conditional_cents:state.alternative.path.relative_cents[i]})):all).filter((row)=>a<=row.sample&&row.sample<=b);
  const finite=points.map(val).filter(Number.isFinite);
  if(finite.length===0){
    c.fillStyle="#806d65";c.font="12px Segoe UI,sans-serif";
    c.fillText(state.units==="cents"?"Confirm Sa for a tonic-relative contour.":"No selected pitch in this view.",left+10,plotEnd/2);
    playhead(c,x,a,b,plotEnd);return;
  }
  const lo=Math.min(...finite),hi=Math.max(...finite),margin=Math.max((hi-lo)*.13,state.units==="hz"?7:28);
  const lower=lo-margin,upper=hi+margin,y=(v)=>5+(upper-v)/(upper-lower)*(plotEnd-9);
  c.fillStyle="#937b6c";c.strokeStyle="#eee3d6";c.font="10px Segoe UI,sans-serif";
  for(let i=0;i<=3;i++){
    const target=upper-(upper-lower)*i/3;const yy=y(target);
    c.fillText(Math.round(target)+(state.units==="hz"?"":"¢"),5,yy+3);
    c.beginPath();c.moveTo(left,yy);c.lineTo(left+inner,yy);c.stroke();
  }
  for(const g of state.doc?.gestures??[]){
    if(g.end<=a||g.start>=b)continue;
    c.fillStyle="#e6a87326";
    c.fillRect(x(Math.max(g.start,a)),5,Math.max(1,x(Math.min(g.end,b))-x(Math.max(g.start,a))),plotEnd-6);
  }
  c.strokeStyle="#a5422e";c.lineWidth=2.1;c.beginPath();
  let begun=false;
  for(const row of points){
    const z=val(row);
    if(!Number.isFinite(z)){begun=false;continue}
    if(begun)c.lineTo(x(row.sample),y(z));else c.moveTo(x(row.sample),y(z));begun=true;
  }
  c.stroke();playhead(c,x,a,b,plotEnd);
  const frame=state.activeFrame;
  if(frame&&a<=frame.sample&&frame.sample<=b&&state.units==="hz"){
    c.fillStyle="#b46852";
    for(const candidate of frame.candidates.slice(0,12)){
      const v=candidate.refinement_accepted?candidate.refined_hz:candidate.original_hz;
      if(v<lower||v>upper)continue;
      c.beginPath();c.arc(x(frame.sample),y(v),3.3,0,Math.PI*2);c.fill();
    }
  }
}
function canvasClick(e,inspect){
  if(!source())return;
  const box=e.currentTarget.getBoundingClientRect();
  const [a,b]=view();
  const f=clamp((e.clientX-box.left-graphLeft)/(box.width-graphLeft-graphRight),0,1);
  const sample=Math.round(a+(b-a)*f);
  seekSample(sample);
  if(inspect&&state.evidence?.frames.length){
    state.activeFrame=state.evidence.frames.reduce((best,next)=>Math.abs(next.sample-sample)<Math.abs(best.sample-sample)?next:best);
    chooseTab("source");renderCandidates();drawPitch();
  }
}
function updateClock(){
  if(!source())return;
  const now=audio.currentTime||0,total=nativeSeconds(source().sample_count);
  hint("position",displayTime(now));
  $("seek").max=total||1;$("seek").value=now;
  const sample=now*source().sample_rate;
  for(const item of $("notation-grid").querySelectorAll("[data-start]"))item.classList.toggle("active",Number(item.dataset.start)<=sample&&sample<Number(item.dataset.end));
  draw();
}

function chooseTab(name){
  for(const tab of document.querySelectorAll("[data-tab]")){
    const selected=tab.dataset.tab===name;
    tab.setAttribute("aria-pressed",String(selected));
    $(tab.dataset.tab+"-tab").hidden=!selected;
  }
}
function field(title,key,props={}){
  const label=text("label",title);
  const el=document.createElement(props.options?"select":"input");
  el.name=key;
  if(props.options){
    for(const option of props.options){const [name,value]=typeof option==="string"?[option,option]:option;
      const item=text("option",name);item.value=value;el.append(item)}
  } else {
    el.type=props.type??"text";
    for(const k of ["min","max","step","placeholder"])if(props[k]!==undefined)el[k]=props[k];
    el.required=Boolean(props.required);
  }
  if(props.value!==undefined)el.value=props.value;
  label.append(el);return label;
}
let submitDialog=null;
function showDialog(title,node,confirm=null,label="Apply"){
  hint("dialog-title",title);
  $("dialog-content").replaceChildren(node);
  submitDialog=confirm;
  $("dialog-submit").hidden=!confirm;
  hint("dialog-submit",label);
  if(!$("dialog").open)$("dialog").showModal();
}
function modal(title,fields,confirm,label){
  const body=document.createDocumentFragment();
  for(const f of fields)body.append(field(f.title,f.key,f));
  showDialog(title,body,confirm,label);
}
$("dialog-form").addEventListener("submit",(event)=>{
  event.preventDefault();
  const data=Object.fromEntries(new FormData(event.target).entries());
  const cb=submitDialog;
  $("dialog").close();
  if(cb) Promise.resolve().then(()=>cb(data)).catch(reportError);
});
$("close-dialog").addEventListener("click",()=>$("dialog").close());
function reportError(error){notice(error.message??String(error),true)}

async function job(operation,params={}){
  if(!state.project)throw Error("Import a WAV into a local project first.");
  if(state.job)throw Error("Wait for the current analysis or cancel it.");
  const key=state.project.id;
  const expected_revision=state.doc?.revision??null;
  const created=await post(`/api/projects/${key}/${operation}`,{expected_revision,...params});
  state.job=created.id;render();
  const poll=async()=>{
      const response=await fetchJson("/api/jobs/"+created.id);
      if(response.type==="progress"){
        notice(response.phase+` · ${response.percent}%`,false,true);
        setTimeout(()=>poll().catch((error)=>{state.job=null;render();reportError(error)}),200);
        return;
      }
      state.job=null;
      if(response.type==="final"){
        await openProject(key,false);
        notice("Analysis saved to project history.");
      } else {
        render();
        notice(response.type==="cancelled"?"Analysis cancelled. Existing revision retained.":response.message??"Analysis failed.",response.type==="error");
      }
  };
  await poll();
}
function localEdit(commands) {
  return job("correct",{commands});
}
function glyph(swara,register,style){
  if(swara==null)return "?";
  if(style==="roman")return register==null?swara+" [?]":`${swara}(${register>=0?"+":""}${register})`;
  const token=(style==="paluskar"?paluskar:hindi)[swara];
  if(register==null)return token+" [?]";
  const mark=style==="paluskar"?(register<0?"̇":"̍"):(register<0?"̣":"̇");
  return token+mark.repeat(Math.abs(register));
}
function saveBrowser(doc){
  if(state.mode==="demo"){
    const origin=state.past[0]?.revision??doc.revision;
    try{localStorage.setItem("swaralipi-review-"+$("demo").value,
      JSON.stringify({origin_revision:origin,analysis:doc}))}catch { /* The current tab retains the edit. */ }
  }
}
function browserEdit(commands) {
  if(state.mode!=="demo")throw Error("Load a synthetic analysis to try editing in the browser.");
  const original=state.doc;
  const draft=structuredClone(original);
  for(const command of commands) {
    const rules=["change_note","set_sa","lock","reopen","mark_region"];
    if(!rules.includes(command.op))throw Error("This operation needs the local scientific worker.");
    if(command.op==="set_sa"){
      const hz=command.anchors[0][1];
      if(!(hz>0))throw Error("Enter a positive Sa frequency.");
      for(const point of draft.contour){
        const f=point.conditional_f0_hz??point.estimator_f0_hz;
        point.conditional_cents=f?1200*Math.log2(f/hz):null;
      }
      (draft.tonic??={}).status="user preview";
      draft.tonic.hypotheses=[{octave_status:"user-confirmed",anchors:command.anchors}];
      draft.projection_notice="Browser preview: relative pitch recomputed; note hypotheses await local scientific recomputation.";
    }
    if(command.op==="mark_region"){
      (draft.user_regions??=[]).push({start:command.start,end:command.end,label:command.label,status:"browser review"});
    }
    if(command.op==="change_note"||command.op==="lock"||command.op==="reopen"){
      for(const [style,tokens] of Object.entries(draft.notation)){
        const e=tokens.find((n)=>n.id===command.id);
        if(!e)throw Error("Select an existing note.");
        if(command.op==="change_note"){
          if(e.confirmed)throw Error("Reopen the locked note before editing.");
          e.swara=swaras[((command.coordinate%12)+12)%12];e.register=Math.floor(command.coordinate/12);
          e.glyph=glyph(e.swara,e.register,style);e.state="nucleus";
        } else e.confirmed=command.op==="lock";
      }
    }
    draft.correction_history.push({actor:"browser review",command});
  }
  state.past.push(original);state.future=[];state.doc=draft;state.manuallyEdited=true;
  saveBrowser(draft);render();notice(draft.projection_notice??"Browser review saved.");
}
async function apply(commands) {
  if(state.mode==="local")return localEdit(commands);
  return browserEdit(commands);
}
async function history(step){
  if(state.mode==="local"){
    if(state.job)throw Error("Finish or cancel analysis before changing revision.");
    await post(`/api/projects/${state.project.id}/${step}`,{expected_revision:state.doc?.revision??null});
    await openProject(state.project.id,false);
  } else {
    const from=step==="undo"?state.past:state.future,to=step==="undo"?state.future:state.past;
    if(from.length){
      to.push(state.doc);state.doc=from.pop();state.manuallyEdited=state.past.length>0;
      saveBrowser(state.doc);render();
    }
  }
}
function noteEditor(){
  const row=state.doc?.notation?.[state.style]?.find((r)=>r.id===state.selected);
  if(!row)return;
  const a=nativeSeconds(row.start),b=nativeSeconds(row.end),body=document.createDocumentFragment();
  body.append(text("div",`Original span: ${a.toFixed(3)}–${b.toFixed(3)} s`,"subtle"));
  const choices=[["Change Swara and register","change_note"],[row.confirmed?"Reopen note":"Lock note",row.confirmed?"reopen":"lock"],["Mark selected span uncertain","mark_region"]];
  if(state.mode==="local") choices.push(["Split note at time","split"],["Move right boundary","move_boundary"],["Merge with next","merge"],
    ["Insert note inside interval","insert_note"],["Clear note label","clear_note"],["Label span as a section","set_section"]);
  body.append(field("Action","op",{options:choices,value:row.confirmed?"reopen":"change_note"}));
  body.append(field("Swara","swara",{options:swaras,value:row.swara??"S"}),field("Register","register",{type:"number",min:-5,max:5,value:row.register??0}));
  body.append(field("Boundary time (seconds)","at",{type:"number",step:"any",min:0,value:((a+b)/2).toFixed(4)}));
  if(state.mode==="local")body.append(field("Inserted note end (seconds)","until",{type:"number",step:"any",min:0,value:(a+.75*(b-a)).toFixed(4)}),
    field("Section label (optional)","label",{placeholder:"e.g. Bandish entry"}));
  showDialog("Edit Swara event",body,(v)=>{
    const command={id:row.id,op:v.op};
    if(v.op==="change_note"||v.op==="insert_note")command.coordinate=12*Number(v.register)+swaras.indexOf(v.swara);
    if(v.op==="insert_note")Object.assign(command,{start:Math.round(Number(v.at)*source().sample_rate),end:Math.round(Number(v.until)*source().sample_rate)});
    if(v.op==="split"||v.op==="move_boundary")command.sample=Math.round(Number(v.at)*source().sample_rate);
    if(v.op==="mark_region")Object.assign(command,{start:row.start,end:row.end,label:"uncertain"});
    if(v.op==="set_section")Object.assign(command,{start:row.start,end:row.end,label:v.label||"Section"});
    return apply([command]);
  },"Save correction");
}
function switchRange(){
  const s=source();if(!s)return;
  const current=view(),length=nativeSeconds(s.sample_count);
  modal("Set view range",[
    {key:"start",title:"Start (seconds)",type:"number",min:0,max:length,step:"any",value:nativeSeconds(current[0]),required:true},
    {key:"end",title:"End (seconds)",type:"number",min:0,max:length,step:"any",value:nativeSeconds(current[1]),required:true}
  ],v=>{
    const a=Math.round(Number(v.start)*s.sample_rate),b=Math.round(Number(v.end)*s.sample_rate);
    if(!(0<=a&&a<b&&b<=s.sample_count))throw Error("Choose a nonempty range inside the recording.");
    state.window=[a,b];seekSample(a);render();
  });
}
function download(name,data,type){
  const url=URL.createObjectURL(new Blob([data],{type}));
  const a=document.createElement("a");a.href=url;a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
function xml(s){return String(s).replace(/[&<>"']/g,v=>({"&":"&amp;","<":"&lt;",">":"&gt;","\"":"&quot;","'":"&apos;"})[v])}
function exportDialog() {
  const rows=state.doc?.notation?.[state.style]??[];
  const formats=[["Analysis + acoustic evidence (JSON)","json"],
    ["Notation and source times (text)","txt"],["Source-linked events (CSV)","csv"],
    ["Notation preview (SVG)","svg"],["Print / Save as PDF","pdf"]];
  if(state.mode==="local"&&state.doc?.contour?.some((p)=>p.conditional_f0_hz!=null))formats.push(["Pitch trajectory (microtonal MIDI)","midi"]);
  modal("Export notation",[{key:"format",title:"Format",options:formats}],async(v)=>{
    if(v.format==="pdf"){window.print();return}
    if(v.format==="midi"){
      const result=await fetch("/api/projects/"+state.project.id+"/midi");
      if(!result.ok)throw Error((await result.json()).error??"MIDI export failed.");
      download("swaralipi-pitch.mid",await result.arrayBuffer(),"audio/midi");return;
    }
    if(v.format==="json"){
      const packet={schema:state.manuallyEdited?"swaralipi-browser-review-v1":"swaralipi-export-v1",
        analysis:state.doc,acoustics:state.evidence,origin:"experimental transcription"};
      download("swaralipi-analysis.json",JSON.stringify(packet,null,2),"application/json");return;
    }
    if(v.format==="csv"){
      const header=["recording_sha256","revision","event_id","start_sample","end_sample_exclusive",
                    "start_seconds","end_seconds","swara","register","matra","user_locked"];
      const records=(state.doc.notation.roman??[]).map(r=>[source().sha256??"",state.doc.revision??"",r.id,r.start,r.end,
        nativeSeconds(r.start).toFixed(6),nativeSeconds(r.end).toFixed(6),r.swara,r.register,r.rhythm?.matra,Boolean(r.confirmed)]);
      const cell=value=>`"${String(value??"").replaceAll('"','""')}"`;
      download("swaralipi-events.csv",[header,...records].map(row=>row.map(cell).join(",")).join("\r\n")+"\r\n","text/csv;charset=utf-8");return;
    }
    const lines=[`SwaraLipi · ${state.style} preview`,"Original source seconds · uncertain register [?]",...rows.map((r)=>
      `${nativeSeconds(r.start).toFixed(3)}–${nativeSeconds(r.end).toFixed(3)} | ${r.glyph}`+(r.rhythm?` | ${r.rhythm.matra} Matra`:""))];
    if(v.format==="txt"){download("swaralipi-notation.txt",lines.join("\n")+"\n","text/plain");return}
    const height=40+25*lines.length;
    download("swaralipi-notation.svg",'<svg xmlns="http://www.w3.org/2000/svg" width="760" height="'+height+
      '"><rect width="100%" height="100%" fill="#fffcf5"/><g font-family="sans-serif" fill="#292125" font-size="15">'+
      lines.map((s,i)=>`<text x="22" y="${32+25*i}">${xml(s)}</text>`).join("")+"</g></svg>","image/svg+xml");
  },"Export");
}

const act=(id,fn)=>$(id).addEventListener("click",()=>Promise.resolve().then(fn).catch(reportError));
act("top-import",()=>$("wav-input").click());
$("wav-input").addEventListener("change",e=>importAudio(e.target.files[0]).catch(reportError).finally(()=>e.target.value=""));
$("demo").addEventListener("change",e=>{if(state.job){notice("Finish or cancel the active analysis before switching.",true);return}loadDemo(e.target.value).catch(reportError)});
act("open-project",async()=>{
  const projects=await fetchJson("/api/projects"),list=document.createDocumentFragment();
  for(const p of projects)list.append(button(p.name+(p.analysed?" · saved analysis":" · not analysed"),()=>{
    if(state.job){notice("Finish or cancel analysis before opening another project.",true);return}
    $("dialog").close();openProject(p.id).catch(reportError);
  }));
  if(state.project){
    list.append(button("Rename current project…",()=>modal("Rename project",
      [{key:"name",title:"Name",value:state.project.name,required:true}],async(v)=>{
        const key=state.project.id;await post("/api/projects/"+key+"/rename",{name:v.name});await openProject(key,false);
      },"Save name")));
    list.append(button("Duplicate current project",()=>{
      if(state.job){notice("Finish or cancel analysis before duplicating a project.",true);return}
      post("/api/projects/"+state.project.id+"/duplicate",{}).then((p)=>{
        $("dialog").close();return openProject(p.id);
      }).catch(reportError);
    }));
  }
  if(!projects.length)list.append(text("div","Import a WAV to create a local project.","subtle"));
  showDialog("Local projects",list);
});
act("analyse",()=>state.job?post("/api/jobs/"+state.job,{}):job("analyse",{span:view(),provider:$("analysis-provider").value}));
act("view-button",switchRange);
act("fit",()=>{state.window=null;render()});
act("export-button",exportDialog);
act("edit-note",noteEditor);
act("undo",()=>history("undo"));act("redo",()=>history("redo"));
act("play",async()=>{
  if(audio.paused){if(audio.currentTime>=audio.duration-.01)audio.currentTime=0;await audio.play()}
  else audio.pause();
});
act("loop",()=>{state.loop=!state.loop;$("loop").setAttribute("aria-pressed",String(state.loop))});
$("seek").addEventListener("input",e=>{audio.currentTime=Number(e.target.value);updateClock()});
$("speed").addEventListener("change",e=>audio.playbackRate=Number(e.target.value));
audio.addEventListener("loadedmetadata",updateClock);
audio.addEventListener("play",()=>{hint("play-icon","Ⅱ");$("play").setAttribute("aria-label","Pause");});
audio.addEventListener("pause",()=>{hint("play-icon","▶");$("play").setAttribute("aria-label","Play");});
audio.addEventListener("timeupdate",()=>{
  if(state.loop&&!audio.paused){
    const chosen=state.doc?.notation?.roman?.find((r)=>r.id===state.selected);
    const [a,b]=chosen?[chosen.start,chosen.end]:view();
    if(audio.currentTime>=nativeSeconds(b))audio.currentTime=nativeSeconds(a);
  }
  updateClock();
});
$("wave").addEventListener("click",e=>canvasClick(e,false));
$("pitch").addEventListener("click",e=>canvasClick(e,true));
for(const id of ["wave","pitch"])$(id).addEventListener("keydown",e=>{
  if(e.key==="ArrowLeft"||e.key==="ArrowRight"){e.preventDefault();audio.currentTime=clamp(audio.currentTime+(e.key==="ArrowLeft"?-.05:.05),0,audio.duration||0);updateClock()}
});
for(const node of document.querySelectorAll("[data-tab]"))node.addEventListener("click",()=>chooseTab(node.dataset.tab));
for(const node of document.querySelectorAll("[data-style]"))node.addEventListener("click",()=>{
  state.style=node.dataset.style;
  for(const b of document.querySelectorAll("[data-style]"))b.setAttribute("aria-pressed",String(b===node));
  renderNotation();
});
for(const mode of ["hz","cents"])act(mode,()=>{state.units=mode;for(const id of ["hz","cents"])$(id).setAttribute("aria-pressed",String(id===mode));drawPitch()});
$("sa-form").addEventListener("submit",(e)=>{
  e.preventDefault();const hz=Number($("sa").value);
  if(!(hz>0)){notice("Enter a positive Sa frequency.",true);return}
  apply([{op:"set_sa",anchors:[[source().span[0],hz]]}]).catch(reportError);
});
act("sa-drift",()=>{
  const {span,sample_rate}=source();
  const confirmed=state.doc.tonic.hypotheses.find(h=>h.octave_status==="user-confirmed");
  const previous=confirmed?.anchors??[[span[0],$("sa").value],[span[1]-1,$("sa").value]];
  const start=previous[0];
  const end=previous.length>1?previous.at(-1):[span[1]-1,start[1]];
  modal("Set source-linked Sa anchors",[
    {key:"start",title:"First anchor (original seconds)",type:"number",step:"any",min:0,required:true,value:start[0]/sample_rate},
    {key:"firstHz",title:"First anchor (Hz)",type:"number",step:"any",min:1,required:true,value:start[1]},
    {key:"end",title:"Second anchor (original seconds)",type:"number",step:"any",min:0,required:true,value:end[0]/sample_rate},
    {key:"lastHz",title:"Second anchor (Hz)",type:"number",step:"any",min:1,required:true,value:end[1]}
  ],v=>{
    const a=Math.round(Number(v.start)*sample_rate),b=Math.round(Number(v.end)*sample_rate);
    if(a<span[0]||b>=span[1]||a>=b)throw Error("Choose two increasing times inside the analyzed view.");
    return apply([{op:"set_sa",anchors:[[a,Number(v.firstHz)],[b,Number(v.lastHz)]]}]);
  });
});
act("raga-button",()=>modal("Add a Raga clue",[
  {key:"name",title:"Raga name",required:true},
  {key:"notes",title:"Expected Swaras (e.g. S R G P D)",required:true},
  {key:"phrase",title:"Characteristic phrase (optional)",placeholder:"S R G"},
  {key:"ref",title:"Source or user attribution",value:"User supplied",required:true}
],v=>{
  const active=v.notes.trim().split(/\s+/);
  if(active.some((s)=>!swaras.includes(s)))throw Error("Use the Roman Swaras S r R g G m M P d D n N.");
  return apply([{op:"set_raga_profile",profile:{id:v.name,active,phrase:v.phrase.trim()?v.phrase.trim().split(/\s+/):[],reference:v.ref,weight:.5}}]);
}));
function openRhythm(proposedBpm=80){return modal("Set rhythmic alignment",[
  {key:"mode",title:"Alignment",options:[["Manual cycle","cycle"],["Free rhythm","free"],["Clear alignment","clear"]]},
  {key:"bpm",title:"Tempo (BPM)",type:"number",min:1,max:400,step:"any",value:proposedBpm},
  {key:"cycle",title:"Matra per cycle",type:"number",min:1,max:128,value:16},
  {key:"sam",title:"Sam (original seconds)",type:"number",min:0,step:"any",value:audio.currentTime.toFixed(3)},
  {key:"vibhag",title:"Vibhag starts (zero-based, optional)",placeholder:"0 4 8 12"},
  {key:"khali",title:"Khali positions (optional)",placeholder:"8"}
],v=>{
  const positions=(raw)=>raw?.trim()?raw.trim().split(/\s+/).map(Number):[];
  const rhythm=v.mode==="clear"?null:v.mode==="free"?{mode:"free"}:{mode:"cycle",tempo:[[0,v.bpm]],
    cycle:Number(v.cycle),sam:Math.round(Number(v.sam)*source().sample_rate),vibhag:positions(v.vibhag),khali:positions(v.khali)};
  return apply([{op:"set_rhythm",rhythm}]);
});}
act("rhythm-button",()=>openRhythm());
act("target-button",()=>{
  const event=state.doc?.notation?.roman?.find((r)=>r.id===state.selected);
  modal("Set target reference",[{key:"name",title:"Intended performer or instrument",required:true},
    {key:"span",title:"Reference excerpt",options:[["Current sample only","sample"],[event?"Selected note span":"Current analysis view","phrase"]]}],v=>
    apply([{op:"set_target",name:v.name,sample:state.activeFrame?.sample??clamp(Math.round(audio.currentTime*source().sample_rate),source().span[0],source().span[1]-1),
      span:v.span==="phrase"?(event?[event.start,event.end]:source().span):null}]));
});
act("backend-button",()=>$("evidence-input").click());
$("evidence-input").addEventListener("change",(e)=>{
  const file=e.target.files[0];e.target.value="";
  if(!file)return;
  file.text().then((body)=>{
    const packet=JSON.parse(body);
    const route={"swaralipi-acoustics-v1":"import-evidence","swaralipi-conservative-input-v1":"import-conservative"};
    return job(route[packet.schema]??"import-sama",
      {span:packet.source?.span??packet.evidence?.source?.span??view(),evidence:packet});
  }).catch(reportError);
});
const observer=new ResizeObserver(()=>draw());observer.observe($("wave"));observer.observe($("pitch"));
async function init(){
  try{const response=await fetch("/api/status");if(response.ok)state.local=(await response.json()).mode==="local-worker"}catch{}
  hint("mode",state.local?"Local workstation":"Browser demonstration");
  $("mode").prepend(document.createElement("i"));
  state.items=await fetchJson("demos/index.json");
  const placeholder=text("option","Choose an example");placeholder.value="";placeholder.disabled=true;$("demo").append(placeholder);
  for(const row of state.items){const opt=text("option",names[row.id]??row.id);opt.value=row.id;$("demo").append(opt)}
  await loadDemo("meend");
}
init().catch(reportError);
