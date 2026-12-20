"""
tests/test_stage3_warehouse_processor_rag.py
------------------------------------------------------------------------
Stage 3 Verification Suite: Warehouse & Processor AI Parity & RAG Knowledge Ingestion.

Validates:
  1. RAG retrieval from 'warehouse_knowledge' and 'processor_knowledge' with metadata citations.
  2. Cognitive WarehouseAgent LLM reasoning, conversational responses, and rate negotiation.
  3. Strict WarehouseValidator cold storage invariant enforcement (perishables rejected in dry godowns).
  4. WarehouseValidator shelf-life vs holding duration degradation warning.
  5. Cognitive ProcessorAgent LLM reasoning, conversational yield quotation, and batch scheduling.
  6. Strict ProcessorValidator statutory moisture ceiling defense (rejection on >3.0% excess).
  7. ProcessorValidator conditioning/drying surcharge for minor moisture excess.
  8. End-to-end multi-agent execution through MasterAgriSupplyChainGraph showing AI parity.
"""

import pytest
import asyncio
import uuid
from typing import Dict, Any

from backend.services.rag_service import rag_service
from backend.agents.stakeholders.warehouse_agent import WarehouseAgent, WarehouseValidator
from backend.agents.stakeholders.processor_agent import ProcessorAgent, ProcessorValidator
from backend.agents.master_graph import build_master_supply_chain_graph, MasterSupplyChainState


# ─────────────────────────────────────────────────────────────────────────────
# 1. RAG KNOWLEDGE RETRIEVAL TESTS
# ─────────────────────────────────────────────────────────────────────────────

def test_01_warehouse_knowledge_rag_retrieval():
    """Verify authentic retrieval from 'warehouse_knowledge' vector collection with citations."""
    docs = rag_service.query_warehouse_knowledge(
        query_text="cold storage facilities for perishable horticultural crops in Maharashtra",
        facility_type="Cold Storage",
        n_results=3
    )
    assert len(docs) > 0, "Expected at least 1 document from warehouse_knowledge"
    for d in docs:
        assert "text" in d and len(d["text"]) > 20
        assert "source" in d and d["source"] == "warehouses.json"
        assert d.get("facility_name") is not None
        assert "Cold Storage" in d["text"] or d["metadata"].get("type") == "Cold Storage"


def test_02_processor_knowledge_rag_retrieval():
    """Verify authentic retrieval from 'processor_knowledge' vector collection with statutory ceilings."""
    docs = rag_service.query_processor_knowledge(
        query_text="industrial solvent extraction and statutory moisture ceiling for Soybean",
        crop="Soybean",
        n_results=3
    )
    assert len(docs) > 0, "Expected at least 1 document from processor_knowledge"
    found_statutory = any("Moisture" in d["text"] or "Solvent" in d["text"] for d in docs)
    assert found_statutory, "Expected statutory moisture or solvent extraction content in retrieved docs"


# ─────────────────────────────────────────────────────────────────────────────
# 2. WAREHOUSE AGENT & VALIDATOR TESTS
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_03_warehouse_agent_cognitive_reasoning():
    """Verify WarehouseAgent generates conversational bid with LLM reasoning and RAG grounding."""
    agent = WarehouseAgent(name="Nashik Valley Agri Cold Storage")
    context = {
        "crop": "Grape",
        "quantity": 3000.0,
        "location": "Pimpalgaon Baswant, Nashik",
        "holding_days": 10,
        "shelf_life": 21,
        "facility_type": "Cold Storage",
        "refrigerated_required": True,
        "price_per_mt_per_day": 50.0,
        "cost_per_kg_per_day": 0.05,
        "total_holding_cost": 1500.0,
        "user_query": "Need 10 days cold storage for 3,000kg export-grade grapes."
    }

    bid_res = await agent.generate_bid(context)

    assert bid_res["is_valid"] is True
    assert bid_res["decision"] in ("CONFIRMED", "COUNTER")
    assert bid_res["bid"] > 0
    assert "grape" in bid_res["message"].lower() or "storage" in bid_res["message"].lower()
    assert bid_res["storage_type"] == "Cold Storage"


def test_04_warehouse_validator_perishable_protection():
    """Verify WarehouseValidator strictly rejects storing perishables in Dry Warehouses."""
    validator = WarehouseValidator()
    state = {
        "crop": "Tomato",
        "quantity": 2500.0,
        "holding_days": 5,
        "shelf_life": 7,
        "facility_type": "Dry Warehouse",  # Violation: Tomato is perishable and needs Cold Storage
        "refrigerated_required": True,
        "total_holding_cost": 187.50
    }
    output = {
        "decision": "CONFIRMED",
        "bid_price": 187.50,
        "message": "We can take your tomatoes in our dry godown."
    }

    is_valid, err_msg, corrected = validator.validate(output, state)

    assert is_valid is False
    assert "requires Cold Storage" in err_msg or "perishable" in err_msg.lower()
    assert corrected["decision"] == "REJECTED"
    assert corrected["spoilage_risk_assessment"] == "CRITICAL"


def test_05_warehouse_validator_shelf_life_warning():
    """Verify WarehouseValidator flags HIGH spoilage risk when holding duration exceeds shelf life."""
    validator = WarehouseValidator()
    state = {
        "crop": "Soybean",
        "quantity": 5000.0,
        "holding_days": 45,
        "shelf_life": 30,  # Holding 45 days > shelf life 30 days
        "facility_type": "Dry Warehouse",
        "refrigerated_required": False,
        "total_holding_cost": 3375.0
    }
    output = {
        "decision": "CONFIRMED",
        "bid_price": 3375.0,
        "message": "Holding for 45 days is accepted."
    }

    is_valid, err_msg, corrected = validator.validate(output, state)

    assert is_valid is True
    assert corrected["spoilage_risk_assessment"] == "HIGH"
    assert any("exceeds crop shelf life" in w for w in corrected.get("warnings", []))


# ─────────────────────────────────────────────────────────────────────────────
# 3. PROCESSOR AGENT & VALIDATOR TESTS
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_06_processor_agent_cognitive_reasoning():
    """Verify ProcessorAgent generates conversational milling quote with yield economics and RAG grounding."""
    agent = ProcessorAgent(name="Marathwada Solvent Extractions & Soya Foods")
    context = {
        "crop": "Soybean",
        "quantity_kg": 5000.0,
        "quality_grade": "Grade A",
        "moisture": 10.5,
        "location": "Latur",
        "processing_tariff_per_kg": 2.20,
        "price_per_kg": 2.20,
        "user_query": "Requesting oil extraction for 5,000kg Grade A Soybean."
    }

    bid_res = await agent.generate_salvage_bid(context)

    assert bid_res["is_valid"] is True
    assert bid_res["decision"] in ("CONFIRMED", "COUNTER")
    assert bid_res["processing_fee"] > 0
    assert "Refined Soybean Oil" in bid_res["primary_output"]
    assert bid_res["estimated_primary_yield_kg"] == 900.0  # 18% of 5000kg
    assert "De-oiled Cake" in bid_res["byproduct"]
    assert len(bid_res["message"]) > 30


def test_07_processor_validator_moisture_ceiling_defense():
    """Verify ProcessorValidator strictly rejects batch when moisture exceeds ceiling by >3.0%."""
    validator = ProcessorValidator()
    # Soybean ceiling is 12.0%. 16.5% is 4.5% excess (> 3.0%), triggering mandatory rejection.
    state = {
        "crop": "Soybean",
        "quantity_kg": 4000.0,
        "moisture": 16.5,
        "processing_tariff_per_kg": 2.50
    }
    output = {
        "decision": "CONFIRMED",
        "processing_fee": 10000.0,
        "message": "We can mill this batch immediately."
    }

    is_valid, err_msg, corrected = validator.validate(output, state)

    assert is_valid is False
    assert "Moisture" in err_msg and "ceiling" in err_msg
    assert corrected["decision"] == "REJECTED"
    assert corrected["moisture_compliant"] is False


def test_08_processor_validator_drying_surcharge():
    """Verify ProcessorValidator accepts minor moisture excess (<=3.0%) with conditioning surcharge."""
    validator = ProcessorValidator()
    # Soybean ceiling is 12.0%. 13.0% is 1.0% excess (within 3.0% tolerance).
    state = {
        "crop": "Soybean",
        "quantity_kg": 2000.0,
        "moisture": 13.0,
        "processing_tariff_per_kg": 2.00
    }
    output = {
        "decision": "CONFIRMED",
        "processing_fee": 4000.0,
        "message": "Accepting batch subject to conditioning."
    }

    is_valid, err_msg, corrected = validator.validate(output, state)

    assert is_valid is True
    # Base fee: 4000. Surcharge: 1.0% * 0.40 * 2000 = 800. Total = 4800.
    assert corrected["processing_fee"] == 4800.0
    assert corrected["moisture_compliant"] is False
    assert any("conditioning surcharge" in w.lower() for w in corrected.get("warnings", []))


# ─────────────────────────────────────────────────────────────────────────────
# 4. MASTER GRAPH END-TO-END AI PARITY
# ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_09_master_graph_warehouse_processor_ai_parity():
    """
    Verify that MasterAgriSupplyChainGraph executes both warehouse_agent_node
    and processor_agent_node with full Cognitive LLM reasoning and RAG enrichment.
    """
    from backend.agents.master_graph import master_supply_chain_graph
    graph = master_supply_chain_graph
    thread_id = f"test_stg3_{uuid.uuid4().hex[:6]}"
    config = {"configurable": {"thread_id": thread_id}}

    seller = {
        "name": "Kisan Sopanrao",
        "seller_name": "Kisan Sopanrao",
        "seller_id": "seller_sopan_01",
        "price": 48.0,
        "final_price": 48.0,
        "quantity": 3000.0,
        "distance_km": 80.0,
        "location": "Latur APMC, Maharashtra",
        "supplier_location": "Latur APMC, Maharashtra",
        "min_price": 46.0,
    }

    state: MasterSupplyChainState = {
        "trace_id": f"tr_{thread_id}",
        "workflow_id": f"wf_{thread_id}",
        "thread_id": thread_id,
        "stakeholder_role": "BUYER",
        "workflow_mode": "FULL_SUPPLY_CHAIN",
        "permitted_agents": ["BUYER", "FARMER", "TRANSPORT", "WAREHOUSE", "PROCESSOR"],
        "crop": "Soybean",
        "quantity": 3000.0,
        "target_price": 49.0,
        "reservation_price": 54.0,
        "budget": 165000.0,
        "location": "Pune APMC, Maharashtra",
        "delivery_location": "Pune APMC, Maharashtra",
        "pickup_location": "Latur APMC, Maharashtra",
        "candidates": [seller],
        "winner": seller,
        "farmer_deal": seller,
        "status": "DEAL_SELECTED",
        "need_transport": True,
        "need_storage": True,
        "allow_processing": True,
        "holding_days": 7,
        "moisture": 10.5,
        "quality_grade": "Grade A",
        "requires_human_approval": True,
        "human_approval_status": "PENDING",
    }

    # Step 1: Run graph until HITL interrupt before contract signing
    await graph.ainvoke(state, config=config)

    paused = await graph.aget_state(config)
    assert paused.next == ("contract_signing",), f"Expected graph paused before contract_signing, got {paused.next}"

    # 1. Verify Warehouse Agent executed with LLM reasoning & RAG
    wh_assign = paused.values.get("warehouse_assignment")
    assert wh_assign is not None, "Expected warehouse_assignment on state"
    assert wh_assign["status"] == "COMPLETED"
    assert "llm_negotiation" in wh_assign, "Expected Cognitive LLM negotiation enrichment on warehouse_assignment"
    assert wh_assign["llm_negotiation"]["decision"] in ("CONFIRMED", "COUNTER")
    assert wh_assign["cost"] > 0

    # 2. Verify Processor Agent executed with LLM reasoning & RAG
    proc_assign = paused.values.get("processor_assignment")
    assert proc_assign is not None, "Expected processor_assignment on state"
    assert proc_assign["status"] == "COMPLETED"
    assert "llm_negotiation" in proc_assign, "Expected Cognitive LLM negotiation enrichment on processor_assignment"
    assert proc_assign["llm_negotiation"]["primary_output"] is not None

    # Step 2: Approve and resume execution
    await graph.aupdate_state(
        config,
        {"human_approval_status": "APPROVED", "approved_by": "Automated Test Runner"}
    )
    res = await graph.ainvoke(None, config=config)

    # 3. Verify workflow finalized cleanly
    assert res.get("contract_id") is not None
    assert res.get("contract_hash") is not None
    assert res["final_plan"]["status"] == "COMPLETED"
