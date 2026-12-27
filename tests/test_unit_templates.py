import json
from pathlib import Path
import runpy
import pytest

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
render = runpy.run_path(str(DEPLOY / "render_unit.py"))["render"]


def test_alternate_site():
    def example(name):
        return render((DEPLOY / name).read_text(), "tester", "staff", "/opt/tester", "/srv/data")
    unit = example("pi-gateway.service")
    assert "User=tester\nGroup=staff" in unit
    assert "RequiresMountsFor=/srv/data" in unit
    assert "ExecStart=/opt/tester/llm-gateway/" in unit
    assert "/opt/tester/benchmarking/" in json.loads(example("pi-task-launchers.json"))["benchmarking"][1]


@pytest.mark.parametrize("path", ["/", "relative", "/mnt/../etc", "/tmp/x\nUser=root", "/mnt/%u"])
def test_invalid_mount(path):
    with pytest.raises(ValueError):
        render("@SHARE@", "tester", "staff", "/opt/tester", path)
