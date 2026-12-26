# LAN chat anchors

An operator can link several saved Codex chats between a desktop and a Linux Gateway.
Open a linked conversation or choose Refresh linked chat in its title to check that
conversation. If the peer has an unfinished turn, the conversation shows its
last saved request and public progress as a preview. Opening or refreshing the
preview leaves the peer turn and its retry schedule alone.
One SSH connection direction handles both directions of message flow.
The desktop keeps an idle outbound SSH connection for requests from the Linux
dashboard. No inbound desktop service is needed.

A laptop or phone can open the Linux Gateway over Tailscale while away from home.
The two Gateways must stay awake and connected on the approved LAN. The browser
does not carry the SSH connection. If a reply stalls past the request deadline,
the Linux worker exits and the desktop reconnects automatically. Refresh the
linked chat after reconnection to check again.

The anchor in the chat list and title shows the last successful check on hover.
A muted anchor means the link has not completed its first check. Click the anchor in a local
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
4. On the desktop put
   `{"host":"my-ssh-alias","address":"192.168.50.32","network":"192.168.50.0/24","links":["<link-id>","<another-link-id>"]}`
   in `anchor-peer.json` beside the main chat database. Replace example values.
   Include one ID per pair. Each pair syncs and forks independently. The original
   single `link` setting is also supported. The list takes precedence when both exist.
   Keep both configuration files private. Both endpoints must share an approved
   RFC 1918 IPv4 subnet with a prefix length of at least 24. Reserve each peer address.
   To allow more than one route, the desktop can use a paths list with up to four
   ordered host, address and network entries in anchor-peer.json. Keep links at the
   top level. All paths must resolve to the same peer and use verified SSH host keys.
   The Linux receiver can use a networks list with up to four approved subnets.
   A connection must have both endpoints in one approved subnet.

       {
         "links": ["<link-id>"],
         "paths": [
           {"host": "gateway-primary", "address": "192.168.50.32", "network": "192.168.50.0/24"},
           {"host": "gateway-secondary", "address": "192.168.60.32", "network": "192.168.60.0/24"}
         ]
       }

   Configure just the wired path when the peer's Wi-Fi is disabled. Gateway tries
   the next path after a connection failure. A peer response such as busy or forked
   still applies to the chat and does not trigger a path change.
5. Restart services after installing new code, once turns are idle. Check the
   title on each side. Removing the desktop peer config disables checks. Unlinking or
   detected divergence permanently retires that binding.

## What moves

Each comparison uses a SHA-256 fingerprint of ordered role, content and creation
time. Only the missing complete exchanges travel in a JSON packet over SSH.
The packet limit is 16 MiB. Larger transfers pause and require operator attention.
Text may itself contain sensitive data. Files, attachment bytes, tool logs, tokens,
thread IDs, workspaces, titles and model settings remain local. A receiver never
starts a turn automatically. After incoming messages, the next request starts
a fresh local Codex thread with a bounded tail of the transcript.

When a user sends on a linked conversation, the Gateway first checks that the saved
histories match and cancels any scheduled continuation on the other Gateway for that
conversation. The other Gateway confirms the cancellation before the new turn
starts. A run already claimed by the scheduler or a peer that cannot be reached
prevents the handoff. To pick up a paused turn, open the linked chat on the other
Gateway and send Continue. The new Codex turn gets a bounded checkpoint with
the original request, later guidance, user-visible progress and changed file
paths. Each Gateway keeps its native Codex session and workspace. The checkpoint
contains no private reasoning, tool outputs, diffs or attachment bytes. Reattach
any files the new Gateway needs. The checkpoint is saved with the new turn so
another handoff or automatic retry can reuse it.

The receiver checks the prefix again under a SQLite write lock. Incoming appends
wait for running or scheduled turns. A network failure leaves the binding intact.
A mismatch in the shared prefix retires the link on both ends, without merging
or overwriting either history. There is no distributed lock. Sending on both
machines before a check can intentionally produce a fork.

## Read-only peer previews

On the SSH initiating Gateway, add a `preview_roots` array to the existing
`anchor-peer.json` to share selected result directories from its Linux peer.
For example, use `"preview_roots": ["/srv/benchmarking/results"]`.
Omit the field to disable this feature. The peer needs Python 3 and no new service.

Every dashboard operator with workspace read access can preview known paths in
these roots, including from chats without anchors. Choose directories without
secrets. The roots are excluded from the local workspace selector. Only file
and image reads are supported. Hidden components, traversal and symlinks are
blocked. Opening a link reads it again over the configured LAN SSH connection.
The response uses no-store and the tab holds the preview in memory. No file
copy is added to chat history or the transfer inbox. The client can be remote
provided the initiating Gateway can still reach its peer on the configured LAN.
