"""Claude Code subscription bridge for dashboard conversations."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import uuid
from datetime import datetime
from pathlib import Path
from time import monotonic

from . import dashboard_mcp_servers


class ClaudeCodeError(RuntimeError):
    pass


class ClaudeCodeExited(ClaudeCodeError):
    """The CLI died unexpectedly, distinct from a rejected request or a user stop."""


# CLI aliases track the latest release of each family, so the catalog never pins a stale ID.
EFFORTS = (("low", "Fastest replies"), ("medium", "Balanced"), ("high", "Thorough reasoning"),
           ("xhigh", "Extended reasoning"), ("max", "Maximum reasoning"))
MODELS = [
    {"model": model, "displayName": name, "isDefault": False, "defaultReasoningEffort": None,
     "supportedReasoningEfforts": [{"reasoningEffort": value, "description": text} for value, text in EFFORTS]}
    for model, name in (("opus", "Opus"), ("fable", "Fable"), ("sonnet", "Sonnet"), ("haiku", "Haiku"))
]


STREAM_LINE_LIMIT = 32 * 1024 * 1024  # One stream-json line can carry a whole tool result.
STREAM_TOTAL_LIMIT = 64 * 1024 * 1024
TURN_TIMEOUT = 4 * 3600  # Long agentic turns are normal now that progress is visible.


def _tool_detail(name: str, arguments) -> str:
    """Keep live activity useful without persisting private command arguments."""
    return name


def _result_text(content) -> str:
    """Tool output stays in the owning tool/session, not the dashboard activity log."""
    return ""


def progress_events(event: dict, started: dict) -> list[dict]:
    """Map one stream-json event to Codex-shaped activity items the dashboard already renders.

    started remembers each open tool call so its result can replace the "Working" row."""
    now = datetime.now().astimezone().isoformat(timespec="milliseconds")
    message = event.get("message") if isinstance(event.get("message"), dict) else {}
    blocks = message.get("content") if isinstance(message.get("content"), list) else []
    items = []
    for index, block in enumerate(blocks):
        if not isinstance(block, dict):
            continue
        kind = block.get("type")
        # Never persist or relay private model reasoning. Interim user-facing text,
        # tool identity and status are sufficient for live activity.
        if event.get("type") == "assistant" and kind == "text" and str(block.get("text", "")).strip():
            items.append({"method": "item/completed", "item": {
                "id": str(message.get("id", "")) + ":" + str(index), "type": "agentMessage",
                "text": block["text"].strip()}})
        elif event.get("type") == "assistant" and kind == "tool_use" and block.get("id"):
            name = str(block.get("name") or "Tool")
            parts = name.split("__")
            item = ({"id": block["id"], "type": "mcpToolCall", "server": parts[1], "tool": "__".join(parts[2:]),
                     "status": "running", "command": _tool_detail(parts[-1], block.get("input"))}
                    if len(parts) >= 3 and parts[0] == "mcp" else
                    {"id": block["id"], "type": "toolCall", "status": "running",
                     "command": _tool_detail(name, block.get("input"))})
            started[block["id"]] = item
            items.append({"method": "item/started", "item": item})
        elif event.get("type") == "user" and kind == "tool_result" and block.get("tool_use_id") in started:
            item = {**started.pop(block["tool_use_id"]), "status": "failed" if block.get("is_error") else "completed",
                    "output": _result_text(block.get("content"))}
            items.append({"method": "item/completed", "item": item})
    return [{**item, "source": "claude", "received_at": now} for item in items]


def model_settings_valid(model, effort) -> bool:
    if model is not None and not any(item["model"] == model for item in MODELS):
        return False
    return effort is None or effort in dict(EFFORTS)


def _cli_servers(access: str, surface: str, session_id: str) -> tuple[dict, list[str]]:
    """Only opt in to named user-level HTTPS servers authenticated by Claude itself."""
    if access not in ("local", "full") or surface not in ("local", "mobile"):
        return {}, []
    sessions = os.getenv("GATEWAY_CLAUDE_MCP_SESSIONS", "").split()
    if sessions and session_id not in sessions:
        return {}, []
    policy = os.getenv("GATEWAY_CLAUDE_MCP_" + surface.upper())
    if not policy:
        return {}, []
    try:
        grants = json.loads(policy)
        config = json.loads((Path.home() / ".claude.json").read_text(encoding="utf-8-sig"))
        entries = config.get("mcpServers", {})
    except (OSError, ValueError, AttributeError):
        return {}, []
    servers, tools = {}, []
    if not isinstance(grants, dict) or not isinstance(entries, dict):
        return servers, tools
    for name, names in grants.items():
        entry = entries.get(name)
        if (not re.fullmatch(r"[a-zA-Z0-9_-]+", name) or not isinstance(names, list)
                or not names or not all(isinstance(t, str) and re.fullmatch(r"[a-zA-Z0-9_-]+", t) for t in names)
                or not isinstance(entry, dict) or set(entry) != {"type", "url"}
                or entry["type"] != "http" or not isinstance(entry["url"], str)
                or not re.fullmatch(r"https://[a-zA-Z0-9.-]+(/[a-zA-Z0-9._/-]*)?", entry["url"])):
            continue
        servers[name] = entry
        tools.extend(f"mcp__{name}__{tool}" for tool in names)
    return servers, tools


class ClaudeTurnInput:
    """A single CLI process owns this input until its final result."""

    def __init__(self, turn_id):
        self.turn_id = turn_id
        self.lock = asyncio.Lock()
        self.writer = None
        self.waiting = []
        self.pending = set()
        self.idle_close = None
        self.closed = False

    def attach(self, writer):
        self.writer = writer
        for frame in self.waiting:
            writer.write(frame)
        self.waiting.clear()

    def send(self, text):
        if self.closed or (self.writer and self.writer.is_closing()):
            raise ClaudeCodeError("Claude Code has finished accepting guidance")
        uid = str(uuid.uuid4())
        frame = (json.dumps({"type": "user", "uuid": uid,
                             "message": {"role": "user", "content": text}}) + "\n").encode()
        if self.writer is None:
            self.waiting.append(frame)
        else:
            self.writer.write(frame)
        self.pending.add(uid)

    async def observe(self, event):
        if event.get("type") == "user" and event.get("isReplay"):
            self.pending.discard(event.get("uuid"))
        elif event.get("type") == "command_lifecycle" and event.get("state") == "started":
            self.pending.discard(event.get("command_uuid"))
        elif event.get("type") == "result":
            # An intermediate result can arrive before queued guidance starts.
            async with self.lock:
                if not self.pending or event.get("is_error"):
                    self.close()
                elif self.idle_close is None:
                    # Older CLIs may omit command acknowledgements. EOF drains their
                    # queued input instead of leaving the process waiting forever.
                    self.idle_close = asyncio.get_running_loop().call_later(10, self.close)
        if not self.pending and self.idle_close:
            self.idle_close.cancel()
            self.idle_close = None

    def close(self):
        if self.idle_close:
            self.idle_close.cancel()
            self.idle_close = None
        self.closed = True
        if self.writer:
            self.writer.close()


class ClaudeCodeBridge:
    def __init__(self, command: str | None = None):
        self.command = command or os.getenv("CLAUDE_CODE_COMMAND", "claude")
        self.login_process: asyncio.subprocess.Process | None = None
        self.login_lock = asyncio.Lock()
        self.account_lock = asyncio.Lock()
        from .fleet import lightweight_mode
        self.disconnected_ttl = 60 if lightweight_mode() else 5
        self.account_cache: tuple[float, dict] | None = None
        self.catalog_lock = asyncio.Lock()
        self.catalog_cache = None
        self.usage_lock = asyncio.Lock()
        self.usage_cache: tuple[float, dict] | None = None

    async def _run(self, *args: str, cwd: Path | None = None, timeout: float = 900,
                   input_data: bytes | None = None, on_started=None, env=None,
                   on_line=None, turn_input=None) -> tuple[int, str, str]:
        if not shutil.which(self.command):
            raise ClaudeCodeError("Claude Code is not installed on the gateway host")
        try:
            process = await asyncio.create_subprocess_exec(
                self.command, *args, env=env, cwd=str(cwd) if cwd else None,
                stdin=asyncio.subprocess.PIPE if input_data is not None else None,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, limit=STREAM_LINE_LIMIT)
            try:
                if on_started:
                    await on_started(process.pid)
                if on_line is None:
                    stdout, stderr = await asyncio.wait_for(process.communicate(input_data), timeout)
                else:
                    stdout, stderr = await asyncio.wait_for(
                        self._stream(process, input_data, on_line, turn_input), timeout)
            except BaseException:
                if process.returncode is None:
                    try:
                        process.kill()
                    except ProcessLookupError:
                        pass
                await process.wait()
                raise
        except asyncio.TimeoutError as exc:
            raise ClaudeCodeError("Claude Code timed out") from exc
        except OSError as exc:
            raise ClaudeCodeError("Claude Code could not start") from exc
        return process.returncode or 0, stdout.decode(errors="replace"), stderr.decode(errors="replace")

    @staticmethod
    async def _stream(process, input_data: bytes | None, on_line, turn_input=None) -> tuple[bytes, bytes]:
        """Hand each stdout line to on_line as it arrives; progress never fails the turn."""
        if input_data is not None:
            process.stdin.write(input_data)
            await process.stdin.drain()
            if turn_input is None:
                process.stdin.close()
            else:
                turn_input.attach(process.stdin)
        errors = asyncio.ensure_future(process.stderr.read())
        lines = []
        total = 0
        try:
            while line := await process.stdout.readline():
                total += len(line)
                if total > STREAM_TOTAL_LIMIT:
                    raise ClaudeCodeError("Claude Code exceeded the streamed output limit")
                lines.append(line)
                try:
                    await on_line(line.decode(errors="replace"))
                except Exception:
                    pass
            await process.wait()
            return b"".join(lines), await errors
        finally:
            if turn_input is not None:
                turn_input.close()
            errors.cancel()

    async def account(self) -> dict:
        async with self.account_lock:
            if self.account_cache is not None:
                age = monotonic() - self.account_cache[0]
                ttl = 60 if self.account_cache[1].get("connected") is True else self.disconnected_ttl
                if age < ttl:
                    return self.account_cache[1]
            result = await self._account()
            self.account_cache = monotonic(), result
            return result

    async def _account(self) -> dict:
        # File-only home installations can skip a large CLI startup on every
        # account refresh. Other credential stores still need the CLI probe.
        if (os.getenv("GATEWAY_CLAUDE_FILE_AUTH") == "1"
                and not any(os.getenv(k) for k in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY",
                                                  "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CONFIG_DIR",
                                                  "CLAUDE_SECURESTORAGE_CONFIG_DIR"))
                and not (Path.home() / ".claude" / ".credentials.json").exists()):
            return {"connected": False, "error": "Claude Code is not signed in"}
        try:
            code, stdout, stderr = await self._run("auth", "status", "--json", timeout=20)
            value = json.loads(stdout or "{}")
        except (ClaudeCodeError, ValueError):
            return {"connected": False, "error": "Claude Code account status is unavailable"}
        if code != 0:
            return {"connected": False, "error": (stderr.strip() or "Claude Code is not signed in")[:300]}
        connected = value.get("loggedIn") is True
        return {"connected": connected,
                "auth_method": value.get("authMethod") if connected else None,
                "email": value.get("email") if connected else None,
                "organization": value.get("orgName") if connected else None,
                "subscription": value.get("subscriptionType") if connected else None}

    async def model_catalog(self) -> list[dict]:
        """Resolve the allowed aliases without sending a prompt or starting a session."""
        async with self.catalog_lock:
            if self.catalog_cache and monotonic() < self.catalog_cache[0]:
                return self.catalog_cache[1]
            request = {"type": "control_request", "request_id": "catalog", "request": {"subtype": "initialize"}}
            models = MODELS
            try:
                code, stdout, _ = await self._run(
                    "--print", "--input-format", "stream-json", "--output-format", "stream-json",
                    "--verbose", "--safe-mode", "--restricted", "--no-session-persistence",
                    "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                    input_data=(json.dumps(request) + "\n").encode(), timeout=10)
                for line in stdout.splitlines() if not code else ():
                    try:
                        event = json.loads(line)
                    except ValueError:
                        continue
                    reply = event.get("response") if isinstance(event, dict) else None
                    if (not isinstance(reply, dict) or reply.get("request_id") != "catalog"
                            or reply.get("subtype") != "success"):
                        continue
                    data = reply.get("response")
                    rows = data.get("models") if isinstance(data, dict) else None
                    if not isinstance(rows, list):
                        continue
                    aliases = {r["value"]: r for r in rows if isinstance(r, dict) and isinstance(r.get("value"), str)}
                    default = aliases.get("default", {}).get("resolvedModel")
                    models = []
                    for item in MODELS:
                        row = aliases.get(item["model"], {})
                        name = row.get("displayName")
                        if not isinstance(name, str) or not name.strip() or len(name) > 80:
                            name = item["displayName"]
                        models.append({**item, "displayName": name,
                                       "isDefault": bool(default and row.get("resolvedModel") == default)})
                    break
            except ClaudeCodeError:
                pass
            self.catalog_cache = monotonic() + (30 if models is MODELS else 300), models
            return models

    async def subscription_limits(self) -> dict:
        """Read Claude Code's structured /usage reply without starting a model turn."""
        async with self.usage_lock:
            if self.usage_cache is not None and monotonic() - self.usage_cache[0] < 60:
                return self.usage_cache[1]
            result = await self._subscription_limits()
            self.usage_cache = monotonic(), result
            return result

    async def _subscription_limits(self) -> dict:
        unavailable = {"state": "unavailable", "windows": []}
        requests = (
            {"type": "control_request", "request_id": "init", "request": {"subtype": "initialize"}},
            {"type": "control_request", "request_id": "usage",
             "request": {"subtype": "get_usage", "skip_behaviors": True}},
        )
        payload = "".join(json.dumps(request) + "\n" for request in requests).encode()
        try:
            code, stdout, _ = await self._run(
                "--print", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--safe-mode", "--restricted", "--no-session-persistence",
                "--strict-mcp-config", "--mcp-config", '{"mcpServers":{}}',
                input_data=payload, timeout=15,
            )
        except ClaudeCodeError:
            return unavailable
        if code:
            return unavailable
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if not isinstance(event, dict) or event.get("type") != "control_response":
                continue
            response = event.get("response")
            if (not isinstance(response, dict) or response.get("request_id") != "usage"
                    or response.get("subtype") != "success"):
                continue
            result = response.get("response")
            usage = result.get("rate_limits") if isinstance(result, dict) else None
            rows = usage.get("limits") if isinstance(usage, dict) else None
            if not isinstance(rows, list):
                return unavailable
            windows = []
            for row in rows:
                if not isinstance(row, dict):
                    continue
                used = row.get("percent")
                kind = row.get("kind")
                if type(used) not in (int, float) or not 0 <= used <= 100 or not isinstance(kind, str):
                    continue
                label = {"session": "5-hour", "weekly_all": "Weekly"}.get(kind, "Weekly" if row.get("group") == "weekly" else "Usage")
                scope = row.get("scope")
                scoped_name = None
                if isinstance(scope, dict):
                    for item in (scope.get("model"), scope.get("surface")):
                        if isinstance(item, dict) and isinstance(item.get("display_name"), str):
                            scoped_name = item["display_name"].strip()[:80]
                            if scoped_name:
                                break
                reset = row.get("resets_at")
                try:
                    when = datetime.fromisoformat(reset.replace("Z", "+00:00"))
                    resets_at = int(when.timestamp()) if when.tzinfo is not None else None
                except (AttributeError, ValueError, OverflowError, OSError):
                    resets_at = None
                windows.append({"label": label + (" · " + scoped_name if scoped_name else ""),
                                "used_percent": used, "resets_at": resets_at})
            if windows:
                return {"state": "available", "windows": windows}
        return unavailable

    async def logout(self) -> None:
        await self.cancel_login()
        code, _stdout, stderr = await self._run("auth", "logout", timeout=30)
        if code != 0:
            raise ClaudeCodeError((stderr.strip() or "Claude Code sign-out failed")[:300])
        async with self.account_lock:
            self.account_cache = monotonic(), {"connected": False}
        async with self.usage_lock:
            self.usage_cache = None

    async def start_login(self) -> dict:
        async with self.login_lock:
            await self.cancel_login()
            if not shutil.which(self.command):
                raise ClaudeCodeError("Claude Code is not installed on the gateway host")
            env = {**os.environ, "BROWSER": "true"}
            try:
                self.login_process = await asyncio.create_subprocess_exec(
                    self.command, "auth", "login", "--claudeai", env=env,
                    stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT)
                deadline = asyncio.get_running_loop().time() + 30
                while asyncio.get_running_loop().time() < deadline:
                    line = await asyncio.wait_for(self.login_process.stdout.readline(), 10)
                    if not line:
                        break
                    match = re.search(r"https://[^\s]+", line.decode(errors="replace"))
                    if match and "/oauth/authorize" in match.group(0):
                        return {"verification_url": match.group(0)}
            except (OSError, asyncio.TimeoutError) as exc:
                await self.cancel_login()
                raise ClaudeCodeError("Claude Code sign-in could not start") from exc
            await self.cancel_login()
            raise ClaudeCodeError("Claude Code did not provide a sign-in URL")

    async def complete_login(self, code: str) -> dict:
        code = code.strip()
        if not code or "\n" in code or len(code) > 4096:
            raise ClaudeCodeError("Paste the one-time Claude authorization code")
        async with self.login_lock:
            process = self.login_process
            if process is None or process.returncode is not None:
                raise ClaudeCodeError("Start Claude Code sign-in again")
            try:
                stdout, _ = await asyncio.wait_for(process.communicate((code + "\n").encode()), 60)
            except asyncio.TimeoutError as exc:
                await self.cancel_login()
                raise ClaudeCodeError("Claude Code sign-in timed out") from exc
            finally:
                self.login_process = None
            if process.returncode != 0:
                raise ClaudeCodeError((stdout.decode(errors="replace").strip() or
                                       "Claude Code rejected the authorization code")[-500:])
            async with self.account_lock:
                self.account_cache = None
            async with self.usage_lock:
                self.usage_cache = None
            return await self.account()

    async def cancel_login(self) -> None:
        process, self.login_process = self.login_process, None
        if process and process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()

    async def close(self) -> None:
        await self.cancel_login()

    async def turn(self, session_id: str | None, prompt: str, *, workspace: Path,
                   mode: str = "chat", surface: str = "local", access: str = "local",
                   additional_workspaces=(), on_started=None, model: str | None = None,
                   effort: str | None = None, images=(), on_progress=None, turn_input=None) -> dict:
        if not model_settings_valid(model, effort):
            raise ClaudeCodeError("Invalid Claude model or effort")
        existing_session = bool(session_id)
        session_id = session_id or str(uuid.uuid4())
        session = ["--resume", session_id] if existing_session else ["--session-id", session_id]
        gateway_config = dashboard_mcp_servers.cloud_config(
            workspace if mode == "coding" else None, cloud_route="cloud/claude-code", mode=mode, surface=surface)
        servers, allowed = {}, []
        for name, value in gateway_config.get("mcp_servers", {}).items():
            servers[name] = {"type": "stdio", "command": value["command"], "args": value["args"]}
            allowed.extend("mcp__" + name + "__" + tool for tool in value.get("enabled_tools", []))
        if access not in ("workspace", "local", "full") or surface not in ("local", "mobile"):
            raise ClaudeCodeError("Invalid Claude access level or dashboard surface")
        native = access != "workspace" and os.getenv("GATEWAY_CLAUDE_NATIVE") == "1"
        personal, grants = ({}, []) if native else _cli_servers(access, surface, session_id)
        # stream-json reports thinking, tool calls and results as they happen, then the result.
        args = ["--print", "--output-format", "stream-json", "--verbose"]
        env = None
        if personal or native:
            if servers.keys() & personal.keys():
                raise ClaudeCodeError("Claude MCP server name conflicts with a Gateway server")
            # Keep Gateway's project/session directory. Only the turn uses the native
            # credential store, never Gateway login/logout or background checks.
            env = {**os.environ, "CLAUDE_SECURESTORAGE_CONFIG_DIR": str(Path.home() / ".claude")}
            if not native:
                env.update(CLAUDE_CODE_DISABLE_AUTO_MEMORY="1", CLAUDE_CODE_DISABLE_CLAUDE_MDS="1")
            code, raw, _ = await self._run("auth", "status", "--json", env=env, timeout=20)
            try:
                cli_account = json.loads(raw)
            except ValueError:
                cli_account = None
            account = await self._account()
            if (code or not isinstance(cli_account, dict) or cli_account.get("loggedIn") is not True
                    or not cli_account.get("email") or cli_account["email"] != account.get("email")
                    or cli_account.get("orgName") != account.get("organization")):
                raise ClaudeCodeError("Sign in to the same Claude account in Gateway and the desktop CLI")
            servers.update(personal)
            allowed.extend(grants)
        # --safe-mode silently drops even explicit --mcp-config entries.
        if native:
            if access == "local":
                args.extend(["--setting-sources", "", "--settings", '{"disableAllHooks":true}'])
        elif personal:
            args.extend(["--setting-sources", "", "--disable-slash-commands", "--settings",
                         json.dumps({"disableAllHooks": True, "claudeMdExcludes": ["**/*"]})])
        else:
            args.append("--safe-mode")
        if not native and access != "full":
            args.append("--restricted")
        if access == "local":
            roots = []
            selected = workspace.resolve()
            for value in additional_workspaces:
                path = Path(value).resolve()
                if path != selected and path.is_dir() and str(path) not in roots:
                    roots.append(str(path))
            if roots:
                args.extend(["--add-dir", *roots])
        permission = "bypassPermissions" if native else ("dontAsk" if personal else "auto")
        args.extend(["--permission-mode", permission, "--permission-prompts", "none"])
        if not native or access != "full":
            args.append("--strict-mcp-config")
        args.extend(["--mcp-config", json.dumps({"mcpServers": servers})])
        # Pass the path, never inline credentials from the CLI's user-level servers.
        cli_config = Path.home() / ".claude.json"
        if native and cli_config.is_file():
            args.append(str(cli_config))
        if allowed:
            args.extend(["--allowedTools", ",".join(allowed)])
        if model:
            args.extend(["--model", model])
        if effort:
            args.extend(["--effort", effort])
        payload = None
        if images or turn_input is not None:
            if turn_input is not None:
                args.append("--replay-user-messages")
            # The initial request must precede guidance queued during startup.
            args.extend(["--input-format", "stream-json", *session])
            content = [{"type": "image", "source": {"type": "base64", "media_type": image["type"],
                                                    "data": image["data_url"].split(",", 1)[1]}}
                       for image in images]
            content.append({"type": "text", "text": prompt})
            payload = (json.dumps({"type": "user", "message": {"role": "user", "content": content}}) + "\n").encode()
        else:
            args.extend([*session, "--", prompt])
        open_tools = {}

        async def follow(line: str) -> None:
            event = json.loads(line) if line.lstrip().startswith("{") else None
            if turn_input is not None and isinstance(event, dict):
                await turn_input.observe(event)
            if not on_progress:
                return
            for item in progress_events(event, open_tools) if isinstance(event, dict) else ():
                await on_progress(item)

        code, stdout, stderr = await self._run(
            *args, cwd=workspace, env=env, input_data=payload, timeout=TURN_TIMEOUT, on_line=follow, turn_input=turn_input,
            on_started=(lambda pid: on_started(session_id, pid)) if on_started else None)
        if code in (-9, -11, -6, 0xC0000005, 0xC0000409):
            raise ClaudeCodeExited("Claude Code exited unexpectedly")
        events = []
        for line in stdout.splitlines():
            try:
                event = json.loads(line)
            except ValueError:
                continue
            if isinstance(event, dict):
                events.append(event)
        result = next((event for event in reversed(events) if event.get("type") == "result"),
                      events[-1] if events else None)
        if result is None:
            raise ClaudeCodeError((stderr.strip() or "Claude Code returned invalid output")[:300])
        if code != 0 or result.get("is_error") or result.get("subtype") not in (None, "success"):
            message = result.get("result") or stderr.strip() or "Claude Code turn failed"
            raise ClaudeCodeError(str(message)[:500])
        answer = result.get("result")
        if not isinstance(answer, str) or not answer.strip():
            raise ClaudeCodeError("Claude Code returned no user-facing answer")
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        return {"answer": answer.strip(), "session_id": result.get("session_id") or session_id,
                "usage": usage, "model": "Claude Code"}
