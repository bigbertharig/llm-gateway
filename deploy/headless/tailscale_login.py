"""One request per systemd socket connection. Never log account data or links."""
import json
import os
import re
import select
import subprocess
import sys
import time


def status(*, pending=False, reveal=False):
    result = subprocess.run(
        ["/usr/bin/tailscale", "status", "--json"],
        capture_output=True, timeout=6,
    )
    info = json.loads(result.stdout)
    state = info["BackendState"]
    if state == "NeedsLogin":
        if pending:
            url = info.get("AuthURL") or ""
            if reveal and re.fullmatch(r"https://login\.tailscale\.com/a/[a-zA-Z0-9_-]+", url):
                return dict(message="Finish signing in, then select Refresh.", login_url=url)
            return dict(message="Sign-in is waiting for you.", pending=True,
                        action="login", label="Show sign-in link")
        return dict(message="Sign in to Tailscale on this Pi.", action="login",
                    label="Log in to Tailscale")
    return dict(message={
        "Running": "Connected to Tailscale. Gateway access remains LAN only.",
        "NeedsMachineAuth": "Approve this Pi in the Tailscale admin console, then refresh.",
        "Stopped": "Tailscale is stopped. Check the Pi's network settings.",
    }.get(state, "Tailscale is starting. Refresh in a moment."))


def login_link(stream):
    end = time.monotonic() + 12
    data = b""
    while len(data) < 8192 and select.select([stream], [], [], max(0, end-time.monotonic()))[0]:
        chunk = os.read(stream.fileno(), 1024)
        if not chunk:
            break
        data += chunk
        match = re.search(rb"(?m)^\s*(https://login\.tailscale\.com/a/[a-zA-Z0-9_-]+)[ \t]*\r?\n", data)
        if match:
            return match[1].decode("ascii")
    raise ValueError("No sign-in link")


def reply(**data):
    print(json.dumps(data), flush=True)


def main():
    import fcntl
    action = sys.stdin.buffer.readline(16)
    if action not in (b"status\n", b"login\n"):
        return reply(error="Unsupported request")
    with open("/run/gateway-zero-login.lock", "a") as lock:
        try:
            mode = fcntl.LOCK_SH if action == b"status\n" else fcntl.LOCK_EX
            fcntl.flock(lock, mode | fcntl.LOCK_NB)
        except BlockingIOError:
            return reply(**status(pending=True, reveal=action == b"login\n"))
        if action == b"status\n":
            # A slow status check must not look like an active login to another tab.
            fcntl.flock(lock, fcntl.LOCK_UN)
            return reply(**status())
        # Only first enrollment. Never reauthenticate or change a signed-in node.
        state = status()
        if state.get("action") != "login":
            return reply(**state)
        with subprocess.Popen(
            ["/usr/bin/tailscale", "up", "--timeout=180s", "--shields-up",
             "--accept-dns=false", "--accept-routes=false"],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
        ) as proc:
            try:
                url = login_link(proc.stdout)
                reply(message="Open the link to sign in, then select Refresh.",
                      login_url=url)
            except Exception:
                proc.terminate()
                raise
            proc.wait()


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        reply(error="Check that Tailscale is installed and running on the Pi.")
