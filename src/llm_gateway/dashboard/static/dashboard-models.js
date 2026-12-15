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
  if (column === "roles") return (model.roles || []).join(", ");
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
function modelBytes(value) {
  const bytes = Number(value || 0);
  if (!Number.isFinite(bytes) || bytes <= 0) return "Unknown size";
  const units = ["B", "KiB", "MiB", "GiB", "TiB"];
  let amount = bytes, index = 0;
  while (amount >= 1024 && index < units.length - 1) { amount /= 1024; index++; }
  return `${amount.toFixed(index > 2 ? 2 : 1)} ${units[index]}`;
}
function starterSourceUrl(row) {
  return `https://huggingface.co/${row.repository}/tree/main`;
}
function starterDownloadUrl(row) {
  return `https://huggingface.co/${row.repository}/resolve/main/${encodeURIComponent(row.gguf_file)}`;
}
function starterCommand(row) {
  return `mkdir -p "/absolute/path/to/models" && curl --fail --location --continue-at - ` +
    `--output "/absolute/path/to/models/${row.gguf_file}" "${starterDownloadUrl(row)}"`;
}
function renderStarterModels(rows, installed) {
  const target = $("#model-starters");
  target.innerHTML = rows.map((row, index) => {
    const present = installed.some((model) => model.model === row.model);
    return `<article class="model-starter-card">
      <div class="model-starter-heading"><div><span class="tag role">${esc(row.id)}</span>
        <h3>${esc(row.model)}</h3></div><span class="tag ${present ? "good" : ""}">${present ? "Published" : "Suggested"}</span></div>
      <p>${esc(row.purpose)}</p>
      <dl><div><dt>File</dt><dd>${esc(row.gguf_file)}</dd></div>
        <div><dt>Quantization</dt><dd>${esc(row.quantization)}</dd></div>
        <div><dt>Approximate size</dt><dd>${modelBytes(row.approx_download_bytes)}</dd></div>
        <div><dt>Starting context</dt><dd>${Number(row.initial_context_tokens).toLocaleString()} tokens</dd></div></dl>
      <div class="model-card-actions"><a class="act-link" href="${esc(starterSourceUrl(row))}" target="_blank" rel="noopener noreferrer">Review publisher files</a>
        <button class="act" type="button" data-starter-copy="${index}">Copy resumable download command</button></div>
      <details><summary>Show command</summary><pre><code>${esc(starterCommand(row))}</code></pre></details>
    </article>`;
  }).join("");
  target.querySelectorAll("[data-starter-copy]").forEach((button) => button.onclick = async () => {
    const command = starterCommand(rows[Number(button.dataset.starterCopy)]);
    try { await navigator.clipboard.writeText(command); toast("Download command copied. Review its destination and source before running it.", "good"); }
    catch (_) { toast(command); }
  });
}
function renderModels(d) {
  modelsData = d;
  const models = d.models || [], starters = d.starters || [], state = d.connection?.state || "unknown";
  const published = models.filter((m) => ["active", "candidate"].includes(m.status)).length;
  $("#model-summary").innerHTML =
    `<div class="rig-metric"><label>Runtime connection</label><strong>${state === "connected" ? "Ready" : state === "configured" ? "Waiting" : "Optional"}</strong><small>${esc(d.connection?.node_id || "Gateway catalog")}</small></div>` +
    `<div class="rig-metric"><label>Published locally</label><strong>${models.length}</strong><small>${published} load candidates</small></div>` +
    `<div class="rig-metric"><label>Starter suggestions</label><strong>${starters.length}</strong><small>packaged with Gateway</small></div>`;
  $("#model-connection").innerHTML = `<h2>${state === "connected" ? "Orchestration connected" : state === "configured" ? "Orchestration configured" : "Standalone model onboarding"}</h2>
    <p>${esc(d.connection?.message || "Local runtime state is unavailable.")}</p>
    <p class="line">${state === "connected" ? "Files and runtime policy remain owned by the connected Orchestration node." :
      "You can review starter models now. Connect Orchestration when this Gateway should install, register, load or validate local models."}</p>`;
  renderStarterModels(starters, models);
  const cols = d.key_tests || [];
  $("#models").innerHTML = models.length ? `<table><tr>` +
    modelHeader("Model", "model") + modelHeader("Status", "status") +
    modelHeader("Placement", "placement") + modelHeader("Roles", "roles") +
    cols.map((c) => modelHeader(c, "test:" + c, true)).join("") +
    modelHeader("pipeline", "pipeline", true) + modelHeader("tok/s", "tok/s", true) +
    modelHeader("ctx", "ctx", true) + modelHeader("Source", "source") + `</tr>` +
    sortedModels(models).map((m) => `<tr><td><b>${esc(m.model)}</b>${m.profiles.length > 1 ? "<br>" + m.profiles.map((p) => `<span class="tag">${esc(p)}</span>`).join("") : ""}</td>
      <td>${esc(m.status)}</td><td>${esc(m.placement || "")}</td>
      <td>${m.roles.map((r) => `<span class="tag role">${esc(r)}</span>`).join("")}</td>` +
      cols.map((c) => { const s = m.scores[c]; return `<td class="score num">${s ? fmt(s.score, 2) + `<small>${s.run_class === "smoke" ? "S" : "V"}</small>` + (s.unreadable ? `<small class="unread" title="${s.unreadable} of ${s.n} answers unreadable">u${s.unreadable}</small>` : "") : "-"}</td>`; }).join("") +
      `<td class="score num">${m.pipeline == null ? "-" : fmt(m.pipeline, 2)}</td>
      <td class="num">${m.runtime ? fmt(m.runtime.decode_tps, 1) : "-"}</td><td class="num">${m.runtime ? esc(m.runtime.ctx || "") : "-"}</td>
      <td>${modelSourceLink(m)}</td></tr>`).join("") + "</table>" :
    `<div class="empty-state"><h3>No local models are published yet</h3><p>That is normal on a fresh Gateway or rig. Choose a starter above, finish Orchestration registration and acceptance, then refresh this tab.</p></div>`;
  $("#models").querySelectorAll("[data-model-sort]").forEach((button) => button.onclick = () => {
    const column = button.dataset.modelSort;
    const numeric = column.startsWith("test:") || ["pipeline", "tok/s", "ctx"].includes(column);
    modelSort = {column, direction: modelSort.column === column ? -modelSort.direction : numeric ? -1 : 1};
    renderModels(modelsData);
  });
  const sel = $("#load-model"), cur = sel.value;
  sel.innerHTML = models.filter((m) => ["active", "candidate"].includes(m.status)).map((m) => `<option>${esc(m.model)}</option>`).join("");
  if (cur) sel.value = cur;
}
