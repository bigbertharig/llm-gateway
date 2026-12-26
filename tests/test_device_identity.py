import json

import pytest

from llm_gateway.device_identity import (
    DeviceIdentityConflict,
    DeviceIdentityDirectory,
    DeviceIdentityError,
    compare_claims,
)


def test_stable_machine_with_multiple_gateway_and_capability_instances(tmp_path):
    path = tmp_path / "device.json"
    directory, first = DeviceIdentityDirectory.create(
        path, machine_label="Laptop", groups=("mobile", "home"), gateway_label="Laptop recipient")
    second = directory.add_gateway_instance("Testing profile")
    status = directory.add_capability("status", "Bounded status", provider_gateway_id=first)
    native = directory.add_capability("storage.fixture", "Synthetic share", provider_gateway_id=None)
    directory.bind("orchestration", "laptop-owner", "machine", directory.read()["machine"]["id"])
    directory.bind("fleet", "old-laptop-name", "capability", status)
    machine_id = directory.read()["machine"]["id"]
    directory.update_machine_metadata(label="Travel laptop", groups=("mobile",))
    document = directory.read()

    assert document["machine"] == {"id": machine_id, "label": "Travel laptop", "groups": ["mobile"]}
    assert set(document["gateway_instances"]) == {first, second}
    assert document["capability_instances"][status]["provider_gateway_id"] == first
    assert document["capability_instances"][native]["provider_gateway_id"] is None
    assert directory.claim(first) == DeviceIdentityDirectory(path).claim(first)
    if path.stat().st_mode & 0o777:
        assert path.stat().st_mode & 0o777 == 0o600


def test_external_bindings_are_idempotent_but_cannot_change_authority(tmp_path):
    directory, gateway = DeviceIdentityDirectory.create(
        tmp_path / "device.json", machine_label="Laptop", gateway_label="Recipient")
    directory.bind("fleet", "laptop", "gateway", gateway)
    directory.bind("fleet", "laptop", "gateway", gateway)
    with pytest.raises(DeviceIdentityConflict):
        directory.bind("fleet", "laptop", "machine", directory.read()["machine"]["id"])


def test_rotation_exposes_stale_cloned_credentials(tmp_path):
    directory, gateway = DeviceIdentityDirectory.create(
        tmp_path / "device.json", machine_label="Laptop", gateway_label="Recipient")
    cloned_claim = directory.claim(gateway)
    current = directory.rotate_gateway_credential(gateway)
    with pytest.raises(DeviceIdentityConflict, match="stale cloned"):
        compare_claims(current, cloned_claim)
    compare_claims(cloned_claim, current)


def test_claim_rejects_cross_machine_instance_reuse(tmp_path):
    first, gateway = DeviceIdentityDirectory.create(
        tmp_path / "first.json", machine_label="First", gateway_label="Recipient")
    known = first.claim(gateway)
    conflicting = {**known, "machine_id": "machine_" + "f" * 32}
    with pytest.raises(DeviceIdentityConflict, match="different machine"):
        compare_claims(known, conflicting)


@pytest.mark.parametrize("change", [
    lambda value: value.update(schema="future/9"),
    lambda value: value["machine"].update(id="hostname-is-not-an-identity"),
    lambda value: value["machine"].update(groups=["home", "home"]),
    lambda value: value["gateway_instances"].update(extra={}),
])
def test_malformed_identity_document_fails_closed(tmp_path, change):
    path = tmp_path / "device.json"
    directory, _ = DeviceIdentityDirectory.create(
        path, machine_label="Laptop", gateway_label="Recipient")
    value = directory.read()
    change(value)
    path.write_text(json.dumps(value))
    path.chmod(0o600)
    with pytest.raises(DeviceIdentityError):
        directory.read()


def test_broad_identity_file_permissions_are_rejected(tmp_path):
    path = tmp_path / "device.json"
    directory, _ = DeviceIdentityDirectory.create(
        path, machine_label="Laptop", gateway_label="Recipient")
    path.chmod(0o644)
    with pytest.raises(DeviceIdentityError, match="owner-private"):
        directory.read()
