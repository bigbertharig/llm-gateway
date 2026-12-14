# External repositories

This is the source trail for code the gateway operates or integrates with.
The [four-repo map](README.md#the-four-repos) covers our own projects.
Original integration review on 2026-11-15. See [current heads](#upstream-watch).

| Upstream | Role here | Current integration / source location |
|---|---|---|
| [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) | `llama-server` provides the inference routes behind the gateway | Rig runtime images and build pins are owned by [llm_orchestration](https://github.com/bigbertharig/llm_orchestration); check its external repo index before an upgrade. |
| [Niko1221/Strata](https://github.com/Niko1221/Strata) | Alternative managed inference backend for registered profiles | Rig release bundle `/data/bench-staging/strata-v0.2.10` is pinned at Control/engine 0.1.56. Pi source checkout `~/Strata` was at `baf16363` on 2026-11-15; source is newer than the deployed bundle. See [benchmarking's Strata evidence](https://github.com/bigbertharig/benchmarking/blob/master/STRATA_MEMORY_TEST_PLAN.md). |
| [openai/codex](https://github.com/openai/codex) | Dashboard Codex bridge and remote agent client behavior | Integration docs: [POWERFUL_GATEWAY_AND_LOCAL_AGENTS.md](docs/POWERFUL_GATEWAY_AND_LOCAL_AGENTS.md). The reference checkout and reviewed revision are tracked by [llm-harness](https://github.com/bigbertharig/llm-harness/blob/main/UPSTREAM.md). |

## Checking for updates

The source links above are the upstream projects. A local checkout or release
pin is a snapshot, not an automatic update. For a checkout, run
`git -C PATH status --short --branch`, then `git -C PATH fetch origin` and
`git -C PATH log --oneline HEAD..origin/BRANCH` (replace PATH and BRANCH from
the table or the checkout's `git branch -r`). Review release notes and changes
before changing a deployed binary, model recipe, or benchmark baseline. Record
the new source revision and the validation receipt here when adopting it.

## Integration review

The [desktop profile](docs/DESKTOP_ACCESS.md) depends on local settings.
Review Tailscale Serve behavior before mobile activation and retest denied
routes. For Orange Pi workers, review Armbian image and first-boot changes
against [the simulator](tools/orange_image/simulate.sh). Fabro informed
[workflow routing](docs/WORK_ORGANIZATION_DIRECTION.md). The other agent
and serving comparisons are design inputs. Update the imported local-agent
tool schema from Harness using `tools/sync_harness_tools.py`. Do not
overwrite it with an upstream agent's tool catalog.

## Upstream watch

Credit belongs to each linked project and its contributors. The table includes
design references as well as direct integrations. A head is an observation
of the default branch, independent of the revision reviewed, built or deployed.
Keep source notices and the license at the exact revision for copied work.
Track model and dataset terms separately. For design-only references, review
the relevant change before proposing local work. Never merge unrelated histories.

From a sibling Benchmarking checkout run
`python3 scripts/integration/upstream_watch.py` to compare all four repos,
or pass one checkout path. Use `--offline` for citation coverage and
`--refresh` to record new observations. Review the diff and record any
adoption with a pin, local changes and regression evidence before committing.
An unresolved lookup keeps the previous observation. Check moves or access
before changing its source. The UTC date is the last successful observation.

| Project and credit | Use or research topic | Observed default branch and revision | UTC date |
|---|---|---|---|
| [armbian/build](https://github.com/armbian/build) | Orange Pi base image tooling | [main a770acb44e2b](https://github.com/armbian/build/commit/a770acb44e2b404c4cf4c01f3272c9e1a2705fe0) | 2026-12-14 |
| [cariboulabs/cariboulite](https://github.com/cariboulabs/cariboulite) | Specialist node concept | [main b98ee083b726](https://github.com/cariboulabs/cariboulite/commit/b98ee083b7263a93d53a797430a7baf45cf6fded) | 2026-12-14 |
| [fabro-sh/fabro](https://github.com/fabro-sh/fabro) | Model routing by work type | [main 78bb2bf77d90](https://github.com/fabro-sh/fabro/commit/78bb2bf77d9044b1adf245d1b184d6efd28665a9) | 2026-12-14 |
| [ggml-org/llama.cpp](https://github.com/ggml-org/llama.cpp) | Inference runtime, Pi source 3376eb34e022 | [master 8d406b03ce1e](https://github.com/ggml-org/llama.cpp/commit/8d406b03ce1e887e2ddee934e00960143bfc9d69) | 2026-12-14 |
| [Minhaj401/localhostai](https://github.com/Minhaj401/localhostai) | Placement, pairing and mobile lifecycle | [main a3a6800ced73](https://github.com/Minhaj401/localhostai/commit/a3a6800ced73c02db0e95ce77497127985558faa) | 2026-12-14 |
| [mudler/LocalAI](https://github.com/mudler/LocalAI) | Local serving patterns | [master 6e1132349b5d](https://github.com/mudler/LocalAI/commit/6e1132349b5d92820a7f6b01ff08120377370e33) | 2026-12-14 |
| [Niko1221/Strata](https://github.com/Niko1221/Strata) | Runtime comparison, Pi source baf16363b440 | [main 68d642db54d4](https://github.com/Niko1221/Strata/commit/68d642db54d4e41054f74ff09d9d173dbcaa446d) | 2026-12-14 |
| [ollama/ollama](https://github.com/ollama/ollama) | Local API compatibility | [main 6c4c2f529968](https://github.com/ollama/ollama/commit/6c4c2f5299689ae20fda5a140368c459159185e8) | 2026-12-14 |
| [openai/codex](https://github.com/openai/codex) | Cloud parent and session bridge | [main 8b7448bd1489](https://github.com/openai/codex/commit/8b7448bd1489ccff187abb4d59a35809f9fd020d) | 2026-12-14 |
| [tailscale/tailscale](https://github.com/tailscale/tailscale) | Private access integration | [main d901013859d2](https://github.com/tailscale/tailscale/commit/d901013859d26af2d9c08e1e8622b35216499700) | 2026-12-14 |
