"""
tests/test_p0_security_remediation.py

Phase 1 (P0 Security) Regression Test Suite:
1. Admin authorization enforcement (await _require_admin across all 8 endpoints).
2. Refresh token cryptographic validation (rejects missing/access/forged tokens, preserves real role).
3. Negotiation API authentication & participant/owner RBAC.
4. Transport API authentication & operator/owner RBAC.
5. Contract approval HTTP forwarding of expected_deal_terms, is_dry_run, and role/owner checks.
6. Processor escalation node handling generate_salvage_bid output without KeyError.
"""

import asyncio
import uuid
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from backend.main import app
from backend.core.security import (
    create_access_token,
    create_refresh_token,
    hash_password,
    verify_token,
)
from backend.db.session import AsyncSessionLocal, init_db
from backend.db.models.schema import DBUser, DBBooking
from backend.db.models.transport_agent_models import DBVehicle
from backend.services.buyer_workflow_service import buyer_workflow_service
from backend.agents.graph_orchestrator import escalated_processing_node
from database.db import Database

client = TestClient(app)


def _auth(sub: str, role: str) -> dict:
    tok = create_access_token({"sub": sub, "role": role})
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def _isolated_db_state():
    asyncio.run(init_db())
    asyncio.run(Database.reset())
    Database.buyer_workflows.clear()
    yield


# ==============================================================================
# 1. ADMIN AUTHORIZATION BYPASS REGRESSION
# ==============================================================================

def test_01_admin_endpoints_reject_unauthenticated_and_non_admin():
    admin_endpoints = [
        ("GET", "/api/v1/admin/users", None),
        ("POST", "/api/v1/admin/users/usr_1/verify", None),
        ("POST", "/api/v1/admin/users/usr_1/set-role?role=buyer", None),
        ("DELETE", "/api/v1/admin/users/usr_1", None),
        ("GET", "/api/v1/admin/negotiations", None),
        ("POST", "/api/v1/admin/negotiations/neg_1/cancel", None),
        ("GET", "/api/v1/admin/audit-logs", None),
        ("GET", "/api/v1/admin/platform-stats", None),
    ]

    for method, path, body in admin_endpoints:
        res_unauth = client.request(method, path, json=body)
        assert res_unauth.status_code in (401, 403), f"{method} {path} allowed unauth: {res_unauth.status_code}"

    for non_admin_role in ("farmer", "buyer", "transporter", "warehouse", "processor"):
        headers = _auth(f"usr_{non_admin_role}", non_admin_role)
        for method, path, body in admin_endpoints:
            res = client.request(method, path, json=body, headers=headers)
            assert res.status_code == 403, f"{method} {path} allowed {non_admin_role}: {res.status_code}"


def test_02_admin_endpoints_allow_admin_role():
    admin_headers = _auth("usr_admin_01", "admin")
    for path in ("/api/v1/admin/users", "/api/v1/admin/negotiations", "/api/v1/admin/audit-logs", "/api/v1/admin/platform-stats"):
        res = client.get(path, headers=admin_headers)
        assert res.status_code == 200, f"GET {path} failed for admin: {res.status_code} {res.text}"
        assert res.json().get("success") is True


# ==============================================================================
# 2. TOKEN REFRESH & SECURITY HELPER REGRESSION
# ==============================================================================

def test_03_verify_token_mock_token_does_not_nameerror(monkeypatch):
    monkeypatch.delenv("ALLOW_MOCK_AUTH", raising=False)
    assert asyncio.run(verify_token("mock_token")) is None


def test_04_refresh_endpoint_rejects_unauth_access_and_forged_tokens():
    # No token
    res_no = client.post("/api/v1/auth/refresh")
    assert res_no.status_code == 401

    # Access token presented as refresh token must fail
    access_tok = create_access_token({"sub": "usr_farmer_1", "role": "farmer"})
    res_access = client.post("/api/v1/auth/refresh", json={"refresh_token": str(access_tok)})
    assert res_access.status_code == 401

    res_bearer_access = client.post("/api/v1/auth/refresh", headers={"Authorization": f"Bearer {access_tok}"})
    assert res_bearer_access.status_code == 401

    # Garbage token
    res_bad = client.post("/api/v1/auth/refresh", json={"refresh_token": "not.a.jwt"})
    assert res_bad.status_code == 401

    # Valid refresh token for non-existent user must fail
    orphan_refresh = create_refresh_token({"sub": "usr_does_not_exist", "role": "buyer"})
    res_orphan = client.post("/api/v1/auth/refresh", json={"refresh_token": str(orphan_refresh)})
    assert res_orphan.status_code == 401

    # /me requires auth
    res_me = client.get("/api/v1/auth/me")
    assert res_me.status_code in (401, 403)


def test_05_refresh_endpoint_validates_cookie_and_preserves_real_user_role():
    uid = f"usr_ref_{uuid.uuid4().hex[:6]}"
    email = f"{uid}@test.com"

    async def _seed_user():
        async with AsyncSessionLocal() as session:
            session.add(DBUser(
                user_id=uid,
                email=email,
                password=str(hash_password("StrongPass123!")),
                name="Real Farmer",
                role="farmer",
                verification_status="VERIFIED",
            ))
            await session.commit()

    asyncio.run(_seed_user())

    login_res = client.post("/api/v1/auth/login", json={"email": email, "password": "StrongPass123!"})
    assert login_res.status_code == 200
    login_data = login_res.json()
    assert login_data.get("refresh_token")

    # Cookie-based refresh (used by frontend axios interceptor)
    refresh_res = client.post("/api/v1/auth/refresh", cookies={"refresh_token": login_data["refresh_token"]})
    assert refresh_res.status_code == 200
    new_access = refresh_res.json()["access_token"]
    claims = asyncio.run(verify_token(new_access))
    assert claims is not None
    assert claims["sub"] == uid
    assert claims["role"] == "farmer"  # Must NOT become hardcoded "buyer" or "user_refreshed"

    me_res = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"})
    assert me_res.status_code == 200
    assert me_res.json()["user_id"] == uid
    assert me_res.json()["role"] == "farmer"


# ==============================================================================
# 3. NEGOTIATION API AUTHENTICATION & AUTHORIZATION
# ==============================================================================

def test_06_negotiation_endpoints_require_auth_and_enforce_ownership():
    neg_id = f"neg_sec_{uuid.uuid4().hex[:6]}"
    asyncio.run(Database.create_negotiation_async({
        "negotiation_id": neg_id,
        "user_id": "farmer_A",
        "farmer_id": "farmer_A",
        "crop": "Soybean",
        "quantity": 1000.0,
        "min_price": 45.0,
        "target_price": 50.0,
        "status": "ACTIVE",
    }))

    unauth_calls = [
        ("GET", "/api/v1/negotiations/", None),
        ("POST", "/api/v1/negotiations/", {"farmer_name": "X", "crop": "Soybean", "quantity": 100, "min_price": 45}),
        ("GET", f"/api/v1/negotiations/{neg_id}", None),
        ("POST", f"/api/v1/negotiations/{neg_id}/accept", {"price": 50.0, "quantity": 1000.0}),
        ("GET", f"/api/v1/negotiations/{neg_id}/transaction", None),
        ("POST", f"/api/v1/negotiations/{neg_id}/reject", None),
        ("POST", f"/api/v1/negotiations/{neg_id}/counter", {"price": 48.0}),
        ("POST", f"/api/v1/negotiations/{neg_id}/copilot", {}),
        ("POST", f"/api/v1/negotiations/{neg_id}/pay", {}),
        ("POST", f"/api/v1/negotiations/{neg_id}/autonomous-step", None),
        ("POST", f"/api/v1/negotiations/{neg_id}/feedback", {}),
        ("GET", f"/api/v1/negotiations/{neg_id}/parallel-branches", None),
        ("POST", f"/api/v1/negotiations/{neg_id}/parallel-procure", {}),
        ("POST", f"/api/v1/negotiations/{neg_id}/dispatch-worker", None),
        ("GET", f"/api/v1/negotiations/{neg_id}/workflow", None),
        ("POST", f"/api/v1/negotiations/{neg_id}/workflow/step", {}),
    ]
    for method, path, body in unauth_calls:
        r = client.request(method, path, json=body)
        assert r.status_code in (401, 403), f"{method} {path} allowed unauth: {r.status_code}"

    # Transporter cannot start negotiation
    r_role = client.post(
        "/api/v1/negotiations/",
        json={"farmer_name": "T", "crop": "Soybean", "quantity": 100, "min_price": 45},
        headers=_auth("trans_1", "transporter"),
    )
    assert r_role.status_code == 403

    # Farmer B cannot access or mutate Farmer A's negotiation
    farmer_b = _auth("farmer_B", "farmer")
    assert client.get(f"/api/v1/negotiations/{neg_id}", headers=farmer_b).status_code == 403
    assert client.post(f"/api/v1/negotiations/{neg_id}/accept", json={"price": 50.0, "quantity": 1000.0}, headers=farmer_b).status_code == 403
    assert client.post(f"/api/v1/negotiations/{neg_id}/reject", headers=farmer_b).status_code == 403
    assert client.post(f"/api/v1/negotiations/{neg_id}/pay", headers=farmer_b).status_code == 403
    assert client.post(f"/api/v1/negotiations/{neg_id}/workflow/step", json={}, headers=farmer_b).status_code == 403

    # Farmer B list_negotiations must not return Farmer A's negotiation
    list_b = client.get("/api/v1/negotiations/", headers=farmer_b)
    assert list_b.status_code == 200
    assert all(n.get("negotiation_id") != neg_id for n in list_b.json())

    # Owner Farmer A and Admin can access
    farmer_a = _auth("farmer_A", "farmer")
    assert client.get(f"/api/v1/negotiations/{neg_id}", headers=farmer_a).status_code == 200
    assert client.post(f"/api/v1/negotiations/{neg_id}/copilot", json={}, headers=farmer_a).status_code == 200
    assert client.get(f"/api/v1/negotiations/{neg_id}", headers=_auth("admin_1", "admin")).status_code == 200


# ==============================================================================
# 4. TRANSPORT API AUTHENTICATION & AUTHORIZATION
# ==============================================================================

def test_07_transport_endpoints_require_auth_and_enforce_rbac():
    unauth_calls = [
        ("GET", "/api/v1/transport/route-estimate?origin=Pune&destination=Nashik", None),
        ("GET", "/api/v1/transport/fuel-estimate", None),
        ("POST", "/api/v1/transport/plan", {"crop": "Soybean", "quantity_kg": 1000, "pickup_location": "Nashik", "delivery_location": "Pune"}),
        ("POST", "/api/v1/transport/parallel-negotiate", {"crop": "Soybean", "quantity_kg": 1000, "pickup_location": "Nashik", "delivery_location": "Pune"}),
        ("POST", "/api/v1/transport/negotiate", {"state": {}, "buyer_offer": 3000.0}),
        ("POST", "/api/v1/transport/requests", {"crop": "Soybean", "quantity_kg": 1000, "pickup_location": "Nashik", "delivery_location": "Pune"}),
        ("GET", "/api/v1/transport/vehicles", None),
        ("GET", "/api/v1/transport/vehicles/veh_1", None),
        ("POST", "/api/v1/transport/vehicles/search", {"quantity_kg": 1000}),
        ("POST", "/api/v1/transport/vehicles/recommend", {"quantity_kg": 1000}),
        ("GET", "/api/v1/transport/trips", None),
        ("GET", "/api/v1/transport/trips/trip_1", None),
        ("GET", "/api/v1/transport/parameters", None),
        ("POST", "/api/v1/transport/marketplace/search", {"quantity_kg": 1000}),
        ("POST", "/api/v1/transport/marketplace/negotiate", {"quantity_kg": 1000}),
        ("POST", "/api/v1/transport/settlement-audit", {"gross_revenue": 10000, "actual_carrier_freight": 500, "quantity_kg": 100, "farmer_product_floor_price": 50}),
    ]
    for method, path, body in unauth_calls:
        r = client.request(method, path, json=body)
        assert r.status_code in (401, 403), f"{method} {path} allowed unauth: {r.status_code}"

    # Seed vehicle owned by trans_A and booking owned by buyer_A
    veh_id = f"veh_sec_{uuid.uuid4().hex[:6]}"
    book_id = f"book_sec_{uuid.uuid4().hex[:6]}"

    async def _seed_transport():
        async with AsyncSessionLocal() as session:
            session.add(DBVehicle(
                vehicle_id=veh_id,
                transporter_id="trans_A",
                vehicle_type="LCV",
                vehicle_name="LCV A",
                capacity_kg=3000.0,
                fuel_type="Diesel",
                fuel_efficiency_kmpl=12.0,
                status="AVAILABLE",
            ))
            session.add(DBBooking(
                booking_id=book_id,
                negotiation_id="neg_t_1",
                crop="Soybean",
                origin_location="Nashik",
                destination_location="Pune",
                booked_by="buyer_A",
                status="SCHEDULED",
                vehicle_id=veh_id,
                truck="LCV A",
                capacity_kg=3000.0,
                quantity=1000.0,
                distance_km=200.0,
                estimated_cost=3500.0,
            ))
            await session.commit()

    asyncio.run(_seed_transport())

    farmer_h = _auth("farmer_1", "farmer")
    buyer_b = _auth("buyer_B", "buyer")
    trans_a = _auth("trans_A", "transporter")
    trans_b = _auth("trans_B", "transporter")

    # Non-operator cannot register vehicle, list trips, or read/modify vehicles/me
    valid_veh_payload = {
        "registration_number": "MH12AB1234",
        "driver_name": "Raju",
        "base_rate_per_km": 18.0,
        "vehicle_type": "LCV",
        "vehicle_name": "Tata Ace",
        "capacity_kg": 2000.0,
        "fuel_type": "Diesel",
        "fuel_efficiency_kmpl": 12.0,
    }
    assert client.post("/api/v1/transport/vehicles", json=valid_veh_payload, headers=farmer_h).status_code == 403
    assert client.get("/api/v1/transport/vehicles/me", headers=farmer_h).status_code == 403
    assert client.get("/api/v1/transport/trips", headers=farmer_h).status_code == 403

    # Transporter B cannot modify/delete Transporter A's vehicle; Transporter A can
    assert client.put(f"/api/v1/transport/vehicles/{veh_id}", json={"status": "MAINTENANCE"}, headers=trans_b).status_code == 403
    assert client.delete(f"/api/v1/transport/vehicles/{veh_id}", headers=trans_b).status_code == 403
    assert client.put(f"/api/v1/transport/vehicles/{veh_id}", json={"status": "AVAILABLE"}, headers=trans_a).status_code == 200

    # Buyer B cannot view or update Buyer A's booking
    assert client.get(f"/api/v1/transport/booking/{book_id}", headers=buyer_b).status_code == 403
    assert client.patch(f"/api/v1/transport/booking/{book_id}/status", json={"status": "DELIVERED"}, headers=buyer_b).status_code == 403
    # Buyer A cannot mark IN_TRANSIT/DELIVERED (only CANCELLED), while transporter can view & update
    assert client.patch(f"/api/v1/transport/booking/{book_id}/status", json={"status": "DELIVERED"}, headers=_auth("buyer_A", "buyer")).status_code == 403
    assert client.get(f"/api/v1/transport/booking/{book_id}", headers=trans_a).status_code == 200
    assert client.patch(f"/api/v1/transport/booking/{book_id}/status", json={"status": "IN_TRANSIT"}, headers=trans_a).status_code == 200


# ==============================================================================
# 5. CONTRACT APPROVAL ENDPOINT SECURITY & TERM FORWARDING
# ==============================================================================

def test_08_contract_approval_endpoint_enforces_role_terms_and_dry_run():
    req_id = f"req_app_{uuid.uuid4().hex[:6]}"
    buyer_id = "buyer_app_01"

    async def _prep():
        st = await buyer_workflow_service.initialize_workflow(
            requirement_id=req_id,
            buyer_id=buyer_id,
            crop="Soybean",
            quantity=1000.0,
            delivery_location="Pune",
        )
        st["workflow_status"] = "AWAITING_HUMAN_APPROVAL"
        st["farmer_deal"] = {
            "seller_id": "s_app_1",
            "crop": "Soybean",
            "quantity": 1000.0,
            "final_price": 50.0,
            "valid": True,
            "status": "DEAL",
        }
        await Database.upsert_buyer_workflow_async(st)
        await buyer_workflow_service.execute_via_master_graph(req_id)

    asyncio.run(_prep())

    # Farmer cannot approve buyer procurement contract
    r_farmer = client.post(f"/api/v1/requirements/{req_id}/workflow/approve", json={}, headers=_auth(buyer_id, "farmer"))
    assert r_farmer.status_code == 403

    # Other buyer cannot approve
    r_other = client.post(f"/api/v1/requirements/{req_id}/workflow/approve", json={}, headers=_auth("buyer_other", "buyer"))
    assert r_other.status_code == 403

    buyer_headers = _auth(buyer_id, "buyer")

    # Forged expected_deal_terms must be rejected with 400
    r_forged = client.post(
        f"/api/v1/requirements/{req_id}/workflow/approve",
        json={"expected_deal_terms": {"crop": "Cotton", "price": 999.0}},
        headers=buyer_headers,
    )
    assert r_forged.status_code == 400
    assert "mismatch" in r_forged.json()["detail"].lower()

    # Dry-run must return SIM-CTR- without marking workflow COMPLETED in DB
    r_dry = client.post(
        f"/api/v1/requirements/{req_id}/workflow/approve",
        json={"expected_deal_terms": {"crop": "Soybean", "quantity": 1000.0, "price": 50.0}, "is_dry_run": True},
        headers=buyer_headers,
    )
    assert r_dry.status_code == 200
    dry_fp = r_dry.json()["workflow"]["final_plan"]
    assert dry_fp["contract_id"].startswith("SIM-CTR-")
    assert dry_fp["is_dry_run"] is True
    persisted_after_dry = asyncio.run(buyer_workflow_service.get_workflow_state(requirement_id=req_id))
    assert persisted_after_dry["workflow_status"] == "AWAITING_HUMAN_APPROVAL"

    # Real approval with valid expected_deal_terms succeeds
    r_real = client.post(
        f"/api/v1/requirements/{req_id}/workflow/approve",
        json={"expected_deal_terms": {"crop": "Soybean", "quantity": 1000.0, "price": 50.0}, "is_dry_run": False},
        headers=buyer_headers,
    )
    assert r_real.status_code == 200
    real_fp = r_real.json()["workflow"]["final_plan"]
    assert real_fp["contract_id"].startswith("CTR-")
    assert real_fp["is_dry_run"] is False


# ==============================================================================
# 6. PROCESSOR ESCALATION NODE REGRESSION
# ==============================================================================

@pytest.mark.asyncio
async def test_09_escalated_processing_node_succeeds_without_bid_keyerror():
    res = await escalated_processing_node({
        "crop": "Soybean",
        "quantity": 1200.0,
        "spoilage_days": 1,
        "min_price": 45.0,
        "logs": [],
    })
    assert res["status"] == "ESCALATED_PROCESSING"
    assert "processor_salvage" in res["deal"]
    assert any("Received salvage bid" in log for log in res["logs"])
