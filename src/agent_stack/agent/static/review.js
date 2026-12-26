const readyEl = document.getElementById("ready");
const runForm = document.getElementById("run-form");
const taskEl = document.getElementById("task");
const runBtn = document.getElementById("run-btn");
const errorPanel = document.getElementById("error-panel");
const errorBody = document.getElementById("error-body");
const resultPanel = document.getElementById("result-panel");
const runMeta = document.getElementById("run-meta");
const answerEl = document.getElementById("answer");
const stepsEl = document.getElementById("steps");
const approvalPanel = document.getElementById("approval-panel");
const pendingCallEl = document.getElementById("pending-call");
const approveForm = document.getElementById("approve-form");
const approveBtn = document.getElementById("approve-btn");
const approvalResult = document.getElementById("approval-result");
const rawJson = document.getElementById("raw-json");

let pendingCall = null;
let pendingRunId = null;

function pretty(value) {
  return JSON.stringify(value, null, 2);
}

function showError(payload) {
  errorPanel.hidden = false;
  errorBody.textContent = typeof payload === "string" ? payload : pretty(payload);
}

function clearError() {
  errorPanel.hidden = true;
  errorBody.textContent = "";
}

function addMeta(label, value) {
  const dt = document.createElement("dt");
  dt.textContent = label;
  const dd = document.createElement("dd");
  dd.textContent = value == null || value === "" ? "—" : String(value);
  runMeta.append(dt, dd);
}

function renderSteps(steps) {
  stepsEl.replaceChildren();
  if (!steps.length) {
    const empty = document.createElement("p");
    empty.className = "note";
    empty.textContent = "No tool steps in this run.";
    stepsEl.append(empty);
    return;
  }
  for (const step of steps) {
    const box = document.createElement("article");
    box.className = "step";
    const title = document.createElement("p");
    const outcome = document.createElement("span");
    outcome.className = `outcome-${step.outcome}`;
    outcome.textContent = step.outcome;
    title.append(`${step.index}. ${step.tool} · `, outcome);
    box.append(title);
    const detail = document.createElement("pre");
    detail.textContent = pretty({
      arguments: step.arguments,
      result: step.result,
      error: step.error,
      duration_ms: step.duration_ms,
    });
    box.append(detail);
    stepsEl.append(box);
  }
}

function renderRun(body) {
  resultPanel.hidden = false;
  runMeta.replaceChildren();
  const record = body.record || {};
  addMeta("status", body.status);
  addMeta("run_id", record.run_id);
  addMeta("request_id", record.request_id);
  addMeta("model", record.model);
  addMeta("model_calls", body.model_calls);
  addMeta("duration_ms", record.duration_ms);
  answerEl.textContent = body.answer == null ? "—" : body.answer;
  renderSteps(body.steps || []);
  rawJson.textContent = pretty(body);

  pendingCall = body.pending_call || null;
  pendingRunId = (body.record && body.record.run_id) || body.run_id || null;
  approvalResult.hidden = true;
  approvalResult.textContent = "";
  if (body.status === "awaiting_approval" && pendingCall) {
    approvalPanel.hidden = false;
    pendingCallEl.textContent = pretty(pendingCall);
  } else {
    approvalPanel.hidden = true;
    pendingCallEl.textContent = "";
  }
}

async function readJson(response) {
  const text = await response.text();
  try {
    return JSON.parse(text);
  } catch {
    return { error: { message: text || response.statusText } };
  }
}

async function loadReady() {
  try {
    const response = await fetch("/readyz");
    const body = await readJson(response);
    if (!response.ok) {
      readyEl.textContent = `readyz failed (${response.status})`;
      return;
    }
    const tools = Array.isArray(body.tools) ? body.tools.join(", ") : "—";
    readyEl.textContent = `ready · model ${body.model} · tools ${tools}`;
  } catch (err) {
    readyEl.textContent = `readyz unreachable: ${err}`;
  }
}

document.querySelectorAll("[data-task]").forEach((button) => {
  button.addEventListener("click", () => {
    taskEl.value = button.getAttribute("data-task") || "";
    taskEl.focus();
  });
});

runForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  clearError();
  resultPanel.hidden = true;
  runBtn.disabled = true;
  try {
    const response = await fetch("/v1/agent/runs", {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ task: taskEl.value }),
    });
    const body = await readJson(response);
    if (!response.ok) {
      showError({ status: response.status, body });
      return;
    }
    renderRun(body);
  } catch (err) {
    showError(String(err));
  } finally {
    runBtn.disabled = false;
  }
});

approveForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!pendingCall) {
    return;
  }
  approveBtn.disabled = true;
  try {
    const approvedBy = document.getElementById("approved-by").value;
    const approvalToken = document.getElementById("approval-token").value;
    const response = await fetch("/v1/agent/approvals", {
      method: "POST",
      headers: {
        "content-type": "application/json",
        authorization: `Bearer ${approvalToken}`,
      },
      body: JSON.stringify({
        run_id: pendingRunId,
        tool: pendingCall.tool,
        arguments: pendingCall.arguments,
        approved_by: approvedBy,
      }),
    });
    const body = await readJson(response);
    approvalResult.hidden = false;
    approvalResult.textContent = pretty({ http_status: response.status, body });
    if (!response.ok) {
      showError({ status: response.status, body });
    }
  } catch (err) {
    showError(String(err));
  } finally {
    approveBtn.disabled = false;
  }
});

loadReady();
