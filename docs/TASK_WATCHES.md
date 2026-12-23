# Wake a Codex coding chat when a task ends

Gateway can start a fresh turn after the launching turn finishes. It saves
the watch in the main conversation database. The job must run independently
of the chat, for example as a managed rig run. Closing a browser is safe.

## Local processing on Windows

For a long authorized job, use the command supplied with the current coding
turn. From the working directory of the project, append the normal foreground
command after the separator. Use a private log outside the repository.

    & $python $watcher --root $chatRoot run --log $logPath TURN_ID UNIQUE_RUN_ID -- python -m my_pipeline

The CLI starts a hidden supervisor and returns a watch ID. End the chat turn.
The supervisor captures stdout and stderr to the log, waits for process exit
and records the outcome. Cancellation silences a watch and leaves work running.
A duplicate ID in the same conversation is refused. A reboot needs job recovery.
For a job that already detached, supervise its own receipt waiter instead.
Use --hours before TURN_ID for a custom deadline.

A producer can return one task-completion/1 object with status and exit_code.
Only the direct child's result can supply a warning or cancellation. An optional
TASK_COMPLETION_FILE is scoped to one job. TASK_COMPLETION_PARENT_PID names the
supervisor. A Windows virtual environment redirector can append .launcher-PID
to the filename, with PID equal to the redirector process ID. Use atomic writes.
The parent ignores extra fields, oversized messages, and conflicting exit codes.
Without a valid message it uses the actual exit status. No log or local receipt
is read into the model. To disable the Windows hint set GATEWAY_TASK_WATCHES=0.

## Restart behavior

A normal Gateway service restart leaves the detached local supervisor and
its child running. The supervisor writes the result to the chat database
even while the dashboard is offline. It retries a busy or locked database
up to three times after the first write attempt. Only the result write is
retried. A restarted dashboard reads pending watches from the same chat
root and delivers queued results when the conversation is idle. Starting
the notification turn claims the result in the same database transaction.
An interrupted notification turn uses normal chat recovery.

A host reboot, forced process-tree termination, prolonged database outage
or expired watch can leave the outcome unknown. Check the job log, active
workers and validated checkpoints before resuming with a new run ID.
The dashboard does not restart commands automatically. A running banner
indicates a recorded start with no result yet, not a live process probe.

## Optional status interface

Gateway runs without a producer. To enable managed tasks, configure
GATEWAY_TASK_SOCKETS as a JSON object mapping producer IDs to trusted local
Unix sockets. A producer owns its private data and answers a bounded query.
No producer checkout, storage mount, database, or Python package is required.
An operator can forward a remote Unix socket to the Gateway host over an
authenticated tunnel. Keep the socket private. The protocol has no network authentication.

Example deployment settings for an arbitrary producer:

    GATEWAY_TASK_SOCKETS='{"analysis":"/run/analysis/status.sock"}'

The wire contract is in contracts/task-status-v1.json. Each connection carries
one UTF-8 JSON request and one response, each a single line terminated by LF,
at most 1024 bytes including LF. Only the three public identifiers cross the
boundary with the schema, state, and item counts. No conversation ID, prompt,
file path, command, log text or receipt is sent. Replies must echo all IDs.
Unknown versions, extra fields, invalid counts and unavailable sockets leave
the watch pending until the next scan or deadline.

    {"schema":"task-status-request/1","producer":"analysis","group":"compare","task_id":"r1"}
    {"schema":"task-status/1","producer":"analysis","group":"compare","task_id":"r1","state":"completed","completed":4,"total":4}

## Register during the launching turn

Use the command supplied in the coding turn. From the Gateway checkout, with
CHAT_DATA_ROOT set to the service chat directory, the equivalent command is:

    watcher=src/llm_gateway/dashboard/task_watches.py
    python3 "$watcher" watch TURN_ID RUN_ID --producer benchmarking --group CAMPAIGN_NAME

Use a unique run ID for each attempt. Verify registration, report the launch
and end the turn. A completed task describes execution only. Scores and private
diagnostics remain with the producer. The old --submission and --campaign
flags were removed. Existing saved campaign watches migrate on startup.

## Pi deployment example

deploy/pi-task-status.conf is a site-specific systemd drop-in for pi-gateway.service.
The default installer does not apply it. On this Pi it maps the local socket and
masks both mounts of raw benchmark logs in the service namespace, exposing only
the submission workspace. This applies to service children as well. Adapt the
mounts to the host before installing. A remote deployment needs only the socket
mapping, with no shared folders. Restart the service after changing its settings.

## Other deterministic jobs

First register the job and pass the returned watch ID to an independent worker
on the Pi. Arrange both success and failure callbacks. Keep detailed output
in the job's own files. The callback accepts only a fixed outcome.

```sh
python3 "$watcher" watch TURN_ID JOB_NAME --hours 12
# Worker calls one of these when it exits.
python3 "$watcher" finish WATCH_ID completed
python3 "$watcher" finish WATCH_ID failed
```

If the worker fails to launch, cancel the watch or signal failure. A worker on
a different host needs a trusted Pi-side wrapper. No public callback is exposed.

## Inspect and cancel

```sh
python3 "$watcher" list
python3 "$watcher" cancel WATCH_ID
```

Cancellation stops a pending notification and leaves the underlying job alone.
The default deadline is 24 hours, configurable from 1 to 168 hours. A missing
or invalid result at the deadline produces an unknown-outcome notification.
Cancelling the original active turn cancels its watches.

## Failure investigation

A failed execution wakes one follow-up turn for diagnosis. The agent may
inspect the local command log and project code within the original scope.
Use the run ID as the log filename stem. No log contents, paths, commands
or private receipts are added to the alert. Remote producers supply only
the bounded summary. A warning, cancellation, timeout or failed quality
assessment on a completed run does not authorize automatic recovery.

The follow-up checks for active or partially completed work before acting.
Resume only after verifying a fix and confirming the original authorization
still applies. Use checkpoints and a fresh run ID. Stop on repeated causes
or missing permissions. The supervisor never resubmits a command itself.
Restart the chat service to load changes to notification instructions.

## Delivery

Gateway queries configured producers every 15 seconds in a background loop. A ready result
waits for local work and scheduled provider retries. Linked conversations require
a reachable peer and a clean handoff. An unfinished peer checkpoint defers
delivery. Resolve it on the peer, or cancel the watch if it is obsolete.
The browser can be closed. Both linked Gateways must remain reachable for handoff.

The database transaction that creates a delivery turn also marks the watch
dispatched. A duplicate callback or scan cannot insert another delivery turn.
A dispatched state means a turn was created. Provider availability and the usual
turn recovery rules govern the answer. The update is visible in chat history
and consumes model quota when processed. This does not send an OS notification.

Configured sockets enable the agent hint. Set GATEWAY_TASK_WATCHES=1 for callback-only use.
For an alternate chat directory pass --root before the CLI command. The scheduler
runs in Gateway's application lifespan. Test histories are excluded.

## Launch and register with one command

Set GATEWAY_TASK_LAUNCHERS to the path of an operator-managed JSON map of
producer IDs to argument arrays. deploy/pi-task-launchers.json is the Pi example.
The producer command receives GROUP and RUN_ID as its final two arguments.
On success it returns a task-status-request/1 JSON object matching the watch.
Only configure launchers for producers with a working status endpoint.

    python3 "$watcher" launch TURN_ID PRODUCER GROUP RUN_ID --config /etc/llm-gateway/task-launchers.json

The CLI reserves the watch before submission. A repeated registration cannot
launch the same ID twice in a conversation. After an ambiguous submission the
watch remains active. Verify the job with the producer before retrying. Cancel
a watch only after confirming the job was never submitted or is no longer needed.

## Scored completion

After a completed status, Gateway makes one optional task-result-request/1
query on the same socket. The result must match contracts/task-result-v1.json.
Only validated bounded scores and identifiers enter the wake-up message. A
missing or invalid result falls back to the execution summary. A missing
qualification decision stays unassessed. The previous score is optional.

## Background status in chat

The open coding chat displays active watches above the composer via the existing
agent refresh. Local jobs launched with run show elapsed minutes after process
launch. External callbacks and older watches show waiting for an update.
Ready results remain queued until delivery starts. Cancelling a watch removes
the indicator and does not terminate the worker. Elapsed time measures time
since launch, not worker health or completion percentage. No logs or commands
are sent to the browser by this indicator.

## Completion messages

For local PASS and WARN updates, review the named job log and authorized
non-private outputs for the actual result, counts, warning impact and next
step. State what is unverified if evidence is missing. The notification
contains no log content. Producer results remain limited to their supplied
summary. A warning does not itself authorize retries.
