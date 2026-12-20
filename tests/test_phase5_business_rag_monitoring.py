"""
tests/test_phase5_business_rag_monitoring.py

Regression tests for Phase 5 (`P5-BIZ-01`, `P5-BIZ-02`, `P5-RAG-01`, `P5-MON-01`):
1. MasterGraph canonical landed cost formula parity.
2. Warehouse PERISHABLE_CROPS includes Onion in both workflow and validator.
3. Processor workflow 2-tier moisture conditioning surcharge & ceiling parity.
4. Statutory benchmarks synced between core constants and negotiation_service.
5. Transport RAG query_transport_knowledge & canonical collection usage.
6. Custom Prometheus counters & valid Grafana provisioning/dashboard files.
"""

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

from fastapi.testclient import TestClient


def test_01_master_graph_uses_canonical_landed_cost():
    from backend.agents.master_graph import candidate_matching_node

    state = {
        "crop": "Soybean",
        "quantity": 1000.0,
        "target_price": 48.0,
        "location": "Pune",
        "candidates": [{"name": "Farmer A", "price": 50.0, "distance_km": 100.0, "match_score": 90.0}],
        "logs": [],
        "emitted_events": [],
    }
    res = asyncio.run(candidate_matching_node(state))
    c = res["candidates"][0]
    expected_freight_total = max(650.0, round(100.0 * 6.50 + 1000.0 * 0.35, 2))  # 1000.0
    expected_freight_kg = round(expected_freight_total / 1000.0, 2)  # 1.0
    expected_cess = round(50.0 * 0.01, 2)  # 0.5
    assert c["freight_per_kg"] == expected_freight_kg
    assert c["apmc_cess_per_kg"] == expected_cess
    assert c["landed_cost_per_kg"] == round(50.0 + expected_freight_kg + expected_cess, 2)


def test_02_warehouse_perishable_includes_onion():
    from backend.agents.warehouse_agent.workflow import PERISHABLE_CROPS as WF_PERISHABLE, run_warehouse_workflow
    from backend.agents.stakeholders.warehouse_agent import PERISHABLE_CROPS as VAL_PERISHABLE, WarehouseValidator

    assert "onion" in WF_PERISHABLE
    assert "onion" in VAL_PERISHABLE

    wf_res = asyncio.run(run_warehouse_workflow({
        "crop": "Onion",
        "quantity_kg": 1000.0,
        "holding_days": 5,
        "location": "Nashik",
    }))
    assert wf_res["status"] == "COMPLETED"
    assert "cold" in wf_res["selected_option"]["type"].lower()

    validator = WarehouseValidator()
    ok, _, corrected = validator.validate(
        {"decision": "CONFIRMED", "storage_type": "Dry Warehouse", "daily_rate_per_kg": 0.02, "bid_price": 100.0},
        {"crop": "Onion", "quantity": 1000.0, "holding_days": 5, "shelf_life": 20},
    )
    assert ok is False
    assert corrected["decision"] == "REJECTED"


def test_03_processor_workflow_2tier_moisture_conditioning():
    from backend.agents.processor_agent.workflow import run_processor_workflow

    # Tier 1: within +3.0% grace band (Soybean ceiling=12.0%, 13.5% -> +1.5% * 0.40 = +0.60/kg)
    res_grace = asyncio.run(run_processor_workflow({
        "crop": "Soybean",
        "quantity_kg": 1000.0,
        "moisture": 13.5,
        "location": "Latur",
    }))
    assert res_grace["status"] == "COMPLETED"
    assert any("conditioning surcharge" in w.lower() for w in res_grace.get("warnings", []))

    # Tier 2: > ceiling + 3.0% (Soybean 16.0%) -> hard reject
    res_fail = asyncio.run(run_processor_workflow({
        "crop": "Soybean",
        "quantity_kg": 1000.0,
        "moisture": 16.0,
        "location": "Latur",
    }))
    assert res_fail["status"] == "FAILED"
    assert res_fail["decision"] == "REJECTED_QUALITY"


def test_04_statutory_benchmarks_in_sync():
    from backend.core.constants import STATUTORY_BENCHMARKS as CONST_BENCH
    from backend.services.negotiation_service import STATUTORY_BENCHMARKS as NEG_BENCH

    for crop, neg_info in NEG_BENCH.items():
        c_info = CONST_BENCH[crop]
        c_kg = c_info["benchmark"] / 100.0 if c_info.get("unit") == "per_quintal" else c_info["benchmark"]
        assert abs(c_kg - neg_info["benchmark"]) < 1e-6, f"Benchmark drift for {crop}: {c_kg} vs {neg_info['benchmark']}"


def test_05_transport_rag_and_ingest_alignment():
    from backend.services.rag_service import rag_service

    fake_doc = MagicMock()
    fake_doc.page_content = "Cold-chain reefer transport spec for Onion Nashik->Mumbai"
    fake_doc.metadata = {"provider_name": "AgriExpress", "source": "transporters.json"}

    fake_vs = MagicMock()
    fake_vs.similarity_search.return_value = [fake_doc]

    with patch.dict(rag_service.vectorstores, {"transport_knowledge": fake_vs}):
        hits = rag_service.query_transport_knowledge("Onion cold truck Nashik", vehicle_type="Truck", n_results=2)
        assert len(hits) == 1
        assert hits[0]["provider_name"] == "AgriExpress"


def test_06_prometheus_metrics_and_grafana_files():
    from backend.main import app
    from backend.core.metrics import NEGOTIATIONS_STARTED

    NEGOTIATIONS_STARTED.labels(workflow_mode="FULL_SUPPLY_CHAIN").inc(0)
    client = TestClient(app)
    r = client.get("/metrics")
    assert r.status_code == 200
    assert "farmgenai_negotiations_started_total" in r.text

    # Verify Grafana provisioning & dashboard JSON exist cleanly in repo (host or mounted if present)
    root = Path(__file__).resolve().parents[1]
    ds_file = root / "monitoring/grafana/provisioning/datasources/prometheus.yml"
    dash_cfg = root / "monitoring/grafana/provisioning/dashboards/dashboards.yml"
    dash_json = root / "monitoring/grafana/dashboards/farmgenai_overview.json"
    if ds_file.exists():
        assert "http://prometheus:9090" in ds_file.read_text(encoding="utf-8")
        assert "/var/lib/grafana/dashboards" in dash_cfg.read_text(encoding="utf-8")
        parsed = json.loads(dash_json.read_text(encoding="utf-8"))
        assert parsed["title"] == "FarmGenAI Platform Overview" and len(parsed["panels"]) >= 4
