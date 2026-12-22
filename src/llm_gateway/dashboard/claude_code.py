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


class ClaudeCodeBridge:
    def __init__(self, command: str | None = None):
        self.command = command or os.getenv("CLAUDE_CODE_COMMAND", "claude")
        self.login_process: asyncio.subprocess.Process | None = None
        self.login_lock = asyncio.Lock()
        self.account_lock = asyncio.Lock()
        self.account_cache: tuple[float, dict] | None = None
        self.usage_lock = asyncio.Lock()
        self.usage_cache: tuple[float, dict] | None = None

    async def _run(self, *args: str, cwd: Path | None = None, timeout: float = 900,
                   input_data: bytes | None = None, on_started=None, env=None) -> tuple[int, str, str]:
        if not shutil.which(self.command):
            raise ClaudeCodeError("Claude Code is not installed on the gateway host")
        try:
            process = await asyncio.create_subprocess_exec(
                self.command, *args, env=env, cwd=str(cwd) if cwd else None,
                stdin=asyncio.subprocess.PIPE if input_data is not None else None,
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
            try:
                if on_started:
                    await on_started(process.pid)
                stdout, stderr = await asyncio.wait_for(process.communicate(input_data), timeout)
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

    async def account(self) -> dict:
        async with self.account_lock:
            if self.account_cache is not None:
                age = monotonic() - self.account_cache[0]
                ttl = 60 if self.account_cache[1].get("connected") is True else 5
                if age < ttl:
                    return self.account_cache[1]
            result = await self._account()
            self.account_cache = monotonic(), result
            return result

    async def _account(self) -> dict:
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
                   additional_workspaces=(), on_started=None) -> dict:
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
        args = ["--print", "--output-format", "json"]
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
        args.extend([*session, "--", prompt])
        code, stdout, stderr = await self._run(
            *args, cwd=workspace, env=env, on_started=(lambda pid: on_started(session_id, pid)) if on_started else None)
        if code in (-9, -11, -6, 0xC0000005, 0xC0000409):
            raise ClaudeCodeExited("Claude Code exited unexpectedly")
        try:
            result = json.loads(stdout)
        except ValueError as exc:
            raise ClaudeCodeError((stderr.strip() or "Claude Code returned invalid output")[:300]) from exc
        if code != 0 or result.get("is_error") or result.get("subtype") not in (None, "success"):
            message = result.get("result") or stderr.strip() or "Claude Code turn failed"
            raise ClaudeCodeError(str(message)[:500])
        answer = result.get("result")
        if not isinstance(answer, str) or not answer.strip():
            raise ClaudeCodeError("Claude Code returned no user-facing answer")
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        return {"answer": answer.strip(), "session_id": result.get("session_id") or session_id,
                "usage": usage, "model": "Claude Code"}
