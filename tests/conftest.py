import pytest

@pytest.fixture(autouse=True)
def cloud_state(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('CLOUD_SETTINGS_ROOT', str(tmp_path / 'cloud'))
    # The developer workstation may itself run the integrated services. Keep
    # tests deterministic while preserving the now-required node contract.
    monkeypatch.setenv('ORCHESTRATION_NODE_ID', 'local')
    monkeypatch.setenv('GATEWAY_RUNTIME_NODES', '{"local":"http://127.0.0.1"}')
