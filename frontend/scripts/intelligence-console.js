const $ = (selector) => document.querySelector(selector);
const fmt = new Intl.NumberFormat("en", {maximumFractionDigits: 1});
const colors = ["#24694f", "#526f9e", "#aa583c"];
const stateNames = ["normal", "degraded", "severe"];
const charts = new Map();

function display(value) {
  if (value === null || value === undefined || value === "") return "—";
  return String(value).replaceAll("_", " ").replace(/^./, (letter) => letter.toUpperCase());
}

function node(tag, value, className) {
  const item = document.createElement(tag);
  if (value !== undefined) item.textContent = value;
  if (className) item.className = className;
  return item;
}

const num = (value) => value == null ? "—" : fmt.format(value);
const ms = (value) => value == null ? "—" : `${num(value)} ms`;
const pct = (value) => value == null ? "—" : `${num(value * 100)}%`;
const clock = (value) => value == null ? "—" : new Date(value).toISOString().slice(11, 23) + " UTC";

function table(id, headings, rows, empty) {
  const result = node("table");
  const header = node("thead");
  const top = node("tr");
  for (const heading of headings) {
    const cell = node("th", heading);
    cell.scope = "col";
    top.append(cell);
  }
  header.append(top);
  const body = node("tbody");
  for (const row of rows) {
    const record = node("tr");
    row.forEach((value) => record.append(node("td", value)));
    body.append(record);
  }
  if (!rows.length) {
    const row = node("tr");
    const blank = node("td", empty, "table-empty");
    blank.colSpan = headings.length;
    row.append(blank);
    body.append(row);
  }
  result.append(header, body);
  $(id).replaceChildren(result);
}

function dl(pairs) {
  const list = node("dl", undefined, "model-list");
  list.replaceChildren(...pairs.flatMap(([key, value]) => [node("dt", key), node("dd", value)]));
  return list;
}

function draw(canvas) {
  const chart = charts.get(canvas);
  if (!chart) return;
  const bounds = canvas.getBoundingClientRect();
  if (!bounds.width || !bounds.height) return;
  const width = bounds.width;
  const height = bounds.height;
  const scale = Math.min(devicePixelRatio, 2);
  canvas.width = Math.round(width * scale);
  canvas.height = Math.round(height * scale);
  const ctx = canvas.getContext("2d");
  ctx.scale(scale, scale);
  const points = chart.series.flat().filter(Number.isFinite);
  if (!points.length) {
    ctx.fillStyle = "#53645a";
    ctx.font = "13px system-ui";
    ctx.fillText("No observations for this measure.", 8, 35);
    return;
  }
  const left = 43;
  const base = height - 14;
  const usable = width - left - 9;
  const ceiling = chart.max || Math.max(1, Math.max(...points) * 1.12);
  const usableY = base - 13;
  const y = (value) => base - value / ceiling * usableY;
  ctx.font = "11px system-ui";
  ctx.textAlign = "right";
  for (const factor of [0, .5, 1]) {
    const level = ceiling * factor;
    ctx.strokeStyle = "#dae5dc";
    ctx.beginPath();
    ctx.moveTo(left, y(level));
    ctx.lineTo(width - 8, y(level));
    ctx.stroke();
    ctx.fillStyle = "#52645a";
    ctx.fillText(fmt.format(level), left - 6, y(level) + 3);
  }
  chart.series.forEach((series, index) => {
    const step = usable / (chart.bars ? series.length : Math.max(1, series.length - 1));
    ctx.strokeStyle = colors[index];
    ctx.fillStyle = colors[index];
    ctx.lineWidth = 2;
    ctx.beginPath();
    let connected = false;
    for (const [column, value] of series.entries()) {
      if (!Number.isFinite(value)) { connected = false; continue; }
      const x = left + step * column;
      if (chart.bars) {
        ctx.fillRect(x + 2, y(value), Math.max(2, step - 4), base - y(value));
      } else if (connected) {
        ctx.lineTo(x, y(value));
      } else {
        ctx.moveTo(x, y(value));
        connected = true;
      }
    }
    ctx.stroke();
    if (!chart.bars) {
      for (const [column, value] of series.entries()) {
        if (!Number.isFinite(value)) continue;
        ctx.beginPath();
        ctx.arc(left + step * column, y(value), series.length <= 30 ? 2.4 : 1.5, 0, Math.PI * 2);
        ctx.fill();
      }
    }
  });
}

function setChart(name, series, description, props = {}) {
  const canvas = document.querySelector(`[data-plot="${name}"]`);
  const chart = {series, ...props};
  charts.set(canvas, chart);
  canvas.parentElement.querySelector(".plot-description").textContent = description;
  canvas.setAttribute("aria-description", description);
  draw(canvas);
}

function plots(requests) {
  $("#network-charts").hidden = requests.length === 0;
  $("#plot-empty").hidden = requests.length > 0;
  const ordered = [...requests].reverse();
  const completed = ordered.filter((row) => row.result === "delivered");
  const established = completed.filter((row) => row.op === 0);
  const menu = completed.filter((row) => row.op !== 0);
  setChart("establish", [established.map((row) => row.actual_delay_ms)], `${established.length} delivered · milliseconds`);
  setChart("menu", [menu.map((row) => row.actual_delay_ms)], `${menu.length} delivered · milliseconds`);
  setChart("comparison", [ordered.map((row) => row.target_delay_ms),
    ordered.map((row) => row.result === "delivered" ? row.actual_delay_ms : null)],
  "Green target · blue completed actual · milliseconds");
  const actual = completed.map((row) => row.actual_delay_ms);
  const bucket = actual.length ? Math.max(50, Math.ceil(Math.max(...actual) / 500) * 50) : 1;
  const bins = actual.length ? Array(10).fill(0) : [];
  actual.forEach((value) => { bins[Math.min(9, Math.floor(value / bucket))] += 1; });
  setChart("distribution", [bins], `${actual.length} completed · bins of ${ms(bucket)}`, {bars: true});
  setChart("degradation", [completed.map((row) => row.infrastructure_degradation_score)],
    "Completed-response EWMA severity · 0 to 100", {max: 100});
  setChart("anomaly", [completed.map((row) => row.response_delay_anomaly_score)],
    "Operation reference severity · 0 to 100", {max: 100});
  const assessed = ordered.filter((row) => row.infrastructure_deadline_ms != null);
  setChart("misses", [assessed.map((row) => row.deadline_miss_expected),
    assessed.map((row) => row.actual_deadline_missed)],
  `Green expected · blue observed · ${assessed.filter((row) => row.actual_deadline_missed).length} observed misses`, {max: 1});
}

function scores(model) {
  const latest = model.requests[0];
  const completed = model.requests.find((row) => row.response_delay_anomaly_score != null);
  $("#score-anomaly").textContent = completed ? `${num(completed.response_delay_anomaly_score)} / 100` : "—";
  $("#score-anomaly-note").textContent = completed
    ? `${display(completed.severity)} · ${clock(completed.observed_at)}. Reference ${ms(completed.reference_latency_ms)}, target ${ms(completed.target_delay_ms)}, actual ${ms(completed.actual_delay_ms)}. Absolute deviation ${ms(completed.absolute_latency_deviation_ms)}, relative ${pct(completed.relative_latency_deviation)}. ${completed.explanation}`
    : "Waiting for a completed infrastructure response.";
  $("#score-risk").textContent = latest ? pct(latest.session_termination_risk) : "—";
  $("#score-risk-note").textContent = latest
    ? `Conditional per request · ${clock(latest.started_at)}. ${latest.risk_explanation} Assumed interruption ${pct(latest.interruption_probability)} · deadline ${ms(latest.infrastructure_deadline_ms)}.`
    : "Conditional per-request scenario risk.";
  $("#score-degradation").textContent = completed ? `${num(completed.infrastructure_degradation_score)} / 100` : "—";
  $("#score-degradation-note").textContent = completed
    ? `${display(completed.classification)} · ${clock(completed.observed_at)}. Network-wide EWMA ${num(completed.ewma_ratio)}× the provisional operation median. Heuristic severity.`
    : "Waiting for completed infrastructure responses.";
  const p = model.performance.all;
  $("#network-performance").replaceChildren(...[
    ["Delivered latency", `Mean ${ms(p.average_ms)} · median ${ms(p.median_ms)} · n=${p.latency_n}`],
    ["Distribution", `P90 ${ms(p.p90_ms)} · P95 ${ms(p.p95_ms)} · SD ${ms(p.population_sd_ms)} · ${p.abnormal_responses}/${p.latency_n} above alert threshold`],
    ["Network reliability", `${p.responses_delivered}/${p.reliability_denominator} delivered · ${p.interruption_count} interrupted · ${p.deadline_miss_count}/${p.deadline_assessed} deadline misses`],
    ["Establishment", `${model.performance.establishment.responses_delivered}/${model.performance.establishment.reliability_denominator} delivered`],
  ].map(([title, val]) => {
    const item = node("div");
    item.append(node("h3", title), node("p", val));
    return item;
  }));
}

function states(model, settings) {
  $("#network-states").replaceChildren(...stateNames.map((state) => {
    const current = model.environment?.state === state;
    const card = node("div", undefined, current ? "state-active" : "");
    const duration = model.state_duration_ms[state];
    card.append(node("strong", display(state)), node("span", duration == null ? "—" : `${num(duration / 1000)} s total`));
    return card;
  }));
  table("#state-matrix", ["From", ...stateNames.map(display)],
    settings ? settings.matrix.map((row, i) => [display(stateNames[i]), ...row.map(pct)]) : [], "No network selected.");
  table("#state-history", ["Time", "Previous", "State", "Cause"], model.network_state_history.map((row) =>
    [clock(row.at), display(row.previous_state), display(row.network_state), display(row.cause)]), "No transitions recorded.");
  const recovery = model.network_recovery;
  $("#recovery-summary").textContent = recovery
    ? `${recovery.recoveries} observed recoveries across ${recovery.transitions} state changes.` : "";
  $("#scenario-history").textContent = model.scenarios.length ? JSON.stringify(model.scenarios, null, 2) : "No scenario runs.";
}

function readiness(models) {
  $("#intelligence-model-status").textContent = models.status;
  const meta = models.active_metadata;
  const primary = $("#intelligence-model-data");
  if (meta) {
    primary.replaceChildren(dl([
      ["Source", meta.source], ["Schema", meta.schema_version], ["Provisional reference traces", meta.reference_sample_count],
      ["Independent validation", display(meta.independent_validation)],
      ["Stage 4A linkage", meta.matches_bundled_stage4 ? "Source checksum matches bundled export" : "External reference checksum"],
      ["Training evidence", "Synthetic only for classifiers"],
      ["Assumed parameters", "State transitions, congestion multipliers and interruption probabilities"],
      ["Missing artifacts", meta.missing_artifacts.join(", ") || "None in the checked set"],
    ]), node("p", `Profile SHA-256 ${meta.checksum}`, "checksum muted"),
    node("p", `Runtime SHA-256 ${meta.runtime_sha256}`, "checksum muted"));
  } else {
    primary.replaceChildren(node("p", "Load a valid Stage 4C JSON to enable intelligent scenarios."));
  }
  const evaluation = (meta?.evaluation || []).filter((item) => item.model !== "prevalence");
  table("#intelligence-evaluation", ["Task", "Test model", "ROC-AUC", "Synthetic n"],
    evaluation.map((row) => [display(row.task), display(row.model), Number(row.roc_auc).toFixed(3), row.n]),
    "No bundled test results are linked to the active profile.");
  const list = node("ul");
  for (const version of models.versions) {
    list.append(node("li", `${version.checksum} · ${version.source}`, "checksum"));
  }
  $("#intelligence-evaluation").append(list);
}

function security(model) {
  const live = model.security[0];
  const features = live ? JSON.parse(live.feature_availability) : {};
  $("#security-feature-data").replaceChildren(dl([
    ["Live inference", live ? display(live.status) : "Waiting for intelligent requests"],
    ["Radio signal flag", display(features.signal_strength_anomaly)],
    ["Unexpected USSD flag", display(features.unexpected_ussd_response)],
    ["Delay features", display(features.log_delay_over_1000)],
    ["Security events", model.security.length ? `${model.security.length} recent feature checks` : "No live feature checks"],
    ["Repeated termination model", "Exploratory diagnostics only"],
  ]));
  const latest = model.synthetic;
  const target = $("#synthetic-scores");
  if (latest) {
    const data = JSON.parse(latest.detail);
    const score = (key) => data.scores[key] == null ? "Unavailable" : Number(data.scores[key]).toFixed(3);
    target.replaceChildren(dl([
      ["Security co-occurrence", score("label")], ["Repeated terminations", score("multiple_session_terminations")],
      ["Fixture outcome", display(data.status)], ["Recorded", clock(latest.at)],
    ]), node("pre", JSON.stringify(data.contributions, null, 2), "ops-json"));
  } else {
    target.replaceChildren();
  }
}

export function setupIntelligence(api) {
  const option = $("#network-choice");
  const observer = new ResizeObserver((entries) => entries.forEach(({target}) => draw(target)));
  document.querySelectorAll("[data-plot]").forEach((canvas) => observer.observe(canvas));
  let generation = 0;
  let lastModel;
  let lastPlots;
  let lastOther;
  let lastNetworks;

  async function update() {
    const version = ++generation;
    try {
      const model = await api(`intelligence?environment=${encodeURIComponent(option.value)}`);
      if (version !== generation) return;
      const networkSignature = JSON.stringify(model.environments);
      if (networkSignature !== lastNetworks) {
        const selected = option.value;
        option.replaceChildren(new Option("Most recent", ""),
          ...model.environments.map((env) => new Option(`${env.name} · ${display(env.mode)} · ${env.id.slice(0, 6)}`, env.id)));
        if ([...option.options].some((item) => item.value === selected)) option.value = selected;
        lastNetworks = networkSignature;
      }
      const env = model.environment;
      const settings = env ? JSON.parse(env.configuration) : null;
      const condition = env ? settings.states[env.state] : null;
      $("#network-context").textContent = env
        ? `${display(env.state)} · ${settings.preset.replaceAll("_", " ")} · ${env.mode} · ${condition.multiplier}× latency · ${pct(condition.interruption_probability_per_request)} assumed interruption per request · ${model.active_sessions} active`
        : model.models.available ? "Start a Stage 4C handset session to populate this view." : "Stage 4C profile unavailable. Import a valid profile to enable scenarios.";
      scores(model);
      const modelSignature = JSON.stringify(model.models);
      if (modelSignature !== lastModel) {
        readiness(model.models);
        lastModel = modelSignature;
      }
      const plotSignature = JSON.stringify(model.requests);
      if (plotSignature !== lastPlots) {
        plots(model.requests);
        table("#ops-requests", ["UTC time", "Operation", "State", "Target", "Actual", "Result"], model.requests.slice(0, 24).map((row) =>
          [clock(row.started_at), display(row.operation), display(row.network_state), ms(row.target_delay_ms),
            ms(row.actual_delay_ms), display(row.result || "scheduled")]), "No intelligent requests recorded.");
        lastPlots = plotSignature;
      }
      const other = JSON.stringify([model.alerts, model.security, model.synthetic, model.termination_reasons]);
      if (other !== lastOther) {
        security(model);
        table("#ops-alerts", ["UTC time", "Alert", "Status", "Occurrences", "Resolved"],
          model.alerts.map((row) => [clock(row.last_seen_at), display(row.kind), display(row.status), row.occurrences, clock(row.resolved_at)]),
          "No infrastructure alerts.");
        $("#ops-terminations").textContent = model.termination_reasons.map((row) =>
          `${display(row.outcome)} (${row.count})`).join(" · ");
        lastOther = other;
      }
      states(model, settings);
    } catch (error) {
      if (version === generation) $("#network-context").textContent = error.message;
    }
  }

  option.addEventListener("change", update);
  $("#intelligence-import").addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = $("#intelligence-file").files[0];
    const message = $("#intelligence-import-message");
    const button = event.target.querySelector("button");
    button.disabled = true;
    try {
      if (file.size > 1_000_000) throw new Error("Select a JSON profile smaller than 1 MB.");
      const replacement = await api("intelligence/import", {profile_json: await file.text()});
      message.textContent = `Profile ${replacement.checksum.slice(0, 12)} activated for new invitations.`;
      await update();
    } catch (error) {
      message.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });
  $("#security-fixture").addEventListener("submit", async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const status = $("#security-message");
    try {
      await api("intelligence/synthetic", {source: "synthetic_fixture", delay_ms: Number(form.get("delay_ms")),
        signal: Number(form.get("signal")), unexpected: Number(form.get("unexpected"))});
      status.textContent = "Synthetic fixture recorded.";
      await update();
    } catch (error) {
      status.textContent = error.message;
    }
  });
  function clear() {
    generation += 1;
    lastModel = lastPlots = lastOther = lastNetworks = null;
    charts.clear();
    ["#network-performance", "#network-states", "#state-matrix", "#state-history", "#ops-requests",
      "#ops-alerts", "#ops-terminations", "#security-feature-data", "#synthetic-scores",
      "#intelligence-model-data", "#intelligence-evaluation", "#scenario-history", "#security-message",
      "#intelligence-import-message"].forEach((id) => $(id).replaceChildren());
    option.replaceChildren(new Option("Most recent", ""));
    $("#network-charts").hidden = true;
    $("#plot-empty").hidden = false;
  }
  return {update, clear};
}
