import pytest

from llm_gateway.recipient_registry import RecipientRegistry, RecipientRegistryError


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


def descriptor(instance="gateway_" + "2" * 32, machine="machine_" + "1" * 32,
               label="Travel laptop", generation=1):
    identity = {"schema": "gateway-device-claim/1", "machine_id": machine,
                "gateway_instance_id": instance,
                "credential_id": "credential_" + "5" * 32,
                "credential_generation": generation}
    return {"schema": "gateway-recipient-descriptor/1", "identity": identity,
            "label": label, "role": "recipient",
            "capabilities": ["status"]}


def enroll(registry, value=None):
    invitation = registry.invite()
    return registry.enroll(invitation["pairing_id"], invitation["code"], value or descriptor())


def test_one_time_pairing_and_authenticated_availability(tmp_path):
    clock = Clock()
    registry = RecipientRegistry(tmp_path / "recipients.db", clock=clock, heartbeat_ttl=30)
    invitation = registry.invite()
    paired = registry.enroll(invitation["pairing_id"], invitation["code"], descriptor())
    assert registry.inventory()[0]["state"] == "enrolled"
    with pytest.raises(RecipientRegistryError, match="already used"):
        registry.enroll(invitation["pairing_id"], invitation["code"], descriptor())
    heartbeat = registry.heartbeat("gateway_" + "2" * 32, paired["credential"],
                                   "session_" + "3" * 32)
    assert heartbeat["state"] == "available"
    assert registry.inventory()[0]["state"] == "available"
    clock.now += 31
    assert registry.inventory()[0]["state"] == "unavailable"
    registry.heartbeat("gateway_" + "2" * 32, paired["credential"],
                       "session_" + "4" * 32)
    assert registry.inventory()[0]["state"] == "available"


def test_pairing_rejects_wrong_expired_and_spoofed_identity(tmp_path):
    clock = Clock()
    registry = RecipientRegistry(tmp_path / "recipients.db", clock=clock)
    invitation = registry.invite(ttl=10)
    with pytest.raises(RecipientRegistryError, match="pairing"):
        registry.enroll(invitation["pairing_id"], "x" * 32, descriptor())
    clock.now += 11
    with pytest.raises(RecipientRegistryError, match="expired"):
        registry.enroll(invitation["pairing_id"], invitation["code"], descriptor())
    first = enroll(registry)
    invitation = registry.invite()
    with pytest.raises(RecipientRegistryError, match="different machine"):
        registry.enroll(invitation["pairing_id"], invitation["code"],
                        descriptor(machine="machine_" + "9" * 32))
    with pytest.raises(RecipientRegistryError, match="credential"):
        registry.heartbeat("gateway_" + "2" * 32, first["credential"] + "wrong",
                           "session_" + "3" * 32)


def test_live_clone_is_rejected_but_stale_session_can_reconnect(tmp_path):
    clock = Clock()
    registry = RecipientRegistry(tmp_path / "recipients.db", clock=clock, heartbeat_ttl=30)
    paired = enroll(registry)
    registry.heartbeat("gateway_" + "2" * 32, paired["credential"],
                       "session_" + "3" * 32)
    with pytest.raises(RecipientRegistryError, match="another session"):
        registry.heartbeat("gateway_" + "2" * 32, paired["credential"],
                           "session_" + "4" * 32)
    clock.now += 31
    registry.heartbeat("gateway_" + "2" * 32, paired["credential"],
                       "session_" + "4" * 32)


def test_rename_does_not_change_identity_and_revoke_is_terminal(tmp_path):
    registry = RecipientRegistry(tmp_path / "recipients.db")
    paired = enroll(registry)
    registry.rename("gateway_" + "2" * 32, paired["credential"], "Renamed laptop")
    [row] = registry.inventory()
    assert row["label"] == "Renamed laptop"
    assert row["machine_id"] == "machine_" + "1" * 32
    assert row["instance_id"] == "gateway_" + "2" * 32
    assert registry.revoke("gateway_" + "2" * 32)
    assert registry.inventory()[0]["state"] == "revoked"
    with pytest.raises(RecipientRegistryError, match="credential"):
        registry.heartbeat("gateway_" + "2" * 32, paired["credential"],
                           "session_" + "3" * 32)


@pytest.mark.parametrize("change", [
    {"schema": "wrong"},
    {"role": "manager"},
    {"capabilities": ["shell"]},
    {"label": ""},
    {"extra": True},
])
def test_descriptor_contract_fails_closed(tmp_path, change):
    registry = RecipientRegistry(tmp_path / "recipients.db")
    invitation = registry.invite()
    value = descriptor()
    value.update(change)
    with pytest.raises(RecipientRegistryError):
        registry.enroll(invitation["pairing_id"], invitation["code"], value)
