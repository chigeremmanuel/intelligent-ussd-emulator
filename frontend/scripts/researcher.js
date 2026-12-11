import {setupStudy} from "/static/study-dashboard.js";
import {setupIntelligence} from "/static/intelligence-console.js";

const $ = (selector) => document.querySelector(selector);
const authKey = "luma.researcher";
const labels = {controlled: "Controlled", realistic: "Emulation", diagnostic: "Diagnostic"};
const messages = {
  invalid_credentials: "The researcher password is incorrect.",
  researcher_required: "Sign in again to continue.",
  input_required: "The handset is no longer waiting for a response.",
  drill_required: "Unattended markers require a drill invitation.",
};
const numberFormat = new Intl.NumberFormat("en", {maximumFractionDigits: 1});
let token = sessionStorage.getItem(authKey);
let refreshTimer;
let detailId;
let detailSignature;
let latest;
let previous = {};

function element(tag, content, className) {
  const item = document.createElement(tag);
  if (content !== undefined) item.textContent = content;
  if (className) item.className = className;
  return item;
}

function label(value) {
  return value ? String(value).replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase()) : "—";
}

function milliseconds(value) {
  return value === null || value === undefined ? "—" : `${numberFormat.format(value)} ms`;
}

function timestamp(value) {
  return new Date(value).toISOString().slice(11, 19) + " UTC";
}

function authed() {
  $("#sign-in").hidden = Boolean(token);
  $("#console-content").hidden = !token;
  $("#logout").hidden = !token;
}

function signedOut(message = "") {
  clearTimeout(refreshTimer);
  token = null;
  latest = null;
  previous = {};
  detailId = null;
  detailSignature = null;
  sessionStorage.removeItem(authKey);
  $("#detail-json").textContent = "";
  $("#session-detail").hidden = true;
  $("#launch-url").value = "";
  $("#launch-output").hidden = true;
  $("#launch-message").textContent = "";
  $("#login-message").textContent = message;
  $("#session-list").replaceChildren();
  $("#events").replaceChildren();
  $("#cohorts").replaceChildren();
  intelligence.clear();
  study.clear();
  studyLastRefresh=0;
  authed();
}

async function api(path, body) {
  const headers = {};
  if (token) headers.Authorization = `Bearer ${token}`;
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(`/api/researcher/${path}`, {
    method: body === undefined ? "GET" : "POST", headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(7000),
  });
  if (path.startsWith("export/") && response.ok) return response.blob();
  const data = await response.json();
  if (!response.ok) {
    const message = messages[data.error] || data.message || "The server could not complete the request.";
    if (response.status === 403 && path !== "login") signedOut(messages.researcher_required);
    throw new Error(message);
  }
  return data;
}

const intelligence = setupIntelligence(api);
const study = setupStudy(api);
let studyLastRefresh=0;

function renderIfChanged(key, data, render) {
  const signature = JSON.stringify(data);
  if (previous[key] === signature) return;
  render(data);
  previous[key] = signature;
}

function tableRow(values) {
  const row = element("tr");
  for (const value of values) {
    const cell = element("td");
    if (value instanceof Node) cell.append(value);
    else cell.textContent = value;
    row.append(cell);
  }
  return row;
}

function emptyRow(text, columns) {
  const row = tableRow([text]);
  row.firstChild.colSpan = columns;
  row.firstChild.className = "table-empty";
  return row;
}

function cohorts(rows) {
  const cards = [30, 45, 60].map((timeout) => {
    const row = rows.find((item) => item.timeout === timeout) || {started: 0, ended: 0, expired: 0, completed: 0};
    const card = element("div", undefined, "cohort");
    card.append(element("h3", `${timeout} seconds`));
    const meter = document.createElement("meter");
    meter.max = row.ended || 1;
    meter.value = row.completed;
    meter.setAttribute("aria-label", "Successful transfers among ended attempts");
    card.append(meter, element("strong", `${row.completed} / ${row.ended} completed`),
      element("small", `${row.started} started · ${row.expired} expired`));
    return card;
  });
  $("#cohorts").replaceChildren(...cards);
}

function reference(model) {
  $("#model-status").textContent = label(model.status);
  const pairs = [
    ["Source", model.source.label],
    ["Trace count", model.source.session_count ?? "—"],
    ["Independent validation", label(model.validation.independent)],
    ["Model", label(model.model_type)],
  ];
  $("#model-info").replaceChildren(...pairs.flatMap(([name, value]) => [element("dt", name), element("dd", value)]));
  const list = element("ul");
  if (Array.isArray(model.limitations)) {
    list.replaceChildren(...model.limitations.map((item) => element("li", item)));
  }
  $("#model-details").replaceChildren(
    element("p", model.source.reconstruction || model.source.verification),
    list, element("p", `SHA-256 ${model.checksum_sha256}`, "checksum")
  );
}

function sessions(rows) {
  const result = rows.map((row) => {
    const inspect = element("button", "Inspect", "button quiet compact");
    inspect.type = "button";
    inspect.addEventListener("click", () => {
      detailId = row.id;
      detailSignature = null;
      loadDetail().then(() => $("#session-detail").scrollIntoView({block: "nearest"}));
    });
    const status = element("span", label(row.outcome || row.phase), "state-label");
    return tableRow([
      timestamp(row.started_at), row.subject || "—", `${labels[row.mode]} · ${label(row.purpose)}`,
      `${row.timeout_ms / 1000} s`, status, label(row.payment), inspect,
    ]);
  });
  $("#session-list").replaceChildren(...(result.length ? result : [emptyRow("No handset sessions yet.", 7)]));
}

function events(rows) {
  const result = rows.map((row) => tableRow([
    timestamp(row.at), row.session_id.slice(0, 8), label(row.kind), label(row.screen),
    element("code", row.data),
  ]));
  $("#events").replaceChildren(...(result.length ? result : [emptyRow("Events will appear when a handset session starts.", 5)]));
}

async function loadDetail() {
  const id = detailId;
  try {
    const detail = await api(`session/${id}`);
    if (detailId !== id) return;
    const signature = JSON.stringify(detail);
    if (signature === detailSignature) return;
    detailSignature = signature;
    const [session] = detail.sessions;
    const config = JSON.parse(session.config);
    $("#session-detail").hidden = false;
    $("#detail-title").textContent = `Session ${id.slice(0, 8)}`;
    $("#detail-summary").textContent = [
      labels[config.mode], label(config.profile), config.version, `${config.timeout_ms / 1000}s response timeout`,
      session.seed === null ? "" : `Seed ${session.seed}`, label(session.phase),
    ].filter(Boolean).join(" · ");
    $("#detail-ops").replaceChildren(...detail.operations.map((operation) => tableRow([
      operation.op === 0 ? "Establish session" : `Reply ${operation.op}`,
      milliseconds(operation.target_ms), milliseconds(operation.wait_ms), milliseconds(operation.actual_ms),
      label(operation.result || operation.fault),
    ])));
    detail.sessions[0] = {...session, config, trace: JSON.parse(session.trace)};
    detail.events = detail.events.map((event) => ({...event, data: JSON.parse(event.data)}));
    $("#detail-json").textContent = JSON.stringify(detail, null, 2);
    const actions = $("#detail-actions");
    actions.replaceChildren();
    if (session.phase === "closed") {
      addDetailAction("Replay trace", async () => {
        const invite = await api("invite", {mode: "diagnostic", replay_session: id, countdown: true});
        showLink(invite);
        $("#launch-output").scrollIntoView({block: "nearest"});
      });
    }
    if (session.purpose === "drill" && session.phase === "input") {
      const lastMarker = detail.events.findLast((event) => event.kind.startsWith("unattended_"));
      const marked = lastMarker?.kind === "unattended_started";
      addDetailAction(marked ? "Mark return" : "Mark unattended", async () => {
        await api(`session/${id}/exposure`, {mark: marked ? "end" : "start"});
        await loadDetail();
      });
    }
  } catch (error) {
    $("#session-message").textContent = error.message;
  }
}

function addDetailAction(text, action) {
  const button = element("button", text, "button quiet compact");
  button.type = "button";
  button.addEventListener("click", async () => {
    button.disabled = true;
    $("#detail-message").textContent = "";
    try { await action(); }
    catch (error) { $("#detail-message").textContent = error.message; }
    finally { button.disabled = false; }
  });
  $("#detail-actions").append(button);
}

async function refresh() {
  if (!token) return;
  const currentToken = token;
  try {
    const network = intelligence.update();
    const data = await api("dashboard");
    if (currentToken !== token) return;
    latest = data;
    if(Date.now()-studyLastRefresh>10000){studyLastRefresh=Date.now();study.update();}
    $("#connection").textContent = "Live";
    $("#connection").classList.add("connected");
    $("#metric-active").textContent = data.stats.active;
    $("#metric-sessions").textContent = data.stats.sessions;
    $("#metric-pending").textContent = data.stats.pending;
    $("#metric-delay").textContent = milliseconds(data.stats.response_ms);
    $("#unattended-marks").textContent = `${data.stats.exposure_marks} unattended-start markers in the research log.`;
    renderIfChanged("cohorts", data.counts, cohorts);
    renderIfChanged("model", data.model, reference);
    renderIfChanged("sessions", data.sessions, sessions);
    renderIfChanged("events", data.events, events);
    synchronizeForm();
    if (detailId) await loadDetail();
    await network;
  } catch {
    if (currentToken === token) {
      $("#connection").textContent = "Reconnecting";
      $("#connection").classList.remove("connected");
    }
  } finally {
    if (currentToken === token) refreshTimer = setTimeout(refresh, 1000);
  }
}

const form = $("#launch-form");
const fields = form.elements;

function synchronizeForm() {
  const isControlled = fields.mode.value === "controlled";
  const isDiagnostic = fields.mode.value === "diagnostic";
  const study = fields.purpose.querySelector('[value="study"]');
  study.disabled = !isControlled;
  if (!isControlled && fields.purpose.value === "study") fields.purpose.value = "demonstration";
  const balanced = fields.timeout.querySelector('[value="balanced"]');
  balanced.disabled = !isControlled || fields.purpose.value !== "study";
  if (balanced.disabled && fields.timeout.value === "balanced") fields.timeout.value = "30";
  const fixture = fields.profile.querySelector('[value="fixture"]');
  fixture.disabled = !isDiagnostic;
  if (!isDiagnostic && fields.profile.value === "fixture") fields.profile.value = "reference";
  $("#protocol-note").hidden = !isControlled;
  $("#scenario").hidden = isControlled;
  $("#scenario").disabled = isControlled;
  $("#custom-fields").hidden = fields.profile.value !== "custom";
  $("#diagnostic-option").hidden = !isDiagnostic;
  $("#scenario-note").textContent = latest?.profiles[fields.profile.value]?.[1] || "";
  const isIntelligent = !isControlled && fields.profile.value === "intelligent";
  $("#intelligent-settings").hidden = !isIntelligent;
  $("#intelligent-settings").disabled = !isIntelligent;
  $("#force-state").hidden = !isDiagnostic;
  fields.forced_state.disabled = !isDiagnostic;
  $("#intelligent-custom").hidden = fields.network_preset.value !== "custom";
}

function showLink(invite, purpose) {
  const url = new URL(purpose === "drill" ? "/security-handset" : "/", location.origin);
  url.hash = new URLSearchParams({launch: invite.token}).toString();
  $("#launch-url").value = url.href;
  $("#open-link").href = url.href;
  $("#launch-output").hidden = false;
  const assigned = invite.config.timeout_ms / 1000;
  $("#launch-message").textContent = `${assigned}s response timeout` + (invite.seed === null ? "." : ` · Seed ${invite.seed}.`);
}

form.addEventListener("change", synchronizeForm);
fields.mode.addEventListener("change", () => {
  if (fields.mode.value === "realistic") fields.profile.value = "intelligent";
  synchronizeForm();
});
fields.network_preset.addEventListener("change", () => {
  if (["700", "8000"].includes(fields.gateway_ms.value)) {
    fields.gateway_ms.value = fields.network_preset.value === "connection_deadline" ? "700" : "8000";
  }
  if (["200", "6000"].includes(fields.application_ms.value)) {
    fields.application_ms.value = fields.network_preset.value === "application_deadline" ? "200" : "6000";
  }
});

function intelligenceOptions(values) {
  const get = (field) => values.get(field);
  const result = {environment: get("network_name"), preset: get("network_preset"),
    transition_policy: get("transition_policy")};
  if (get("forced_state")) result.forced_state = get("forced_state");
  if (get("network_matrix")?.trim()) result.matrix = JSON.parse(get("network_matrix"));
  if (result.preset === "custom") {
    for (const [name, field] of [["multiplier", "network_multiplier"], ["interruption_probability", "network_hazard"],
      ["interruption_every", "interruption_every"]]) {
      if (get(field)) result[name] = Number(get(field));
    }
  }
  result.alerts = {};
  for (const name of ["elevated", "severe", "degradation", "overhead_ms", "interruption"]) {
    if (get(`alert_${name}`)) result.alerts[name] = Number(get(`alert_${name}`));
  }
  return result;
}

form.addEventListener("submit", async (event) => {
  event.preventDefault();
  const submit = form.querySelector('button[type="submit"]');
  submit.disabled = true;
  const values = new FormData(form);
  const spec = Object.fromEntries(values);
  spec.language ||= null;
  if (spec.timeout !== "balanced") spec.timeout = Number(spec.timeout);
  for (const name of ["seed", "multiplier", "failure_rate", "recovery_ms", "overall_ms", "gateway_ms",
    "application_ms", "settlement_ms", "reversal_ms"]) {
    if (spec[name]) spec[name] = Number(spec[name]);
    else delete spec[name];
  }
  spec.countdown = values.has("countdown");
  $("#launch-message").textContent = "";
  try {
    if (spec.profile === "intelligent") {
      spec.intelligence = intelligenceOptions(values);
      for (const name of Object.keys(spec)) {
        if (/^(network_|alert_|transition_policy$|forced_state$|interruption_every$)/.test(name)) delete spec[name];
      }
    }
    showLink(await api("invite", spec), spec.purpose);
  }
  catch (error) { $("#launch-message").textContent = error.message; }
  finally { submit.disabled = false; }
});
$("#copy-link").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("#launch-url").value);
    $("#launch-message").textContent = "Link copied.";
  } catch {
    $("#launch-url").select();
    $("#launch-message").textContent = "Copy the selected link from the field.";
  }
});
$("#login-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const input = $("#password");
  const button = event.target.querySelector("button");
  button.disabled = true;
  try {
    const login = await api("login", {password: input.value});
    token = login.token;
    sessionStorage.setItem(authKey, token);
    input.value = "";
    authed();
    refresh();
  } catch (error) {
    $("#login-message").textContent = error.message;
  } finally {
    button.disabled = false;
  }
});
$("#logout").addEventListener("click", async () => {
  try { await api("logout", {}); }
  catch { /* The local session is cleared even if the server is unreachable. */ }
  signedOut();
});
$("#export-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const name = $("#export-data").value;
  const format = $("#export-format").value;
  try {
    const prefix = ["sessions", "events", "operations", "payments", "ledger"].includes(name) ? "ussd-" : "";
    await download(`${name}.${format}`, `${prefix}${name}.${format}`);
  } catch (error) {
    $("#session-message").textContent = error.message;
  }
});
async function download(path, filename) {
  const url = URL.createObjectURL(await api(`export/${path}`));
  const link = document.createElement("a");
  link.download = filename;
  link.href = url;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
$("#download-bundle").addEventListener("click", async () => {
  try { await download("consolidated.zip", "ussd-research-exports.zip"); }
  catch (error) { $("#session-message").textContent = error.message; }
});
authed();
synchronizeForm();
if (token) refresh();
