// ---------------------------------------------------------------- benchmarks
function renderBenchmarks(d) {
  const models = d.models || [], tested = models.filter((m) => Object.keys(m.scores || {}).length);
  const characterized = models.filter((m) => m.runtime && Number.isFinite(m.runtime.decode_tps));
  $("#benchmark-summary").innerHTML =
    `<div class="rig-metric"><label>Models in catalog</label><strong>${models.length}</strong><small>published snapshot</small></div>` +
    `<div class="rig-metric"><label>With test results</label><strong>${tested.length}</strong><small>scored model entries</small></div>` +
    `<div class="rig-metric"><label>With speed data</label><strong>${characterized.length}</strong><small>decode characterization</small></div>`;
  const cols = d.key_tests || [];
  $("#benchmark-evidence").innerHTML = models.length ? `<table><tr><th>Model</th><th>Status</th><th>Test coverage</th><th class="num">Decode</th><th class="num">Context</th></tr>` +
    models.map((m) => `<tr><td>${esc(m.model)}</td><td>${esc(m.status)}</td><td>${cols.map((name) => {
      const score = m.scores?.[name]; return score ? `<span class="tag">${esc(name)} ${fmt(score.score, 2)} ${score.run_class === "smoke" ? "S" : "V"}</span>` : "";
    }).join("") || "-"}</td><td class="num">${m.runtime?.decode_tps == null ? "-" : fmt(m.runtime.decode_tps, 1) + " t/s"}</td>` +
    `<td class="num">${esc(m.runtime?.ctx || "-")}</td></tr>`).join("") + "</table>" :
    `<div class="line">${esc(d.error || "No published model evidence yet.")}</div>`;
}
