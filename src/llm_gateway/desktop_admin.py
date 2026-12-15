"""Run the certificate-authenticated desktop dashboard on Windows loopback."""

import argparse
import os
from pathlib import Path
import ssl

import uvicorn

from .lan_dashboard import create_app
from .profile import configure, default_path, load_profile


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=default_path())
    parser.add_argument("--tls-dir", type=Path, required=True)
    parser.add_argument("--port", type=int, default=18443)
    args = parser.parse_args()
    try:
        settings = configure(load_profile(args.config.resolve()))
    except (OSError, ValueError, RuntimeError) as exc:
        parser.error(str(exc))

    os.environ["LAN_DASHBOARD_ALLOWED_HOSTS"] = f"localhost:{args.port}"
    app = create_app(upstream_url=f"http://127.0.0.1:{settings.port}", gateway_key=settings.api_keys[0])
    uvicorn.run(
        app, host="127.0.0.1", port=args.port, proxy_headers=False,
        ssl_certfile=str(args.tls_dir / "server.crt"), ssl_keyfile=str(args.tls_dir / "server.key"),
        ssl_ca_certs=str(args.tls_dir / "ca.crt"), ssl_cert_reqs=ssl.CERT_REQUIRED,
    )


if __name__ == "__main__":
    main()
