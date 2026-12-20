"""
tests/test_warehouse_location_safety.py
------------------------------------------------------------------------
Targeted Regression Suite for Warehouse Location Resolution & Safety Fixes.

Verifies:
  1. Prompt location extraction across punctuation, state qualifiers, and hyphens:
     - 'in Nashik for 10 days' -> Nashik
     - 'in Pune APMC for 5 days' -> Pune APMC
     - 'in Latur, Maharashtra for 14 days' -> Latur, Maharashtra
     - 'in Latur-APMC for 10 days' -> Latur-APMC
  2. Missing location returns structured MISSING_INPUT and blocks warehouse workflow invocation.
  3. Conflicting / ambiguous locations return AMBIGUOUS_INPUT and block allocation.
  4. Trusted workflow-state location resolution is honored where permitted, but broad
     regions ('Maharashtra') are rejected without silent arbitrary allocation.
  5. Missing / malformed tool arguments produce safe structured failure, not fabricated location.
"""

import pytest
from unittest.mock import patch, AsyncMock

from backend.agents.tools.supply_chain_tools import (
    execute_autonomous_tool_selection,
    allocate_warehouse_storage,
    resolve_warehouse_location,
)


# =============================================================================
# 1. Prompt Location Extraction Tests
# =============================================================================

def test_extract_nashik():
    prompt = "Allocate cold storage for 1000kg tomatoes in Nashik for 10 days"
    loc, err, mode = resolve_warehouse_location(prompt)
    assert loc == "Nashik"
    assert err is None
    assert mode == "PROMPT_EXTRACTION"


def test_extract_pune_apmc():
    prompt = "Book cold storage for 2000kg onions in Pune APMC for 5 days"
    loc, err, mode = resolve_warehouse_location(prompt)
    assert loc == "Pune APMC"
    assert err is None
    assert mode == "PROMPT_EXTRACTION"


def test_extract_latur_comma_maharashtra():
    prompt = "Reserve warehouse storage for 2500kg soybean in Latur, Maharashtra for 14 days"
    loc, err, mode = resolve_warehouse_location(prompt)
    assert loc == "Latur, Maharashtra"
    assert err is None
    assert mode == "PROMPT_EXTRACTION"


def test_extract_latur_hyphen_apmc():
    prompt = "Need dry warehouse storage for 3000kg jowar in Latur-APMC for 10 days"
    loc, err, mode = resolve_warehouse_location(prompt)
    assert loc == "Latur-APMC"
    assert err is None
    assert mode == "PROMPT_EXTRACTION"


# =============================================================================
# 2. Autonomous Tool Selection Workflow Invariants & Mock Verification
# =============================================================================

@pytest.mark.asyncio
async def test_no_location_returns_missing_input_and_blocks_allocation():
    """
    When no destination location is provided in prompt, tool args, or workflow state:
    Returns structured MISSING_INPUT with missing_fields=['location'].
    Must NOT execute warehouse allocation.
    """
    prompt = "Allocate cold storage for 1000kg tomatoes for 10 days"

    with patch("backend.agents.warehouse_agent.workflow.run_warehouse_workflow", new_callable=AsyncMock) as mock_wh:
        res = await execute_autonomous_tool_selection(prompt, persona="BUYER", force_fallback=True)

        # Assert returned result
        assert res["status"] == "MISSING_INPUT"
        assert res["tool"] == "allocate_warehouse_storage"
        assert "location" in res.get("missing_fields", [])
        assert "location" in res.get("error", "").lower()

        # Assert warehouse workflow was NOT invoked
        assert mock_wh.called is False, "Warehouse allocation must not be invoked when location is missing"


@pytest.mark.asyncio
async def test_conflicting_locations_returns_ambiguous_and_blocks_allocation():
    """
    When conflicting locations are supplied (e.g. 'Pune or Nashik'):
    Returns AMBIGUOUS_INPUT and must NOT execute warehouse allocation.
    """
    prompt = "Book cold storage for 1000kg tomatoes in Pune or Nashik for 10 days"

    with patch("backend.agents.warehouse_agent.workflow.run_warehouse_workflow", new_callable=AsyncMock) as mock_wh:
        res = await execute_autonomous_tool_selection(prompt, persona="BUYER", force_fallback=True)

        assert res["status"] == "AMBIGUOUS_INPUT"
        assert res["tool"] == "allocate_warehouse_storage"
        assert "ambiguous" in res.get("error", "").lower() or "conflicting" in res.get("error", "").lower()

        # Assert warehouse workflow was NOT invoked
        assert mock_wh.called is False, "Warehouse allocation must not be invoked on ambiguous locations"


@pytest.mark.asyncio
async def test_trusted_workflow_state_location_used_when_prompt_omits_it():
    """
    When prompt omits location, but trusted workflow state provides a specific destination:
    Resolves location from workflow state and executes allocation.
    """
    prompt = "Allocate cold storage for 1000kg tomatoes for 10 days"
    state = {"delivery_location": "Pune", "workflow_id": "wf_test_01"}

    res = await execute_autonomous_tool_selection(
        prompt,
        persona="BUYER",
        force_fallback=True,
        workflow_state=state
    )

    assert res["status"] == "SUCCESS"
    assert res["tool"] == "allocate_warehouse_storage"
    assert res["arguments"]["location"] == "Pune"
    assert res["result"]["status"] in ("CONFIRMED", "CONFIRMED_ESTIMATE", "COMPLETED")


@pytest.mark.asyncio
async def test_broad_workflow_state_maharashtra_rejected_without_arbitrary_allocation():
    """
    When workflow state has generic 'Maharashtra', it must NOT be substituted as a facility destination.
    Must return MISSING_INPUT and block allocation.
    """
    prompt = "Allocate cold storage for 1000kg tomatoes for 10 days"
    state = {"delivery_location": "Maharashtra", "workflow_id": "wf_test_02"}

    with patch("backend.agents.warehouse_agent.workflow.run_warehouse_workflow", new_callable=AsyncMock) as mock_wh:
        res = await execute_autonomous_tool_selection(
            prompt,
            persona="BUYER",
            force_fallback=True,
            workflow_state=state
        )

        assert res["status"] == "MISSING_INPUT"
        assert "location" in res.get("missing_fields", [])
        assert mock_wh.called is False, "Must not allocate facility based on broad 'Maharashtra'"


@pytest.mark.asyncio
async def test_direct_tool_rejects_broad_or_malformed_location():
    """
    Direct invocation of allocate_warehouse_storage with 'Maharashtra' or empty location:
    Returns structured REJECTED_LOCATION with zero cost, not a fabricated booking.
    """
    # 1. Broad Maharashtra
    res_broad = await allocate_warehouse_storage.ainvoke({
        "crop": "Soybean",
        "quantity_kg": 2000.0,
        "location": "Maharashtra",
        "holding_days": 10,
        "refrigerated_required": False
    })
    assert res_broad["status"] == "REJECTED_LOCATION"
    assert res_broad["total_storage_cost"] == 0.0
    assert res_broad["facility_name"] is None

    # 2. Empty string
    res_empty = await allocate_warehouse_storage.ainvoke({
        "crop": "Soybean",
        "quantity_kg": 2000.0,
        "location": "",
        "holding_days": 10,
        "refrigerated_required": False
    })
    assert res_empty["status"] == "REJECTED_LOCATION"
    assert res_empty["total_storage_cost"] == 0.0


@pytest.mark.asyncio
async def test_explicit_valid_tool_arg_not_silently_replaced():
    """
    Explicit tool argument 'Nashik' is preserved even if user prompt mentions another locality.
    """
    loc, err, mode = resolve_warehouse_location(
        user_prompt="Store in Pune for 10 days",
        explicit_arg="Nashik"
    )
    assert loc == "Nashik"
    assert mode == "EXPLICIT_ARG"
    assert err is None
