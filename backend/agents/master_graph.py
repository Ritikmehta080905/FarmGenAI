"""
backend/agents/master_graph.py
------------------------------------------------------------------------
Master Agri Supply Chain LangGraph Orchestrator (Stage 1 Core Unification)

Unifies the multi-stakeholder supply chain into a single, canonical,
stateful LangGraph StateGraph with persistent checkpointing (MemorySaver)
and Human-in-the-Loop (HITL) interrupt gates.

Workflow Stages:
  1. validate_intake: Validates crop, quantity, pricing, location, and parameters.
  2. policy_gatekeeper: Enforces workflow_mode (SINGLE_AGENT vs FULL_SUPPLY_CHAIN) and permitted_agents.
  3. market_intelligence: Assembles live APMC Mandi modal prices, weather, and ChromaDB domain knowledge.
  4. candidate_matching: Evaluates candidate counterparties via Net Farmer Margin and True Landed Cost.
  5. parallel_negotiation: Concurrent multi-round sessions with statutory floor and budget ceiling defenses.
  6. deal_evaluation: Confirms best viable deal and produce freshness.
  7. dependency_assessment: Dynamically evaluates conditional logistics (Transport, Warehouse, Processor).
  8. transport_agent: Executes carrier dispatch, route distance, toll calculation, and freight pricing.
  9. warehouse_agent: Executes godown and cold storage capacity matching and holding tariff reservation.
  10. processor_agent: Executes industrial milling yield calculation and statutory moisture verification.
  11. contract_signing: Human-in-the-Loop interrupt node (paused for user authorization when required).
  12. workflow_completion: Compiles final cryptographic contract hash, persists durable records, and closes workflow.
"""

import json
import math
import uuid
import logging
import asyncio
import hashlib
from datetime import datetime, timezone
from typing import TypedDict, List, Dict, Any, Optional

from langgraph.graph import StateGraph, END
from langgraph.checkpoint.memory import MemorySaver

from shared.crop_catalog import (
    is_supported_buyer_crop,
    normalize_crop_name,
)
from backend.services.buyer_market_context_service import buyer_market_context_service
from backend.agents.transport_agent.graph import run_transport_workflow
from backend.agents.warehouse_agent.workflow import run_warehouse_workflow
from backend.agents.processor_agent.workflow import run_processor_workflow
from backend.agents.stakeholders.warehouse_agent import WarehouseAgent
from backend.agents.stakeholders.processor_agent import ProcessorAgent
from database.db import Database

logger = logging.getLogger("MasterSupplyChainGraph")


# ─────────────────────────────────────────────────────────────────────────────
# 1. UNIFIED STATE SCHEMA
# ─────────────────────────────────────────────────────────────────────────────

class MasterSupplyChainState(TypedDict, total=False):
    # Identity & Tracing
    trace_id: str
    workflow_id: str
    thread_id: str
    user_id: Optional[str]
    requirement_id: Optional[str]
    negotiation_id: Optional[str]
    stakeholder_role: str                     # "FARMER" | "BUYER" | "ADMIN"

    # Commercial Requirement
    crop: str
    quantity: float
    target_price: float
    min_price: float
    reservation_price: float
    budget: float
    location: str
    pickup_location: str
    delivery_location: str
    spoilage_days: int
    quality_grade: str
    moisture: Optional[float]

    # Workflow Policy & Permitted Logistics Scoping
    workflow_mode: str                        # "SINGLE_AGENT" | "FULL_SUPPLY_CHAIN"
    permitted_agents: List[str]               # e.g. ["BUYER", "TRANSPORT", "WAREHOUSE", "PROCESSOR"]
    required_agents: List[str]                # dynamically determined downstream agents
    delivery_option: Optional[str]            # "need_transport" | "buyer_pickup" | "seller_delivery"
    need_transport: bool
    need_storage: bool
    holding_days: int
    refrigerated_required: bool
    allow_processing: bool
    processing_purpose: str

    # Market Intelligence & RAG
    market_context: Optional[Dict[str, Any]]
    runtime_facts: Optional[Dict[str, Any]]
    rag_knowledge: Optional[Dict[str, Any]]

    # Candidate Matching
    candidates: List[Dict[str, Any]]
    candidate_count: int
    selected_candidate: Optional[Dict[str, Any]]

    # Negotiation Loop
    max_rounds: int
    negotiations: List[Dict[str, Any]]
    executable_deals: List[Dict[str, Any]]
    winner: Optional[Dict[str, Any]]
    farmer_deal: Optional[Dict[str, Any]]

    # Downstream Logistics Assignments
    transport_assignment: Optional[Dict[str, Any]]
    warehouse_assignment: Optional[Dict[str, Any]]
    processor_assignment: Optional[Dict[str, Any]]

    # Human-in-the-Loop Signoff
    requires_human_approval: bool
    human_approval_status: str                # "PENDING" | "APPROVED" | "REJECTED"
    approved_by: Optional[str]
    approval_notes: Optional[str]

    # Final Contract & Telemetry
    contract_id: Optional[str]
    contract_hash: Optional[str]
    contract_signature: Optional[str]
    contract_data: Optional[Dict[str, Any]]
    final_plan: Optional[Dict[str, Any]]
    status: str
    chat_transcript: str
    logs: List[str]
    emitted_events: List[str]


# ─────────────────────────────────────────────────────────────────────────────
# 2. GRAPH NODES IMPLEMENTATION
# ─────────────────────────────────────────────────────────────────────────────

async def validate_intake_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 1: Validate input parameters, canonical crop, and positive values."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    crop = state.get("crop", "Soybean")
    norm_crop = normalize_crop_name(crop) or crop
    qty = float(state.get("quantity", 0))
    target_p = float(state.get("target_price", 0))
    res_p = float(state.get("reservation_price") or target_p * 1.20)
    budget = float(state.get("budget", target_p * qty * 1.1))

    logs.append(f"🔍 [1. Intake Validation] Validating request for {qty}kg {norm_crop} (Target: ₹{target_p}/kg, P_max: ₹{res_p}/kg).")

    if not is_supported_buyer_crop(norm_crop):
        err = f"Unsupported crop '{crop}'. Platform negotiates canonical Maharashtra crops."
        logs.append(f"❌ [1. Intake Validation] {err}")
        return {"status": "ERROR_UNSUPPORTED_CROP", "logs": logs, "emitted_events": events}

    if qty <= 0 or math.isnan(qty) or math.isinf(qty):
        err = f"Invalid quantity: {qty}. Must be a positive finite number."
        logs.append(f"❌ [1. Intake Validation] {err}")
        return {"status": "ERROR_INVALID_QUANTITY", "logs": logs, "emitted_events": events}

    events.append("INTAKE_VALIDATED")
    ret_dict = {
        "crop": norm_crop,
        "quantity": qty,
        "target_price": target_p,
        "reservation_price": res_p,
        "budget": budget,
        "status": "VALIDATED",
        "logs": logs,
        "emitted_events": events,
    }
    if state.get("moisture") is not None:
        try:
            ret_dict["moisture"] = float(state["moisture"])
        except (ValueError, TypeError):
            pass
    return ret_dict


async def policy_gatekeeper_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 2: Enforce workflow policy mode and permitted agents scope."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))

    wf_mode = state.get("workflow_mode") or "FULL_SUPPLY_CHAIN"
    permitted = state.get("permitted_agents")

    if not permitted:
        if wf_mode == "SINGLE_AGENT":
            permitted = ["BUYER"] if state.get("stakeholder_role", "BUYER") == "BUYER" else ["FARMER"]
        else:
            permitted = ["FARMER", "BUYER", "TRANSPORT", "WAREHOUSE", "PROCESSOR"]

    logs.append(f"🛡️ [2. Policy Gatekeeper] Mode: {wf_mode}. Permitted Scope: {permitted}.")
    events.append(f"POLICY_ENFORCED:{wf_mode}")

    return {
        "workflow_mode": wf_mode,
        "permitted_agents": permitted,
        "logs": logs,
        "emitted_events": events,
    }


async def market_intelligence_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 3: Fetch APMC Mandi modal prices, weather, and ChromaDB domain knowledge."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    crop = state.get("crop", "Soybean")
    loc = state.get("location") or state.get("delivery_location") or "Maharashtra"

    logs.append(f"📊 [3. Market Intelligence] Gathering APMC mandi benchmarks & telemetry for {crop} in {loc}.")
    runtime_facts = {"source": "agmarknet_live_feed", "commodity": crop, "state": "Maharashtra"}
    rag_knowledge = {"source": "chromadb_domain_knowledge", "quality_norms": "Grade A APMC Standard"}
    mkt_ctx = {}

    if buyer_market_context_service:
        try:
            res = buyer_market_context_service.build_market_context(
                crop=crop,
                location=loc,
                context=dict(state)
            )
            if hasattr(res, "current_market") and res.current_market:
                runtime_facts["modal_price"] = res.current_market.modal_price
                runtime_facts["min_price"] = res.current_market.min_price
                runtime_facts["max_price"] = res.current_market.max_price
            if hasattr(res, "ml_forecast") and res.ml_forecast and getattr(res.ml_forecast, "predicted_modal_price", None) is not None:
                runtime_facts["predicted_modal_price"] = res.ml_forecast.predicted_modal_price
                runtime_facts["ml_audit_status"] = getattr(res.ml_forecast, "audit_status", "ML_USED")
            b_rag = getattr(res, "buyer_rag", None) or getattr(res, "rag_summary", None)
            if b_rag:
                if getattr(b_rag, "content", None):
                    rag_knowledge["content"] = b_rag.content
                else:
                    rag_parts = list(getattr(b_rag, "relevant_knowledge", []) or [])
                    for fld in ("quality_context", "procurement_context", "government_rules_context", "negotiation_memory_context"):
                        val = getattr(b_rag, fld, "")
                        if val:
                            rag_parts.append(val)
                    if rag_parts:
                        rag_knowledge["content"] = " | ".join(rag_parts)
                    rag_knowledge["domains"] = getattr(b_rag, "knowledge_domains", [])
                    rag_knowledge["is_available"] = bool(getattr(b_rag, "is_available", False))
            mkt_ctx = getattr(res, "__dict__", {})
        except Exception as e:
            logger.debug(f"Market context service note: {e}")

    events.append("MARKET_INTELLIGENCE_LOADED")
    logs.append(f"📈 [3. Market Intelligence] APMC Modal Price: ₹{runtime_facts.get('modal_price', 0.0)}/kg.")

    return {
        "market_context": mkt_ctx,
        "runtime_facts": runtime_facts,
        "rag_knowledge": rag_knowledge,
        "logs": logs,
        "emitted_events": events,
    }


async def candidate_matching_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 4: Evaluates candidate counterparties using true Landed Cost (Base + Freight + Cess)."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    crop = state.get("crop", "Soybean")
    loc = state.get("delivery_location") or state.get("location") or "Pune"

    candidates = list(state.get("candidates") or [])
    if not candidates:
        if state.get("winner") or state.get("farmer_deal"):
            w = state.get("winner") or state.get("farmer_deal")
            candidates = [{
                "name": w.get("seller_name", "Supplier"),
                "seller_name": w.get("seller_name", "Supplier"),
                "seller_id": w.get("seller_id", "seller_default"),
                "price": float(w.get("final_price") or state.get("target_price", 25.0)),
                "quantity": float(w.get("quantity") or state.get("quantity", 1000.0)),
                "distance_km": float(w.get("distance_km") or 60.0),
                "location": w.get("supplier_location", loc),
                "match_score": 98.0
            }]
        else:
            from backend.services.matching_service import match_requirement_to_listings
            req_obj = {
                "crop": crop,
                "quantity": state.get("quantity", 1000.0),
                "target_price": state.get("target_price", 25.0),
                "location": loc
            }
            raw_matches = await match_requirement_to_listings(req_obj)
            candidates = raw_matches[:5]

    # Compute landed costs using canonical buyer procurement freight & APMC cess formula
    qty_val = max(1.0, float(state.get("quantity") or 1000.0))
    for c in candidates:
        dist = float(c.get("distance_km") or 60.0)
        freight_total = max(650.0, round(dist * 6.50 + qty_val * 0.35, 2))
        freight_per_kg = round(freight_total / qty_val, 2)
        base_p = float(c.get("price") or c.get("initial_ask") or state["target_price"])
        cess_per_kg = round(base_p * 0.01, 2)
        c["landed_cost_per_kg"] = round(base_p + freight_per_kg + cess_per_kg, 2)
        c["freight_per_kg"] = freight_per_kg
        c["apmc_cess_per_kg"] = cess_per_kg
        events.append(f"MATCH_FOUND:{c.get('name', 'Supplier')}")

    candidates.sort(key=lambda item: (item.get("landed_cost_per_kg", 999.0), -item.get("match_score", 90.0)))
    logs.append(f"🎯 [4. Candidate Matching] Evaluated {len(candidates)} candidates via Net Farmer Margin & Landed Cost.")

    return {
        "candidates": candidates,
        "candidate_count": len(candidates),
        "logs": logs,
        "emitted_events": events,
    }


async def parallel_negotiation_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 5: Execute multi-round negotiation protecting floor and ceiling limits."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    candidates = state.get("candidates", [])

    events.append("NEGOTIATION_STARTED")
    logs.append(f"⚡ [5. Parallel Negotiation] Launching {len(candidates)} concurrent negotiation branches.")

    # Re-use existing validated deal if already established
    existing_winner = state.get("winner") or state.get("farmer_deal")
    if existing_winner and (
        state.get("status") in ("DEAL_SELECTED", "ACCEPTED", "DEAL", "SUCCESS")
        or existing_winner.get("is_valid")
        or existing_winner.get("deal_id")
    ):
        logs.append(f"⚡ [5. Parallel Negotiation] Using established deal for {existing_winner.get('seller_name', 'Counterparty')}.")
        return {
            "negotiations": state.get("negotiations", []),
            "executable_deals": [existing_winner],
            "winner": existing_winner,
            "farmer_deal": existing_winner,
            "status": "DEAL_SELECTED",
            "chat_transcript": state.get("chat_transcript", ""),
            "logs": logs,
            "emitted_events": events,
        }

    from backend.services.buyer_orchestrator import buyer_orchestration_service

    req_dict = {
        "crop": state["crop"],
        "quantity": state["quantity"],
        "target_price": state["target_price"],
        "max_price": state["reservation_price"],
        "reservation_price": state["reservation_price"],
        "budget": state["budget"],
        "location": state.get("location", "Maharashtra"),
        "sellers": candidates,
    }

    orch_res = await buyer_orchestration_service.orchestrate_negotiation(
        req_dict,
        max_candidates=len(candidates),
        max_rounds=state.get("max_rounds", 5),
    )

    events.append("OFFER_RECEIVED")
    events.append("COUNTER_OFFER")

    winner = orch_res.get("winner")
    status = orch_res.get("status", "NO_EXECUTABLE_DEAL")
    logs.append(f"📊 [5. Parallel Negotiation] Concluded with status: {status}.")

    return {
        "negotiations": orch_res.get("negotiations", []),
        "executable_deals": orch_res.get("executable_deals", []),
        "winner": winner,
        "farmer_deal": winner,
        "status": status,
        "chat_transcript": orch_res.get("chat_transcript", ""),
        "logs": logs,
        "emitted_events": events,
    }


async def deal_evaluation_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 6: Confirm winning deal and assess produce freshness."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    winner = state.get("winner") or state.get("farmer_deal")

    if winner and (
        state.get("status") in ("DEAL_SELECTED", "ACCEPTED", "DEAL", "SUCCESS")
        or winner.get("valid")
        or winner.get("is_valid")
    ):
        events.append("DEAL_SELECTED")
        price = winner.get("final_price") or winner.get("price")
        name = winner.get("seller_name") or winner.get("supplier_name") or "Supplier"
        logs.append(f"🏆 [6. Deal Evaluation] Winning deal confirmed with {name} at ₹{price}/kg.")
        return {
            "status": "DEAL_SELECTED",
            "winner": winner,
            "farmer_deal": winner,
            "logs": logs,
            "emitted_events": events,
        }
    else:
        events.append("DEAL_FAILED")
        logs.append("⚠️ [6. Deal Evaluation] No viable procurement deal achieved within reservation ceiling.")
        return {
            "status": "DEAL_FAILED",
            "logs": logs,
            "emitted_events": events,
        }


async def dependency_assessment_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 7: Dynamically evaluates required downstream logistics based on actual deal parameters."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    permitted = state.get("permitted_agents") or []

    need_transport = state.get("need_transport", True)
    need_storage = state.get("need_storage", False)
    allow_proc = state.get("allow_processing", False)

    # Recheck perishable shelf life vs delivery
    crop = state.get("crop", "Soybean").lower()
    holding_days = state.get("holding_days", 0)
    if holding_days > 0 or crop in {"tomato", "strawberry", "grape"}:
        need_storage = True

    required = []
    if need_transport and "TRANSPORT" in permitted:
        required.append("TRANSPORT")
    if need_storage and "WAREHOUSE" in permitted:
        required.append("WAREHOUSE")
    if allow_proc and "PROCESSOR" in permitted:
        required.append("PROCESSOR")

    logs.append(f"🔗 [7. Dependency Assessment] Permitted: {permitted}. Required: {required}.")
    events.append(f"DEPENDENCIES_RESOLVED:{','.join(required)}")

    return {
        "required_agents": required,
        "need_transport": need_transport,
        "need_storage": need_storage,
        "logs": logs,
        "emitted_events": events,
    }


async def transport_agent_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 8: Execute carrier dispatch and freight costing via compiled Transport StateGraph."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    winner = state.get("winner") or {}

    pickup = state.get("pickup_location") or winner.get("supplier_location") or "Nashik APMC"
    delivery = state.get("delivery_location") or state.get("location") or "Pune APMC"
    qty = float(state.get("quantity", 1000.0))
    crop = state.get("crop", "Produce")

    req = {
        "request_id": f"TR-{uuid.uuid4().hex[:6]}",
        "workflow_id": state.get("workflow_id", "wf_master"),
        "crop": crop,
        "quantity_kg": qty,
        "pickup_location": pickup,
        "delivery_location": delivery,
        "delivery_deadline_hours": 24.0,
        "refrigerated_required": crop.lower() in {"tomato", "strawberry", "grape"}
    }

    logs.append(f"🚚 [8. Transport Agent] Invoking Transport StateGraph for {qty}kg {crop} ({pickup} → {delivery}).")
    t_res = await run_transport_workflow(req)

    events.append("TRANSPORT_ASSIGNED")
    logs.append(f"✅ [8. Transport Agent] Allocated Carrier: {t_res.get('selected_vehicle', {}).get('vehicle_type')} (Freight: ₹{t_res.get('total_operating_cost', 0):,.2f}).")

    return {
        "transport_assignment": t_res,
        "logs": logs,
        "emitted_events": events,
    }


async def warehouse_agent_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 9: Execute warehouse & cold storage capacity reservation with Cognitive Agent RAG reasoning."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    qty = float(state.get("quantity", 1000.0))
    crop = state.get("crop", "Produce")
    loc = state.get("delivery_location") or state.get("location") or "Pune"

    req = {
        "requirement_id": state.get("requirement_id", "req_master"),
        "workflow_id": state.get("workflow_id", "wf_master"),
        "crop": crop,
        "quantity_kg": qty,
        "location": loc,
        "holding_days": state.get("holding_days", 7),
        "refrigerated_required": crop.lower() in {"tomato", "strawberry", "grape"}
    }

    logs.append(f"🏬 [9. Warehouse Agent] Evaluating storage options for {qty}kg {crop} in {loc}.")
    w_res = await run_warehouse_workflow(req)

    # Stage 3 AI Parity: Enrich with Cognitive Warehouse Agent reasoning & RAG
    try:
        wh_facility_name = w_res.get("selected_option", {}).get("name", "Maharashtra Godown Hub")
        wh_agent = WarehouseAgent(name=wh_facility_name)
        wh_eval = await wh_agent.generate_bid({
            "crop": crop,
            "quantity": qty,
            "location": loc,
            "holding_days": req["holding_days"],
            "shelf_life": state.get("shelf_life", 30),
            "facility_type": w_res.get("selected_option", {}).get("type", "Dry Warehouse"),
            "refrigerated_required": req["refrigerated_required"],
            "price_per_mt_per_day": w_res.get("selected_option", {}).get("price_per_mt_per_day", 15.0),
            "cost_per_kg_per_day": w_res.get("selected_option", {}).get("cost_per_kg_per_day", 0.015),
            "total_holding_cost": w_res.get("cost", 0.0),
            "user_query": f"Requesting storage for {qty}kg {crop} for {req['holding_days']} days."
        })
        w_res["llm_negotiation"] = wh_eval
        if wh_eval.get("message"):
            logs.append(f"💬 [9. Warehouse Agent Reasoner] {wh_facility_name}: {wh_eval['message'][:140]}...")
        if wh_eval.get("decision") == "REJECTED" or not wh_eval.get("is_valid", True):
            w_res["status"] = "REJECTED"
            w_res["reason"] = wh_eval.get("reason")
            events.append("WAREHOUSE_REJECTED")
            logs.append(f"❌ [9. Warehouse Agent] Storage Rejected: {wh_eval.get('reason')}")
        else:
            events.append("WAREHOUSE_ASSIGNED")
            logs.append(f"✅ [9. Warehouse Agent] Reserved Facility: {w_res.get('selected_option', {}).get('name')} (Cost: ₹{w_res.get('cost', 0):,.2f}).")
    except Exception as e_wh:
        logger.debug(f"Warehouse agent reasoning enrichment: {e_wh}")
        events.append("WAREHOUSE_ASSIGNED")
        logs.append(f"✅ [9. Warehouse Agent] Reserved Facility: {w_res.get('selected_option', {}).get('name')} (Cost: ₹{w_res.get('cost', 0):,.2f}).")

    return {
        "warehouse_assignment": w_res,
        "logs": logs,
        "emitted_events": events,
    }


async def processor_agent_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 10: Execute industrial milling yield allocation and moisture checks with Cognitive Agent RAG reasoning."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))
    qty = float(state.get("quantity", 1000.0))
    crop = state.get("crop", "Soybean")

    req = {
        "requirement_id": state.get("requirement_id", "req_master"),
        "workflow_id": state.get("workflow_id", "wf_master"),
        "crop": crop,
        "quantity_kg": qty,
        "quality_grade": state.get("quality_grade", "Grade A"),
        "moisture": float(state.get("moisture", 10.0)),
        "location": state.get("location", "Maharashtra")
    }

    logs.append(f"🏭 [10. Processor Agent] Evaluating agro-processing options for {qty}kg {crop}.")
    p_res = await run_processor_workflow(req)

    # Stage 3 AI Parity: Enrich with Cognitive Processor Agent reasoning & RAG
    proc_opt = p_res.get("selected_option") or p_res.get("selected_processor") or {}
    proc_mill_name = proc_opt.get("name", "Sahyadri Agro Milling")
    proc_tariff = p_res.get(
        "processing_cost_per_kg",
        p_res.get("processing_fee_per_kg", proc_opt.get("processing_cost_per_kg", 2.50)),
    )
    try:
        proc_agent = ProcessorAgent(name=proc_mill_name)
        proc_eval = await proc_agent.generate_salvage_bid({
            "crop": crop,
            "quantity_kg": qty,
            "quality_grade": req["quality_grade"],
            "moisture": req["moisture"],
            "location": req["location"],
            "processing_tariff_per_kg": proc_tariff,
            "price_per_kg": proc_tariff,
            "user_query": f"Requesting milling intake for {qty}kg {crop} (Moisture: {req['moisture']}%)."
        })
        p_res["llm_negotiation"] = proc_eval
        if proc_eval.get("message"):
            logs.append(f"💬 [10. Processor Agent Reasoner] {proc_mill_name}: {proc_eval['message'][:140]}...")
        if proc_eval.get("decision") == "REJECTED" or not proc_eval.get("is_valid", True):
            p_res["status"] = "REJECTED"
            p_res["reason"] = proc_eval.get("reason")
            events.append("PROCESSOR_REJECTED")
            logs.append(f"❌ [10. Processor Agent] Batch Rejected: {proc_eval.get('reason')}")
        else:
            events.append("PROCESSOR_ASSIGNED")
            logs.append(f"✅ [10. Processor Agent] Allocated Mill: {proc_mill_name}.")
    except Exception as e_proc:
        logger.debug(f"Processor agent reasoning enrichment: {e_proc}")
        events.append("PROCESSOR_ASSIGNED")
        logs.append(f"✅ [10. Processor Agent] Allocated Mill: {proc_mill_name}.")

    return {
        "processor_assignment": p_res,
        "logs": logs,
        "emitted_events": events,
    }


async def contract_signing_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """
    Node 11: Human-in-the-Loop Interrupt Node.
    Execution pauses before this node if requires_human_approval=True.
    When resumed:
      - Validates that human_approval_status == 'APPROVED'.
      - Prevents duplicate contract creation on repeated calls (idempotent).
      - Prevents production commitments for dry-run/simulation workflows.
      - Binds cryptographic SHA-256 integrity hash across contract terms.
    """
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))

    # 1. Idempotency Check: Do not regenerate contract if already signed
    if state.get("contract_id") and state.get("contract_hash"):
        logs.append(f"ℹ️ [11. Contract Signing] Contract {state['contract_id']} already signed. Retaining existing contract.")
        return {
            "contract_id": state["contract_id"],
            "contract_hash": state["contract_hash"],
            "human_approval_status": state.get("human_approval_status", "APPROVED"),
            "logs": logs,
            "emitted_events": events,
        }

    # 2. Authorization & Approval Gate
    requires_approval = state.get("requires_human_approval", True)
    approval_status = state.get("human_approval_status")
    if requires_approval and approval_status != "APPROVED":
        logs.append(f"⛔ [11. Contract Signing] Unauthorized attempt to bypass HITL approval gate. Status: '{approval_status}'")
        events.append("APPROVAL_REJECTED_UNAUTHORIZED")
        return {
            "status": "APPROVAL_REJECTED",
            "contract_id": None,
            "contract_hash": None,
            "human_approval_status": approval_status or "UNAUTHORIZED",
            "logs": logs,
            "emitted_events": events,
        }

    approved_by = state.get("approved_by") or state.get("user_id") or "authorized_signatory"
    is_dry_run = bool(state.get("is_dry_run") or state.get("workflow_mode") in ("DRY_RUN", "SIMULATION"))
    prefix = "SIM-CTR-" if is_dry_run else "CTR-"
    contract_id = f"{prefix}{uuid.uuid4().hex[:8].upper()}"

    contract_data = {
        "contract_id": contract_id,
        "is_dry_run": is_dry_run,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "crop": state.get("crop"),
        "quantity": state.get("quantity"),
        "winner": state.get("winner"),
        "transport": state.get("transport_assignment", {}).get("selected_vehicle"),
        "warehouse": state.get("warehouse_assignment", {}).get("selected_option"),
        "processor": (
            state.get("processor_assignment", {}).get("selected_option")
            or state.get("processor_assignment", {}).get("selected_processor")
        ),
        "approved_by": approved_by,
        "approval_status": "APPROVED"
    }

    # Cryptographic SHA-256 tamper-evident digest + keyed HMAC-SHA256 contract signature
    from backend.core.security import sign_contract_payload
    contract_hash, contract_signature = sign_contract_payload(contract_data)
    logs.append(f"✍️ [11. Contract Signing] {'[DRY RUN] ' if is_dry_run else ''}Contract signed by {approved_by}. Hash: {contract_hash[:12]}...")
    events.append(f"CONTRACT_SIGNED:{contract_id}")

    return {
        "contract_id": contract_id,
        "contract_hash": contract_hash,
        "contract_signature": contract_signature,
        "contract_data": contract_data,
        "human_approval_status": "APPROVED",
        "logs": logs,
        "emitted_events": events,
    }


async def workflow_completion_node(state: MasterSupplyChainState) -> Dict[str, Any]:
    """Node 12: Aggregates durable supply chain plan and closes workflow."""
    logs = list(state.get("logs", []))
    events = list(state.get("emitted_events", []))

    final_plan = {
        "workflow_id": state.get("workflow_id"),
        "trace_id": state.get("trace_id"),
        "crop": state.get("crop"),
        "quantity": state.get("quantity"),
        "farmer_deal": state.get("winner"),
        "transport": state.get("transport_assignment"),
        "warehouse": state.get("warehouse_assignment"),
        "processor": state.get("processor_assignment"),
        "contract_id": state.get("contract_id"),
        "contract_hash": state.get("contract_hash"),
        "contract_signature": state.get("contract_signature"),
        "contract_data": state.get("contract_data"),
        "status": "COMPLETED" if state.get("contract_id") else state.get("status", "CLOSED"),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }

    logs.append(f"🏁 [12. Completion] Multi-Agent Workflow {state.get('workflow_id')} finalized successfully.")
    events.append("WORKFLOW_COMPLETED")

    return {
        "final_plan": final_plan,
        "status": final_plan["status"],
        "logs": logs,
        "emitted_events": events,
    }


# ─────────────────────────────────────────────────────────────────────────────
# 3. CONDITIONAL ROUTING EDGES
# ─────────────────────────────────────────────────────────────────────────────

def route_after_intake(state: MasterSupplyChainState) -> str:
    if state.get("status", "").startswith("ERROR"):
        return "workflow_completion"
    return "policy_gatekeeper"


def route_after_deal_evaluation(state: MasterSupplyChainState) -> str:
    if state.get("status") in ("DEAL_SELECTED", "ACCEPTED", "DEAL"):
        return "dependency_assessment"
    if state.get("allow_processing") and "PROCESSOR" in state.get("permitted_agents", []):
        return "processor_agent"
    return "workflow_completion"


def route_after_dependencies(state: MasterSupplyChainState) -> str:
    required = state.get("required_agents") or []
    if "TRANSPORT" in required:
        return "transport_agent"
    if "WAREHOUSE" in required:
        return "warehouse_agent"
    if "PROCESSOR" in required:
        return "processor_agent"
    return "contract_signing"


def route_after_transport(state: MasterSupplyChainState) -> str:
    required = state.get("required_agents") or []
    if "WAREHOUSE" in required and not state.get("warehouse_assignment"):
        return "warehouse_agent"
    if "PROCESSOR" in required and not state.get("processor_assignment"):
        return "processor_agent"
    return "contract_signing"


def route_after_warehouse(state: MasterSupplyChainState) -> str:
    required = state.get("required_agents") or []
    if "PROCESSOR" in required and not state.get("processor_assignment"):
        return "processor_agent"
    return "contract_signing"


# ─────────────────────────────────────────────────────────────────────────────
# 4. COMPILE UNIFIED MASTER STATEGRAPH WITH CHECKPOINTER & INTERRUPT
# ─────────────────────────────────────────────────────────────────────────────

def build_master_supply_chain_graph(with_checkpointer: bool = True, checkpointer: Any = None):
    """
    Builds and compiles the canonical 12-node MasterAgriSupplyChainGraph.
    Enforces persistent checkpointer (PostgresSaver/AsyncPostgresSaver/MemorySaver) and HITL interrupt_before=['contract_signing'].
    """
    builder = StateGraph(MasterSupplyChainState)

    # 1. Add all 12 nodes
    builder.add_node("validate_intake", validate_intake_node)
    builder.add_node("policy_gatekeeper", policy_gatekeeper_node)
    builder.add_node("market_intelligence", market_intelligence_node)
    builder.add_node("candidate_matching", candidate_matching_node)
    builder.add_node("parallel_negotiation", parallel_negotiation_node)
    builder.add_node("deal_evaluation", deal_evaluation_node)
    builder.add_node("dependency_assessment", dependency_assessment_node)
    builder.add_node("transport_agent", transport_agent_node)
    builder.add_node("warehouse_agent", warehouse_agent_node)
    builder.add_node("processor_agent", processor_agent_node)
    builder.add_node("contract_signing", contract_signing_node)
    builder.add_node("workflow_completion", workflow_completion_node)

    # 2. Set entry point
    builder.set_entry_point("validate_intake")

    # 3. Primary flow edges
    builder.add_conditional_edges(
        "validate_intake",
        route_after_intake,
        {
            "policy_gatekeeper": "policy_gatekeeper",
            "workflow_completion": "workflow_completion",
        }
    )

    builder.add_edge("policy_gatekeeper", "market_intelligence")
    builder.add_edge("market_intelligence", "candidate_matching")
    builder.add_edge("candidate_matching", "parallel_negotiation")
    builder.add_edge("parallel_negotiation", "deal_evaluation")

    # Downstream logistics branching
    builder.add_conditional_edges(
        "deal_evaluation",
        route_after_deal_evaluation,
        {
            "dependency_assessment": "dependency_assessment",
            "processor_agent": "processor_agent",
            "workflow_completion": "workflow_completion",
        }
    )

    builder.add_conditional_edges(
        "dependency_assessment",
        route_after_dependencies,
        {
            "transport_agent": "transport_agent",
            "warehouse_agent": "warehouse_agent",
            "processor_agent": "processor_agent",
            "contract_signing": "contract_signing",
        }
    )

    builder.add_conditional_edges(
        "transport_agent",
        route_after_transport,
        {
            "warehouse_agent": "warehouse_agent",
            "processor_agent": "processor_agent",
            "contract_signing": "contract_signing",
        }
    )

    builder.add_conditional_edges(
        "warehouse_agent",
        route_after_warehouse,
        {
            "processor_agent": "processor_agent",
            "contract_signing": "contract_signing",
        }
    )

    builder.add_edge("processor_agent", "contract_signing")
    builder.add_edge("contract_signing", "workflow_completion")
    builder.add_edge("workflow_completion", END)

    # Compile with checkpointer and HITL interrupt gate
    if checkpointer is not None:
        active_checkpointer = checkpointer
    elif with_checkpointer:
        active_checkpointer = MemorySaver()
    else:
        active_checkpointer = None

    return builder.compile(
        checkpointer=active_checkpointer,
        interrupt_before=["contract_signing"]
    )


# Compile singleton master graph instance (MemorySaver default for instant sync/testing)
master_supply_chain_graph = build_master_supply_chain_graph(with_checkpointer=True)

_durable_checkpointer = None
_durable_pool = None
_transient_fallback_checkpointer = None

async def get_or_init_durable_checkpointer():
    """
    Returns an active AsyncPostgresSaver checkpointer if PostgreSQL is available,
    otherwise falls back gracefully to a non-sticky MemorySaver so later calls
    can automatically recover to PostgreSQL once reachable.
    """
    global _durable_checkpointer, _durable_pool, _transient_fallback_checkpointer
    if _durable_checkpointer is not None:
        try:
            loop = asyncio.get_running_loop()
            lock = getattr(_durable_checkpointer, "lock", None)
            if lock and getattr(lock, "_loop", None) and lock._loop != loop:
                _durable_checkpointer.lock = asyncio.Lock()
        except RuntimeError:
            pass
        return _durable_checkpointer

    try:
        from config.settings import settings
        db_url = getattr(settings, "DATABASE_URL", "")
        if "postgres" in db_url.lower():
            from psycopg_pool import AsyncConnectionPool
            from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
            pg_conninfo = db_url.replace("postgresql+asyncpg://", "postgresql://")
            pool = AsyncConnectionPool(
                conninfo=pg_conninfo,
                min_size=1,
                max_size=5,
                kwargs={"autocommit": True},
                open=False,
            )
            await pool.open()
            saver = AsyncPostgresSaver(pool)
            await saver.setup()
            _durable_pool = pool
            _durable_checkpointer = saver
            logger.info("Durable AsyncPostgresSaver initialized successfully for MasterGraph.")
            return _durable_checkpointer
    except Exception as exc:
        logger.warning(f"Could not initialize PostgreSQL checkpointer: {exc}. Using non-sticky MemorySaver fallback.")

    if _transient_fallback_checkpointer is None:
        _transient_fallback_checkpointer = MemorySaver()
    return _transient_fallback_checkpointer

async def get_durable_master_graph():
    """Returns a MasterAgriSupplyChainGraph instance compiled with the durable checkpointer."""
    cp = await get_or_init_durable_checkpointer()
    return build_master_supply_chain_graph(checkpointer=cp)
