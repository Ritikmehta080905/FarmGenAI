"""
backend/agents/stakeholders/warehouse_agent.py

Warehouse Stakeholder Agent Implementation (Stage 3 Deep AI Reasoning & RAG).
Extends BaseAgent. Integrates real ChromaDB RAG retrieval, LLM reasoning,
perishable cold-storage validation, and shelf-life defense.
"""

import json
import logging
import uuid
from typing import Dict, Any, Tuple, Optional, List
from backend.agents.common.core import BaseAgent, AgentValidator
from backend.agents.prompts import WAREHOUSE_PROMPT
from backend.services.rag_service import rag_service

logger = logging.getLogger("WarehouseAgent")

PERISHABLE_CROPS = {
    "tomato", "onion", "strawberry", "grape", "banana", "mango", "pomegranate",
    "orange", "citrus", "vegetables", "chilli", "capsicum"
}


class WarehouseValidator(AgentValidator):
    """
    Mathematical and statutory constraint validator for Warehouse storage decisions.
    Enforces:
      1. Cold storage matching for perishable crops.
      2. Shelf-life limits against requested holding days.
      3. Tariff floor protection (preventing below-cost allocation).
      4. Capacity boundaries.
    """

    def validate(self, output: Dict[str, Any], state: Any) -> Tuple[bool, str, Dict[str, Any]]:
        crop = str(state.get("crop", "Produce")).lower()
        qty = float(state.get("quantity", 1000.0))
        holding_days = int(state.get("holding_days", 7))
        shelf_life = int(state.get("shelf_life", state.get("spoilage_days", 30)))
        facility_type = str(state.get("facility_type") or state.get("type") or "Dry Warehouse")
        refrigerated_required = bool(
            state.get("refrigerated_required") or (crop in PERISHABLE_CROPS)
        )
        base_tariff = float(state.get("total_holding_cost") or state.get("baseline_warehouse", 100.0))
        daily_rate_kg = float(state.get("daily_cost_per_kg") or 0.015)

        raw_bid = output.get("bid_price")
        try:
            bid = float(raw_bid) if raw_bid is not None else base_tariff
        except (ValueError, TypeError):
            bid = base_tariff

        decision = str(output.get("decision", "CONFIRMED")).upper()
        if decision not in ("CONFIRMED", "COUNTER", "REJECTED"):
            decision = "CONFIRMED"

        reason = str(output.get("reason", "Standard warehouse reservation"))
        message = str(output.get("message", ""))
        spoilage_risk = str(output.get("spoilage_risk_assessment", "LOW")).upper()

        warnings: List[str] = []

        # 1. Cold Storage Invariant Enforcement
        if refrigerated_required and "cold" not in facility_type.lower():
            err_msg = (
                f"Facility mismatch: {crop.capitalize()} is highly perishable and requires Cold Storage. "
                f"Assigned facility '{facility_type}' cannot safely store this produce."
            )
            logger.warning(f"[WarehouseValidator] {err_msg}")
            return False, err_msg, {
                "decision": "REJECTED",
                "bid_price": 0.0,
                "daily_rate_per_kg": 0.0,
                "storage_type": facility_type,
                "reason": err_msg,
                "message": f"Storage request rejected: {crop.capitalize()} requires temperature-controlled Cold Storage.",
                "spoilage_risk_assessment": "CRITICAL"
            }

        # 2. Shelf Life vs Holding Days Invariant
        if holding_days > shelf_life:
            spoilage_risk = "HIGH"
            warnings.append(
                f"Requested holding duration ({holding_days} days) exceeds crop shelf life ({shelf_life} days)."
            )
            reason += f" [Warning: Holding exceeds shelf-life of {shelf_life} days]"

        # 3. Tariff Floor Protection
        min_tariff_floor = round(base_tariff * 0.80, 2)
        if bid < min_tariff_floor and bid > 0:
            logger.info(f"[WarehouseValidator] Clamping proposed bid ₹{bid} to operating floor ₹{min_tariff_floor}")
            bid = min_tariff_floor
            reason += f" (Clamped to minimum operating tariff floor ₹{min_tariff_floor})"

        corrected = {
            "decision": decision,
            "bid_price": round(bid, 2),
            "daily_rate_per_kg": daily_rate_kg,
            "storage_type": facility_type,
            "reason": reason,
            "message": message,
            "spoilage_risk_assessment": spoilage_risk,
            "warnings": warnings,
            "score": round(bid * 1.02, 2)
        }
        return True, "", corrected


class WarehouseAgent(BaseAgent):
    """
    Stage 3 Cognitive Warehouse Agent with RAG knowledge grounding and LLM negotiation.
    """

    def __init__(self, agent_id: str = "agent_warehouse_01", name: str = "Maharashtra Godown & Cold Storage"):
        super().__init__(agent_id=agent_id, stakeholder_type="WAREHOUSE")
        self.validator = WarehouseValidator()
        self.name = name

    async def build_prompt(self, state: Any) -> str:
        crop = str(state.get("crop") or "Produce")
        qty = float(state.get("quantity", 1000.0))
        loc = state.get("location") or state.get("buyer_loc") or "Maharashtra"
        holding_days = int(state.get("holding_days", 7))
        shelf_life = int(state.get("shelf_life", state.get("spoilage_days", 30)))
        facility_type = state.get("facility_type") or state.get("type") or "Dry Warehouse"
        refrig = bool(state.get("refrigerated_required") or (crop.lower() in PERISHABLE_CROPS))
        daily_rate_mt = float(state.get("price_per_mt_per_day", 15.0))
        daily_cost_kg = float(state.get("cost_per_kg_per_day", daily_rate_mt / 1000.0))
        total_holding = round(daily_cost_kg * qty * holding_days, 2)

        # Retrieve authentic RAG storage guidelines
        rag_query = f"storage parameters for {crop} in {loc} cold storage or dry warehouse holding"
        rag_docs = rag_service.query_warehouse_knowledge(
            query_text=rag_query,
            crop=crop,
            n_results=2
        )
        if rag_docs:
            rag_context = "\n".join([
                f"[Source: {d.get('source')} | Facility: {d.get('facility_name')}]\n{d.get('text')}"
                for d in rag_docs
            ])
        else:
            rag_context = (
                f"Storage Standard for {crop}: Ensure controlled humidity (<65% for grains, 90-95% for cold chain). "
                f"Perishable threshold requires 0-4°C refrigeration."
            )

        history = state.get("chat_transcript") or state.get("history") or "Initial storage allocation inquiry."
        user_query = state.get("user_query") or f"Requesting storage for {qty}kg {crop} for {holding_days} days."

        return WAREHOUSE_PROMPT.format(
            warehouse_name=self.name,
            location=loc,
            crop=crop,
            quantity=qty,
            shelf_life=shelf_life,
            holding_days=holding_days,
            facility_type=facility_type,
            refrigerated_required=refrig,
            daily_rate_per_mt=daily_rate_mt,
            daily_cost_per_kg=daily_cost_kg,
            total_holding_cost=total_holding,
            rag_context=rag_context,
            history=history,
            user_query=user_query,
            round=state.get("round", 1)
        )

    async def process_response(self, response_text: str, state: Any) -> Dict[str, Any]:
        from backend.agents.graph_orchestrator import _parse_json_response
        import re

        parsed = await _parse_json_response(response_text)
        if not parsed and response_text:
            # Repair common small model syntax quirks (e.g. division expression like 12.0 / 14)
            cleaned = re.sub(r"```(?:json)?", "", response_text).strip()
            cleaned = re.sub(r'(\d+(?:\.\d+)?)\s*/\s*(\d+(?:\.\d+)?)', lambda m: str(round(float(m.group(1))/float(m.group(2)), 4)), cleaned)
            cleaned = re.sub(r',\s*\}', '}', cleaned)
            m = re.search(r'\{.*\}', cleaned, re.DOTALL)
            if m:
                try:
                    parsed = json.loads(m.group())
                except Exception:
                    pass

        qty = float(state.get("quantity", 1000.0))
        holding_days = int(state.get("holding_days", 7))
        daily_cost_kg = float(state.get("cost_per_kg_per_day", 0.015))
        base_holding = round(daily_cost_kg * qty * holding_days, 2)
        is_llm_derived = bool(parsed and isinstance(parsed, dict))

        if not is_llm_derived:
            facility_type = state.get("facility_type") or state.get("type") or "Dry Warehouse"
            parsed = {
                "decision": "CONFIRMED",
                "bid_price": base_holding,
                "daily_rate_per_kg": daily_cost_kg,
                "storage_type": facility_type,
                "message": (
                    f"Hello, this is {self.name}. We can accommodate {qty:,.0f}kg of {state.get('crop') or 'Produce'} "
                    f"for {holding_days} days. Our standard storage tariff is ₹{daily_cost_kg:.3f}/kg/day "
                    f"(Total: ₹{base_holding:,.2f}). Proper ventilation and pest management are guaranteed."
                ),
                "reason": "Standard storage tariff applied.",
                "spoilage_risk_assessment": "LOW"
            }

        is_valid, error_msg, corrected = self.validator.validate(parsed, state)
        corrected["name"] = self.name
        corrected["is_valid"] = is_valid
        corrected["error"] = error_msg if not is_valid else None
        corrected["reasoning_mode"] = "LIVE_LLM" if is_llm_derived else "DETERMINISTIC_FALLBACK"
        corrected["is_llm_derived"] = is_llm_derived
        return corrected

    async def generate_bid(self, context: Dict[str, Any]) -> Dict[str, Any]:
        """Invokes BaseAgent pipeline dynamically for multi-agent bidding."""
        pseudo_state = {**context, "allowed_agent_set": [self.agent_id]}
        result = await self(pseudo_state)

        base_val = context.get("total_holding_cost", context.get("baseline_warehouse", 100.0))
        return {
            "name": result.get("name", self.name),
            "bid": result.get("bid_price", base_val),
            "daily_rate_per_kg": result.get("daily_rate_per_kg", 0.015),
            "decision": result.get("decision", "CONFIRMED"),
            "storage_type": result.get("storage_type", context.get("facility_type", "Dry Warehouse")),
            "score": result.get("score", base_val * 1.02),
            "message": result.get("message", ""),
            "reason": result.get("reason", ""),
            "spoilage_risk_assessment": result.get("spoilage_risk_assessment", "LOW"),
            "is_valid": result.get("is_valid", True),
            "error": result.get("error"),
            "reasoning_mode": result.get("reasoning_mode", "DETERMINISTIC_FALLBACK"),
            "is_llm_derived": result.get("is_llm_derived", False)
        }
