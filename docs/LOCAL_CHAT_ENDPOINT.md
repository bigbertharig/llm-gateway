# Chat through a local inference endpoint

Gateway can use one explicitly configured OpenAI-compatible text endpoint on the Gateway host. This option uses the normal Chat picker and conversation history. You can use it with the standalone Gateway profile, or alongside Orchestration-managed inference. A local endpoint owns its own model process and resource limits. Gateway does not schedule, lease, or unload that process.

For one-click setup of a packaged starter, use the
[Models tab](MODEL_LIBRARY_HANDOFF.md). The instructions below connect an
existing server and model to Gateway.

Start a compatible server bound to loopback with an API key. It must report the configured model at `GET /v1/models` and accept text at `POST /v1/chat/completions`. Configure these variables in Gateway's protected service environment:

| Setting | Purpose |
| --- | --- |
| `GATEWAY_LOCAL_CHAT_URL` | Explicit loopback HTTP base, such as `http://127.0.0.1:18083`. Omit `/v1`. |
| `GATEWAY_LOCAL_CHAT_MODEL` | The exact model ID returned by the endpoint, including its alias if configured. |
| `GATEWAY_LOCAL_CHAT_LABEL` | Optional display label for the Chat picker. |
| `GATEWAY_LOCAL_CHAT_KEY_FILE` | Owner-readable file containing the endpoint's private bearer key. |

Restart Gateway, open Chat, select the local endpoint model, and send a short test message. Verify the reply and saved conversation. Text runs use the existing token and elapsed-time fields when the backend reports usage. File attachments, tools and Coding are outside this provider's current scope. The endpoint remains private, and the browser uses Gateway's existing ingress authentication.
