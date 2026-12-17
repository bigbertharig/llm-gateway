# LAN chat anchors

An operator can link several saved Codex chats between a desktop and a Linux Gateway.
The desktop checks every 15 seconds while Gateway runs. One SSH connection direction
handles both directions of message flow. No inbound desktop service is needed.

The anchor in the chat list and title shows the last successful check on hover.
A muted anchor means the check is overdue or pending. Click the anchor in a local
dashboard title to unlink. A fork leaves a broken link indicator. Local and remote
copies remain usable, including after deletion of the other copy.

## Pairing

Use trusted hosts and an existing SSH alias with a verified host key and noninteractive
key authentication. This uses the operator's SSH account and its existing privileges.
It does not grant the other Gateway a login. No dashboard token is exchanged.

1. Choose the source conversation and create an empty Codex conversation of the same
   mode on the other Gateway. Each keeps its own workspace and access settings.
2. Generate one random ID with `python -c "import uuid; print(uuid.uuid4().hex)"`.
   On each host, in its checkout, run
   `python src/llm_gateway/dashboard/anchors.py bind <path-to-conversations.sqlite3> <local-conversation-id> <link-id>`.
   Use the same link ID and the corresponding local conversation ID on each machine.
3. On the Linux responder with the checkout at `~/llm-gateway`, put
   `{"database":"/absolute/path/to/conversations.sqlite3","network":"192.168.50.0/24"}`
   in `~/.config/llm-gateway/anchor-receiver.json`.
4. On the polling machine put
   `{"host":"my-ssh-alias","address":"192.168.50.32","network":"192.168.50.0/24","links":["<link-id>","<another-link-id>"]}`
   in `anchor-peer.json` beside the main chat database. Replace example values.
   Include one ID per pair. Each pair syncs and forks independently. The original
   single `link` setting is also supported. The list takes precedence when both exist.
   Keep both configuration files private. Both endpoints must be in the configured
   RFC 1918 IPv4 subnet with a prefix length of at least 24. Reserve the peer address.
5. Restart services after installing new code, once turns are idle. Check the
   title on each side. Removing the polling config pauses checks. Unlinking or
   detected divergence permanently retires that binding.

## What moves

Each comparison uses a SHA-256 fingerprint of ordered role, content and creation
time. Only the missing complete exchanges travel in a JSON packet over SSH.
The packet limit is 16 MiB. Larger transfers pause and require operator attention.
Text may itself contain sensitive data. Files, attachment bytes, tool logs, tokens,
thread IDs, workspaces, titles and model settings remain local. A receiver never
starts a turn automatically. After incoming messages, the next request starts
a fresh local Codex thread with a bounded tail of the transcript.

The receiver checks the prefix again under a SQLite write lock. Incoming appends
wait for running or scheduled turns. A network failure leaves the binding intact.
A mismatch in the shared prefix retires the link on both ends, without merging
or overwriting either history. There is no distributed lock. Sending on both
machines before a check can intentionally produce a fork.
