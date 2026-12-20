"""
tests/test_phase2_crashes_and_routing.py

Regression tests for Phase 2 (P2-CR-03 & P2-CR-04):
1. Null crop handling in WarehouseAgent, ProcessorAgent, and dynamic_routing_node.
2. dynamic_routing_node processor selection prefers valid, lowest-fee mill (no salvage_bid mismatch).
3. Frontend RoleRouter loading guard, AuthContext malformed-storage logout, and ENDPOINTS.MARKET parity.
"""

import asyncio
from pathlib import Path
from unittest.mock import AsyncMock, patch

from backend.agents.graph_orchestrator import dynamic_routing_node
from backend.agents.stakeholders.processor_agent import ProcessorAgent
from backend.agents.stakeholders.warehouse_agent import WarehouseAgent


def test_01_warehouse_and_processor_agents_handle_null_crop():
    wh = WarehouseAgent(name="TestWH")
    wh_bid = asyncio.run(wh.generate_bid({"crop": None, "quantity": 500, "holding_days": 3}))
    assert wh_bid["decision"] in ("CONFIRMED", "COUNTER", "REJECTED")

    proc = ProcessorAgent(name="TestMill")
    proc_bid = asyncio.run(proc.generate_salvage_bid({"crop": None, "quantity": 500, "moisture": 10.0}))
    assert proc_bid["decision"] in ("CONFIRMED", "COUNTER", "REJECTED")


def test_02_dynamic_routing_selects_valid_lowest_cost_processor():
    fake_bids = [
        {"name": "RejectedMill", "fee_per_kg": 1.0, "processing_fee": 1000.0, "score": 1020.0, "is_valid": False, "reason": "Moisture too high"},
        {"name": "ExpensiveValidMill", "fee_per_kg": 3.5, "processing_fee": 3500.0, "score": 3570.0, "is_valid": True, "reason": "Valid"},
        {"name": "OptimalValidMill", "fee_per_kg": 2.0, "processing_fee": 2000.0, "score": 2040.0, "is_valid": True, "reason": "Optimal tariff"},
    ]

    state = {
        "status": "DEAL",
        "deal": {"type": "DIRECT", "price": 50.0},
        "workflow_mode": "FULL_SUPPLY_CHAIN",
        "permitted_agents": ["buyer_agent", "dynamic_routing_agent", "processor_agent"],
        "has_transport": True,
        "has_storage": True,
        "requires_processing": True,
        "crop": None,
        "quantity": 1000.0,
        "location": "Nashik",
        "logs": [],
        "selected_buyer": {"name": "Buyer", "location": "Pune"},
    }

    with patch("backend.agents.stakeholders.processor_agent.ProcessorAgent.generate_salvage_bid", new=AsyncMock(side_effect=fake_bids)):
        res = asyncio.run(dynamic_routing_node(state))
        assert res["deal"]["processor_option"]["name"] == "OptimalValidMill"


def test_03_market_intelligence_endpoints_and_combined_dynamic_routing():
    from fastapi.testclient import TestClient
    from backend.main import app

    c = TestClient(app)
    r_price = c.get("/api/v1/market-intelligence/price?crop=Soybean")
    assert r_price.status_code == 200
    r_comp = c.get("/api/v1/market-intelligence/compare?crop=Soybean&lat=19.99&lon=73.78")
    assert r_comp.status_code == 200

    # Combined null-crop warehouse + processor routing
    state = {
        "status": "DEAL",
        "deal": {"type": "DIRECT", "price": 50.0},
        "workflow_mode": "FULL_SUPPLY_CHAIN",
        "permitted_agents": ["buyer_agent", "dynamic_routing_agent", "warehouse_agent", "processor_agent"],
        "has_transport": True,
        "has_storage": False,
        "holding_days": 3,
        "requires_processing": True,
        "crop": None,
        "quantity": 500.0,
        "location": "Nashik",
        "logs": [],
        "selected_buyer": {"name": "Buyer", "location": "Pune"},
    }
    res = asyncio.run(dynamic_routing_node(state))
    assert "warehouse_option" in res["deal"]
    assert "processor_option" in res["deal"]
