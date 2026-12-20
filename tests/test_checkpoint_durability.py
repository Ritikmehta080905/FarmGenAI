"""
tests/test_checkpoint_durability.py

Durable Checkpointing Verification Suite.
Demonstrates that workflow state paused at HITL gate survives complete process exit
and can be resumed from PostgreSQL without re-running completed nodes.
"""

import uuid
import pytest
from psycopg_pool import AsyncConnectionPool
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from backend.agents.master_graph import build_master_supply_chain_graph, MasterSupplyChainState

POSTGRES_URI = "postgresql://admin:admin_password@postgres:5432/agrinegotiator"


@pytest.mark.asyncio
async def test_durable_checkpoint_across_process_restart():
    """
    1. Start a multi-agent supply chain workflow.
    2. Pause at Human-in-the-Loop interrupt before contract_signing.
    3. Close the connection pool and discard the graph (simulating container/process crash).
    4. Instantiate a completely fresh graph and checkpointer in a new session.
    5. Verify that state, completed nodes, and pending approval are preserved.
    6. Resume with human approval to complete contract signing.
    """
    thread_id = f"restart_test_{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": thread_id}}

    candidate_seller = {
        "seller_id": "seller_durability_01",
        "seller_name": "Kisan Balasaheb",
        "name": "Kisan Balasaheb",
        "price": 24.50,
        "final_price": 24.50,
        "quantity": 2500.0,
        "distance_km": 45.0,
        "location": "Nashik APMC",
        "supplier_location": "Nashik APMC",
        "valid": True,
        "status": "DEAL",
    }

    initial_state: MasterSupplyChainState = {
        "trace_id": f"tr_{thread_id}",
        "workflow_id": f"wf_{thread_id}",
        "thread_id": thread_id,
        "crop": "Soybean",
        "quantity": 2500.0,
        "target_price": 25.0,
        "reservation_price": 28.0,
        "budget": 70000.0,
        "location": "Pune",
        "delivery_location": "Pune APMC",
        "pickup_location": "Nashik APMC",
        "candidates": [candidate_seller],
        "winner": candidate_seller,
        "farmer_deal": candidate_seller,
        "status": "DEAL_SELECTED",
        "need_transport": True,
        "need_storage": True,
        "allow_processing": False,
        "permitted_agents": ["BUYER", "TRANSPORT", "WAREHOUSE"],
        "requires_human_approval": True,
        "human_approval_status": "PENDING_APPROVAL",
    }

    # ── Phase 1: First Process Session (Run until HITL Interrupt) ────────────
    pool1 = AsyncConnectionPool(conninfo=POSTGRES_URI, min_size=1, max_size=5, kwargs={"autocommit": True}, open=False)
    await pool1.open()
    cp1 = AsyncPostgresSaver(pool1)
    await cp1.setup()

    graph1 = build_master_supply_chain_graph(checkpointer=cp1)

    # Invoke graph: Should pause right before 'contract_signing'
    await graph1.ainvoke(initial_state, config=config)

    paused_state1 = await graph1.aget_state(config)
    assert paused_state1.next == ("contract_signing",), "Graph must pause at HITL gate"
    assert paused_state1.values.get("transport_assignment") is not None
    assert paused_state1.values.get("warehouse_assignment") is not None
    assert paused_state1.values.get("contract_id") is None

    # Simulate container crash / process exit by abruptly closing pool1 and deleting graph1
    await pool1.close()
    del graph1
    del cp1

    # ── Phase 2: Second Process Session (Independent Recovery from DB) ───────
    pool2 = AsyncConnectionPool(conninfo=POSTGRES_URI, min_size=1, max_size=5, kwargs={"autocommit": True}, open=False)
    await pool2.open()
    cp2 = AsyncPostgresSaver(pool2)
    # cp2 reads existing checkpoints from PostgreSQL

    graph2 = build_master_supply_chain_graph(checkpointer=cp2)

    # Verify state was preserved in PostgreSQL across the crash
    recovered_state = await graph2.aget_state(config)
    assert recovered_state is not None, "State must be recoverable from PostgreSQL"
    assert recovered_state.next == ("contract_signing",), "Pending node must still be contract_signing"
    assert recovered_state.values.get("crop") == "Soybean"
    assert recovered_state.values.get("quantity") == 2500.0
    assert recovered_state.values.get("transport_assignment") is not None
    assert recovered_state.values.get("warehouse_assignment") is not None

    # Resume the recovered graph with Human Approval
    await graph2.aupdate_state(
        config,
        {
            "human_approval_status": "APPROVED",
            "approved_by": "Compliance Director",
        }
    )

    final_result = await graph2.ainvoke(None, config=config)

    # ── Phase 3: Assertions on Final Execution ────────────────────────────────
    assert final_result.get("contract_id") is not None
    assert len(final_result.get("contract_hash", "")) == 64
    assert final_result.get("human_approval_status") == "APPROVED"
    assert final_result.get("final_plan") is not None
    assert final_result["final_plan"]["status"] == "COMPLETED"

    await pool2.close()
