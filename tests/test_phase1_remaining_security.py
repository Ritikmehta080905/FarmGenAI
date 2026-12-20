"""
tests/test_phase1_remaining_security.py

Regression tests for Phase 1 remaining items (P1-SEC-06 & P1-SEC-07):
1. Authentication & authorization on P2P, Dataset, Simulation, and Agent-Testing routes.
2. Refresh token jti single-use rotation & logout revocation.
3. Keyed HMAC-SHA256 contract signing & tamper detection on read (409 Conflict).
4. DB idempotency_key persistence & replay deduplication on deal acceptance.
"""

import asyncio
import uuid

from fastapi.testclient import TestClient

from backend.core.security import (
    create_access_token,
    create_refresh_token,
    sign_contract_payload,
    verify_contract_signature,
)
from backend.db.models.schema import DBUser
from backend.db.session import AsyncSessionLocal
from backend.main import app
from backend.repositories.database_repo import Database

client = TestClient(app)


def _auth_header(user_id: str, role: str) -> dict:
    tok = str(create_access_token({"sub": user_id, "role": role}))
    return {"Authorization": f"Bearer {tok}"}


def test_01_p2p_routes_require_auth_and_node_ownership():
    assert client.post("/api/node/n1/announce", json={"crop": "Soybean", "quantity": 100, "min_price": 40}).status_code in (401, 403)
    assert client.get("/api/node/n1/scenarios?crop=Soybean").status_code in (401, 403)
    assert client.post("/api/node/n1/select", json={"crop": "Soybean", "peer_node": "p1"}).status_code in (401, 403)
    assert client.get("/api/nodes").status_code in (401, 403)
    assert client.get("/api/ledger").status_code in (401, 403)

    # Cross-node spoof rejected (403)
    other_hdr = _auth_header("usr_farmer_A", "farmer")
    r_cross = client.post("/api/node/usr_farmer_B/announce", json={"crop": "Soybean", "quantity": 100, "min_price": 40}, headers=other_hdr)
    assert r_cross.status_code == 403

    # Owner allowed
    owner_hdr = _auth_header("usr_farmer_p2p_test", "farmer")
    r_ok = client.post("/api/node/usr_farmer_p2p_test/announce", json={"crop": "Soybean", "quantity": 100, "min_price": 40}, headers=owner_hdr)
    assert r_ok.status_code == 200
    assert client.get("/api/nodes", headers=owner_hdr).status_code == 200
    assert client.get("/api/ledger", headers=owner_hdr).status_code == 200


def test_02_dataset_and_simulation_routes_require_auth_and_admin_for_save():
    assert client.get("/api/v1/datasets/inventory").status_code in (401, 403)
    assert client.post("/api/v1/datasets/join/preview", json={"dataset_a": "a.json", "dataset_b": "b.json", "join_keys_a": ["k1", "k2"], "join_keys_b": ["k1", "k2"]}).status_code in (401, 403)
    assert client.post("/api/v1/datasets/join/execute", json={"dataset_a": "a.json", "dataset_b": "b.json", "join_keys_a": ["k1", "k2"], "join_keys_b": ["k1", "k2"], "save_output": True}).status_code in (401, 403)
    assert client.post("/api/v1/simulation/run-simulation", json={"crop": "Soybean"}).status_code in (401, 403)
    assert client.post("/api/v1/simulation/simulate", json={"crop": "Soybean"}).status_code in (401, 403)

    # Non-admin blocked from persisting dataset join output
    farmer_hdr = _auth_header("usr_ds_farmer", "farmer")
    r_ds_save = client.post(
        "/api/v1/datasets/join/execute",
        json={"dataset_a": "a.json", "dataset_b": "b.json", "join_keys_a": ["k1", "k2"], "join_keys_b": ["k1", "k2"], "save_output": True},
        headers=farmer_hdr,
    )
    assert r_ds_save.status_code == 403

    # Authenticated user can read inventory
    assert client.get("/api/v1/datasets/inventory", headers=farmer_hdr).status_code == 200


def test_03_agent_testing_routes_reject_unauth_and_enforce_rbac():
    # Unauthenticated execute & sessions must fail (401/403) — no guest bypass
    assert client.post("/api/v1/agent-testing/execute", json={"agent_type": "farmer", "message": "hi"}).status_code in (401, 403)
    assert client.get("/api/v1/agent-testing/sessions").status_code in (401, 403)
    assert client.get("/api/v1/agent-testing/sessions/fake_sess").status_code in (401, 403)

    # Authenticated farmer blocked from buyer & shared_workflow agent testing (403)
    farmer_hdr = _auth_header("usr_rbac_farmer", "farmer")
    assert client.post("/api/v1/agent-testing/execute", json={"agent_type": "buyer", "message": "hi"}, headers=farmer_hdr).status_code == 403
    assert client.post("/api/v1/agent-testing/execute", json={"agent_type": "shared_workflow", "message": "hi"}, headers=farmer_hdr).status_code == 403


def test_04_refresh_token_jti_single_use_and_logout_revocation():
    uid = f"usr_jti_{uuid.uuid4().hex[:8]}"

    async def _seed_user():
        async with AsyncSessionLocal() as s:
            s.add(DBUser(
                user_id=uid,
                email=f"{uid}@example.com",
                password="x",
                role="farmer",
                name="JTI Test Farmer",
                verification_status="ACTIVE",
            ))
            await s.commit()

    asyncio.run(_seed_user())

    rt1 = str(create_refresh_token({"sub": uid, "role": "farmer"}))
    # First refresh succeeds and rotates rt1 -> rt2 (revoking rt1's jti)
    r1 = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert r1.status_code == 200
    rt2 = r1.json()["refresh_token"]
    assert rt2 != rt1

    # Replay of rt1 must fail (401)
    r_replay = client.post("/api/v1/auth/refresh", json={"refresh_token": rt1})
    assert r_replay.status_code == 401

    # Logout revokes rt2 -> subsequent refresh with rt2 fails (401)
    r_out = client.post("/api/v1/auth/logout", json={"refresh_token": rt2})
    assert r_out.status_code == 200
    r_after_logout = client.post("/api/v1/auth/refresh", json={"refresh_token": rt2})
    assert r_after_logout.status_code == 401


def test_05_contract_hmac_signing_tamper_detection_and_idempotency():
    neg_id = f"neg_sec_{uuid.uuid4().hex[:8]}"
    buyer_id = "usr_buyer_sec_01"
    idemp_key = f"idemp_{uuid.uuid4().hex[:10]}"

    async def _seed_neg():
        await Database.create_negotiation_async({
            "negotiation_id": neg_id,
            "user_id": buyer_id,
            "buyer_id": buyer_id,
            "farmer_id": "usr_farmer_sec_01",
            "crop": "Soybean",
            "quantity": 1000.0,
            "min_price": 45.0,
            "market_price": 50.0,
            "status": "ACTIVE",
        })

    asyncio.run(_seed_neg())
    buyer_hdr = _auth_header(buyer_id, "buyer")

    # 1. Accept deal with idempotency key -> generates keyed HMAC signature
    r_acc1 = client.post(
        f"/api/v1/negotiations/{neg_id}/accept",
        json={"price": 49.0, "quantity": 1000.0, "crop": "Soybean", "idempotency_key": idemp_key},
        headers=buyer_hdr,
    )
    assert r_acc1.status_code == 200
    body1 = r_acc1.json()
    assert body1["contract_signature"].startswith("0x")
    assert len(body1["contract_signature"]) == 66  # 0x + 64 hex HMAC-SHA256 digest
    assert verify_contract_signature(
        body1["contract"]["contract_data"],
        body1["contract_hash"],
        body1["contract_signature"],
    ) is True

    # 2. Idempotent replay returns same contract_hash without mutating/regenerating
    r_acc2 = client.post(
        f"/api/v1/negotiations/{neg_id}/accept",
        json={"price": 49.0, "quantity": 1000.0, "crop": "Soybean", "idempotency_key": idemp_key},
        headers=buyer_hdr,
    )
    assert r_acc2.status_code == 200
    body2 = r_acc2.json()
    assert body2.get("idempotent_replay") is True
    assert body2["contract_hash"] == body1["contract_hash"]

    # DB lookup by idempotency_key succeeds
    persisted = asyncio.run(Database.get_negotiation_by_idempotency_key_async(idemp_key))
    assert persisted is not None and persisted["negotiation_id"] == neg_id

    # 3. Clean read verifies integrity
    r_txn_ok = client.get(f"/api/v1/negotiations/{neg_id}/transaction", headers=buyer_hdr)
    assert r_txn_ok.status_code == 200
    assert r_txn_ok.json()["integrity_verified"] is True

    # 4. Tamper with stored contract_data -> GET /transaction must reject with 409 Conflict
    async def _tamper():
        rec = await Database.get_negotiation_async(neg_id)
        deal = dict(rec["end_to_end_deal"])
        cdata = dict(deal["contract_data"])
        cdata["final_price"] = 999.0  # Tampered price!
        deal["contract_data"] = cdata
        await Database.update_negotiation_async(neg_id, {"end_to_end_deal": deal})

    asyncio.run(_tamper())
    r_tamper = client.get(f"/api/v1/negotiations/{neg_id}/transaction", headers=buyer_hdr)
    assert r_tamper.status_code == 409

    # Also verify standalone helper catches forged hash/sig
    h, s = sign_contract_payload({"crop": "Soybean", "price": 50})
    assert verify_contract_signature({"crop": "Soybean", "price": 51}, h, s) is False
    assert verify_contract_signature({"crop": "Soybean", "price": 50}, h, "0xforged") is False
