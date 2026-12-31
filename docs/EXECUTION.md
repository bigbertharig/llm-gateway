# Gateway execution and Fleet chat

Settings → Execution applies to one installation. Pi Zero uses Prefer remote by default. Other machines use Local. The CLI and dashboard must share the same account and CLOUD_SETTINGS_ROOT. Chat, editing, status checks and packaging stay on the Gateway. The preference governs the named suite tool and workload CLI. Codex coding turns also receive guidance. Direct shell commands and independent tools have no operating system enforcement.

From a trusted Gateway checkout with Python 3.11 or newer, run

    python3 tools/run_test_suite.py placement_and_fleet_chat
    PYTHONPATH=src python3 -m llm_gateway.workload --status JOB_ID

For Prefer remote, an unavailable target stops submission with exit 3. Retry after fixing access, cancel, or explicitly approve one attempt with --allow-local-once. Remote only ignores that approval. Check status after any uncertain submission before retrying. A successful submission is asynchronous. Status exits 0 for success, 1 for failure and 2 for pending or unknown. Use a stable --job ID for idempotent manual requests. Automatic rig IDs check for matching active commands. Do not race two submissions.

## Worker requirements

Use the existing local Gateway API with the same RIGCTL_URL and RIGCTL_KEY as rigctl where required. Rig jobs require an integrated controller and a private GATEWAY_JOB_SHARE mounted at the same absolute path on both machines. The Pi default is /mnt/shared/gateways/pi0. Each other installation needs its own directory. Restrict directory access to the two service accounts. The source archive must be readable by the rig. Test and build inputs include the source, test, tool, documentation, contract and deployment directories and selected metadata, including untracked files there. Review those inputs first. Never include secrets in files, arguments or test output.

The rig needs Python with tarfile data filtering and a prepared ~/.cache/gateway-test-worker/venv with Gateway dependencies and pytest for @python. Tests use a per-job HOME, a limited PATH and disabled provider commands. These are trusted jobs with the rig account's filesystem access. The worker checks the archive digest before extraction. Test receipts include the final 4 KiB of output. Full output and build products remain in the job directory on the rig. Source archives, receipts and job directories persist until manually cleaned after review.

The workload CLI accepts tests, build, storage, download and benchmark followed by a command and its arguments. Put flags before the workload kind. For example

    PYTHONPATH=src python3 -m llm_gateway.workload storage df -h /mnt/shared

Only tests and builds transfer source. Other commands require installed tools and explicit worker paths. Use the existing managed benchmark campaign and its admission rules for GPU work. Do not use a bare GPU process. No credentials, build dependencies or download tokens are copied. For a registered CPU task use --cpu-kind KIND with one JSON payload in place of a command, and the same option for status. The Fleet scheduler owns admission and leases. No generic CPU shell or automatic source transfer to CPU workers is provided.

## Fleet chat

An integrated Gateway publishes Orchestration chat offers through its existing authenticated mobile surface. A cloud Gateway needs an online Fleet controller and a trusted Gateway peer on Tailscale with observe, model-control, create and continue permissions. Orchestration remains LAN-only. The peer rechecks the offer and capacity before inference. The originating Gateway stores the chat. Text history is sent to the selected peer and rig. A changed route requires a new conversation. Attachments, shared KV and tool calls are excluded. Chat discovery grants no access to the job API.
