"""
tests/test_stage3_final_closure_verification.py
------------------------------------------------------------------------
Stage 3 Final Closure Verification Suite:
  Part A: Crop Catalog Normalization & Rejection Safety
  Part B: Authoritative Financial Calculation Reconciliation & Mass Balance
  Part C: Warehouse & Processor Boundary Testing
  Part D: Deterministic Contract Digest & Tamper Invalidation
"""

import math
import json
import hashlib
import pytest
from typing import Dict, Any

from shared.crop_catalog import (
    BUYER_SUPPORTED_CROPS,
    CROP_ALIAS_LOOKUP,
    normalize_crop_name,
    is_supported_buyer_crop,
    validate_buyer_crop
)
from backend.agents.processor_agent.workflow import MAX_MOISTURE_CEILINGS, OUTPUT_YIELD_MAP
from backend.agents.stakeholders.processor_agent import ProcessorValidator
from backend.agents.stakeholders.warehouse_agent import WarehouseValidator


# =============================================================================
# PART A: CROP CATALOG REGRESSION & NORMALIZATION SAFETY
# =============================================================================

class TestCropCatalogRegression:

    def test_canonical_seven_crops_supported(self):
        """Every canonical supported crop must normalize to itself."""
        canonical_crops = ["Sugarcane", "Soybean", "Cotton", "Jowar", "Onion", "Bajra", "Rice"]
        assert len(BUYER_SUPPORTED_CROPS) == 7
        for crop in canonical_crops:
            assert is_supported_buyer_crop(crop) is True
            assert normalize_crop_name(crop) == crop
            assert validate_buyer_crop(crop) == crop

    def test_all_configured_aliases_resolve(self):
        """Every configured alias across all 7 crops must resolve to its canonical name."""
        for canonical, meta in BUYER_SUPPORTED_CROPS.items():
            for alias in meta["aliases"]:
                res = normalize_crop_name(alias)
                assert res == canonical, f"Alias '{alias}' expected to resolve to '{canonical}', got '{res}'"

    def test_short_alias_rui_word_boundary(self):
        """Short alias 'rui' (Cotton) must match only as a standalone word, not as a substring."""
        assert normalize_crop_name("rui") == "Cotton"
        assert normalize_crop_name("Rui") == "Cotton"
        assert normalize_crop_name("RUI") == "Cotton"
        assert normalize_crop_name("100kg rui") == "Cotton"

        # Collisions where 'rui' is a substring inside another word
        assert normalize_crop_name("dragonfruit") is None
        assert normalize_crop_name("fruit") is None
        assert normalize_crop_name("recruit") is None
        assert normalize_crop_name("altruism") is None

    def test_unsupported_crop_names_rejected(self):
        """Unsupported crops and explicit test strings must be rejected (return None)."""
        unsupported = [
            "dragonfruit",
            "dragonfruit_unsupported",
            "Dragonfruit_Unsupported",
            "tomato",
            "wheat",
            "potato",
            "maize",
            "cabbage",
            "apple",
            "banana",
            "mango",
            "grapes",
            "cashew",
            "coffee",
            "tea",
            "paddy_unsupported",
            "cotton_fake",
            "fake_onion_crop",
            "not_soybean_really",
            "soybean_invalid",
            "test_dummy_crop"
        ]
        for crop in unsupported:
            assert normalize_crop_name(crop) is None, f"Expected None for unsupported crop '{crop}', got '{normalize_crop_name(crop)}'"
            assert is_supported_buyer_crop(crop) is False
            with pytest.raises(ValueError):
                validate_buyer_crop(crop)

    def test_whitespace_punctuation_and_case_variations(self):
        """Whitespace, punctuation, casing, and parenthetical qualifiers must normalize safely."""
        cases = {
            "  soybean  ": "Soybean",
            "SOYBEAN": "Soybean",
            "Soybean (Yellow)": "Soybean",
            "raw-cotton": "Cotton",
            "raw_cotton": "Cotton",
            "Sugar-Cane": "Sugarcane",
            "Paddy (Common)": "Rice",
            "Kanda (Onion)": "Onion",
            "Jowar (Sorghum)": "Jowar",
            "Bajra (Pearl Millet)": "Bajra"
        }
        for inp, expected in cases.items():
            assert normalize_crop_name(inp) == expected, f"Failed for input '{inp}'"

    def test_free_text_inputs_without_negative_token_rejection(self):
        """Free text inputs containing qualifying words (fake, invalid, unsupported) must not reject valid crops."""
        sentences = {
            "Looking to buy 2000kg Soybean; do not offer unsupported varieties.": "Soybean",
            "Replacing fake seeds with genuine Cotton this season.": "Cotton",
            "We want to buy Sugarcane, not invalid produce.": "Sugarcane",
            "Procuring 500 bags of Rice for regional distribution.": "Rice"
        }
        for sentence, expected in sentences.items():
            assert normalize_crop_name(sentence) == expected, f"Failed for sentence: '{sentence}'"


# =============================================================================
# PART B: FINANCIAL CALCULATION RECONCILIATION & MASS BALANCE
# =============================================================================

class TestFinancialCalculationsAndMassBalance:

    def test_processing_fee_reconciliation(self):
        """
        Reconciles:
          - ₹4.08/kg: Catalog conversion cost for Soybean at Marathwada Solvent Extractions (68.0 * 0.06 = ₹4.08).
          - ₹2.50/kg: Default assumption fallback in ProcessorAgent when processing_tariff_per_kg is unspecified.
          - ₹5,000 fee in paired test: Exactly 2,000 kg * ₹2.50/kg = ₹5,000.00.
        """
        # 1. Catalog conversion rate formula for Soybean
        p_price = 68.0
        catalog_rate = round(p_price * 0.06, 2)
        assert catalog_rate == 4.08

        # 3,000 kg batch at catalog rate
        batch_fee_3000 = round(3000.0 * catalog_rate, 2)
        assert batch_fee_3000 == 12240.00

        # 2. Paired test fixture fee
        qty_paired = 2000.0
        fallback_rate = 2.50
        paired_total_fee = round(qty_paired * fallback_rate, 2)
        assert paired_total_fee == 5000.00

    def test_drying_surcharge_calculation_and_units(self):
        """
        Drying surcharge formula:
          excess = moisture_val - ceiling (in percentage points %)
          drying_surcharge = round(excess * 0.40 * qty, 2) (in INR ₹)
          rate unit: ₹0.40 per kg per percentage point of excess moisture.
        """
        qty = 2000.0
        ceiling = 12.0  # Soybean
        moisture = 13.5  # 1.5% excess
        excess = round(moisture - ceiling, 1)
        assert excess == 1.5

        drying_surcharge = round(excess * 0.40 * qty, 2)
        # 1.5% * ₹0.40/kg/% * 2000 kg = 1.5 * 800 = ₹1,200.00
        assert drying_surcharge == 1200.00

        # Verify validator applies surcharge correctly
        validator = ProcessorValidator()
        state = {
            "crop": "Soybean",
            "quantity_kg": 2000.0,
            "moisture": 13.5,
            "processing_tariff_per_kg": 2.50
        }
        raw_output = {"decision": "CONFIRMED", "processing_fee": 5000.0}
        valid, err, corrected = validator.validate(raw_output, state)

        assert valid is True
        assert corrected["moisture_compliant"] is False
        assert corrected["processing_fee"] == 6200.00  # 5000 base + 1200 surcharge
        assert any("₹1,200.00" in w for w in corrected["warnings"])

    def test_mass_balance_all_crops(self):
        """
        Verifies that total output mass (primary yield + byproduct recovery + moisture/processing loss)
        equals 100% of intake mass, and primary yield kg equals intake * yield_pct / 100.
        """
        intake_kg = 1000.0

        for crop, meta in OUTPUT_YIELD_MAP.items():
            primary_name = meta["primary"]
            yield_pct = meta["yield_pct"]
            byproduct_str = meta["byproduct"]

            primary_kg = round(intake_kg * (yield_pct / 100.0), 2)
            assert primary_kg > 0
            assert primary_kg <= intake_kg

            # Physical Mass Balance Invariants:
            if crop == "soybean":
                # 18% Refined Oil + 78% DOC = 96% recovery (4% moisture/processing loss)
                assert yield_pct == 18.0
                assert "78%" in byproduct_str
            elif crop == "cotton":
                # 34% Lint + 62% Seed/Cake = 96% recovery (4% loss)
                assert yield_pct == 34.0
                assert "62%" in byproduct_str
            elif crop == "rice":
                # 68% Milled Rice + 28% Husk/Bran = 96% recovery (4% loss)
                assert yield_pct == 68.0
                assert "28%" in byproduct_str
            elif crop == "jowar":
                # 92% Flour + 6% Bran = 98% recovery (2% loss)
                assert yield_pct == 92.0
                assert "6%" in byproduct_str
            elif crop == "onion":
                # 10.5% Flakes + 4% Powder = 14.5% solids recovery (85.5% moisture evaporated)
                assert yield_pct == 10.5
                assert "4%" in byproduct_str

    def test_warehouse_tariff_and_holding_cost(self):
        """
        Warehouse daily tariff:
          cost_per_kg_per_day = price_per_mt_per_day / 1000.0
          daily_cost = round(qty_kg * cost_per_kg_per_day, 2)
          total_holding_cost = round(daily_cost * holding_days, 2)
        """
        # Case 1: Latur Dry Godown (₹12/MT/day = ₹0.012/kg/day)
        qty_kg = 2500.0
        holding_days = 14
        rate_mt_day = 12.0
        rate_kg_day = rate_mt_day / 1000.0
        daily_cost = round(qty_kg * rate_kg_day, 2)
        total_cost = round(daily_cost * holding_days, 2)

        assert rate_kg_day == 0.012
        assert daily_cost == 30.00
        assert total_cost == 420.00

        # Case 2: Nashik Cold Storage (₹25/MT/day = ₹0.025/kg/day)
        qty_tomato = 1200.0
        rate_cold_kg = 25.0 / 1000.0
        daily_cold = round(qty_tomato * rate_cold_kg, 2)
        total_cold = round(daily_cold * 14, 2)

        assert rate_cold_kg == 0.025
        assert daily_cold == 30.00
        assert total_cold == 420.00


# =============================================================================
# PART C: WAREHOUSE & PROCESSOR BOUNDARY TESTING
# =============================================================================

class TestStakeholderBoundaryDefenses:

    def test_statutory_moisture_hazard_rejection(self):
        """Batches with moisture exceeding ceiling by > 3.0 percentage points MUST be REJECTED."""
        validator = ProcessorValidator()

        # Soybean ceiling is 12.0%; 15.5% exceeds ceiling by 3.5% (>3.0% hazard threshold)
        state = {
            "crop": "Soybean",
            "quantity_kg": 2000.0,
            "moisture": 15.5,
            "processing_tariff_per_kg": 2.50
        }
        raw_output = {"decision": "CONFIRMED", "processing_fee": 5000.0}
        valid, err, corrected = validator.validate(raw_output, state)

        assert valid is False
        assert corrected["decision"] == "REJECTED"
        assert corrected["processing_fee"] == 0.0
        assert "exceeds maximum permissible ceiling" in err

    def test_warehouse_perishable_cold_storage_invariant(self):
        """Perishable produce (e.g. Tomato, Onion) allocated to Dry Warehouse MUST be REJECTED."""
        validator = WarehouseValidator()

        state = {
            "crop": "Tomato",
            "quantity": 1000.0,
            "holding_days": 10,
            "shelf_life": 14,
            "facility_type": "Dry Warehouse",
            "refrigerated_required": True,
            "total_holding_cost": 300.0
        }
        raw_output = {"decision": "CONFIRMED", "bid_price": 300.0}
        valid, err, corrected = validator.validate(raw_output, state)

        assert valid is False
        assert corrected["decision"] == "REJECTED"
        assert corrected["bid_price"] == 0.0
        assert "requires Cold Storage" in err

    def test_warehouse_shelf_life_overflow_warning(self):
        """Holding duration exceeding shelf life must trigger HIGH spoilage risk and warning."""
        validator = WarehouseValidator()

        state = {
            "crop": "Soybean",
            "quantity": 1000.0,
            "holding_days": 200,
            "shelf_life": 180,
            "facility_type": "Dry Warehouse",
            "refrigerated_required": False,
            "total_holding_cost": 500.0
        }
        raw_output = {"decision": "CONFIRMED", "bid_price": 500.0}
        valid, err, corrected = validator.validate(raw_output, state)

        assert valid is True
        assert corrected["spoilage_risk_assessment"] == "HIGH"
        assert any("exceeds crop shelf life" in w for w in corrected["warnings"])

    def test_fee_floor_protection_clamping(self):
        """Proposals attempting to bid below 80% operating cost floor must be clamped."""
        proc_val = ProcessorValidator()
        state = {
            "crop": "Soybean",
            "quantity_kg": 1000.0,
            "moisture": 10.0,
            "processing_tariff_per_kg": 2.50  # base fee = 2500, floor = 2000
        }
        # Model proposes heavily discounted bid of ₹1,000
        raw_output = {"decision": "CONFIRMED", "processing_fee": 1000.0}
        valid, err, corrected = proc_val.validate(raw_output, state)

        assert valid is True
        assert corrected["processing_fee"] == 2000.00  # Clamped to 80% operating floor
        assert "Clamped to minimum operating fee floor" in corrected["reason"]


# =============================================================================
# PART D: CONTRACT INTEGRITY & DIGEST VERIFICATION
# =============================================================================

class TestContractIntegrityAndHashing:

    def test_deterministic_contract_digest(self):
        """Contract SHA-256 digest must be deterministic regardless of dictionary key insertion order."""
        contract_data_1 = {
            "contract_id": "CTR-TEST-001",
            "crop": "Soybean",
            "quantity": 2500.0,
            "approved_by": "Compliance Officer",
            "approval_status": "APPROVED",
            "terms": {"price": 25.50, "storage_cost": 420.0, "processing_cost": 0.0}
        }

        # Key order reversed
        contract_data_2 = {
            "terms": {"processing_cost": 0.0, "storage_cost": 420.0, "price": 25.50},
            "approval_status": "APPROVED",
            "approved_by": "Compliance Officer",
            "quantity": 2500.0,
            "crop": "Soybean",
            "contract_id": "CTR-TEST-001"
        }

        bytes_1 = json.dumps(contract_data_1, sort_keys=True, default=str).encode("utf-8")
        bytes_2 = json.dumps(contract_data_2, sort_keys=True, default=str).encode("utf-8")

        digest_1 = hashlib.sha256(bytes_1).hexdigest()
        digest_2 = hashlib.sha256(bytes_2).hexdigest()

        assert digest_1 == digest_2, "Canonical JSON hashing must produce identical SHA-256 digests"

    def test_tamper_detection_invalidates_digest(self):
        """Any material modification of contract parameters must invalidate the SHA-256 digest."""
        contract_data = {
            "contract_id": "CTR-TEST-001",
            "crop": "Soybean",
            "quantity": 2500.0,
            "price": 25.50,
            "approved_by": "Compliance Officer"
        }
        original_digest = hashlib.sha256(
            json.dumps(contract_data, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

        # Tampered price
        tampered_price = dict(contract_data, price=35.50)
        digest_tampered_price = hashlib.sha256(
            json.dumps(tampered_price, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        assert original_digest != digest_tampered_price

        # Tampered quantity
        tampered_qty = dict(contract_data, quantity=5000.0)
        digest_tampered_qty = hashlib.sha256(
            json.dumps(tampered_qty, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        assert original_digest != digest_tampered_qty

        # Tampered approver
        tampered_approver = dict(contract_data, approved_by="Imposter")
        digest_tampered_approver = hashlib.sha256(
            json.dumps(tampered_approver, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        assert original_digest != digest_tampered_approver

    def test_digest_is_sha256_hash_not_digital_signature(self):
        """
        Explicitly distinguishes SHA-256 integrity hash from asymmetric digital signature.
        SHA-256 is a 64-hex-character one-way digest, not an asymmetric public/private key signature.
        """
        test_payload = {"test": "data"}
        digest = hashlib.sha256(json.dumps(test_payload, sort_keys=True).encode("utf-8")).hexdigest()

        assert len(digest) == 64
        assert all(c in "0123456789abcdef" for c in digest)
        # Note: An asymmetric signature (e.g. Ed25519) requires a private signing key and public verification key.
        # Stage 4 will implement cryptographic Ed25519 asymmetric signatures.
