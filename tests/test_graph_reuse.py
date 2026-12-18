import asyncio

import pytest

from backend.app import agent, providers
from backend.app.models import Profile
from backend.app.store import Store


def test_chat_reuses_graph_for_concurrent_owner_stores(tmp_path, monkeypatch):
    path = tmp_path / "owners.sqlite3"
    db = Store(path)
    owners = [db.register(name, "password-fixture-123") for name in ("owner_a", "owner_b")]
    stores = [Store(path, owner["id"]) for owner in owners]
    for store, name, sport in zip(stores, ("甲", "乙"), ("fitness", "basketball")):
        store.save_profile(Profile(name=name, sport=sport).model_dump())
        store.save_run({"run_id": name, "sport": sport, "message": f"{name}的历史", "answer": name})

    graph = agent._GRAPH

    def unexpected_compile(*args, **kwargs):
        pytest.fail("Concurrent chats should reuse the compiled graph")

    monkeypatch.setattr(agent, "build_graph", unexpected_compile)
    monkeypatch.setattr(agent.StateGraph, "compile", unexpected_compile)
    monkeypatch.setattr(providers, "rag_embedder", unexpected_compile)

    async def chat():
        arrived = set()
        ready = asyncio.Event()

        async def read_context(database, user_id, sport, *_):
            arrived.add(user_id)
            if len(arrived) == 2:
                ready.set()
            await asyncio.wait_for(ready.wait(), timeout=3)
            owner_store = Store(database, user_id)
            return {"profile": owner_store.profile(sport), "sessions": [], "active_plan": None}

        monkeypatch.setattr(agent, "read_context", read_context)
        return await asyncio.gather(*(agent.run_chat(store, "有哪些运动知识？", "demo") for store in stores))

    results = asyncio.run(chat())
    assert agent._GRAPH is graph
    for index, (run, store, name, sport) in enumerate(zip(results, stores, ("甲", "乙"), ("fitness", "basketball"))):
        snapshot = run["context_snapshot"]
        assert run["sport"] == sport and snapshot["profile"]["name"] == name
        assert [turn["message"] for turn in snapshot["history"]] == [f"{name}的历史"]
        assert store.run(run["run_id"]) == run
        assert stores[1 - index].run(run["run_id"]) is None
