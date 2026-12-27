"""Print a Pi unit for the invoking service account without installing it."""
import grp
import os
from pathlib import Path
import pwd
import re
import sys


def render(template, user, group, home, share):
    for value in (user, group):
        if not re.fullmatch(r"[a-z_][a-z0-9_-]*", value):
            raise ValueError("Invalid service account")
    if user == "root" or group == "root":
        raise ValueError("Run as the unprivileged service account")
    for value in (home, share):
        if not re.fullmatch(r"/[A-Za-z0-9_./-]+", value) or ".." in Path(value).parts or Path(value) == Path("/"):
            raise ValueError("Expected a simple absolute directory")
    values = dict(ACCOUNT=user, GROUP=group, HOME=home, SHARE=share)
    return re.sub(r"@([A-Z_]+)@", lambda match: values[match[1]], template)


if __name__ == "__main__":
    account = pwd.getpwuid(os.getuid())
    unit = sys.argv[1]
    if unit not in {"pi-gateway.service", "pi-rig-tunnel.service", "pi-mobile-dashboard.service",
                    "pi-lan-dashboard-app.service", "pi-task-launchers.json", "pi-task-status.conf"}:
        sys.exit("Unknown template")
    template = Path(__file__).with_name(unit).read_text()
    print(render(template, account.pw_name, grp.getgrgid(account.pw_gid).gr_name,
                 account.pw_dir, os.getenv("GATEWAY_SHARED_ROOT") or f"/media/{account.pw_name}/shared"), end="")
