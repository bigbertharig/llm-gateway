from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
import build_orange_image as image
sys.path.pop(0)


def test_root_has_no_factory_login():
    assert image.lock_root("root:dummy:1:2:3\nother:!:4\n") == "root:!:1:2:3\nother:!:4\n"
    for bad in ("", "root:x:1\nroot:y:2\n"):
        with pytest.raises(ValueError):
            image.lock_root(bad)


@pytest.mark.parametrize("value", ["", "bad", "ssh-ed25519", "abc\ndef", "ssh-rsa dummy"])
def test_reject_malformed_controller_key(value):
    with pytest.raises(ValueError):
        image.public_key(value)


def test_builder_rejects_bad_source_and_keeps_existing_image(tmp_path):
    key = tmp_path / "test"
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key], check=True)
    pub = key.with_suffix(".pub")
    assert image.public_key(pub.read_text()).split() == pub.read_text().split()[:2]
    out = tmp_path / "candidate.img"
    base = tmp_path / "wrong.xz"
    base.write_bytes(image.lzma.compress(b"wrong"))
    with pytest.raises(ValueError, match="base image"):
        image.build(base, pub, out)
    assert not out.exists()
    out.write_bytes(b"existing")
    with pytest.raises(ValueError, match="fresh"):
        image.build(base, pub, out)
    assert out.read_bytes() == b"existing"


def test_stock_autologin_and_host_keys_removed():
    for kind in ("getty", "serial-getty"):
        assert f"/etc/systemd/system/{kind}@.service.d/override.conf" in image.DROP
    for key in ("rsa", "ecdsa", "ed25519"):
        assert f"/etc/ssh/ssh_host_{key}_key" in image.DROP
    assert "/root/.not_logged_in_yet" in image.DROP
    assert "AuthenticationMethods publickey" in image.SSH
    assert "PermitRootLogin no" in image.SSH
