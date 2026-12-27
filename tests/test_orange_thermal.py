"""Test the same controller installed in the image, including fault handoff."""
import json
from pathlib import Path
import importlib.util
import pytest
TOOLS=Path(__file__).resolve().parents[1]/"tools"
spec=importlib.util.spec_from_file_location("orange_thermal",TOOLS/"orange_thermal.py")
t=importlib.util.module_from_spec(spec)
spec.loader.exec_module(t)
CFG=t.load_policy(TOOLS/"orange_image/thermal-policy.json")

@pytest.mark.parametrize("temp,expected",[(65,"hold"),(70,"watch"),(73.29,"watch"),(75,"watch"),(80,"slow"),(85,"cutoff"),(-5,"invalid"),(float("nan"),"invalid")])
def test_policy(temp,expected):
    assert t.govern(temp,61,1368,4,None,None,CFG)[0]==expected

def test_ramp_and_hold():
    for low,high in zip(t.STEPS,t.STEPS[1:]):
        assert t.govern(60,60,low,4.99,0,None,CFG)[1]==low
        assert t.govern(60,60,low,5,0,None,CFG)[1]==high
    assert t.govern(70,60,1368,4,None,0,CFG)[1]==1008
    assert t.govern(70,60,1368,5,None,0,CFG)[1]==816
    assert t.govern(80,60,1368,5,None,0,CFG)[1]==648
    assert t.govern(65,85,1368,5,None,0,CFG)[1]==480

@pytest.mark.parametrize("key,bad",[("max_mhz",1500),("step_seconds",0),("recover_c",70),("cutoff_c",90),("watch_mhz",999)])
def test_reject_unsafe_config(tmp_path,key,bad):
    f=tmp_path/"test.json"
    f.write_text(json.dumps(dict(CFG,**{key:bad})))
    with pytest.raises(ValueError):t.load_policy(f)

def test_monitor_fault(monkeypatch):
    states=iter([dict(controller=1,fault_id=i) for i in (0,0,1)])
    monkeypatch.setattr(t,"status",lambda:next(states))
    read=t.monitor()
    read()
    with pytest.raises(RuntimeError):read()

def test_setup_paths():
    for name in ("build_orange_image.py","setup_orange_worker.py"):
        text=(TOOLS/name).read_text()
        for part in ("orange_thermal.py","thermal-policy.json","bertha-thermal.service"):
            assert part in text
    assert "bertha-thermal check" in (TOOLS/"orange_image/bertha-deps").read_text()
