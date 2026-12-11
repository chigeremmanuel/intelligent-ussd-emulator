const $ = (selector) => document.querySelector(selector);
const dictionaries = Object.fromEntries(await Promise.all(["en", "rw"].map(async (lang) =>
  [lang, await fetch(`/static/${lang}.json`).then((response) => response.json())])));
const live = location.pathname === "/live";
const launch = live ? "" : new URLSearchParams(location.hash.slice(1)).get("launch") || "";
document.body.classList.toggle("live-handset", live);
window.addEventListener("hashchange", () => location.reload());
const sessionKey = `luma.handset.${live ? "live" : launch || "practice"}`;
const device = localStorage.getItem("luma.device") || crypto.randomUUID();
localStorage.setItem("luma.device", device);

const digits = $("#digits");
const choice = $("#language");
const keys = [...document.querySelectorAll("[data-key]")];
let language = localStorage.getItem("luma.language") === "rw" ? "rw" : "en";
let languageLocked = false;
let state = null;
let dialId = null;
let errorKey = null;
let busy = false;
let timer;
let generation = 0;
let remainingAt = 0;
let acknowledging = null;
let renderedRevision = null;
let renderedId = null;
let firstPaintAt = null;
let correctionCount = 0;
let lengthBefore = 0;
let inviteUnavailable = false;
let studyTrial = null;
let feedbackBusy = false;
const feedbackForm = $("#study-feedback-form");
for (const select of feedbackForm.querySelectorAll("select")) {
  select.append(new Option("—", ""));
  for(let i=1;i<=5;i++) select.append(new Option(String(i),String(i)));
}
function showStudy(trial) {
  if (!trial) return;
  studyTrial=trial; $("#study-position").hidden=false;
  $("#study-position").textContent=t("trial_position",{position:trial.position});
  $("#task-recipient").textContent=trial.expected_recipient;
  $("#task-amount").textContent=Number(trial.expected_amount).toLocaleString("en")+" RWF";
}
async function sendFeedback(skip) {
  if (feedbackBusy || !state || state.phase!=="closed" || !studyTrial) return;
  feedbackBusy=true;
  for(const b of feedbackForm.querySelectorAll("button")) b.disabled=true;
  try {
    if(!state.feedback_submitted) await api(`/api/study/feedback/${state.id}`,skip?{skip:true}:{ease:Number(feedbackForm.elements.ease.value),pressure:Number(feedbackForm.elements.pressure.value),confidence:Number(feedbackForm.elements.confidence.value)});
    state.feedback_submitted=true;
    const entry=sessionStorage.getItem("luma.study.entry");
    if(!entry){$("#feedback-message").textContent=t("feedback_resume");return;}
    const progress=await api("/api/study/register",{entry});
    if(progress.complete){feedbackForm.hidden=true;$("#feedback-message").textContent=t("feedback_complete");return;}
    location.assign("/#"+new URLSearchParams({launch:progress.launch}));
  }catch(error){$("#feedback-message").textContent=error.message;}finally{feedbackBusy=false;for(const b of feedbackForm.querySelectorAll("button"))b.disabled=false;}
}
feedbackForm.addEventListener("submit",e=>{e.preventDefault();sendFeedback(false);});
$("#feedback-skip").addEventListener("click",()=>sendFeedback(true));

function t(key, data = {}) {
  return (dictionaries[language][key] || dictionaries[language].request_error)
    .replace(/\{(\w+)\}/g, (_, name) => data[name] ?? "");
}

function setText(node, value) {
  if (node.textContent !== value) node.textContent = value;
}

function localize() {
  document.documentElement.lang = language;
  choice.value = language;
  choice.setAttribute("aria-label", t("language"));
  $("#phone").setAttribute("aria-label", t("handset"));
  $("#keypad").setAttribute("aria-label", t("keypad"));
  $("#backspace").setAttribute("aria-label", t("backspace"));
  for (const element of document.querySelectorAll("[data-text]")) {
    const key = element.dataset.text;
    setText(element, t(live && ["heading", "description"].includes(key) ? `live_${key}` : key));
  }
}

async function api(path, body) {
  const headers = {"X-USSD-Device": device};
  if (body !== undefined) headers["Content-Type"] = "application/json";
  const response = await fetch(path, {
    method: body === undefined ? "GET" : "POST", headers,
    body: body === undefined ? undefined : JSON.stringify(body),
    signal: AbortSignal.timeout(5000),
  });
  const result = await response.json();
  if (!response.ok) throw Object.assign(new Error(result.error), {code: result.error});
  return result;
}

function render() {
  const phase = state?.phase || "dial";
  showStudy(state?.study_trial || studyTrial);
  $("#study-feedback").hidden=!(studyTrial && phase==="closed");
  if(studyTrial && state?.feedback_submitted && !feedbackBusy) $("#feedback-message").textContent=t("feedback_saved");
  const input = phase === "input" || phase === "ready";
  const editable = !busy && !inviteUnavailable && (phase === "dial" || phase === "input");
  const isPin = ["pin", "balance_pin", "history_pin"].includes(state?.screen);
  const inputType = isPin ? "password" : "text";
  if (digits.type !== inputType) digits.type = inputType;
  digits.inputMode = input ? "numeric" : "none";
  digits.disabled = !editable;
  $("#reply-form").hidden = !(phase === "dial" || input);
  setText($("#digits-label"), t(phase === "dial" ? "dial_input" : "reply_input"));
  choice.disabled = languageLocked || !!state || busy;
  for (const button of keys) {
    button.disabled = !editable || (input && /[*#]/.test(button.dataset.key));
  }
  $("#send").disabled = busy || inviteUnavailable || phase === "waiting" || phase === "ready" || (!!studyTrial && phase === "closed");
  $("#backspace").disabled = !editable;
  $("#end").disabled = busy || phase === "closed";
  setText($("#send-label"), t(phase === "dial" ? "call" : phase === "closed" ? "new_session" : "send"));
  setText($("#end-label"), t(phase === "dial" ? "clear" : "cancel"));
  let message;
  if (phase === "dial") {
    message = t(busy ? "waiting" : live ? "live_dial" : "dial_title");
  } else if (phase === "waiting") {
    message = t(state.processing ? "processing" : state.revision === 1 ? "waiting" : "wait_reply");
  } else if (state.screen === "payment") {
    message = t(state.payment.status, state.payment);
  } else if (state.screen === "history") {
    const lines = state.history.map((entry) => t("history_item", {...entry, status: t(`payment_state_${entry.status}`)}));
    message = lines.length ? [t("history"), ...lines].join("\n") : t("history_empty");
  } else {
    message = t(state.screen, state);
  }
  setText($("#screen-message"), message);
  setText($("#screen-notice"), errorKey ? t(errorKey) : state?.notice ? t(state.notice) : "");
  const tech = $("#technical");
  tech.hidden = !state?.countdown;
  if (state?.countdown) {
    const operation = t("operation", {operation: state.operation + 1});
    const value = state.phase === "input"
      ? t("remaining", {seconds: Math.max(0, Math.ceil((remainingAt - performance.now()) / 1000))})
      : state.outcome;
    setText(tech, value ? `${operation} · ${value}` : operation);
  }
}

function update(next) {
  const previousPhase = state?.phase;
  if (renderedRevision !== next.revision || renderedId !== next.id) {
    digits.value = "";
    renderedRevision = next.revision;
    renderedId = next.id;
    correctionCount = 0;
    lengthBefore = 0;
    firstPaintAt = null;
    acknowledging = null;
  }
  state = next;
  if (language !== next.language) {
    language = next.language;
    localize();
  }
  if (next.remaining_ms !== undefined) remainingAt = performance.now() + next.remaining_ms;
  sessionStorage.setItem(sessionKey, next.id);
  errorKey = null;
  render();
  if (next.phase === "input" && previousPhase !== "input") digits.focus({preventScroll: true});
  if (next.phase === "closed" && previousPhase !== "closed") (studyTrial ? $("#study-feedback-form select") : $("#send")).focus({preventScroll: true});
  schedule();
}

function schedule() {
  clearTimeout(timer);
  if (!state || busy) return;
  if (state.phase === "ready") {
    if (!document.hidden) acknowledge();
    return;
  }
  let interval;
  if (state.phase === "waiting") interval = 100;
  if (state.phase === "input") interval = Math.max(30, remainingAt - performance.now() + 25);
  if (state.phase === "closed" && state.payment_updates) interval = 500;
  if (interval !== undefined) timer = setTimeout(sync, interval);
}

async function sync() {
  if (!state || busy) return;
  const current = generation;
  try {
    const next = await api(`/api/session/${state.id}`);
    if (current === generation) update(next);
  } catch {
    if (current === generation) {
      errorKey = "request_error";
      render();
      timer = setTimeout(sync, 1000);
    }
  }
}

function acknowledge() {
  if (!state || state.phase !== "ready" || acknowledging === state.revision) return;
  const current = generation;
  acknowledging = state.revision;
  requestAnimationFrame(() => requestAnimationFrame(async () => {
    if (generation !== current) {
      acknowledging = null;
      schedule();
      return;
    }
    if (document.hidden) {
      acknowledging = null;
      return;
    }
    firstPaintAt ??= performance.now();
    const saved = await act("visible");
    if (!saved) {
      acknowledging = null;
      timer = setTimeout(schedule, 1000);
    }
  }));
}

async function act(kind, extra = {}) {
  if (busy) return false;
  busy = true;
  clearTimeout(timer);
  generation += 1;
  errorKey = null;
  render();
  try {
    const next = kind === "dial"
      ? await api(live ? "/api/live/dial" : "/api/dial", extra)
      : await api(`/api/session/${state.id}/${kind}`, {revision: state.revision, ...extra});
    busy = false;
    update(next);
    return true;
  } catch (error) {
    busy = false;
    errorKey = error.code === "wrong_code" || error.code === "invite_unavailable" ? error.code : "request_error";
    render();
    if (kind !== "visible" && state) timer = setTimeout(sync, 350);
    return false;
  }
}

function edit(text) {
  if (digits.disabled) return;
  const start = digits.selectionStart ?? digits.value.length;
  const end = digits.selectionEnd ?? start;
  if (text === null && start === end && start === 0) return;
  const from = text === null && start === end ? start - 1 : start;
  if (text !== null && digits.value.length + 1 - (end - start) > digits.maxLength) return;
  digits.setRangeText(text ?? "", from, end, "end");
  digits.dispatchEvent(new Event("input"));
}

function reset() {
  generation += 1;
  sessionStorage.removeItem(sessionKey);
  state = null;
  errorKey = null;
  digits.value = "";
  render();
  digits.focus({preventScroll: true});
}

async function submit() {
  if (busy || inviteUnavailable || (studyTrial && state?.phase === "closed")) return;
  if (!state) {
    dialId ||= crypto.randomUUID();
    if (await act("dial", {dial_id: dialId, code: digits.value.trim(), language, launch})) {
      dialId = null;
      if (launch) languageLocked = true;
    }
  } else if (state.phase === "input") {
    await act("reply", {
      value: digits.value,
      corrections: correctionCount,
      browser_ms: firstPaintAt === null ? null : Math.round(performance.now() - firstPaintAt),
    });
  } else if (state.phase === "closed") {
    reset();
  }
}

function cancel() {
  if (busy) return;
  if (!state) {
    digits.value = "";
    errorKey = null;
    render();
    digits.focus({preventScroll: true});
  } else if (state.phase !== "closed") {
    act("cancel");
  }
}

digits.addEventListener("input", (event) => {
  const before = digits.value;
  const filtered = before.replace(state ? /[^0-9]/g : /[^0-9*#]/g, "");
  if (before !== filtered) digits.value = filtered;
  if (event.inputType?.startsWith("delete") || filtered.length < lengthBefore) correctionCount += 1;
  lengthBefore = filtered.length;
});
$("#reply-form").addEventListener("submit", (event) => { event.preventDefault(); submit(); });
$("#send").addEventListener("click", submit);
$("#end").addEventListener("click", cancel);
$("#backspace").addEventListener("click", () => edit(null));
$("#keypad").addEventListener("pointerdown", (event) => { if (event.target.closest("[data-key]")) event.preventDefault(); });
for (const button of keys) button.addEventListener("click", () => edit(button.dataset.key));
choice.addEventListener("change", () => {
  language = choice.value;
  localStorage.setItem("luma.language", language);
  localize();
  render();
});
document.addEventListener("keydown", (event) => {
  if (event.altKey || event.ctrlKey || event.metaKey || event.target === choice || event.target.closest("#study-feedback")) return;
  if (event.key === "Escape") { event.preventDefault(); cancel(); }
  if (event.target === digits) return;
  if (/^[0-9*#]$/.test(event.key) && (!state || /^[0-9]$/.test(event.key))) edit(event.key);
  if (event.key === "Backspace") { event.preventDefault(); edit(null); }
  if (event.key === "Enter" && !event.target.closest("button")) submit();
});
document.addEventListener("visibilitychange", () => {
  if (document.hidden || !state || busy) return;
  if (state.phase === "ready") schedule();
  else sync();
});
setInterval(() => { if (state?.countdown) render(); }, 250);

if (launch) {
  try {
    const info = await api("/api/invite", {launch});
    showStudy(info.study_trial);
    if (info.language) {
      language = info.language;
      languageLocked = true;
    }
  } catch (error) {
    inviteUnavailable = error.code === "invite_unavailable" || error.code === "invalid_key";
    errorKey = inviteUnavailable ? "invite_unavailable" : "request_error";
  }
}
localize();
const remembered = sessionStorage.getItem(sessionKey) || studyTrial?.session_id;
if (remembered) {
  try { update(await api(`/api/session/${remembered}`)); }
  catch { sessionStorage.removeItem(sessionKey); render(); }
} else {
  render();
}
