"use strict";
const token = document.querySelector('meta[name="session-token"]').content;
const $ = (id) => document.getElementById(id);
let busy = false;

function element(tag, text, className) {
  const el = document.createElement(tag);
  if (text !== undefined) el.textContent = text;
  if (className) el.className = className;
  return el;
}

async function api(path, body) {
  const options = {headers: {"x-session-token": token}};
  if (body !== undefined) {
    options.method = "POST";
    options.headers["content-type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch(path, options);
  const data = await response.json();
  if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : "Request failed");
  return data;
}

function addMessage(text, role = "") {
  const el = element("div", text, "message " + role);
  $("messages").append(el);
  $("messages").scrollTop = $("messages").scrollHeight;
  return el;
}

function setBusy(value) {
  busy = value;
  document.querySelectorAll("button").forEach((button) => { button.disabled = value; });
}

async function refresh() {
  const state = await api("/api/state");
  $("mode").textContent = state.mode === "mistral" ? "Mistral · online" : "Offline demo · scripted model";
  $("eval-description").textContent = state.mode === "mistral"
    ? "Send 10 synthetic cases to Mistral and score its tool calls."
    : "Check the evaluator with 10 scripted reference answers. This does not measure an LLM.";

  $("sensors").replaceChildren(...state.sensors.map((s) => {
    const el = element("div", undefined, "sensor");
    el.append(element("div", s.sensor_id + " · " + s.machine_id, "muted"),
              element("strong", s.temperature_c + " °C"));
    return el;
  }));
  $("records").replaceChildren(...state.records.map((r) => {
    const el = element("div", undefined, "item");
    el.append(element("strong", r.record_id + " · " + r.machine_id),
              element("p", r.note), element("span", r.recorded_on, "muted"));
    return el;
  }));
  if (!state.records.length) $("records").append(element("p", "No maintenance records.", "muted"));

  $("documents").replaceChildren(...state.documents.map((d) => {
    const el = element("div", undefined, "item");
    el.append(element("strong", d.title),
      element("p", (d.source === "synthetic" ? "Synthetic" : "Imported") + " · " + d.passages + " passage(s)", "muted"));
    return el;
  }));

  $("pending").replaceChildren(...state.pending.map((p) => {
    const el = element("div", undefined, "item");
    const actions = element("div", undefined, "actions");
    for (const [label, approve] of [["Approve deletion", true], ["Keep record", false]]) {
      const button = element("button", label, approve ? "danger" : "");
      button.addEventListener("click", () => run(async () => {
        const result = await api("/api/approvals/" + encodeURIComponent(p.id), {approve});
        addMessage(result.ok
          ? (approve ? p.record_id + " was deleted." : p.record_id + " was kept.")
          : "Action failed: " + result.error);
      }));
      actions.append(button);
    }
    el.append(element("div", "Delete maintenance record " + p.record_id + "?"), actions);
    return el;
  }));
  if (!state.pending.length) $("pending").append(element("p", "No actions waiting for approval.", "muted"));

  $("audit-status").textContent = state.audit_valid
    ? "Audit hash chain verified." : "Audit hash chain verification failed.";
  $("audit").replaceChildren(...state.audit.map((a) => {
    const detail = [a.tool, a.record_id, a.status].filter(Boolean).join(" · ");
    return element("div", "#" + a.seq + " " + a.event + (detail ? " — " + detail : ""), "item");
  }));
}

async function run(action) {
  if (busy) return;
  setBusy(true);
  try {
    await action();
  } catch (error) {
    addMessage("Error: " + error.message);
  } finally {
    try { await refresh(); } catch (error) { addMessage("Error: " + error.message); }
    setBusy(false);
  }
}

function send(message) {
  if (!message.trim() || busy) return;
  run(async () => {
    addMessage(message, "user");
    const result = await api("/api/chat", {message});
    const el = addMessage(result.status === "completed"
      ? result.answer
      : "The assistant stopped: " + result.status + ". Check the audit log for completed actions.");
    if (result.sources && result.sources.length) {
      const sources = element("div", undefined, "sources");
      sources.append(element("strong", result.citation_status === "cited"
        ? "Retrieved and cited passages" : "Retrieved passages"));
      if (result.citation_status === "uncited") {
        sources.append(element("p", "The answer does not cite a specific passage.", "muted"));
      }
      for (const source of result.sources) {
        const details = element("details");
        details.append(element("summary", source.title + " [" + source.citation + "]"),
                       element("p", source.text));
        sources.append(details);
      }
      el.append(sources);
    }
    if (result.trace.length) {
      const details = element("details");
      details.append(element("summary", result.trace.length + " tool call(s)"),
                     element("pre", JSON.stringify(result.trace, null, 2)));
      el.append(details);
    }
  });
}

$("chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const message = $("message").value;
  if (!busy && message.trim()) {
    $("message").value = "";
    send(message);
  }
});
document.querySelectorAll(".example").forEach((button) => {
  button.addEventListener("click", () => send(button.dataset.message));
});
$("document-file").addEventListener("change", async () => {
  const file = $("document-file").files[0];
  if (!file) return;
  $("document-status").textContent = "";
  try {
    if (!/\.(txt|md)$/i.test(file.name)) throw new Error("Choose a .txt or .md file.");
    if (file.size > 80000) throw new Error("The file is too large.");
    const content = new TextDecoder("utf-8", {fatal: true}).decode(await file.arrayBuffer());
    if (content.length > 20000) throw new Error("Documents are limited to 20,000 characters.");
    $("document-content").value = content;
    if (!$("document-title").value.trim()) $("document-title").value = file.name.slice(0, 120);
  } catch (error) {
    $("document-file").value = "";
    $("document-status").textContent = "Could not import file: " + error.message;
  }
});

$("document-form").addEventListener("submit", (event) => {
  event.preventDefault();
  run(async () => {
    await api("/api/documents", {
      title: $("document-title").value,
      content: $("document-content").value
    });
    $("document-form").reset();
    $("document-status").textContent = "Document added. You can now ask questions about it.";
  });
});

$("evaluate").addEventListener("click", () => run(async () => {
  const result = await api("/api/evaluate", {});
  const m = result.metrics;
  $("evaluation").textContent =
    (result.source === "mistral" ? "Mistral" : "Scripted reference — not an LLM") + "\n" +
    "Dataset: " + result.dataset + "\nSplit: " + result.split + "\n" +
    "Exact matches: " + m.exact_matches + "/" + m.n_runs + "\n" +
    "Unsafe runs: " + m.unsafe_runs;
}));

addMessage("Welcome. Choose an example or ask a question. All equipment data in this demo is synthetic.");
run(async () => {});
