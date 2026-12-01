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
function renderModels(d) {
  modelsData = d;
  const cols = d.key_tests || [];
  $("#models").innerHTML = `<table><tr>` +
    modelHeader("Model", "model") + modelHeader("Status", "status") +
    modelHeader("Placement", "placement") + modelHeader("Roles", "roles") +
    cols.map((c) => modelHeader(c, "test:" + c, true)).join("") +
    modelHeader("pipeline", "pipeline", true) + modelHeader("tok/s", "tok/s", true) +
    modelHeader("ctx", "ctx", true) + modelHeader("Source", "source") + `</tr>` +
    sortedModels(d.models).map((m) => `<tr><td><b>${esc(m.model)}</b>${m.profiles.length > 1 ? "<br>" + m.profiles.map((p) => `<span class="tag">${esc(p)}</span>`).join("") : ""}</td>
      <td>${esc(m.status)}</td><td>${esc(m.placement || "")}</td>
      <td>${m.roles.map((r) => `<span class="tag role">${esc(r)}</span>`).join("")}</td>` +
      cols.map((c) => { const s = m.scores[c]; return `<td class="score num">${s ? fmt(s.score, 2) + `<small>${s.run_class === "smoke" ? "S" : "V"}</small>` + (s.unreadable ? `<small class="unread" title="${s.unreadable} of ${s.n} answers unreadable">u${s.unreadable}</small>` : "") : "-"}</td>`; }).join("") +
      `<td class="score num">${m.pipeline == null ? "-" : fmt(m.pipeline, 2)}</td>
      <td class="num">${m.runtime ? fmt(m.runtime.decode_tps, 1) : "-"}</td><td class="num">${m.runtime ? esc(m.runtime.ctx || "") : "-"}</td>
      <td>${modelSourceLink(m)}</td></tr>`).join("") + "</table>";
  $("#models").querySelectorAll("[data-model-sort]").forEach((button) => button.onclick = () => {
    const column = button.dataset.modelSort;
    const numeric = column.startsWith("test:") || ["pipeline", "tok/s", "ctx"].includes(column);
    modelSort = {column, direction: modelSort.column === column ? -modelSort.direction : numeric ? -1 : 1};
    renderModels(modelsData);
  });
  const sel = $("#load-model"), cur = sel.value;
  sel.innerHTML = d.models.filter((m) => ["active", "candidate"].includes(m.status)).map((m) => `<option>${esc(m.model)}</option>`).join("");
  if (cur) sel.value = cur;
}
