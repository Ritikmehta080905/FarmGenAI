"""
tests/test_phase4_durability.py

Regression tests for Phase 4 (`P4-DUR-02` & `P4-DUR-03`):
1. `agent_worker._process_job` fails explicitly (status="FAILED" + DLQ + XACK) rather than silently fabricating a fake "DEAL".
2. `Database.update_booking_async` commits updates durably across sessions.
3. `DBNegotiation` has canonical JSON `warehouse_plan`/`processor_plan` columns without duplicate definitions.
"""

import asyncio
import json
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

from backend.db.models.schema import DBBooking, DBNegotiation
from backend.db.session import AsyncSessionLocal
from backend.repositories.database_repo import Database


def test_01_worker_does_not_fabricate_deal_on_graph_error():
    from backend.workers import agent_worker

    fake_redis = MagicMock()
    published = []

    async def _cap_pub(channel, body):
        published.append(json.loads(body))

    fake_redis.publish = AsyncMock(side_effect=_cap_pub)
    fake_redis.xadd = AsyncMock()
    fake_redis.xack = AsyncMock()

    neg_id = f"neg_fail_{uuid.uuid4().hex[:8]}"
    data = {"neg_id": neg_id, "payload": json.dumps({"crop": "Soybean", "quantity": 500, "min_price": 45.0})}

    fake_graph = MagicMock()
    fake_graph.astream = MagicMock(side_effect=RuntimeError("LangGraph node explosion"))

    with patch.object(agent_worker, "graph_orchestrator", fake_graph), \
         patch.object(agent_worker, "_build_initial_state", new=AsyncMock(return_value={"crop": "Soybean", "quantity": 500, "min_price": 45.0, "market_price": 49.0, "market_offers": []})):
        ok = asyncio.run(agent_worker._process_job(fake_redis, "99-0", data))
    assert ok is False

    # Must record FAILED in DB, NOT fake DEAL
    rec = asyncio.run(Database.get_negotiation_async(neg_id))
    assert rec is not None and rec["status"] == "FAILED"
    assert rec.get("final_price") is None

    # Must publish FAILED event, route to DLQ, and XACK
    fin_events = [p["event"] for p in published if p["event"]["type"] == "negotiation_finished"]
    assert fin_events and fin_events[-1]["data"]["status"] == "FAILED"
    fake_redis.xadd.assert_awaited_once()
    assert fake_redis.xadd.call_args.args[0] == agent_worker.DLQ_STREAM_KEY
    fake_redis.xack.assert_awaited_once()


def test_02_update_booking_async_commits_durably():
    bid = f"bkg_dur_{uuid.uuid4().hex[:8]}"

    async def _run():
        async with AsyncSessionLocal() as s:
            s.add(DBBooking(booking_id=bid, crop="Soybean", status="PENDING"))
            await s.commit()

        await Database.update_booking_async(bid, {"status": "CONFIRMED", "updated_at": "2026-12-20T09:00:00Z"})

        async with AsyncSessionLocal() as s2:
            row = await s2.get(DBBooking, bid)
            assert row is not None
            assert row.status == "CONFIRMED"
            assert row.updated_at == "2026-12-20T09:00:00Z"

    asyncio.run(_run())


def test_03_db_negotiation_json_columns_persist_dicts():
    neg_id = f"neg_json_{uuid.uuid4().hex[:8]}"

    async def _run():
        await Database.create_negotiation_async({
            "negotiation_id": neg_id,
            "crop": "Soybean",
            "quantity": 1000.0,
            "status": "ACTIVE",
        })
        await Database.update_negotiation_async(neg_id, {
            "warehouse_plan": {"facility": "Nashik Cold Hub", "cost": 1200.0},
            "processor_plan": {"mill": "Latur Dal Mill", "cost": 2500.0},
        })
        loaded = await Database.get_negotiation_async(neg_id)
        assert isinstance(loaded["warehouse_plan"], dict)
        assert loaded["warehouse_plan"]["facility"] == "Nashik Cold Hub"
        assert isinstance(loaded["processor_plan"], dict)
        assert loaded["processor_plan"]["mill"] == "Latur Dal Mill"

    asyncio.run(_run())
    assert str(DBNegotiation.__table__.columns["warehouse_plan"].type) == "JSON"
    assert str(DBNegotiation.__table__.columns["processor_plan"].type) == "JSON"


def test_04_reclaim_does_not_count_dead_lettered_job_as_recovered():
    from backend.workers import agent_worker

    fake_redis = MagicMock()
    fake_redis.xautoclaim = AsyncMock(
        return_value=["0-0", [("10-0", {"neg_id": "neg_bad", "payload": "{invalid_json"})]]
    )
    fake_redis.xpending_range = AsyncMock(return_value=[{"times_delivered": 1}])
    fake_redis.xadd = AsyncMock()
    fake_redis.xack = AsyncMock()

    recovered = asyncio.run(agent_worker._reclaim_pending_jobs(fake_redis, min_idle_ms=0, count=5))
    assert recovered == 0
    fake_redis.xadd.assert_awaited_once()
    assert fake_redis.xadd.call_args.args[0] == agent_worker.DLQ_STREAM_KEY
    fake_redis.xack.assert_awaited_once()


def test_05_append_offer_async_logs_db_failure_warning(caplog):
    import logging

    broken_session = MagicMock()
    broken_session.__aenter__ = AsyncMock(side_effect=RuntimeError("simulated DB outage"))
    broken_session.__aexit__ = AsyncMock(return_value=False)

    with caplog.at_level(logging.WARNING, logger="backend.repositories.database_repo"), \
         patch("backend.repositories.database_repo.AsyncSessionLocal", return_value=broken_session):
        offer = asyncio.run(Database.append_offer_async("neg_log_test", {"round": 1, "price": 48.0, "quantity": 500}))

    assert offer["negotiation_id"] == "neg_log_test"
    assert any("append_offer_async failed for neg_log_test" in rec.message for rec in caplog.records)
