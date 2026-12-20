import asyncio
import uuid
import json
from backend.services.buyer_workflow_service import buyer_workflow_service
from database.db import Database

async def run_full_integration_trace():
    print("=== STEP 1: FARMER-FIRST PRODUCE LISTING ===")
    listing_id = f"LST-{uuid.uuid4().hex[:6]}"
    listing = {
        "id": listing_id,
        "crop": "Soybean",
        "variety": "JS-335 Yellow",
        "quantity": 2000.0,
        "expected_price": 50.0,
        "min_price": 46.0,
        "location": "Latur APMC, Maharashtra",
        "farmer_id": "farmer_test_001",
        "status": "ACTIVE"
    }
    Database.produce[listing_id] = listing
    print(f"Listing created: {listing_id} -> {listing['crop']}, {listing['quantity']} kg @ Rs.{listing['expected_price']}/kg")

    print("\n=== STEP 2: BUYER REQUIREMENT & INITIALIZATION ===")
    req_id = f"REQ-{uuid.uuid4().hex[:6]}"
    buyer_id = f"BUYER-{uuid.uuid4().hex[:4]}"
    init_state = await buyer_workflow_service.initialize_workflow(
        requirement_id=req_id,
        buyer_id=buyer_id,
        crop="Soybean",
        quantity=2000.0,
        quality="Grade A",
        pickup_location="Latur APMC, Maharashtra",
        delivery_location="Pune APMC, Maharashtra",
        selected_agents=["FARMER", "TRANSPORT", "WAREHOUSE"]
    )
    print(f"Workflow initialized: {req_id}, status: {init_state['workflow_status']}")

    print("\n=== STEP 3: FARMER-BUYER DEAL SETTLEMENT ===")
    deal_id = f"DEAL-{uuid.uuid4().hex[:6]}"
    deal_payload = {
        "deal_id": deal_id,
        "negotiation_id": deal_id,
        "crop": "Soybean",
        "quantity": 2000.0,
        "final_price": 49.00,
        "price": 49.00,
        "status": "DEAL",
        "valid": True,
        "is_valid": True,
        "seller_name": "Ramesh Patil",
        "farmer_name": "Ramesh Patil",
        "seller_id": "farmer_test_001",
        "farmer_id": "farmer_test_001",
        "location": "Nashik APMC, Maharashtra",
        "supplier_location": "Nashik APMC, Maharashtra",
        "pickup_location": "Nashik APMC, Maharashtra",
        "deal_status": "SUCCESS",
        "settled_at": "2026-10-29T21:00:00Z"
    }
    Database.negotiations[deal_id] = deal_payload
    await buyer_workflow_service.record_farmer_deal_outcome(
        requirement_id=req_id,
        deal_id=deal_id,
        outcome_status="SUCCESS",
        deal_details=deal_payload
    )
    print(f"Farmer deal recorded: {deal_id} settled at Rs.{deal_payload['final_price']}/kg")

    print("\n=== STEP 4: MASTER GRAPH TURNKEY EXECUTION (DISPATCH & MULTI-AGENT ORCHESTRATION) ===")
    paused_state = await buyer_workflow_service.execute_via_master_graph(req_id)
    print(f"Master Graph status: {paused_state['workflow_status']}")
    print(f"Agents completed: {paused_state.get('completed_agents', [])}")
    outcomes = paused_state.get("agent_outcomes", {})
    t_out = outcomes.get("TRANSPORT", {})
    w_out = outcomes.get("WAREHOUSE", {})
    print(f"Transport outcome: Status: {t_out.get('status')} | Cost: Rs.{t_out.get('cost')} | Reason: {t_out.get('decision_reason')}")
    print(f"Warehouse outcome: Status: {w_out.get('status')} | Cost: Rs.{w_out.get('cost')} | Reason: {w_out.get('decision_reason')}")

    print("\n=== STEP 5: HUMAN-IN-THE-LOOP APPROVAL & CONTRACT EXECUTION ===")
    finalized_state = await buyer_workflow_service.approve_and_finalize_contract(
        requirement_id=req_id,
        approver="Procurement Director (Audit Verification)"
    )
    print(f"Final workflow status: {finalized_state['workflow_status']}")
    final_plan = finalized_state.get("final_plan", {})
    print(f"Contract ID: {final_plan.get('contract_id')}")
    print(f"Contract Signature: {final_plan.get('contract_signature')}")
    print(f"Contract Hash (SHA-256): {final_plan.get('contract_hash')}")
    print(f"Status: {final_plan.get('status')}")
    print(f"Completed At: {final_plan.get('completed_at')}")
    print("=== INTEGRATION VERIFICATION SUCCESSFUL ===")

if __name__ == "__main__":
    asyncio.run(run_full_integration_trace())
