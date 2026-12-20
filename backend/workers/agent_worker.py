"""
backend/workers/agent_worker.py

Asynchronous worker daemon that consumes negotiation jobs from Redis Stream
and executes them via the LangGraph state machine (graph_orchestrator).

Architecture:
  Redis Stream  →  agent_worker.py  →  graph_orchestrator  →  ChromaDB/DB
  Redis Pub/Sub ←─────────────────────────────────────────────────────────
"""

import sys
import os
import asyncio
import json
import logging
from datetime import datetime, timezone

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(name)s - %(levelname)s - %(message)s')

# Ensure project root is in PYTHONPATH
sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..")))

import redis.asyncio as aioredis
from config.settings import REDIS_URL
from database.db import init_db, Database

# FIX: Import graph_orchestrator at the top level to prevent async import hangs
from backend.agents.graph_orchestrator import graph_orchestrator

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s"
)
logger = logging.getLogger("AgentWorker")

STREAM_KEY = "agri:negotiation:jobs"
DLQ_STREAM_KEY = "agri:negotiation:dlq"
CONSUMER_GROUP = "worker_group"
CONSUMER_NAME = "worker_1"
TELEMETRY_CHANNEL = "agri:telemetry:updates"
MAX_JOB_RETRIES = 3
PEL_RECLAIM_IDLE_MS = 60000


async def _build_initial_state(payload: dict, neg_id: str) -> dict:
    """
    Convert the raw negotiation payload from the API into a NegotiationState
    compatible dict for the LangGraph graph_orchestrator.
    """
    market_price = float(payload.get("market_price", 0) or 0)
    min_price = float(payload.get("min_price", 0) or 0)
    if market_price == 0:
        market_price = min_price * 1.15  # fallback estimate

    from backend.services.negotiation_service import NegotiationService
    
    # We pass None for DB as we just need the helper methods for agent construction
    service = NegotiationService(db=None)
    
    farmer_obj = await service._build_farmer(payload)
    
    # Generate mock market offers based on payload criteria
    market_offers = await service._generate_market_offers(payload)
    
    buyer_objs = []
    for off in market_offers[:5]:  # Take top 5
        b_obj = await service._build_buyer({
            "name": off["buyer_name"],
            "budget": off["budget"],
            "max_quantity": off["offered_quantity"],
            "target_price": off["target_price"],
            "location": off["location"],
            "strategy": off.get("strategy", "")
        })
        buyer_objs.append(b_obj)

    return {
        "crop": payload.get("crop", "Unknown"),
        "quantity": float(payload.get("quantity", 100)),
        "min_price": min_price,
        "target_price": float(payload.get("target_price", min_price * 1.2) or min_price * 1.2),
        "spoilage_days": int(payload.get("spoilage_days", 7) or 7),
        "location": payload.get("location", "Market"),
        "market_price": market_price,
        "round": 0,
        "max_rounds": int(payload.get("max_rounds", 6) or 6),
        "history": [],
        "buyer_profile": None,
        "logs": [f"🚀 [Worker] Negotiation {neg_id} dispatched via Redis Stream."],
        "status": "ACTIVE",
        "proposed_scenario": "direct-sale",
        "next_action": "start",
        "deal": None,
        "plan": None,
        "reflection": None,
        "selected_buyer": None,
        "market_offers": market_offers,
        "user_id": payload.get("user_id"),
        "latest_farmer_ask": None,
        "latest_buyer_offer": None,
        "buyers_list": payload.get("buyers_list", []),
        "rag_context": None,
        "market_intelligence": None,
        "recommendation": None,
        "farmer_agent_obj": farmer_obj,
        "buyer_agent_objs": buyer_objs,
        "workflow_mode": payload.get("workflow_mode", "FULL_SUPPLY_CHAIN"),
        "permitted_agents": payload.get("permitted_agents", ["buyer_agent", "dynamic_routing_agent"]),
        "has_transport": bool(payload.get("has_transport", False)),
        "has_storage": bool(payload.get("has_storage", False)),
        "requires_processing": bool(payload.get("requires_processing", False)),
        "sell_hold_decision": payload.get("sell_hold_decision"),
    }


async def _serialize_result(final_state: dict, neg_id: str) -> dict:
    """
    Convert the final LangGraph state into the negotiation result dict
    that gets stored in the database and broadcast via WebSocket.
    """
    deal = final_state.get("deal") or {}
    final_price = deal.get("price") or final_state.get("latest_buyer_offer")

    return {
        "negotiation_id": neg_id,
        "user_id": final_state.get("user_id"),
        "crop": final_state.get("crop"),
        "quantity": final_state.get("quantity"),
        "market_price": final_state.get("market_price"),
        "min_price": final_state.get("min_price"),
        "status": final_state.get("status", "UNKNOWN"),
        "final_price": final_price,
        "deal": deal,
        "transport_plan": deal.get("transport_plan") or final_state.get("transport_assignment"),
        "warehouse_plan": deal.get("warehouse_plan") or final_state.get("warehouse_assignment") or final_state.get("warehouse_plan"),
        "processor_plan": deal.get("processor_plan") or final_state.get("processor_assignment") or final_state.get("processor_plan"),
        "end_to_end_deal": deal.get("end_to_end_deal") or final_state.get("end_to_end_deal"),
        "contract_hash": deal.get("contract_hash") or final_state.get("contract_hash"),
        "selected_buyer": final_state.get("selected_buyer"),
        "market_offers": final_state.get("market_offers", []),
        "logs": final_state.get("logs", []),
        "history": final_state.get("history", []),
        "plan": final_state.get("plan"),
        "reflection": final_state.get("reflection"),
        "recommendation": final_state.get("recommendation"),
        "market_intelligence": final_state.get("market_intelligence"),
        "rounds": final_state.get("round", 0),
        "summary": (
            f"Deal at ₹{final_price}/kg with {deal.get('buyer_name', 'Unknown')}"
            if final_state.get("status") == "DEAL"
            else f"Escalated to {final_state.get('status', 'UNKNOWN').lower()}"
        ),
        "completed_at": datetime.now(timezone.utc).isoformat(),
    }


async def _move_to_dlq_and_ack(redis_client, msg_id: str, data: dict, error_reason: str):
    """Send poisoned/exceeded-retry stream messages to DLQ and acknowledge them from the PEL."""
    try:
        await redis_client.xadd(
            DLQ_STREAM_KEY,
            {
                "original_msg_id": str(msg_id),
                "neg_id": str(data.get("neg_id", "unknown")),
                "payload": str(data.get("payload", "{}")),
                "error": error_reason[:500],
                "failed_at": datetime.now(timezone.utc).isoformat(),
            },
        )
    except Exception as dlq_err:
        logger.warning(f"Failed writing to DLQ for {msg_id}: {dlq_err}")
    await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, msg_id)
    try:
        from backend.core.metrics import WORKER_JOBS
        WORKER_JOBS.labels(outcome="dlq").inc()
    except Exception as m_err:
        logger.debug(f"Failed incrementing DLQ worker metric: {m_err}")


async def _process_job(redis_client, msg_id: str, data: dict) -> bool:
    """Execute one negotiation job from Redis Stream and XACK when completed or dead-lettered."""
    try:
        payload = json.loads(data.get("payload", "{}"))
    except Exception as parse_err:
        logger.error(f"Malformed JSON payload in stream message {msg_id}: {parse_err}")
        await _move_to_dlq_and_ack(redis_client, msg_id, data or {}, f"malformed_payload: {parse_err}")
        return False

    neg_id = data.get("neg_id", "unknown")
    logger.info(f"📥 Processing negotiation job: {neg_id} ({msg_id})")

    async def publish(event_type: str, event_data: dict):
        await redis_client.publish(
            TELEMETRY_CHANNEL,
            json.dumps({
                "negotiation_id": neg_id,
                "event": {"type": event_type, "data": event_data},
            }),
        )

    if graph_orchestrator is None:
        err_msg = "LangGraph orchestrator unavailable; aborting job without simulated success."
        logger.error(f"❌ {err_msg} ({neg_id})")
        await Database.update_negotiation_async(neg_id, {
            "status": "FAILED",
            "summary": err_msg,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })
        await publish("status_update", {"message": f"❌ {err_msg}"})
        await publish("negotiation_finished", {
            "negotiation_id": neg_id,
            "status": "FAILED",
            "summary": err_msg,
            "error": err_msg,
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })
        await _move_to_dlq_and_ack(redis_client, msg_id, data or {}, "graph_orchestrator_unavailable")
        return False

    try:
        await publish("status_update", {"message": f"🔄 LangGraph started for {neg_id}"})
        initial_state = await _build_initial_state(payload, neg_id)

        crop_val = initial_state.get("crop") or payload.get("crop", "Produce")
        qty_val = initial_state.get("quantity") or payload.get("quantity", 100)
        mp_val = initial_state.get("market_price") or payload.get("market_price", 0)
        minp_val = initial_state.get("min_price") or payload.get("min_price", 0)
        offers_val = initial_state.get("market_offers") or []

        # Immediately save market offers and initial fields so frontend shows them
        await Database.update_negotiation_async(neg_id, {
            "crop": crop_val,
            "quantity": qty_val,
            "market_price": mp_val,
            "min_price": minp_val,
            "market_offers": offers_val,
            "status": "ACTIVE"
        })
        await publish("market_offers_matched", {
            "market_offers": offers_val,
            "crop": crop_val,
            "quantity": qty_val,
            "market_price": mp_val,
            "min_price": minp_val
        })

        final_state = dict(initial_state)
        last_log_idx = 0

        async for state in graph_orchestrator.astream(initial_state, stream_mode="values"):
            final_state = state
            logs = state.get("logs", [])
            while last_log_idx < len(logs):
                await publish("status_update", {"message": logs[last_log_idx]})
                last_log_idx += 1

            # If market_offers are generated/updated, sync them
            if state.get("market_offers") and len(state.get("market_offers", [])) > 0:
                offers_val = state["market_offers"]
                await Database.update_negotiation_async(neg_id, {
                    "market_offers": offers_val,
                    "status": state.get("status", "ACTIVE")
                })
                await publish("market_offers_matched", {
                    "market_offers": offers_val,
                    "crop": state.get("crop") or crop_val,
                    "quantity": state.get("quantity") or qty_val,
                    "market_price": state.get("market_price") or mp_val,
                    "min_price": state.get("min_price") or minp_val
                })

        result = await _serialize_result(final_state, neg_id)
        if not result.get("crop"): result["crop"] = crop_val
        if not result.get("quantity"): result["quantity"] = qty_val
        if not result.get("market_price"): result["market_price"] = mp_val
        if not result.get("min_price"): result["min_price"] = minp_val
        if not result.get("market_offers"): result["market_offers"] = offers_val

        await Database.update_negotiation_async(neg_id, result)
        await publish("negotiation_finished", result)
        logger.info(f"✅ Negotiation {neg_id} completed via LangGraph. Status: {result['status']}")
        try:
            from backend.core.metrics import WORKER_JOBS
            WORKER_JOBS.labels(outcome="completed").inc()
        except Exception as m_err:
            logger.debug(f"Failed incrementing completed worker metric: {m_err}")
    except Exception as e:
        err_summary = f"LangGraph execution failed for {neg_id}: {e}"
        logger.error(f"❌ {err_summary}", exc_info=True)
        try:
            await Database.update_negotiation_async(neg_id, {
                "status": "FAILED",
                "summary": err_summary,
                "completed_at": datetime.now(timezone.utc).isoformat(),
            })
        except Exception as db_err:
            logger.error(f"Failed persisting FAILED status for {neg_id}: {db_err}", exc_info=True)
        await publish("status_update", {"message": f"❌ {err_summary}"})
        await publish("negotiation_finished", {
            "negotiation_id": neg_id,
            "status": "FAILED",
            "summary": err_summary,
            "error": str(e),
            "completed_at": datetime.now(timezone.utc).isoformat(),
        })
        await _move_to_dlq_and_ack(redis_client, msg_id, data or {}, f"graph_error: {e}")
        return False

    # Acknowledge processed message
    await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, msg_id)
    return True


async def _reclaim_pending_jobs(redis_client, min_idle_ms: int = PEL_RECLAIM_IDLE_MS, count: int = 5):
    """Recover unacknowledged jobs left in the Pending Entries List (PEL) via XAUTOCLAIM."""
    try:
        res = await redis_client.xautoclaim(
            name=STREAM_KEY,
            groupname=CONSUMER_GROUP,
            consumername=CONSUMER_NAME,
            min_idle_time=min_idle_ms,
            start_id="0-0",
            count=count,
        )
        claimed_messages = res[1] if isinstance(res, (list, tuple)) and len(res) > 1 else []
        if not claimed_messages:
            return 0

        recovered = 0
        for msg_id, data in claimed_messages:
            if not data:
                await redis_client.xack(STREAM_KEY, CONSUMER_GROUP, msg_id)
                continue

            # Check delivery attempts via XPENDING range to prevent infinite poison-pill loops
            deliveries = 1
            try:
                pend = await redis_client.xpending_range(
                    STREAM_KEY, CONSUMER_GROUP, min=msg_id, max=msg_id, count=1
                )
                if pend:
                    deliveries = int(pend[0].get("times_delivered", 1))
            except Exception as pend_err:
                logger.warning(f"Failed reading xpending_range for {msg_id}: {pend_err}")

            if deliveries > MAX_JOB_RETRIES:
                logger.error(f"Moving poisoned PEL message {msg_id} to DLQ after {deliveries} attempts.")
                await _move_to_dlq_and_ack(redis_client, msg_id, data, f"exceeded_max_retries:{deliveries}")
                continue

            logger.info(f"♻️ Reclaimed stale PEL message {msg_id} (attempt {deliveries})")
            ok = await _process_job(redis_client, msg_id, data)
            if ok is not False:
                recovered += 1
                try:
                    from backend.core.metrics import WORKER_JOBS
                    WORKER_JOBS.labels(outcome="reclaimed").inc()
                except Exception as m_err:
                    logger.debug(f"Failed incrementing reclaimed worker metric: {m_err}")
        return recovered
    except Exception as exc:
        logger.warning(f"PEL recovery check failed: {exc}")
        return 0


async def run_worker():
    logger.info("🚀 AgentWorker initializing...")
    await init_db()

    logger.info(f"Connecting to Redis at {REDIS_URL}...")
    redis_client = aioredis.from_url(REDIS_URL, decode_responses=True)

    # Ensure consumer group exists
    try:
        await redis_client.xgroup_create(STREAM_KEY, CONSUMER_GROUP, id="0", mkstream=True)
        logger.info(f"Consumer group '{CONSUMER_GROUP}' created on stream '{STREAM_KEY}'.")
    except Exception as grp_err:
        if "BUSYGROUP" in str(grp_err):
            logger.debug(f"Consumer group '{CONSUMER_GROUP}' already exists.")
        else:
            logger.warning(f"xgroup_create warning for '{CONSUMER_GROUP}': {grp_err}")

    # Recover any orphaned pending jobs from previous crashed worker runs immediately on boot
    await _reclaim_pending_jobs(redis_client, min_idle_ms=0, count=10)

    logger.info("✅ AgentWorker ready. Listening for negotiation jobs...")

    idle_cycles = 0
    while True:
        try:
            jobs = await redis_client.xreadgroup(
                groupname=CONSUMER_GROUP,
                consumername=CONSUMER_NAME,
                streams={STREAM_KEY: ">"},
                count=1,
                block=2000,
            )

            if not jobs:
                idle_cycles += 1
                if idle_cycles >= 10:
                    idle_cycles = 0
                    await _reclaim_pending_jobs(redis_client, min_idle_ms=PEL_RECLAIM_IDLE_MS, count=5)
                await asyncio.sleep(0.1)
                continue

            idle_cycles = 0
            stream_name, messages = jobs[0]
            for msg_id, data in messages:
                await _process_job(redis_client, msg_id, data)

        except Exception as e:
            logger.error(f"Worker loop error: {e}", exc_info=True)
            await asyncio.sleep(1)


if __name__ == "__main__":
    try:
        asyncio.run(run_worker())
    except KeyboardInterrupt:
        logger.info("AgentWorker terminated by user.")

