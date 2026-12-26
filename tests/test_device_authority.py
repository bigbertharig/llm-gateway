import pytest

from llm_gateway.device_authority import (
    AuthorityError,
    DeviceAuthority,
    LOCAL_OPERATOR,
)


class Clock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def authority(tmp_path):
    clock = Clock()
    store = DeviceAuthority(tmp_path / "authority.sqlite3", clock=clock, max_lease_seconds=60)
    store.configure_capability("desktop.main", ["observe", "interact"], actor=LOCAL_OPERATOR)
    store.grant("manager-a", "desktop.main", ["observe", "interact"],
                actor=LOCAL_OPERATOR)
    return store, clock, tmp_path / "authority.sqlite3"


def error(exc, status, kind):
    assert exc.value.status == status
    assert exc.value.kind == kind


def test_only_local_operator_changes_authority(authority):
    store, _, _ = authority
    with pytest.raises(AuthorityError) as exc:
        store.grant("manager-b", "desktop.main", ["observe"], actor="model")
    error(exc, 403, "operator_required")
    with pytest.raises(AuthorityError) as exc:
        store.set_paused("desktop.main", True, actor="manager-a")
    error(exc, 403, "operator_required")


def test_grant_cannot_exceed_local_ceiling(authority):
    store, _, _ = authority
    with pytest.raises(AuthorityError) as exc:
        store.grant("manager-b", "desktop.main", ["shell"], actor=LOCAL_OPERATOR)
    error(exc, 403, "denied")


def test_one_active_controller_and_no_automatic_handover(authority):
    store, _, _ = authority
    store.grant("manager-b", "desktop.main", ["observe"], actor=LOCAL_OPERATOR)
    first = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    with pytest.raises(AuthorityError) as exc:
        store.acquire("manager-b", "desktop.main", ["observe"], "watch app", 30)
    error(exc, 409, "lease_conflict")
    store.release("manager-a", "desktop.main", first["lease_id"], first["generation"])
    second = store.acquire("manager-b", "desktop.main", ["observe"], "watch app", 30)
    assert second["generation"] > first["generation"]


def test_pause_and_revoke_fence_active_lease(authority):
    store, _, _ = authority
    lease = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    paused = store.set_paused("desktop.main", True, actor=LOCAL_OPERATOR)
    assert paused["paused"] and paused["lease"] is None
    with pytest.raises(AuthorityError) as exc:
        store.begin_operation("op-1", "manager-a", "desktop.main", "observe",
                              lease["lease_id"], lease["generation"], {})
    assert exc.value.kind in ("paused", "stale_lease")

    store.set_paused("desktop.main", False, actor=LOCAL_OPERATOR)
    lease = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    result = store.revoke("manager-a", "desktop.main", actor=LOCAL_OPERATOR)
    assert result["revoked"] and result["lease_fenced"]
    with pytest.raises(AuthorityError) as exc:
        store.begin_operation("op-2", "manager-a", "desktop.main", "observe",
                              lease["lease_id"], lease["generation"], {})
    error(exc, 409, "stale_lease")


def test_expired_lease_cannot_execute_and_new_generation_wins(authority):
    store, clock, _ = authority
    old = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 10)
    clock.now += 11
    new = store.acquire("manager-a", "desktop.main", ["observe"], "inspect again", 10)
    assert new["generation"] > old["generation"]
    with pytest.raises(AuthorityError) as exc:
        store.begin_operation("old-op", "manager-a", "desktop.main", "observe",
                              old["lease_id"], old["generation"], {})
    error(exc, 409, "stale_lease")


def test_restart_fences_persisted_lease(authority):
    store, clock, path = authority
    old = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    restarted = DeviceAuthority(path, clock=clock, max_lease_seconds=60)
    assert restarted.capability("desktop.main")["lease"] is None
    new = restarted.acquire("manager-a", "desktop.main", ["observe"], "after restart", 30)
    assert new["generation"] > old["generation"]
    with pytest.raises(AuthorityError) as exc:
        restarted.begin_operation("old-op", "manager-a", "desktop.main", "observe",
                                  old["lease_id"], old["generation"], {})
    error(exc, 409, "stale_lease")


def test_restart_marks_inflight_operation_uncertain(authority):
    store, clock, path = authority
    lease = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    args = ("op-1", "manager-a", "desktop.main", "observe",
            lease["lease_id"], lease["generation"], {"window": "editor"})
    store.begin_operation(*args)
    restarted = DeviceAuthority(path, clock=clock, max_lease_seconds=60)
    receipt = restarted.operation("op-1")
    assert receipt["state"] == "uncertain"
    assert receipt["result"] == {"reason": "recipient restarted"}
    assert restarted.begin_operation(*args)["duplicate"]


def test_expired_lease_is_absent_from_status(authority):
    store, clock, _ = authority
    store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 10)
    clock.now += 11
    assert store.capability("desktop.main")["lease"] is None


def test_operations_are_idempotent_and_never_repeated_implicitly(authority):
    store, _, _ = authority
    lease = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    args = ("op-1", "manager-a", "desktop.main", "observe",
            lease["lease_id"], lease["generation"], {"window": "editor"})
    accepted = store.begin_operation(*args)
    assert accepted["state"] == "accepted" and not accepted["duplicate"]
    duplicate = store.begin_operation(*args)
    assert duplicate["state"] == "accepted" and duplicate["duplicate"]

    uncertain = store.finish_operation("op-1", "uncertain", {"reason": "connection lost"})
    assert uncertain["state"] == "uncertain" and not uncertain["duplicate"]
    repeated = store.begin_operation(*args)
    assert repeated["state"] == "uncertain" and repeated["duplicate"]
    with pytest.raises(AuthorityError) as exc:
        store.finish_operation("op-1", "completed", {"ok": True})
    error(exc, 409, "operation_conflict")


def test_operation_id_cannot_be_reused_for_different_request(authority):
    store, _, _ = authority
    lease = store.acquire("manager-a", "desktop.main", ["observe"], "inspect app", 30)
    store.begin_operation("op-1", "manager-a", "desktop.main", "observe",
                          lease["lease_id"], lease["generation"], {"target": "a"})
    with pytest.raises(AuthorityError) as exc:
        store.begin_operation("op-1", "manager-a", "desktop.main", "observe",
                              lease["lease_id"], lease["generation"], {"target": "b"})
    error(exc, 409, "operation_conflict")


def test_narrowed_grant_fences_broader_lease(authority):
    store, _, _ = authority
    lease = store.acquire("manager-a", "desktop.main", ["observe", "interact"],
                          "edit app", 30)
    store.grant("manager-a", "desktop.main", ["observe"], actor=LOCAL_OPERATOR)
    assert store.capability("desktop.main")["lease"] is None
    with pytest.raises(AuthorityError) as exc:
        store.begin_operation("op-1", "manager-a", "desktop.main", "observe",
                              lease["lease_id"], lease["generation"], {})
    error(exc, 409, "stale_lease")
