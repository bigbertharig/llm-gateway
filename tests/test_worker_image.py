import importlib.util
from pathlib import Path

import pytest


def load_tool(monkeypatch, name):
    tools = Path(__file__).parents[1] / "tools"
    monkeypatch.syspath_prepend(str(tools))
    spec = importlib.util.spec_from_file_location(name, tools / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def site(monkeypatch, tmp_path):
    import json
    tool = load_tool(monkeypatch, "setup_orange_worker")
    cfg = tmp_path/"site.json"
    cfg.write_text(json.dumps(dict(account="worker", export="share.example:/models",
                                  probe="tools/probe.py", image_host="SHA256:"+"a"*43)))
    return tool.load_site(cfg)


def test_setup_plan_is_repeatable(monkeypatch, site):
    t = load_tool(monkeypatch, "setup_orange_worker")
    assert t.plan("worker-18", "orangepiprime", t.IMAGE, "orangepiprime", 1000, 1000,
                  "SHA256:fresh", "", site) == {"rename": True, "add_mount": True}
    assert not any(t.plan("worker-18", "orangepiprime", t.IMAGE, "worker-18", 1000, 1000,
                          "SHA256:fresh", site["entry"], site).values())


@pytest.mark.parametrize("index,value", [
    (0,"controller-wifi"), (1,"raspberrypi"), (2,"old-image"), (3,"worker-11"),
    (4,0), (5,0), (6,None), (7,"other /media/worker/shared nfs defaults 0 0"),
])
def test_setup_refuses_unsafe_targets(monkeypatch, index, value, site):
    t = load_tool(monkeypatch, "setup_orange_worker")
    args = ["worker-18", "orangepiprime", t.IMAGE, "orangepiprime", 1000, 1000, "SHA256:fresh", ""]
    args[index] = site["image_host"] if value is None else value
    with pytest.raises(ValueError):
        t.plan(*args, site)


def test_inventory_detects_duplicate_ids_and_drift(monkeypatch):
    t = load_tool(monkeypatch, "audit_cpu_workers")
    a = dict(hostname="a", machine_id_sha256="1", host_fingerprint="same",
             worker_sha256="hash", shared=["nfs"], enabled=["ssh"], packages={"python":"1"})
    b = dict(a, hostname="b", packages={"python":"2", "extra":"1"})
    report = t.compare({"a":a,"b":b})["comparison"]
    for name in "ab":
        assert "duplicate_host_fingerprint" in report[name]["flags"]
        assert "duplicate_machine_id_sha256" in report[name]["flags"]
    assert report["b"]["package_changes"] == ["extra", "python"]


@pytest.mark.parametrize("uid,tty,remote,pin,allowed", [
    (0, True, False, None, True),
    (0, True, True, None, False),
    (0, True, True, "SHA256:different", False),
    (0, True, True, "SHA256:target", True),
    (0, False, True, "SHA256:target", False),
    (1000, True, True, "SHA256:target", False),
])
def test_interactive_setup_pin(monkeypatch, uid, tty, remote, pin, allowed):
    t = load_tool(monkeypatch, "setup_orange_worker")
    if allowed:
        t.validate_apply(uid, tty, remote, pin, "SHA256:target")
    else:
        with pytest.raises(ValueError):
            t.validate_apply(uid, tty, remote, pin, "SHA256:target")


@pytest.mark.parametrize("field,value", [
    ("account","root"), ("account","test;bad"), ("probe","../other"),
    ("export","x:/path bad"), ("image_host",""), ("passwordless_sudo","yes")])
def test_reject_bad_site(monkeypatch, tmp_path, site, field, value):
    import json
    tool = load_tool(monkeypatch, "setup_orange_worker")
    cfg = tmp_path/"site.json"
    cfg.write_text(json.dumps(dict(site, **{field:value})))
    with pytest.raises(ValueError):
        tool.load_site(cfg)


def test_render_separate_site(monkeypatch, site):
    import subprocess
    image = load_tool(monkeypatch, "build_orange_image")
    assert "AllowUsers worker" in image.render(image.SSH, site)
    for name in ("bertha-bootstrap", "bertha-deps"):
        body = image.render((image.FILES/name).read_text(), site)
        assert "@ACCOUNT@" not in body and "@PROBE@" not in body
        subprocess.run(["bash","-n"], input=body, text=True, check=True)
    assert "/media/worker/shared/tools/probe.py" in body
    assert "media-worker-shared.automount" in body
