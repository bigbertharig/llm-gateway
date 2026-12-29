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
