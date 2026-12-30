/** Real browser smoke test against disposable local and static hosts. */
import assert from "node:assert/strict";
import {spawn} from "node:child_process";
import fs from "node:fs/promises";
import path from "node:path";
import {fileURLToPath} from "node:url";
import readline from "node:readline";

const ROOT=path.dirname(path.dirname(fileURLToPath(import.meta.url)));
const py=process.argv[2]||"python";
const chrome=process.argv[3]||"C:/Program Files/Google/Chrome/Application/chrome.exe";
const pause=(ms)=>new Promise((r)=>setTimeout(r,ms));
await fs.mkdir(path.join(ROOT,"local"),{recursive:true});
const scratch=await fs.mkdtemp(path.join(ROOT,"local","browser-"));
const args=["-B",path.join(ROOT,"run.py"),"--port","0","--data",path.join(scratch,"projects")];
const server=spawn(py,args,{cwd:ROOT,env:{...process.env,OPENBLAS_NUM_THREADS:"1"},stdio:["ignore","pipe","pipe"],windowsHide:true});
server.stderr.on("data",data=>{if(process.env.SWARALIPI_TEST_TRACE)process.stderr.write(data)});
let browser;
let socket;
let staticServer;
const watchdog=setTimeout(()=>{
  browser?.kill();server.kill();staticServer?.kill();socket?.close();
  console.error("Browser smoke timed out");process.exit(1);
},155000).unref();
const wait=async (predicate,message,timeout=16000)=>{
  const until=Date.now()+timeout;
  do{const result=await predicate();if(result)return result;await pause(130)}while(Date.now()<until);
  throw Error(message);
};
function firstLine(proc,test,label) {
  return new Promise((resolve,reject)=>{
    const guard=setTimeout(()=>reject(Error(label+" did not start")),27000);
    const lines=readline.createInterface({input:proc.stdout});
    lines.on("line",line=>{const m=line.match(test);if(m){clearTimeout(guard);resolve(m[1]);lines.close()}});
    proc.once("exit",code=>{clearTimeout(guard);reject(Error(label+" exited "+code))});
    proc.once("error",reject);
  });
}
const marks=[];
try {
  const url=await firstLine(server,/SwaraLipi local workstation: (http:\/\/\S+)/,"workstation");
  browser=spawn(chrome,["--headless=new","--disable-gpu","--no-first-run","--disable-extensions",
    "--disable-background-networking","--no-default-browser-check","--mute-audio",
    ...(process.env.SWARALIPI_TEST_CHROME_NO_SANDBOX==="1"?["--no-sandbox"]:[]),
    "--remote-debugging-port=0","--user-data-dir="+path.join(scratch,"chrome"),"about:blank"],
    {stdio:["ignore","ignore","pipe"],windowsHide:true});
  browser.stderr.on("data",data=>{if(process.env.SWARALIPI_TEST_TRACE)process.stderr.write(data)});
  const token=await wait(()=>fs.readFile(path.join(scratch,"chrome","DevToolsActivePort"),"utf8").catch(()=>null),
    "Chrome debugging endpoint unavailable",10000);
  const port=token.split("\n")[0].trim();
  const pages=await wait(async()=>fetch("http://127.0.0.1:"+port+"/json/list",{signal:AbortSignal.timeout(1500)})
    .then((r)=>r.json()).catch(()=>null),"Chrome DevTools endpoint is unreachable",9000);
  const ws=new WebSocket(pages.find((p)=>p.type==="page").webSocketDebuggerUrl);
  socket=ws;
  await new Promise((r,j)=>{ws.addEventListener("open",r,{once:true});ws.addEventListener("error",j,{once:true})});
  const pending=new Map();
  const uncaught=[];
  let seq=0;
  ws.addEventListener("message",(ev)=>{
    const m=JSON.parse(ev.data);
    if(m.id&&pending.has(m.id)){const [resolve,reject]=pending.get(m.id);pending.delete(m.id);if(m.error)reject(Error(m.error.message));else resolve(m.result)}
    else if(m.method==="Runtime.exceptionThrown")uncaught.push(m.params.exceptionDetails.text);
  });
  function send(method,params={}){
    return new Promise((resolve,reject)=>{
      const id=++seq;
      const timer=setTimeout(()=>{pending.delete(id);reject(Error("Browser command timed out: "+method));},15000);
      pending.set(id,[(v)=>{clearTimeout(timer);resolve(v)},(e)=>{clearTimeout(timer);reject(e)}]);
      ws.send(JSON.stringify({id,method,params}));
    });
  }
  async function evaluate(expression){
    const result=await send("Runtime.evaluate",{expression,returnByValue:true,awaitPromise:true,userGesture:true});
    if(result.exceptionDetails)throw Error(result.exceptionDetails.exception?.description??result.exceptionDetails.text);
    return result.result.value;
  }
  const dom=(selector)=>`document.querySelector(${JSON.stringify(selector)})`;
  const click=(selector)=>evaluate(`${dom(selector)}.click()`);
  const type=(selector,value)=>evaluate(`${dom(selector)}.value=${JSON.stringify(value)}`);
  const has=(selector,s)=>evaluate(`${dom(selector)}?.textContent.includes(${JSON.stringify(s)})`);
  const capture=async(file)=>{
    const shot=await send("Page.captureScreenshot",{format:"png"});
    await fs.writeFile(path.join(ROOT,"local",file),Buffer.from(shot.data,"base64"));
  };
  await send("Runtime.enable");await send("Page.enable");
  await send("Emulation.setDeviceMetricsOverride",{width:1440,height:1050,deviceScaleFactor:1,mobile:false});
  await send("Page.navigate",{url});
  await wait(()=>has("#recording-title","Meend"),"Default demo did not load");
  assert(await has("#mode","Local workstation"));
  assert(await evaluate("document.querySelectorAll('.score-note').length>2"));
  marks.push("loaded current-clock demo and score");
  await capture("studio-browser.png");

  await click("#play");
  await wait(()=>evaluate("!document.querySelector('audio').paused"),"Browser audio did not start");
  await click("#play");
  await evaluate("document.querySelector('#pitch').dispatchEvent(new MouseEvent('click',{bubbles:true,clientX:330}))");
  assert(await evaluate("!document.querySelector('#source-tab').hidden"));
  assert(await has("#candidates","Hz"));
  marks.push("playback and candidate inspection");

  await click("[data-style=roman]");
  await click(".score-note[data-state=nucleus]");
  await click("#edit-note");
  await type("#dialog-content [name=swara]","M");
  await click("#dialog-submit");
  await wait(()=>has("#studio-status","Browser review"),"Browser edit did not save");
  await click("#undo");
  assert(await evaluate("!document.querySelector('#redo').disabled"));
  await click("#redo");
  marks.push("static demo correction, undo and redo");

  const root=(await send("DOM.getDocument")).root;
  const nodeId=(await send("DOM.querySelector",{nodeId:root.nodeId,selector:"#wav-input"})).nodeId;
  await send("DOM.setFileInputFiles",{nodeId,files:[path.join(ROOT,"dist","demos","clean.wav")]});
  await wait(()=>has("#recording-title","clean.wav"),"Local WAV import failed");
  assert(await evaluate("!document.querySelector('#analyse').disabled"));
  await click("#analyse");
  await wait(()=>has("#studio-status","Analysis saved"),"Integrated local analysis failed",22000);
  await click("[data-tab=analysis]");
  await type("#sa","196");
  await click("#sa-form button");
  await wait(()=>has("#tonic-status","confirmed"),"Confirm Sa did not produce an analysis",22000);
  await wait(()=>evaluate("document.querySelectorAll('.score-note[data-state=nucleus]').length>0"),"No local note events");
  marks.push("uploaded WAV, isolated acoustic analysis and supplied Sa");

  await click("#rhythm-button");
  await type("#dialog-content [name=sam]","0");
  await click("#dialog-submit");
  await wait(()=>has("#rhythm-info","Matra"),"Manual rhythmic alignment failed",22000);
  await click("#undo");
  await wait(()=>has("#rhythm-info","Unknown"),"Local undo failed");
  await click("#redo");
  await wait(()=>has("#rhythm-info","Matra"),"Local redo failed");
  marks.push("manual rhythmic alignment persisted with undo/redo");

  const download=path.join(scratch,"downloads");
  await fs.mkdir(download);
  await send("Page.setDownloadBehavior",{behavior:"allow",downloadPath:download});
  await click("#export-button");
  await click("#dialog-submit");
  const filename=path.join(download,"swaralipi-analysis.json");
  const exported=await wait(()=>fs.readFile(filename,"utf8").catch(()=>null),"Analysis export missing");
  const payload=JSON.parse(exported);
  assert.equal(payload.analysis.schema,"swaralipi-analysis-v1");
  assert.equal(payload.acoustics.schema,"swaralipi-acoustics-v1");
  marks.push("downloaded valid analysis + acoustic evidence JSON");
  const print=await send("Page.printToPDF",{printBackground:true});
  assert(Buffer.from(print.data,"base64").subarray(0,4).equals(Buffer.from("%PDF")));
  const previewServer="from http.server import ThreadingHTTPServer,SimpleHTTPRequestHandler; import functools,sys; s=ThreadingHTTPServer(('127.0.0.1',0),functools.partial(SimpleHTTPRequestHandler,directory=sys.argv[1])); print(f'Static: http://127.0.0.1:{s.server_port}',flush=True); s.serve_forever()";
  const publicDir=process.env.SWARALIPI_PUBLIC_DIR;
  staticServer=spawn(py,["-B","-c",previewServer,publicDir||path.join(ROOT,"dist")],{cwd:ROOT,stdio:["ignore","pipe","ignore"],windowsHide:true});
  const staticUrl=await firstLine(staticServer,/Static: (http:\/\/\S+)/,"static host");
  await send("Emulation.setDeviceMetricsOverride",{width:390,height:844,deviceScaleFactor:1,mobile:false});
  if(publicDir){
    await send("Page.navigate",{url:staticUrl});
    await wait(()=>has("h1","recording in view"),"Public home did not load");
    for(const width of [360,390,768,1024,1280,1440,1920]){
      await send("Emulation.setDeviceMetricsOverride",{width,height:1000,deviceScaleFactor:1,mobile:false});
      assert(await evaluate("document.documentElement.scrollWidth<=window.innerWidth"),"Homepage overflow at "+width);
      await capture("vii-site-"+width+".png");
    }
    assert(await evaluate("document.querySelector('.studio-figure img').naturalWidth>0"));
    await click(".intro-actions .launch");
    marks.push("public homepage, screenshot load and studio link verified across seven widths");
  }else{
    await send("Page.navigate",{url:staticUrl});
  }
  await wait(()=>has("#mode","Browser demonstration"),"Standalone static mode did not initialize");
  await wait(()=>has("#recording-title","Meend"),"Standalone static demo did not load");
  for(const width of (publicDir?[360,390,768,1024,1280,1440,1920]:[390])){
    await send("Emulation.setDeviceMetricsOverride",{width,height:1050,deviceScaleFactor:1,mobile:false});
    assert(await evaluate("document.documentElement.scrollWidth<=window.innerWidth"),"Studio overflow at "+width);
    if(publicDir)await capture("vii-studio-"+width+".png");
  }
  marks.push("verified PDF printing and a standalone static build at narrow viewport");
  assert.deepEqual(uncaught,[]);
  const report={browser:"Chromium CDP",viewport:[1440,1050],checks:marks,client_exceptions:uncaught,
    evidence:"deterministic original synthetic recording"};
  await fs.writeFile(path.join(ROOT,"local","browser_smoke.json"),JSON.stringify(report,null,2)+"\n");
  console.log(JSON.stringify(report,null,2));
  ws.close();
} finally {
  clearTimeout(watchdog);
  socket?.close();
  browser?.kill();
  staticServer?.kill();
  server.kill();
}
