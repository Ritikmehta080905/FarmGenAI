"""
backend/repositories/agent_test_repository.py

Repository for persisting and querying Agent Testing Console sessions,
execution traces, and evaluation results.
"""

import logging
from typing import Optional, List, Dict, Any
from sqlalchemy import select, desc
from backend.db.session import AsyncSessionLocal
from backend.db.models.schema import DBAgentTestSession

logger = logging.getLogger("agent_test_repository")

# In-memory fallback if database engine encounters connection delays during isolated tests
_IN_MEMORY_SESSIONS: Dict[str, Dict[str, Any]] = {}


class AgentTestRepository:
    @staticmethod
    async def save_session(data: Dict[str, Any]) -> Dict[str, Any]:
        """Persist a test session to database with in-memory caching."""
        session_id = data.get("session_id")
        if not session_id:
            import uuid
            session_id = f"test_{uuid.uuid4().hex[:12]}"
            data["session_id"] = session_id

        # Cache in memory
        _IN_MEMORY_SESSIONS[session_id] = dict(data)

        try:
            async with AsyncSessionLocal() as session:
                async with session.begin():
                    record = DBAgentTestSession(
                        session_id=session_id,
                        agent_type=data.get("agent_type", "farmer"),
                        test_mode=data.get("test_mode", "custom"),
                        scenario_id=data.get("scenario_id"),
                        user_id=data.get("user_id"),
                        user_role=data.get("user_role"),
                        input_message=data.get("input_message"),
                        input_context=data.get("input_context") or {},
                        output_decision=data.get("output_decision"),
                        output_message=data.get("output_message"),
                        counter_price=data.get("counter_price"),
                        model_info=data.get("model_info") or {},
                        execution_trace=data.get("execution_trace") or [],
                        structured_result=data.get("structured_result") or {},
                        is_success=data.get("is_success", True),
                        error_message=data.get("error_message"),
                        latency_ms=float(data.get("latency_ms", 0.0)),
                        created_at=data.get("created_at"),
                    )
                    session.add(record)
                    await session.flush()
        except Exception as e:
            logger.warning(f"Could not persist test session to DB, retained in memory cache: {e}")

        return data

    @staticmethod
    async def get_by_id(session_id: str) -> Optional[Dict[str, Any]]:
        """Retrieve test session by unique ID."""
        try:
            async with AsyncSessionLocal() as session:
                res = await session.execute(
                    select(DBAgentTestSession).where(DBAgentTestSession.session_id == session_id)
                )
                record = res.scalar_one_or_none()
                if record:
                    return {
                        "session_id": record.session_id,
                        "agent_type": record.agent_type,
                        "test_mode": record.test_mode,
                        "scenario_id": record.scenario_id,
                        "user_id": record.user_id,
                        "user_role": record.user_role,
                        "input_message": record.input_message,
                        "input_context": record.input_context,
                        "output_decision": record.output_decision,
                        "output_message": record.output_message,
                        "counter_price": record.counter_price,
                        "model_info": record.model_info,
                        "execution_trace": record.execution_trace,
                        "structured_result": record.structured_result,
                        "is_success": record.is_success,
                        "error_message": record.error_message,
                        "latency_ms": record.latency_ms,
                        "created_at": record.created_at,
                    }
        except Exception as e:
            logger.debug(f"DB lookup failed for {session_id}, checking memory: {e}")

        return _IN_MEMORY_SESSIONS.get(session_id)

    @staticmethod
    async def list_sessions(
        agent_type: Optional[str] = None,
        user_id: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, Any]]:
        """List past agent testing sessions ordered by newest first."""
        results: List[Dict[str, Any]] = []
        try:
            async with AsyncSessionLocal() as session:
                query = select(DBAgentTestSession)
                if agent_type:
                    query = query.where(DBAgentTestSession.agent_type == agent_type)
                if user_id:
                    query = query.where(DBAgentTestSession.user_id == user_id)
                query = query.order_by(desc(DBAgentTestSession.created_at)).limit(limit)
                res = await session.execute(query)
                records = res.scalars().all()
                for record in records:
                    results.append({
                        "session_id": record.session_id,
                        "agent_type": record.agent_type,
                        "test_mode": record.test_mode,
                        "scenario_id": record.scenario_id,
                        "user_id": record.user_id,
                        "user_role": record.user_role,
                        "input_message": record.input_message,
                        "input_context": record.input_context,
                        "output_decision": record.output_decision,
                        "output_message": record.output_message,
                        "counter_price": record.counter_price,
                        "model_info": record.model_info,
                        "execution_trace": record.execution_trace,
                        "structured_result": record.structured_result,
                        "is_success": record.is_success,
                        "error_message": record.error_message,
                        "latency_ms": record.latency_ms,
                        "created_at": record.created_at,
                    })
                if results:
                    return results
        except Exception as e:
            logger.debug(f"DB session query error, falling back to memory: {e}")

        # Fallback to memory
        mem_list = list(_IN_MEMORY_SESSIONS.values())
        if agent_type:
            mem_list = [s for s in mem_list if s.get("agent_type") == agent_type]
        if user_id:
            mem_list = [s for s in mem_list if s.get("user_id") == user_id]
        mem_list.sort(key=lambda s: s.get("created_at") or "", reverse=True)
        return mem_list[:limit]
