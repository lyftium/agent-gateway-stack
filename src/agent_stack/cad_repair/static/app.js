"use strict";
const $ = (id) => document.getElementById(id);
const mode = document.querySelector('meta[name="mode"]').content;
const token = document.querySelector('meta[name="session-token"]').content;
const STATIC_DATA = __STATIC_DATA__;
const clone = (x) => JSON.parse(JSON.stringify(x));
let data, original, proposal = null, approved = null, dirty = false, busy = false;

async function api(path, body) {
  const options = {headers: {"x-session-token": token}};
  if (body !== undefined) {
    options.method = "POST";
    options.headers["content-type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Request failed");
  return result;
}

function validate(m) {
  const exact = (o, keys) => o && typeof o === "object" && !Array.isArray(o) &&
    Object.keys(o).length === keys.length && keys.every((k) => Object.hasOwn(o, k));
  const num = (v, lo, hi, exclusive = false) =>
    typeof v === "number" && Number.isFinite(v) && (exclusive ? v > lo : v >= lo) && v <= hi;
  if (!exact(m, ["width", "height", "thickness", "holes"]) ||
      !num(m.width, 0, 300, true) || !num(m.height, 0, 300, true) ||
      !num(m.thickness, 0, 100, true) || !Array.isArray(m.holes) || m.holes.length > 4)
    throw new Error("Invalid plate model");
  const ids = new Set();
  for (const h of m.holes) {
    if (!exact(h, ["id", "x", "y", "diameter"]) || !["H1","H2","H3","H4"].includes(h.id) ||
        ids.has(h.id) || !num(h.x,-100,300) || !num(h.y,-100,300) ||
        !num(h.diameter,0,100,true)) throw new Error("Invalid plate model");
    ids.add(h.id);
  }
  return clone(m);
}

const same = (a,b) => Math.abs(a-b) <= 0.01;
const fmt = (v) => String(Number(v.toFixed(6)));

function localVerify(input) {
  const m = validate(input), target = data.specification, checks = [];
  const add = (name, passed, detail) => checks.push({
    name, status: passed === null ? "Insufficient evidence" : passed ? "Compliant" : "Needs review", detail
  });
  for (const k of ["width","height","thickness"])
    add(k[0].toUpperCase()+k.slice(1), same(m[k],target[k]), `${fmt(m[k])} mm; required ${fmt(target[k])} mm`);
  for (const t of target.holes) {
    const h = m.holes.find((x) => x.id === t.id);
    if (!h) { add(t.id,null,"Required hole is missing"); continue; }
    add(t.id, ["x","y","diameter"].every((k) => same(h[k],t[k])),
      `Center (${fmt(h.x)}, ${fmt(h.y)}), diameter ${fmt(h.diameter)} mm; required (${fmt(t.x)}, ${fmt(t.y)}), diameter ${fmt(t.diameter)} mm`);
  }
  for (const h of m.holes) {
    const r=h.diameter/2;
    const c=Math.min(h.x-r,h.y-r,m.width-h.x-r,m.height-h.y-r);
    add(`${h.id} edge clearance`,c>=5,`${c.toFixed(2)} mm; minimum 5 mm`);
  }
  for (let i=0;i<m.holes.length;i++) for(let j=i+1;j<m.holes.length;j++) {
    const a=m.holes[i], b=m.holes[j];
    const c=Math.hypot(a.x-b.x,a.y-b.y)-(a.diameter+b.diameter)/2;
    add(`${a.id}–${b.id} clearance`,c>=5,`${c.toFixed(2)} mm; minimum 5 mm`);
  }
  const status = checks.some((c)=>c.status==="Insufficient evidence") ? "Insufficient evidence" :
    checks.some((c)=>c.status==="Needs review") ? "Needs review" : "Compliant";
  return {status,checks};
}

function localRepair(input) {
  const initial=validate(input), draft=clone(initial), target=data.specification, trace=[];
  const record=(tool,args,result)=>trace.push({tool,arguments:clone(args),result:{ok:true,data:clone(result)},model:clone(draft)});
  record("inspect_model",{}, {model:draft,specification:target});
  for(const k of ["width","height","thickness"]) {
    if(!same(draft[k],target[k])) {
      draft[k]=target[k];
      record("set_dimension",{dimension:k,value:target[k]},draft);
    }
  }
  for(const t of target.holes) {
    const h=draft.holes.find((x)=>x.id===t.id);
    if(!h || !["x","y","diameter"].every((k)=>same(h[k],t[k]))) {
      draft.holes=draft.holes.filter((x)=>x.id!==t.id).concat([clone(t)]);
      draft.holes.sort((a,b)=>a.id.localeCompare(b.id));
      record("set_hole",t,draft);
    }
  }
  const verification=localVerify(draft);
  record("verify_model",{},verification);
  return {original:initial,proposed:draft,before:localVerify(initial),verification,
    outcome:"completed",answer:"Scripted correction finished. Review the verification results.",
    trace,can_approve:verification.status==="Compliant",proposal_id:"browser"};
}

function svg(tag, attrs, text) {
  const el=document.createElementNS("http://www.w3.org/2000/svg",tag);
  for(const [k,v] of Object.entries(attrs)) el.setAttribute(k,String(v));
  if(text!==undefined) el.textContent=text;
  return el;
}

function draw(id,m) {
  const root=$(id);
  root.replaceChildren();
  if(!m) {
    const p=document.createElement("p");
    p.className="muted"; p.textContent="Run the correction to see a proposed model.";
    root.append(p); return;
  }
  let minX=0,minY=0,maxX=m.width,maxY=m.height;
  for(const h of m.holes) {
    const r=h.diameter/2;
    minX=Math.min(minX,h.x-r); maxX=Math.max(maxX,h.x+r);
    minY=Math.min(minY,h.y-r); maxY=Math.max(maxY,h.y+r);
  }
  const scale=Math.max(maxX-minX,maxY-minY,1);
  const pad=scale*.13;
  const image=svg("svg",{viewBox:`${minX-pad} ${-maxY-pad} ${maxX-minX+2*pad} ${maxY-minY+2*pad}`,
    role:"img","aria-label":`Plate ${m.width} by ${m.height} mm with ${m.holes.length} holes`});
  image.append(svg("rect",{x:0,y:-m.height,width:m.width,height:m.height,fill:"#dbeafe",stroke:"#1e3a8a","stroke-width":scale/300}));
  for(const h of m.holes) {
    image.append(svg("circle",{cx:h.x,cy:-h.y,r:h.diameter/2,fill:"#f8fafc",stroke:"#1e3a8a","stroke-width":scale/350}));
    image.append(svg("text",{x:h.x,y:-h.y-h.diameter/2-scale*.018,"text-anchor":"middle","font-size":scale*.035,fill:"#172033"},h.id));
  }
  image.append(svg("text",{x:m.width/2,y:pad*.55,"text-anchor":"middle","font-size":scale*.04,fill:"#172033"},
    `${fmt(m.width)} × ${fmt(m.height)} mm · thickness ${fmt(m.thickness)} mm`));
  root.append(image);
}

function status(el,value) {
  el.textContent=value;
  el.className="status "+(value==="Compliant"?"good":"bad");
}

function checks(report) {
  $("checks").replaceChildren(...report.checks.map((c)=>{
    const tr=document.createElement("tr");
    for(const [i,v] of [c.name,c.status,c.detail].entries()) {
      const td=document.createElement("td"); td.textContent=v;
      if(i===1) td.className=v==="Compliant"?"good":"bad";
      tr.append(td);
    }
    return tr;
  }));
}

function field(container,label,value,key) {
  const l=document.createElement("label"); l.textContent=label;
  const input=document.createElement("input");
  input.type="number"; input.step="any"; input.value=value; input.dataset.key=key;
  input.addEventListener("input",markDirty);
  l.append(input); container.append(l);
}

function editor() {
  const root=$("editor"); root.replaceChildren();
  const dims=document.createElement("div"); dims.className="fields";
  for(const k of ["width","height","thickness"]) field(dims,k[0].toUpperCase()+k.slice(1),original[k],k);
  root.append(dims);
  for(const id of ["H1","H2","H3","H4"]) {
    const h=original.holes.find((x)=>x.id===id);
    const values=h || data.specification.holes.find((x)=>x.id===id);
    const row=document.createElement("div"); row.className="fields";
    const label=document.createElement("label"); label.textContent=id+" present";
    const present=document.createElement("input"); present.type="checkbox"; present.checked=Boolean(h);
    present.dataset.key=id+".present"; present.addEventListener("change",markDirty);
    label.append(present); row.append(label);
    for(const k of ["x","y","diameter"]) field(row,k,values[k],id+"."+k);
    root.append(row);
  }
}

function markDirty() {
  dirty=true;
  $("notice").textContent="Apply your edits before running the correction.";
  controls();
}

function readEditor() {
  const inputs=new Map([...$("editor").querySelectorAll("input")].map((i)=>[i.dataset.key,i]));
  const n=(key)=>{
    const v=inputs.get(key).value.trim();
    if(!v) throw new Error("Fill in every dimension.");
    return Number(v);
  };
  const m={width:n("width"),height:n("height"),thickness:n("thickness"),holes:[]};
  for(const id of ["H1","H2","H3","H4"]) {
    if(inputs.get(id+".present").checked)
      m.holes.push({id,x:n(id+".x"),y:n(id+".y"),diameter:n(id+".diameter")});
  }
  return validate(m);
}

function controls() {
  document.querySelectorAll("button, input, select").forEach((el)=>{el.disabled=busy;});
  if(busy) return;
  $("run").disabled=dirty;
  $("approve").disabled=dirty || !proposal || !proposal.can_approve || Boolean(proposal.decided);
  $("reject").disabled=dirty || !proposal || Boolean(proposal.decided);
  $("step").disabled=!proposal || !proposal.trace.length;
  for(const id of ["export-scad","export-dxf","export-json"]) $(id).disabled=!approved || dirty;
}

async function action(fn) {
  if(busy) return;
  busy=true; controls();
  try { await fn(); }
  catch(error) { $("notice").textContent="Error: "+error.message; }
  finally { busy=false; controls(); }
}

async function verification(m) {
  return mode==="static" ? localVerify(m) : api("/api/cad/verify",{model:m});
}

async function load(m) {
  const valid=validate(m);
  const report=await verification(valid);
  original=valid; proposal=null; approved=null; dirty=false;
  draw("before",original); draw("after",null);
  status($("before-status"),report.status);
  $("after-status").textContent="";
  checks(report); editor();
  $("trace").replaceChildren();
  $("step").max="0"; $("step").value="0";
  $("notice").textContent="";
}

function showStep(index) {
  if(!proposal) return;
  const entries=proposal.trace;
  const m=index===0 ? proposal.original : entries[index-1].model;
  draw("after",m);
  [...$("trace").children].forEach((li,i)=>li.classList.toggle("active",i===index-1));
  $("after-status").textContent = index===entries.length ?
    proposal.verification.status : "Intermediate step";
  $("after-status").className="status";
  if(index===entries.length) status($("after-status"),proposal.verification.status);
}

$("run").addEventListener("click",()=>action(async()=>{
  if(dirty) return;
  proposal=null; approved=null;
  draw("after",null); $("trace").replaceChildren(); $("after-status").textContent="";
  checks(await verification(original));
  $("notice").textContent="Correcting and verifying…";
  proposal=mode==="static" ? localRepair(original) : await api("/api/cad/repair",{model:original});
  $("trace").replaceChildren(...proposal.trace.map((t)=>{
    const li=document.createElement("li");
    li.textContent=t.tool+" "+JSON.stringify(t.arguments)+(t.result.ok?"":" — "+t.result.error+(t.result.detail?": "+t.result.detail:""));
    return li;
  }));
  $("step").max=String(proposal.trace.length);
  $("step").value=String(proposal.trace.length);
  showStep(proposal.trace.length);
  checks(proposal.verification);
  $("notice").textContent=proposal.can_approve ?
    "The proposed correction passed verification. Approve or reject it." :
    `The correction cannot be approved. Agent outcome: ${proposal.outcome}. Verification: ${proposal.verification.status}.`;
}));

async function decide(approve) {
  const current=proposal;
  const result=mode==="static" ?
    {approved:approve,model:clone(approve?current.proposed:current.original)} :
    await api("/api/cad/proposals/"+encodeURIComponent(current.proposal_id),{approve});
  current.decided=true;
  approved=result.approved ? result.model : null;
  if(result.approved) {
    $("step").value=String(current.trace.length); showStep(current.trace.length);
    $("notice").textContent="Correction approved. You can now export the model.";
  } else {
    draw("after",null); $("after-status").textContent="Rejected";
    $("notice").textContent="Correction rejected. The original model is unchanged.";
  }
}
$("approve").addEventListener("click",()=>action(()=>decide(true)));
$("reject").addEventListener("click",()=>action(()=>decide(false)));
$("step").addEventListener("input",()=>showStep(Number($("step").value)));
$("scenario").addEventListener("change",()=>action(()=>load(data.scenarios[$("scenario").value].model)));
$("reset").addEventListener("click",()=>action(()=>load(data.scenarios[$("scenario").value].model)));
$("apply-edits").addEventListener("click",()=>action(async()=>load(readEditor())));
$("import").addEventListener("change",()=>action(async()=>{
  const file=$("import").files[0];
  if(!file) return;
  try {
    if(file.size>20000) throw new Error("The file is too large.");
    await load(JSON.parse(await file.text()));
  } finally { $("import").value=""; }
}));

function download(name,content,type) {
  const url=URL.createObjectURL(new Blob([content],{type}));
  const a=document.createElement("a"); a.href=url; a.download=name;
  document.body.append(a); a.click(); a.remove();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}
$("export-json").addEventListener("click",()=>{
  if(approved) download("mounting-plate.json",JSON.stringify(approved,null,2),"application/json");
});
$("export-scad").addEventListener("click",()=>{
  if(!approved) return;
  const m=approved;
  const holes=m.holes.map((h)=>`  translate([${h.x}, ${h.y}, -1]) cylinder(h=${m.thickness+2}, d=${h.diameter}, $fn=64);`).join("\n");
  download("mounting-plate.scad",`// Dimensions in millimeters\ndifference() {\n  cube([${m.width}, ${m.height}, ${m.thickness}]);\n${holes}\n}\n`,"text/plain");
});
$("export-dxf").addEventListener("click",()=>{
  if(!approved) return;
  const m=approved, out=[0,"SECTION",2,"HEADER",9,"$ACADVER",1,"AC1009",0,"ENDSEC",0,"SECTION",2,"ENTITIES"];
  const points=[[0,0],[m.width,0],[m.width,m.height],[0,m.height]];
  for(let i=0;i<4;i++) {
    const a=points[i],b=points[(i+1)%4];
    out.push(0,"LINE",8,"0",10,a[0],20,a[1],30,0,11,b[0],21,b[1],31,0);
  }
  for(const h of m.holes) out.push(0,"CIRCLE",8,"0",10,h.x,20,h.y,30,0,40,h.diameter/2);
  out.push(0,"ENDSEC",0,"EOF");
  download("mounting-plate.dxf",out.join("\n")+"\n","application/dxf");
});

$("mode").textContent=mode==="mistral" ? "Mistral · online" :
  mode==="static" ? "Browser demo · scripted agent, not an LLM" : "Offline demo · scripted agent, not an LLM";
if(mode==="static") $("back").hidden=true;
action(async()=>{
  data=mode==="static" ? STATIC_DATA : await api("/api/cad/scenarios");
  for(const [key,s] of Object.entries(data.scenarios)) {
    const option=document.createElement("option"); option.value=key; option.textContent=s.title;
    $("scenario").append(option);
  }
  await load(data.scenarios[$("scenario").value].model);
});
