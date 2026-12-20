"""
tests/test_approval_contract_security.py

Stage 3 Verification Suite: Approval & Contract Security.
Tests negative cases: forged terms, stale workflows, duplicate approvals,
unauthorized graph bypass attempts, and dry-run isolation.
"""

import pytest
import uuid
from backend.services.buyer_workflow_service import buyer_workflow_service
from backend.agents.master_graph import build_master_supply_chain_graph, MasterSupplyChainState
from database.db import Database


@pytest.mark.asyncio
async def test_unauthorized_graph_bypass_rejected():
    """Verifies that an unauthorized execution cannot bypass the HITL gate without APPROVED status."""
    thread_id = f"sec_bypass_{uuid.uuid4().hex[:8]}"
    config = {"configurable": {"thread_id": thread_id}}

    winner = {
        "seller_id": "seller_sec_01",
        "name": "Kisan Balasaheb",
        "price": 25.0,
        "final_price": 25.0,
        "quantity": 2500.0,
        "valid": True,
        "status": "DEAL",
    }

    state: MasterSupplyChainState = {
        "workflow_id": f"wf_{thread_id}",
        "thread_id": thread_id,
        "crop": "Soybean",
        "quantity": 2500.0,
        "target_price": 25.0,
        "reservation_price": 28.0,
        "budget": 70000.0,
        "winner": winner,
        "farmer_deal": winner,
        "status": "DEAL_SELECTED",
        "need_transport": False,
        "need_storage": False,
        "allow_processing": False,
        "permitted_agents": ["BUYER"],
        "requires_human_approval": True,
        # Attempt to resume with forged/unauthorized status
        "human_approval_status": "FORGED_ATTEMPT",
    }

    graph = build_master_supply_chain_graph(with_checkpointer=True)
    # Pause at HITL interrupt
    await graph.ainvoke(state, config=config)

    # Attempt to bypass without setting human_approval_status = APPROVED
    resumed = await graph.ainvoke(None, config=config)

    assert resumed.get("contract_id") is None, "Unauthorized request must not generate a contract"
    assert resumed.get("contract_hash") is None, "Unauthorized request must not generate a contract hash"
    assert resumed.get("status") == "APPROVAL_REJECTED"


@pytest.mark.asyncio
async def test_repeated_approval_is_idempotent():
    """Verifies that repeated approval calls return existing contract without creating duplicate contracts."""
    req_id = f"sec_dup_{uuid.uuid4().hex[:8]}"
    initial = await buyer_workflow_service.initialize_workflow(
        requirement_id=req_id,
        buyer_id="buyer_secure_01",
        crop="Soybean",
        quantity=2000.0,
        delivery_location="Pune APMC",
    )
    # Simulate workflow reaching AWAITING_HUMAN_APPROVAL
    initial["workflow_status"] = "AWAITING_HUMAN_APPROVAL"
    initial["farmer_deal"] = {
        "seller_id": "seller_01",
        "crop": "Soybean",
        "quantity": 2000.0,
        "final_price": 26.50,
        "valid": True,
        "status": "DEAL"
    }
    await Database.upsert_buyer_workflow_async(initial)

    # Execute workflow to HITL pause
    await buyer_workflow_service.execute_via_master_graph(req_id)

    # First approval
    res1 = await buyer_workflow_service.approve_and_finalize_contract(req_id, approver="Compliance Officer")
    contract_id1 = res1["final_plan"]["contract_id"]
    contract_hash1 = res1["final_plan"]["contract_hash"]
    assert contract_id1.startswith("CTR-")

    # Second repeated approval attempt
    res2 = await buyer_workflow_service.approve_and_finalize_contract(req_id, approver="Compliance Officer")
    contract_id2 = res2["final_plan"]["contract_id"]
    contract_hash2 = res2["final_plan"]["contract_hash"]

    # Must be 100% identical and idempotent (no new duplicate contract)
    assert contract_id1 == contract_id2, "Repeated approval must not generate duplicate contract IDs"
    assert contract_hash1 == contract_hash2, "Repeated approval must preserve original contract hash"


@pytest.mark.asyncio
async def test_forged_deal_terms_rejected():
    """Verifies that an approval attempt with altered/forged deal terms is rejected."""
    req_id = f"sec_forged_{uuid.uuid4().hex[:8]}"
    initial = await buyer_workflow_service.initialize_workflow(
        requirement_id=req_id,
        buyer_id="buyer_secure_01",
        crop="Soybean",
        quantity=2000.0,
        delivery_location="Pune APMC",
    )
    initial["workflow_status"] = "AWAITING_HUMAN_APPROVAL"
    initial["farmer_deal"] = {
        "crop": "Soybean",
        "quantity": 2000.0,
        "final_price": 26.50,
        "valid": True,
        "status": "DEAL"
    }
    await Database.upsert_buyer_workflow_async(initial)

    # Attempt approval with tampered price (forged terms)
    with pytest.raises(ValueError, match="Deal terms mismatch"):
        await buyer_workflow_service.approve_and_finalize_contract(
            req_id,
            approver="Malicious Actor",
            expected_deal_terms={"crop": "Soybean", "quantity": 2000.0, "price": 999.0}
        )

    # Attempt approval with tampered crop
    with pytest.raises(ValueError, match="Deal terms mismatch"):
        await buyer_workflow_service.approve_and_finalize_contract(
            req_id,
            approver="Malicious Actor",
            expected_deal_terms={"crop": "Gold", "quantity": 2000.0, "price": 26.50}
        )


@pytest.mark.asyncio
async def test_premature_approval_on_stale_workflow_rejected():
    """Verifies that attempting to approve a workflow that is not awaiting approval is rejected."""
    req_id = f"sec_stale_{uuid.uuid4().hex[:8]}"
    initial = await buyer_workflow_service.initialize_workflow(
        requirement_id=req_id,
        buyer_id="buyer_secure_01",
        crop="Soybean",
        quantity=1000.0,
    )
    # Workflow status is FARMER_NEGOTIATING, not AWAITING_HUMAN_APPROVAL
    assert initial["workflow_status"] in ("NEW", "FARMER_NEGOTIATING")

    with pytest.raises(ValueError, match="Cannot approve workflow with status"):
        await buyer_workflow_service.approve_and_finalize_contract(req_id, approver="Test Signer")


@pytest.mark.asyncio
async def test_dry_run_does_not_create_production_commitments():
    """Verifies that dry-run approvals generate simulation IDs and do not persist binding commitments."""
    req_id = f"sec_dry_{uuid.uuid4().hex[:8]}"
    initial = await buyer_workflow_service.initialize_workflow(
        requirement_id=req_id,
        buyer_id="buyer_secure_01",
        crop="Soybean",
        quantity=1500.0,
    )
    initial["workflow_status"] = "AWAITING_HUMAN_APPROVAL"
    initial["farmer_deal"] = {
        "crop": "Soybean",
        "quantity": 1500.0,
        "final_price": 25.0,
        "valid": True,
    }
    await Database.upsert_buyer_workflow_async(initial)

    # Advance workflow to HITL pause point
    await buyer_workflow_service.execute_via_master_graph(req_id)

    res = await buyer_workflow_service.approve_and_finalize_contract(
        req_id,
        approver="Dry Run Tester",
        is_dry_run=True
    )

    contract_id = res["final_plan"]["contract_id"]
    assert contract_id.startswith("SIM-CTR-"), f"Dry-run contract must have simulation prefix: {contract_id}"
    assert res["final_plan"]["is_dry_run"] is True
