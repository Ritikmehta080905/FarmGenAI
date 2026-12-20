"""
tests/test_master_supply_chain_graph.py
------------------------------------------------------------------------
Verification suite for Stage 1: Master Agri Supply Chain LangGraph StateGraph.

Tests:
  1. Successful compilation and structure verification of MasterAgriSupplyChainGraph (12 nodes).
  2. Input parameter validation and error-exit routing on unsupported crop.
  3. Full supply chain execution with Human-in-the-Loop pause at contract_signing.
  4. Resumption of checkpointed graph on human approval and contract signing.
  5. Single-agent policy gating (stopping before downstream logistics).
"""

import uuid
import pytest
from backend.agents.master_graph import (
    master_supply_chain_graph,
    MasterSupplyChainState
)


@pytest.mark.asyncio
async def test_01_master_graph_structure():
    """Verify that MasterAgriSupplyChainGraph compiles with 12 distinct nodes and checkpointer."""
    graph = master_supply_chain_graph
    assert graph is not None
    node_keys = list(graph.nodes.keys())
    expected_nodes = [
        "validate_intake",
        "policy_gatekeeper",
        "market_intelligence",
        "candidate_matching",
        "parallel_negotiation",
        "deal_evaluation",
        "dependency_assessment",
        "transport_agent",
        "warehouse_agent",
        "processor_agent",
        "contract_signing",
        "workflow_completion",
    ]
    for n in expected_nodes:
        assert n in node_keys, f"Node '{n}' must be present in MasterAgriSupplyChainGraph"


@pytest.mark.asyncio
async def test_02_validation_error_routing():
    """Verify that invalid crop routes straight to workflow_completion with error status."""
    thread_id = f"test_err_{uuid.uuid4().hex[:6]}"
    state: MasterSupplyChainState = {
        "trace_id": "tr_test_err",
        "workflow_id": "wf_test_err",
        "crop": "Pineapple",  # Unsupported commodity outside 7 canonical crops
        "quantity": 500.0,
        "target_price": 50.0,
    }
    config = {"configurable": {"thread_id": thread_id}}
    result = await master_supply_chain_graph.ainvoke(state, config=config)
    assert result["status"] == "ERROR_UNSUPPORTED_CROP"
    assert any("Unsupported crop" in log for log in result.get("logs", []))


@pytest.mark.asyncio
async def test_03_hitl_interrupt_and_resumption():
    """
    Verifies that the graph:
      1. Pauses at 'contract_signing' via interrupt_before.
      2. Preserves state in checkpointer under thread_id.
      3. Resumes when invoked with approval, generating contract_id and SHA-256 hash.
    """
    thread_id = f"test_hitl_{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread_id}}

    candidate_seller = {
        "seller_id": "farmer_ramesh_01",
        "seller_name": "Ramesh Patil",
        "name": "Ramesh Patil",
        "price": 46.0,
        "initial_ask": 46.0,
        "quantity": 2000.0,
        "distance_km": 45.0,
        "location": "Nashik APMC",
        "min_price": 42.0,
    }

    state: MasterSupplyChainState = {
        "trace_id": f"tr_{thread_id}",
        "workflow_id": f"wf_{thread_id}",
        "thread_id": thread_id,
        "stakeholder_role": "BUYER",
        "workflow_mode": "FULL_SUPPLY_CHAIN",
        "crop": "Soybean",
        "quantity": 1000.0,
        "target_price": 46.0,
        "reservation_price": 50.0,
        "budget": 60000.0,
        "location": "Pune",
        "pickup_location": "Nashik APMC",
        "delivery_location": "Pune APMC",
        "need_transport": True,
        "need_storage": False,
        "holding_days": 0,
        "candidates": [candidate_seller],
        "requires_human_approval": True,
        "human_approval_status": "PENDING",
    }

    # Step 1: Run graph until interrupt at contract_signing
    await master_supply_chain_graph.ainvoke(state, config=config)

    # Check paused state
    checkpoint_state = await master_supply_chain_graph.aget_state(config)
    assert checkpoint_state is not None
    assert checkpoint_state.next == ("contract_signing",), f"Graph must pause at 'contract_signing', got {checkpoint_state.next}"

    # Step 2: Update state with human approval
    await master_supply_chain_graph.aupdate_state(
        config,
        {"human_approval_status": "APPROVED", "approved_by": "lead_procurement_officer@agrinegotiator.com"}
    )

    # Step 3: Resume graph to completion
    resumed_result = await master_supply_chain_graph.ainvoke(None, config=config)

    # Verify finalized contract
    assert resumed_result["human_approval_status"] == "APPROVED"
    assert resumed_result.get("contract_id") is not None
    assert resumed_result["contract_id"].startswith("CTR-")
    assert resumed_result.get("contract_hash") is not None
    assert len(resumed_result["contract_hash"]) == 64  # SHA-256 length
    assert resumed_result.get("final_plan") is not None
    assert resumed_result["final_plan"]["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_04_single_agent_policy_gating():
    """Verify that SINGLE_AGENT mode skips downstream logistics and routes to contract signing."""
    thread_id = f"test_single_{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread_id}}

    candidate_seller = {
        "seller_id": "farmer_ramesh_01",
        "seller_name": "Ramesh Patil",
        "name": "Ramesh Patil",
        "price": 24.0,
        "initial_ask": 24.0,
        "quantity": 1500.0,
        "distance_km": 30.0,
        "location": "Pune APMC",
        "min_price": 22.0,
    }

    state: MasterSupplyChainState = {
        "trace_id": f"tr_{thread_id}",
        "workflow_id": f"wf_{thread_id}",
        "thread_id": thread_id,
        "stakeholder_role": "BUYER",
        "workflow_mode": "SINGLE_AGENT",
        "permitted_agents": ["BUYER"],
        "crop": "Rice",
        "quantity": 1000.0,
        "target_price": 25.0,
        "reservation_price": 28.0,
        "budget": 30000.0,
        "location": "Pune",
        "candidates": [candidate_seller],
        "need_transport": True,  # Requested, but blocked by policy
        "requires_human_approval": True,
        "human_approval_status": "PENDING",
    }

    # Step 1: Run graph until interrupt
    await master_supply_chain_graph.ainvoke(state, config=config)
    paused = await master_supply_chain_graph.aget_state(config)
    assert paused.next == ("contract_signing",)

    # Step 2: Approve and resume
    await master_supply_chain_graph.aupdate_state(
        config,
        {"human_approval_status": "APPROVED", "approved_by": "admin@agrinegotiator.com"}
    )
    resumed = await master_supply_chain_graph.ainvoke(None, config=config)

    # Transport must not be assigned in SINGLE_AGENT mode
    assert resumed.get("transport_assignment") is None, "Transport must not be assigned in SINGLE_AGENT mode"
    assert resumed.get("contract_id") is not None
    assert resumed["final_plan"]["status"] == "COMPLETED"


@pytest.mark.asyncio
async def test_05_buyer_workflow_service_master_bridge():
    """
    Verify end-to-end bridge between BuyerWorkflowService and MasterAgriSupplyChainGraph.
    Ensures that execute_via_master_graph pauses at HITL gate and approve_and_finalize_contract
    resumes the checkpoint to generate the SHA-256 digital contract signature.
    """
    from backend.services.buyer_workflow_service import buyer_workflow_service

    req_id = f"REQ-BRIDGE-{uuid.uuid4().hex[:6]}"
    buyer_id = f"BUYER-{uuid.uuid4().hex[:4]}"

    # Step 1: Initialize workflow
    init_state = await buyer_workflow_service.initialize_workflow(
        requirement_id=req_id,
        buyer_id=buyer_id,
        crop="Soybean",
        quantity=2000.0,
        quality="Grade A",
        pickup_location="Nashik APMC, Maharashtra",
        delivery_location="Pune APMC, Maharashtra",
        selected_agents=["FARMER", "TRANSPORT", "WAREHOUSE"]
    )
    assert init_state["workflow_status"] in ("INITIALIZED", "FARMER_NEGOTIATING")

    # Step 2: Record validated farmer deal
    from database.db import Database
    deal_id = f"DEAL-{uuid.uuid4().hex[:6]}"
    deal_payload = {
        "deal_id": deal_id,
        "crop": "Soybean",
        "quantity": 2000.0,
        "final_price": 26.50,
        "price": 26.50,
        "status": "DEAL",
        "seller_name": "Farmer Sopanrao",
        "farmer_name": "Farmer Sopanrao",
        "seller_id": "seller_sop_101",
        "farmer_id": "seller_sop_101",
        "supplier_location": "Nashik APMC, Maharashtra",
        "location": "Nashik APMC, Maharashtra",
        "pickup_location": "Nashik APMC, Maharashtra",
        "deal_status": "SUCCESS",
        "settled_at": "2026-10-29T20:30:00Z"
    }
    Database.negotiations[deal_id] = deal_payload
    await buyer_workflow_service.record_farmer_deal_outcome(
        requirement_id=req_id,
        deal_id=deal_id,
        outcome_status="SUCCESS",
        deal_details=deal_payload
    )

    # Step 3: Execute turnkey supply chain via Master Graph
    paused_state = await buyer_workflow_service.execute_via_master_graph(req_id)
    assert paused_state["workflow_status"] == "AWAITING_HUMAN_APPROVAL"
    assert "TRANSPORT" in paused_state["completed_agents"]
    assert "WAREHOUSE" in paused_state["completed_agents"]

    # Step 4: Human-in-the-Loop Approval & Contract Finalization
    finalized_state = await buyer_workflow_service.approve_and_finalize_contract(
        requirement_id=req_id,
        approver="Chief Procurement Officer"
    )

    assert finalized_state["workflow_status"] == "COMPLETED"
    assert finalized_state["final_plan"] is not None
    assert finalized_state["final_plan"]["contract_signature"].startswith("0x") or len(finalized_state["final_plan"].get("contract_hash", "")) == 64
    assert finalized_state["final_plan"]["status"] == "COMPLETED"

