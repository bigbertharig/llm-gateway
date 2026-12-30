"""Host-side regression checks for the headless kit. No real credentials or disk required."""

import importlib.util
import ipaddress
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from starlette.testclient import TestClient


def load(name):
    file = Path(__file__).with_name(name + ".py")
    spec = importlib.util.spec_from_file_location(name, file)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class HeadlessTests(unittest.TestCase):
    def test_pending_login(self):
        import json
        helper = load("tailscale_login")
        url = "https://login.tailscale.com/a/test"
        with patch.object(helper.subprocess, "run") as command:
            info = {"BackendState": "NeedsLogin", "AuthURL": url}
            command.return_value.stdout = json.dumps(info)
            self.assertNotIn("login_url", helper.status())
            pending = helper.status(pending=True)
            self.assertTrue(pending["pending"])
            self.assertNotIn("login_url", pending)
            self.assertEqual(helper.status(pending=True, reveal=True)["login_url"], url)
            info["AuthURL"] = "https://example.org/a/test"
            command.return_value.stdout = json.dumps(info)
            self.assertNotIn("login_url", helper.status(pending=True, reveal=True))
            info.update(BackendState="Running", AuthURL=url)
            command.return_value.stdout = json.dumps(info)
            self.assertNotIn("login_url", helper.status(pending=True, reveal=True))

    def test_login_boundary(self):
        lan = load("lan")
        base = "http://192.168.1.55:18444"
        path = "/dashboard/api/tailscale"
        addr = ipaddress.IPv4Interface("192.168.1.55/24")
        with patch.object(lan, "interface", return_value=addr), patch.object(
            lan, "login_request", return_value={"message": "ok"}
        ) as helper, TestClient(lan.app, base_url=base, client=("192.168.1.9", 1234)) as c:
            payload = {"action": "login"}
            for origin in ("http://other.invalid", ""):
                self.assertEqual(c.post(path, json=payload, headers={"origin": origin}).status_code, 403)
            headers = {"origin": base}
            self.assertEqual(c.post(path, json={"action":"enable"}, headers=headers).status_code, 400)
            helper.assert_not_called()
            self.assertEqual(c.get(path).status_code, 200)
            helper.assert_awaited_once_with("status")
            response = c.post(path, json=payload, headers=headers)
            self.assertEqual(response.headers["cache-control"], "no-store")
            helper.assert_awaited_with("login")

    def test_login_link(self):
        import sys
        import subprocess
        helper = load("tailscale_login")
        # Windows select() does not accept pipes.
        if sys.platform == "win32":
            self.skipTest("Linux host helper")
        with subprocess.Popen([sys.executable, "-c", "print('  https://login.tailscale.com/a/test')"],
                              stdout=subprocess.PIPE) as p:
            self.assertEqual(helper.login_link(p.stdout), "https://login.tailscale.com/a/test")

    def test_wifi(self):
        wifi = load("wifi")
        country, data = wifi.profile("country=US\nssid=IEEE\npassword=password\n")
        self.assertEqual(country, "US")
        self.assertIn("ssid=73;69;69;69;", data)
        self.assertIn(
            "psk=f42c6fc52df0ebef9ebb4b90b38a5f902e83fe1b135a70e23aed762e9710a12e", data
        )
        self.assertNotIn("password", data)
        with self.assertRaises(ValueError):
            wifi.profile("country=US\nssid=IEEE\npassword=short\n")

    def test_no_stage_on_configured_pi(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            cmd = root / "cmdline.txt"
            cmd.write_text("console=tty1 rootwait")
            with self.assertRaises(ValueError):
                load("stage").stage(root, root)
            self.assertEqual(cmd.read_text(), "console=tty1 rootwait")

    def test_lan_boundaries(self):
        lan = load("lan")
        addr = ipaddress.IPv4Interface("192.168.1.55/24")
        with patch.object(lan, "interface", return_value=addr):
            for ip in ("192.168.1.9", "10.1.1.9"):
                with TestClient(
                    lan.app, base_url="http://192.168.1.55:18444", client=(ip, 2345)
                ) as client:
                    if ip.startswith("10."):
                        self.assertEqual(client.get("/health").status_code, 403)
                    else:
                        self.assertEqual(client.get("/v1/models").status_code, 404)
                        self.assertEqual(
                            client.get(
                                "/health", headers={"host": "example.org"}
                            ).status_code,
                            403,
                        )
                        self.assertEqual(
                            client.post(
                                "/dashboard/api/cloud/claude",
                                headers={"origin": "http://example.org"},
                            ).status_code,
                            403,
                        )


if __name__ == "__main__":
    unittest.main()
