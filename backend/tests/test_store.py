import pytest
from backend.app.models import Profile, SessionRequest
from backend.app.store import Conflict, Store


def draft(store, base=0, minutes=20):
    return store.save_draft({"sport": "fitness", "title": "test", "rationale": "test", "total_minutes": minutes, "blocks": [{"name": "test", "minutes": minutes, "instructions": "test", "requires_partner": False, "requires_court": False}], "source_ids": []}, base, Profile().model_dump())


def test_plan_confirmation_is_idempotent_and_stale_draft_rejected(tmp_path):
    store = Store(tmp_path / "state.db")
    first, second = draft(store), draft(store)
    assert store.confirm(first["id"], 0)["version"] == 1
    assert store.confirm(first["id"], 0)["version"] == 1
    with pytest.raises(Conflict):
        store.confirm(second["id"], 0)
    assert Store(store.path).active_plan()["id"] == first["id"]


def test_confirm_rechecks_profile_constraints(tmp_path):
    store = Store(tmp_path / "state.db")
    plan = draft(store)
    profile = store.profile()
    store.save_profile(dict(profile, available_minutes=10))
    with pytest.raises(Conflict):
        store.confirm(plan["id"], 0)
    assert store.active_plan() is None


def test_same_key_different_payload_rejected(tmp_path):
    store = Store(tmp_path / "state.db")
    body = SessionRequest(idempotency_key="test-1234", minutes=20, difficulty=5, notes="test")
    first = store.record_session(body)
    assert store.record_session(body)["id"] == first["id"]
    with pytest.raises(Conflict):
        store.record_session(body.model_copy(update={"minutes": 30}))
    assert len(store.sessions()) == 1
