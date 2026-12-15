// ---------------------------------------------------------------- models
let modelsData = null;
let modelSort = {column: null, direction: 1};
function hfModelPageUrl(sourceUrl) {
  if (!sourceUrl) return null;
  try {
    const url = new URL(sourceUrl);
    if (url.protocol !== "https:" || url.hostname !== "huggingface.co") return null;
    const parts = url.pathname.split("/").filter(Boolean);
    if (parts.length < 2) return null;
    return `https://huggingface.co/${parts[0]}/${parts[1]}`;
  } catch (_) {
    return null;
  }
}
function modelSourceLink(model) {
  const page = hfModelPageUrl(model.source_url);
  return page ? `<a href="${esc(page)}" rel="noopener" target="_blank">HF</a>` : "";
}
function modelSortValue(model, column) {
  if (column.startsWith("test:")) return model.scores?.[column.slice(5)]?.score ?? null;
  if (column === "pipeline") return model.pipeline;
  if (column === "tok/s") return model.runtime?.decode_tps ?? null;
  if (column === "ctx") return model.runtime?.ctx ?? null;
  if (column === "profiles") return (model.profiles || []).join(", ");
  if (column === "source") return model.source_url || null;
  return model[column] ?? null;
}
function modelHeader(label, column, numeric = false) {
  const selected = modelSort.column === column;
  const order = selected ? (modelSort.direction === 1 ? "ascending" : "descending") : "none";
  const arrow = selected ? (modelSort.direction === 1 ? "▲" : "▼") : "↕";
  return `<th${numeric ? ' class="num"' : ""} aria-sort="${order}">` +
    `<button type="button" class="sort-header" data-model-sort="${esc(column)}" aria-label="Sort by ${esc(label)}">` +
    `${esc(label)}<span aria-hidden="true">${arrow}</span></button></th>`;
}
function sortedModels(models) {
  if (!modelSort.column) return models;
  const {column, direction} = modelSort;
  return [...models].sort((a, b) => {
    const left = modelSortValue(a, column), right = modelSortValue(b, column);
    if (left == null || left === "") return right == null || right === "" ?
      String(a.model).localeCompare(String(b.model), undefined, {numeric: true}) : 1;
    if (right == null || right === "") return -1;
    const comparison = typeof left === "number" && typeof right === "number" ? left - right :
      String(left).localeCompare(String(right), undefined, {numeric: true, sensitivity: "base"});
    return comparison * direction || String(a.model).localeCompare(String(b.model), undefined, {numeric: true});
  });
}
function modelStatus(row) {
  const status = row.status || "unknown";
  return `<span class="model-status" data-status="${esc(status)}">${esc(status)}</span>`;
}

function renderModels(d) {
  modelsData = d;
  const models = d.models || [], state = d.connection?.state;
  const ready = state === "connected";
  $("#model-connection-title").textContent = ready ? "Orchestration connected"
    : state === "configured" ? "Waiting for Orchestration" : "Connect Orchestration";
  $("#model-connection-message").textContent = ready ? "" : d.connection?.message ||
    "Connect an Orchestration controller to install and run local models.";
  const instructions = $("#model-install-instructions");
  instructions.hidden = ready && models.length > 0;
  $("#model-library").hidden = !models.length;
  if (d.evidence_error) {
    $("#model-connection-message").textContent = d.evidence_error;
  } else if (d.source === "benchmarking_export") {
    const differs = d.runtime_source_sha256 && d.runtime_source_sha256 !== d.source_sha256;
    $("#model-connection-message").textContent = "Viewing Benchmarking evidence. " +
      (differs ? "Orchestration uses a different library revision." : ready ? "Orchestration controls runtime availability." : d.connection.message);
  } else if (ready && !models.length) {
    $("#model-connection-message").textContent = "Register a model in Orchestration to populate the library.";
  }

  const cols = d.key_tests || [];
  const evidence = cols.length > 0;
  $("#model-evidence-legend").hidden = !evidence;
  const evidenceHead = !evidence ? "" :
    cols.map((c) => modelHeader(c, "test:" + c, true)).join("") + modelHeader("Pipeline", "pipeline", true) +
    modelHeader("tok/s", "tok/s", true) + modelHeader("Context", "ctx", true);
  const rows = sortedModels(models);
  const table = $("#models");
  table.innerHTML = `<table class="models-table"><thead><tr>` +
    modelHeader("Model", "model") + modelHeader("Status", "status") + modelHeader("Placement", "placement") +
    modelHeader("Profiles", "profiles") + evidenceHead + modelHeader("Source", "source") + "</tr></thead><tbody>" +
    rows.map((m) => {
      const profiles = m.profiles || [];

      const scores = evidence ? cols.map((key) => {
        const score = m.scores?.[key];
        return `<td class="score num">${score ? fmt(score.score, 2) +
          `<small>${score.run_class === "smoke" ? "S" : "V"}</small>` +
          (score.unreadable ? `<small class="unread" title="${esc(score.unreadable)} unreadable answers">u${esc(score.unreadable)}</small>` : "") : "—"}</td>`;
      }).join("") +
        `<td class="num">${m.pipeline == null ? "—" : fmt(m.pipeline, 2)}</td>
         <td class="num">${m.runtime?.decode_tps == null ? "—" : fmt(m.runtime.decode_tps, 1)}</td>
         <td class="num">${esc(m.runtime?.ctx || "—")}</td>` : "";
      return `<tr><th scope="row">${esc(m.model)}</th>
        <td>${modelStatus(m)}</td><td>${esc(m.placement || "—")}</td>
        <td>${profiles.map((profile) => `<span class="tag">${esc(profile)}</span>`).join("") || "—"}</td>
        ${scores}<td>${modelSourceLink(m) || "—"}</td></tr>`;
    }).join("") + "</tbody></table>";
  table.querySelectorAll("[data-model-sort]").forEach((button) => button.onclick = () => {
    const column = button.dataset.modelSort;
    const numeric = column.startsWith("test:") || ["pipeline", "tok/s", "ctx"].includes(column);
    modelSort = {column, direction: modelSort.column === column ? -modelSort.direction : numeric ? -1 : 1};
    renderModels(modelsData);
  });
  const sel = $("#load-model"), cur = sel.value;
  sel.innerHTML = models.filter((m) => ["active", "candidate"].includes(m.status)).map((m) => `<option>${esc(m.model)}</option>`).join("");
  if (cur) sel.value = cur;
}
