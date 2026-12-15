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
function modelBytes(bytes) {
  const gib = bytes / 1024 ** 3;
  return gib >= 1 ? gib.toFixed(2) + " GiB" : (bytes / 1024 ** 2).toFixed(0) + " MiB";
}

const rigModelSources = [
  ["minicpm5:2b", "openbmb/MiniCPM5-2B-GGUF", "8ad02b786ab81e33d465e1c80562640c55ab2877"],
  ["ministral-3:8b", "unsloth/Ministral-3-8B-Instruct-2512-GGUF", "3731507ec3e867db16d620f73e14d689125758f4"],
  ["phi-4:14b", "unsloth/phi-4-GGUF", "5110b7771e8166d5530e73346a15aea096a8cb99"],
  ["qwen4:35b-a3b", "ggml-org/Qwen4-35B-A3B-GGUF", "3491e7cd686ae33d406931faf76db98fc6cb9c06"],
  ["nemotron-3.5-bolt:74b-a9b", "unsloth/NVIDIA-Nemotron-3.5-Bolt-74B-A9B-GGUF", "34841e360524d421c564cc3ed247aa04a865473b"],
];

function modelRows(data) {
  const library = data.starter_library || {};
  const installed = new Set(library.installed || []);
  const models = new Map((data.models || []).map((model) => [model.model.toLowerCase(), model]));
  for (const starter of data.starters || []) {
    if (starter.legacy && !installed.has(starter.id) && library.job?.id !== starter.id) continue;
    const key = (starter.catalog_id || starter.model).toLowerCase();
    if (!models.has(key)) models.set(key, {
      model: starter.model, placement: "Gateway CPU", starter,
      source_url: "https://huggingface.co/" + starter.repository,
      install_url: "https://huggingface.co/" + starter.repository + "/resolve/" +
        starter.revision + "/" + encodeURIComponent(starter.gguf_file),
      status: library.active === starter.id ? "active" : installed.has(starter.id) ? "installed" : "install",
    });
  }
  for (const [model, repo, revision] of rigModelSources) {
    if (!models.has(model)) models.set(model, {
      model, status: "install", placement: "Orchestration",
      source_url: "https://huggingface.co/" + repo + "/tree/" + revision,
      install_url: "https://huggingface.co/" + repo + "/tree/" + revision,
    });
  }
  return [...models.values()];
}

function modelInstallLink(row) {
  if (!hfModelPageUrl(row.install_url)) return "—";
  const label = row.starter ? "Download GGUF from Hugging Face" : "Open publisher files for Orchestration setup";
  return `<a class="model-install" href="${esc(row.install_url)}" title="${esc(label)}" rel="noopener noreferrer" target="_blank">Install</a>`;
}

function modelStatus(row, library) {
  if (row.starter) {
    const id = row.starter.id, job = library.job;
    if (job?.id === id && !["error", "ready"].includes(job.state)) {
      const label = job.state === "downloading" && job.size
        ? "Downloading " + Math.floor(job.received / job.size * 100) + "%" : "Preparing runtime…";
      return `<span class="model-status" role="status">${esc(label)}</span>`;
    }
    const canActivate = library.runtime_available && library.installable_ids?.includes(id) && hasDashboardPermission("model-control");
    const busy = job && !["error", "ready"].includes(job.state);
    const action = (label) => `<button class="act model-install" type="button" data-starter-activate="${esc(id)}" ${busy ? "disabled" : ""}>${label}</button>`;
    const error = job?.id === id && job.state === "error"
      ? `<small class="model-row-note bad" role="status">${esc(job.message)}</small>` : "";
    if (row.status === "install") return (canActivate ? action("Install") : modelInstallLink(row)) + error;
    if (row.status === "installed" && canActivate)
      return '<span class="model-status">Installed</span> ' + action("Activate") + error;
  }
  if (row.status === "install") return modelInstallLink(row);
  const status = row.status || "unknown";
  return `<span class="model-status" data-status="${esc(status)}">${esc(status)}</span>`;
}

let starterPoll;
function renderModels(d) {
  modelsData = d;
  const models = d.models || [], library = d.starter_library || {}, state = d.connection?.state;
  $("#model-connection-title").textContent = state === "connected" ? "Orchestration connected"
    : library.active ? "Local model ready" : state === "configured" ? "Waiting for Orchestration" : "Models setup";
  const ready = state === "connected" || !!library.active;
  $("#model-connection-message").textContent = ready ? "" : "Install a Gateway CPU model below, or connect Orchestration to manage rig models.";
  const instructions = $("#model-install-instructions");
  instructions.hidden = ready;
  if (!instructions.dataset.initialized) {
    instructions.open = state !== "connected";
    instructions.dataset.initialized = "true";
  }
  $("#starter-runtime-help").hidden = ready || library.runtime_available || !hasDashboardPermission("model-control");
  const job = library.job;
  clearTimeout(starterPoll);
  if (job && !["error", "ready"].includes(job.state)) starterPoll = setTimeout(() => {
    if (tab === "models") api("models").then(renderModels).catch((error) => toast(error.message, "bad"));
  }, 2000);

  const cols = d.key_tests || [];
  const evidence = cols.length > 0;
  $("#model-evidence-legend").hidden = !evidence;
  const evidenceHead = !evidence ? "" :
    cols.map((c) => modelHeader(c, "test:" + c, true)).join("") + modelHeader("Pipeline", "pipeline", true) +
    modelHeader("tok/s", "tok/s", true) + modelHeader("Context", "ctx", true);
  const rows = sortedModels(modelRows(d));
  const table = $("#models");
  table.innerHTML = `<table class="models-table"><thead><tr>` +
    modelHeader("Model", "model") + modelHeader("Status", "status") + modelHeader("Placement", "placement") +
    modelHeader("Roles", "roles") + evidenceHead + modelHeader("Source", "source") + "</tr></thead><tbody>" +
    rows.map((m) => {
      const profiles = m.profiles || [];
      const note = m.starter ? m.starter.quantization + " · " + modelBytes(m.starter.approx_download_bytes)
        : profiles.length > 1 ? profiles.join(" · ") : "";
      const scores = evidence ? cols.map((key) => {
        const score = m.scores?.[key];
        return `<td class="score num">${score ? fmt(score.score, 2) +
          `<small>${score.run_class === "smoke" ? "S" : "V"}</small>` +
          (score.unreadable ? `<small class="unread" title="${esc(score.unreadable)} unreadable answers">u${esc(score.unreadable)}</small>` : "") : "—"}</td>`;
      }).join("") +
        `<td class="num">${m.pipeline == null ? "—" : fmt(m.pipeline, 2)}</td>
         <td class="num">${m.runtime?.decode_tps == null ? "—" : fmt(m.runtime.decode_tps, 1)}</td>
         <td class="num">${esc(m.runtime?.ctx || "—")}</td>` : "";
      return `<tr><th scope="row">${esc(m.model)}${note ? `<small class="model-row-note">${esc(note)}</small>` : ""}</th>
        <td>${modelStatus(m, library)}</td><td>${esc(m.placement || "—")}</td>
        <td>${(m.roles || []).map((role) => `<span class="tag role">${esc(role)}</span>`).join("") || "—"}</td>
        ${scores}<td>${modelSourceLink(m) || "—"}</td></tr>`;
    }).join("") + "</tbody></table>";
  table.querySelectorAll("[data-starter-activate]").forEach((button) => {
    button.onclick = async () => {
      button.disabled = true;
      try {
        const starter_library = await api("models/activate", {id: button.dataset.starterActivate});
        renderModels({...modelsData, starter_library});
      } catch (error) {
        toast(error.message, "bad");
        button.disabled = false;
      }
    };
  });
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
