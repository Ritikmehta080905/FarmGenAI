"""
tests/test_supply_chain_tools.py

Test Suite for Stage 2: Context-Sensitive Autonomous Tool Binding.
Verifies LangChain @tool decorators, typed Pydantic v2 schemas, and execution.
"""

import pytest
from backend.agents.tools.supply_chain_tools import (
    query_apmc_mandi_rates,
    calculate_transport_freight,
    allocate_warehouse_storage,
    evaluate_agro_processing,
    verify_counterparty_compliance,
    ALL_SUPPLY_CHAIN_TOOLS,
    get_tools_for_persona,
)


def test_01_tool_registration_and_schemas():
    """Verify all 5 tools are registered with valid Pydantic schemas and metadata."""
    assert len(ALL_SUPPLY_CHAIN_TOOLS) == 5
    tool_names = {t.name for t in ALL_SUPPLY_CHAIN_TOOLS}
    expected_names = {
        "query_apmc_mandi_rates",
        "calculate_transport_freight",
        "allocate_warehouse_storage",
        "evaluate_agro_processing",
        "verify_counterparty_compliance",
    }
    assert tool_names == expected_names
    for t in ALL_SUPPLY_CHAIN_TOOLS:
        assert t.description, f"Tool {t.name} missing description"
        assert t.args_schema is not None, f"Tool {t.name} missing args_schema"


@pytest.mark.asyncio
async def test_02_apmc_tool_execution():
    """Verify live APMC mandi rates querying via tool ainvoke."""
    res = await query_apmc_mandi_rates.ainvoke({"crop": "Soybean", "location": "Latur"})
    assert res["crop"] == "Soybean"
    assert res["location"] == "Latur"
    assert res["modal_price_per_kg"] > 0
    assert res["min_price_per_kg"] <= res["modal_price_per_kg"]
    assert res["max_price_per_kg"] >= res["modal_price_per_kg"]


@pytest.mark.asyncio
async def test_03_transport_freight_tool():
    """Verify transport freight tool evaluates routing and cost."""
    res = await calculate_transport_freight.ainvoke({
        "crop": "Tomato",
        "quantity_kg": 1500.0,
        "pickup_location": "Nashik APMC",
        "delivery_location": "Pune APMC",
        "refrigerated_required": True
    })
    assert res["status"] in ("ALLOCATED", "ALLOCATED_ESTIMATE")
    assert res["total_operating_cost"] > 0
    assert res["distance_km"] > 0
    assert res["refrigerated"] is True


@pytest.mark.asyncio
async def test_04_warehouse_storage_tool():
    """Verify warehouse allocation tool reserves bays and computes storage fees."""
    res = await allocate_warehouse_storage.ainvoke({
        "crop": "Soybean",
        "quantity_kg": 3000.0,
        "location": "Pune",
        "holding_days": 14,
        "refrigerated_required": False
    })
    assert res["status"] in ("CONFIRMED", "CONFIRMED_ESTIMATE", "COMPLETED")
    assert res["facility_name"]
    assert res["total_storage_cost"] > 0
    assert res["holding_days"] == 14


@pytest.mark.asyncio
async def test_05_agro_processing_tool():
    """Verify agro processing tool evaluates milling yield and conversion tariffs."""
    res = await evaluate_agro_processing.ainvoke({
        "crop": "Cotton",
        "quantity_kg": 5000.0,
        "location": "Maharashtra",
        "quality_grade": "Grade A",
        "moisture_pct": 7.5
    })
    assert res["status"] in ("FEASIBLE", "FEASIBLE_ESTIMATE", "COMPLETED")
    assert res["processor_name"]
    assert res["output_commodity"]
    assert res["processing_cost"] > 0
    assert res["estimated_recovery_pct"] > 0


@pytest.mark.asyncio
async def test_06_compliance_check_tool():
    """Verify counterparty compliance tool provides trust and KYC clearance."""
    res = await verify_counterparty_compliance.ainvoke({
        "counterparty_id": "buyer_test_01",
        "stakeholder_role": "BUYER",
        "transaction_value": 75000.0
    })
    assert res["compliance_status"] in ("APPROVED", "FLAGGED")
    assert res["trust_score"] >= 0
    assert res["risk_tier"] in ("LOW", "MEDIUM", "HIGH")


def test_07_persona_tool_filtering():
    """Verify persona-specific tool scoping adheres to least-privilege security."""
    buyer_tools = get_tools_for_persona("BUYER")
    farmer_tools = get_tools_for_persona("FARMER")
    transport_tools = get_tools_for_persona("TRANSPORT")
    warehouse_tools = get_tools_for_persona("WAREHOUSE")
    processor_tools = get_tools_for_persona("PROCESSOR")

    # Buyer has full visibility across tools
    assert len(buyer_tools) == 5

    # Farmer has market + warehouse + compliance (no freight carrier dispatch or industrial milling)
    farmer_names = {t.name for t in farmer_tools}
    assert "query_apmc_mandi_rates" in farmer_names
    assert "calculate_transport_freight" not in farmer_names
    assert "evaluate_agro_processing" not in farmer_names

    # Transport has carrier routing + compliance
    transport_names = {t.name for t in transport_tools}
    assert "calculate_transport_freight" in transport_names
    assert "evaluate_agro_processing" not in transport_names

    # Processor has milling + market rates + compliance
    processor_names = {t.name for t in processor_tools}
    assert "evaluate_agro_processing" in processor_names
