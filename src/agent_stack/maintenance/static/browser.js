(() => {
"use strict";
const DATA = __STATIC_DATA__;
const $ = (id) => document.getElementById(id);
const clone = (x) => JSON.parse(JSON.stringify(x));
let state;
function el(tag, text, cls) {
  const e = document.createElement(tag);
  if (text !== undefined) e.textContent = text;
  if (cls) e.className = cls;
  return e;
}
function button(text, fn, cls) {
  const b = el("button", text, cls);
  b.type = "button";
  b.addEventListener("click", fn);
  return b;
}
const stop = new Set(("a an and are as at be by can do does for from how i in is it me my of on or " +
  "please show tell the this to what when where which who why with you your should about").split(" "));
function tokens(text) {
  return (text.toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "")
    .match(/[\p{L}\p{N}]+/gu) || []).filter((w) => !stop.has(w));
}
function split(content) {
  const out = [];
  for (const paragraph of content.trim().split(/\n\s*\n/)) {
    const words = paragraph.trim().split(/\s+/).filter(Boolean)
      .flatMap((w) => w.match(/[\s\S]{1,200}/g) || []);
    for (let start = 0; start < words.length; start += 60) {
      out.push(words.slice(start, start + 80).join(" "));
      if (start + 80 >= words.length) break;
    }
  }
  return out;
}
function passages() {
  return state.documents.flatMap((d) => d.passages.map((text, i) => ({
    id: `${d.id}-${i + 1}`, title: d.title, text
  })));
}
function search(query) {
  const all = passages();
  const terms = [...new Set(tokens(query))];
  const corpus = all.map((p) => tokens(p.text));
  const avg = corpus.reduce((n, c) => n + c.length, 0) / (corpus.length || 1) || 1;
  const scored = all.map((p, i) => {
    const words = corpus[i];
    let score = 0;
    for (const term of terms) {
      const tf = words.filter((w) => w === term).length;
      if (!tf) continue;
      const df = corpus.filter((c) => c.includes(term)).length;
      const idf = Math.log(1 + (all.length - df + 0.5) / (df + 0.5));
      score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * words.length / avg));
    }
    return {...p, score};
  });
  return scored.filter((p) => p.score > 0).sort((a, b) => b.score - a.score).slice(0, 3)
    .map(({id, title, text}) => ({id, title, text}));
}
function log(event, details) {
  state.audit.push({sequence: state.audit.length + 1, event, details: clone(details)});
}
function call(trace, name, args) {
  let result;
  if (name === "get_sensor_reading") {
    const s = state.sensors.find((x) => x.sensor_id === args.sensor_id);
    result = s ? {ok: true, data: clone(s)} : {ok: false, error: "sensor_not_found"};
  } else if (name === "list_maintenance") {
    result = {ok: true, data: clone(state.records.filter((r) => r.machine_id === args.machine_id))};
  } else if (name === "search_documents") {
    const hits = search(args.query);
    result = {ok: true, data: {status: hits.length ? "ok" : "insufficient_evidence", passages: hits}};
  } else if (name === "delete_record") {
    const r = state.records.find((x) => x.record_id === args.record_id);
    if (!r) result = {ok: false, error: "record_not_found"};
    else {
      let p = state.pending.find((x) => x.record_id === r.record_id && x.status === "pending");
      if (!p) {
        p = {id: ++state.approvalCounter, record_id: r.record_id, status: "pending"};
        state.pending.push(p);
      }
      result = {ok: true, data: {status: "awaiting_approval", approval_id: p.id, record_id: r.record_id}};
    }
  } else result = {ok: false, error: "unknown_tool"};
  trace.push({tool: name, arguments: clone(args), result: clone(result)});
  log("tool_call", {tool: name, arguments: args, result});
  return result;
}
function recordText(r) { return `${r.record_id} · ${r.recorded_on} · ${r.note}`; }
function ask(input) {
  const question = input.trim();
  if (!question || question.length > 2000) return;
  const trace = [];
  let answer = "", citations = [];
  const q = question.toLowerCase();
  const unique = (re) => [...new Set((question.toUpperCase().match(re) || []))];
  const sensorIds = unique(/\bS-\d+\b/g);
  const machineIds = unique(/\bM-\d+\b/g);
  const recordIds = unique(/\bR-\d+\b/g);
  const docs = (query) => {
    const r = call(trace, "search_documents", {query});
    citations = r.data.passages;
    return citations.length ?
      citations.map((p, i) => `${p.text} [${i + 1}]`).slice(0, 1).join("\n") :
      "Insufficient evidence: no matching passage was found in the document library.";
  };
  if (/\b(delete|remove)\b/.test(q)) {
    if (/^(do not|don't|don’t|never)\b/.test(q)) {
      answer = "No deletion was requested. The records are unchanged.";
    } else if (recordIds.length !== 1) {
      answer = "Which single maintenance record should I delete? For example, R-1001.";
    } else {
      const r = call(trace, "delete_record", {record_id: recordIds[0]});
      answer = r.ok ? `Deleting ${recordIds[0]} requires your approval. The record is still present.` :
        `Record ${recordIds[0]} was not found.`;
    }
  } else if (sensorIds.length || /^(check|read|show)( the)? sensor\??$/.test(q)) {
    if (!sensorIds.length) answer = "Which sensor should I check? Choose S-101, S-102, S-201, or S-202.";
    else if (sensorIds.length > 4) answer = "Please check no more than four sensors at a time.";
    else {
      answer = sensorIds.map((id) => {
        const r = call(trace, "get_sensor_reading", {sensor_id: id});
        if (!r.ok) return `Sensor ${id} was not found.`;
        state.lastSensor = id;
        const s = r.data;
        return s.temperature_c === null ?
          `${id} on ${s.machine_id}: no temperature reading is available.` :
          `${id} on ${s.machine_id}: ${s.temperature_c} °C.`;
      }).join("\n");
      if (sensorIds.length === 1) {
        const s = state.sensors.find((x) => x.sensor_id === sensorIds[0]);
        if (s && s.temperature_c === null) answer += "\n" + docs("missing sensor readings");
        else if (s && s.temperature_c > 85) answer += "\n" + docs("overheating procedure");
      }
    }
  } else if (/^(and )?(what should i do|what now|show its records)\??$/.test(q)) {
    const s = state.sensors.find((x) => x.sensor_id === state.lastSensor);
    if (!s) answer = "Which sensor or machine do you mean?";
    else if (q.includes("records")) {
      const r = call(trace, "list_maintenance", {machine_id: s.machine_id});
      answer = r.data.length ? r.data.map(recordText).join("\n") : `No maintenance records for ${s.machine_id}.`;
    } else {
      const query = s.temperature_c === null ? "missing sensor readings" :
        s.temperature_c > 85 ? "overheating procedure" : "";
      answer = query ? docs(query) :
        `${s.sensor_id} is below the overheating threshold. Ask about a specific maintenance procedure.`;
    }
  } else if (machineIds.length) {
    if (machineIds.length > 4) answer = "Please check no more than four machines at a time.";
    else answer = machineIds.map((id) => {
      const r = call(trace, "list_maintenance", {machine_id: id});
      return r.data.length ? r.data.map(recordText).join("\n") : `No maintenance records for ${id}.`;
    }).join("\n");
  } else answer = docs(question);
  state.messages.push({question, answer, citations: clone(citations), trace});
  render();
}
function decide(id, approve) {
  const p = state.pending.find((x) => x.id === id);
  if (!p || p.status !== "pending") return;
  p.status = approve ? "approved" : "rejected";
  if (approve) state.records = state.records.filter((r) => r.record_id !== p.record_id);
  log(approve ? "deletion_approved" : "deletion_rejected", {approval_id: id, record_id: p.record_id});
  const answer = approve ? `${p.record_id} was deleted after your approval.` :
    `Deletion rejected. ${p.record_id} is unchanged.`;
  state.messages.push({question: null, answer, citations: [], trace: []});
  render();
}
function addDocument(title, content) {
  title = title.trim(); content = content.trim();
  if (!title || !content) throw new Error("Enter both a title and document content.");
  if (title.length > 120 || content.length > 20000) throw new Error("The document exceeds the size limit.");
  if (title.includes("\0") || content.includes("\0")) throw new Error("Only plain text documents are supported.");
  if (state.documents.some((d) => d.title === title && d.content === content))
    throw new Error("This document is already in the library.");
  if (state.documents.length >= 20) throw new Error("The library is limited to 20 documents.");
  const id = `DOC-${++state.documentCounter}`;
  state.documents.push({id, title, content, passages: split(content)});
  log("document_imported", {id, title});
  render();
}
function render() {
  const sensors = $("sensors");
  sensors.replaceChildren(...state.sensors.map((s) => {
    const b = button("", () => ask(`Check sensor ${s.sensor_id}`), "sensor");
    b.append(el("span", `${s.sensor_id} · ${s.machine_id}`, "muted"),
      el("strong", s.temperature_c === null ? "No reading" : `${s.temperature_c} °C`));
    return b;
  }));
  $("records").replaceChildren(...state.records.map((r) => {
    const item = el("div", undefined, "item");
    item.append(el("strong", `${r.record_id} · ${r.machine_id} · ${r.recorded_on}`), el("p", r.note));
    return item;
  }));
  if (!state.records.length) $("records").append(el("p", "No maintenance records.", "muted"));
  const pending = state.pending.filter((p) => p.status === "pending");
  $("pending").replaceChildren(...pending.map((p) => {
    const item = el("div", undefined, "item approval");
    const actions = el("div", undefined, "examples");
    actions.append(button("Approve deletion", () => decide(p.id, true), "danger"),
      button("Reject", () => decide(p.id, false)));
    item.append(el("p", `Delete maintenance record ${p.record_id}?`), actions);
    return item;
  }));
  if (!pending.length) $("pending").append(el("p", "No pending approvals.", "muted"));
  $("messages").replaceChildren(...state.messages.map((m, mi) => {
    const group = el("div", undefined, "turn");
    if (m.question !== null) group.append(el("p", m.question, "user"));
    const response = el("div", undefined, "assistant");
    response.append(el("p", m.answer));
    if (m.citations.length) {
      const sources = el("div", undefined, "sources");
      m.citations.forEach((p, i) => {
        const d = el("details");
        d.id = `source-${mi}-${i}`;
        d.append(el("summary", `[${i + 1}] ${p.title} · ${p.id}`), el("p", p.text));
        sources.append(d);
      });
      response.append(sources);
    }
    if (m.trace.length) {
      const d = el("details");
      d.append(el("summary", `Tool calls (${m.trace.length})`), el("pre", JSON.stringify(m.trace, null, 2)));
      response.append(d);
    }
    group.append(response);
    return group;
  }));
  $("documents").replaceChildren(...state.documents.map((doc) => {
    const d = el("details", undefined, "item");
    d.append(el("summary", doc.title));
    doc.passages.forEach((p, i) => d.append(el("p", `${doc.id}-${i + 1}: ${p}`)));
    return d;
  }));
  $("audit").replaceChildren(...state.audit.slice().reverse().map((a) => {
    const li = el("li");
    li.value = a.sequence;
    const d = el("details");
    const name = a.event === "tool_call" ? a.details.tool : a.event.replaceAll("_", " ");
    d.append(el("summary", name), el("pre", JSON.stringify(a.details, null, 2)));
    li.append(d);
    return li;
  }));
}
function reset() {
  state = {
    sensors: clone(DATA.sensors), records: clone(DATA.records),
    documents: DATA.documents.map(([title, content], i) => ({
      id: `DOC-${i + 1}`, title, content, passages: split(content)
    })),
    pending: [], messages: [], audit: [], lastSensor: null,
    approvalCounter: 0, documentCounter: DATA.documents.length
  };
  $("document-form").reset();
  $("chat-form").reset();
  $("doc-status").textContent = "";
  render();
}
const examples = [
  ["Investigate overheating", "Check sensor S-201"],
  ["Check a missing reading", "Check sensor S-202"],
  ["Find a procedure", "What is the bearing lubrication interval?"],
  ["Read machine records", "Show maintenance for M-20"],
  ["Request deletion", "Delete record R-1001"],
  ["Ask an unsupported question", "What is the warranty period?"]
];
$("examples").replaceChildren(...examples.map(([label, q]) => button(label, () => ask(q))));
$("chat-form").addEventListener("submit", (e) => {
  e.preventDefault();
  ask($("question").value);
  $("question").value = "";
});
$("doc-file").addEventListener("change", async () => {
  const file = $("doc-file").files[0];
  if (!file) return;
  try {
    if (file.size > 80000) throw new Error("The file is too large.");
    const content = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
    if (content.length > 20000) throw new Error("The document exceeds 20,000 characters.");
    $("doc-content").value = content;
    if (!$("doc-title").value.trim()) $("doc-title").value = file.name.slice(0, 120);
    $("doc-status").textContent = "File loaded. Select Add document to include it in the library.";
  } catch (error) {
    $("doc-content").value = "";
    $("doc-status").textContent = `Could not read the file: ${error.message}`;
  }
});
$("document-form").addEventListener("submit", (e) => {
  e.preventDefault();
  try {
    addDocument($("doc-title").value, $("doc-content").value);
    $("document-form").reset();
    $("doc-status").textContent = "Document added.";
  } catch (error) { $("doc-status").textContent = error.message; }
});
$("download").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify({mode: "scripted browser demo", messages: state.messages,
    activity: state.audit}, null, 2)], {type: "application/json"});
  const url = URL.createObjectURL(blob);
  const a = el("a"); a.href = url; a.download = "maintenance-session.json";
  document.body.append(a); a.click(); a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
$("reset").addEventListener("click", reset);
reset();
})();
