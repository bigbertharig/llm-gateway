// ---------------------------------------------------------------- benchmarks
function renderBenchmarks(d) {
  const models = d.models || [], tested = models.filter((m) => Object.keys(m.scores || {}).length);
  const characterized = models.filter((m) => m.runtime && Number.isFinite(m.runtime.decode_tps));
  const state = d.connection?.state || "unknown";
  $("#benchmark-summary").innerHTML =
    `<div class="rig-metric"><label>Evidence source</label><strong>${state === "connected" ? "Connected" : "Optional"}</strong><small>Orchestration snapshot</small></div>` +
    `<div class="rig-metric"><label>Models in catalog</label><strong>${models.length}</strong><small>published snapshot</small></div>` +
    `<div class="rig-metric"><label>With test results</label><strong>${tested.length}</strong><small>scored model entries</small></div>` +
    `<div class="rig-metric"><label>With speed data</label><strong>${characterized.length}</strong><small>decode characterization</small></div>`;
  $("#benchmark-connection").innerHTML = state === "connected" ?
    `<h2>Validated local snapshot</h2><p>${esc(d.connection?.message || "Orchestration is connected.")}</p>
      <p class="line">Benchmarking may publish newer measurements to Orchestration. Gateway reads only Orchestration's validated snapshot and never imports executable code from another checkout.</p>` :
    `<h2>Benchmark evidence is optional</h2><p>${esc(d.connection?.message || "No local runtime source is connected.")}</p>
      <ol><li>Gateway remains usable for cloud and configured local-endpoint chats.</li>
        <li>Connect Orchestration to show its local model inventory.</li>
        <li>Optionally publish Benchmarking evidence into Orchestration, then refresh this tab.</li></ol>`;
  const cols = d.key_tests || [];
  $("#benchmark-evidence").innerHTML = models.length ? `<table><tr><th>Model</th><th>Status</th><th>Test coverage</th><th class="num">Decode</th><th class="num">Context</th></tr>` +
    models.map((m) => `<tr><td>${esc(m.model)}</td><td>${esc(m.status)}</td><td>${cols.map((name) => {
      const score = m.scores?.[name]; return score ? `<span class="tag">${esc(name)} ${fmt(score.score, 2)} ${score.run_class === "smoke" ? "S" : "V"}</span>` : "";
    }).join("") || "-"}</td><td class="num">${m.runtime?.decode_tps == null ? "-" : fmt(m.runtime.decode_tps, 1) + " t/s"}</td>` +
    `<td class="num">${esc(m.runtime?.ctx || "-")}</td></tr>`).join("") + "</table>" :
    `<div class="empty-state"><h3>No published benchmark evidence yet</h3><p>${esc(d.error || "This does not block Gateway or model onboarding. Benchmarking is an optional evidence producer.")}</p></div>`;
}
