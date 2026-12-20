"""
backend/routes/agent_testing_routes.py

API Endpoints for FarmGenAI Agent Testing Console.
Provides direct communication, inspection, and trace telemetry for:
- Farmer Agent
- Buyer Agent
- Transport Agent
- Warehouse Agent
- Processor Agent
- Shared Multi-Agent Supply Chain Workflow
"""

import logging
from typing import Optional, Dict, Any, List
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field

from backend.core.security import get_current_user
from backend.services.agent_testing_service import AgentTestingService
from backend.repositories.agent_test_repository import AgentTestRepository

logger = logging.getLogger("agent_testing_routes")
router = APIRouter(tags=["Agent Testing Console"])


class AgentTestExecuteRequest(BaseModel):
    agent_type: str = Field(..., description="Target agent: farmer, buyer, transport, warehouse, processor, shared_workflow")
    message: str = Field(..., description="Prompt, offer, or query to send directly to the agent")
    test_mode: str = Field("custom", description="Test mode: understanding, realistic, adversarial, handoff, custom")
    scenario_id: Optional[str] = Field(None, description="Optional preset identifier")
    context: Optional[Dict[str, Any]] = Field(default_factory=dict, description="Execution parameters (crop, quantity, price, etc.)")


def _check_agent_permissions(agent_type: str, user: Optional[Dict[str, Any]]):
    """Enforces strict role-based permissions for agent testing."""
    if not user:
        raise HTTPException(status_code=401, detail="Authentication required for agent testing")

    role = (user.get("role") or "").lower()
    agent_norm = agent_type.lower().strip()

    # Admin has unrestricted access to test all agents and shared workflows
    if role in ["admin", "superadmin", "tester"]:
        return

    # Role-specific parity
    role_agent_map = {
        "farmer": ["farmer"],
        "buyer": ["buyer"],
        "trader": ["buyer"],
        "transporter": ["transport", "transporter"],
        "transport": ["transport", "transporter"],
        "warehouse": ["warehouse"],
        "processor": ["processor"],
    }

    allowed = role_agent_map.get(role, [])
    if agent_norm not in allowed:
        raise HTTPException(
            status_code=403,
            detail=f"Permission denied: As a '{role}', you can only test your own agent ({', '.join(allowed)}). Admin privilege required for full fleet & shared workflow testing."
        )


@router.get("/agents")
async def get_testable_agents():
    """Retrieve metadata for all 5 canonical agents plus the shared workflow orchestrator."""
    agents = AgentTestingService.get_canonical_agents()
    return {
        "success": True,
        "count": len(agents),
        "agents": agents
    }


@router.get("/presets")
async def get_test_presets(agent_type: Optional[str] = Query(None, description="Filter presets by agent")):
    """Retrieve understanding, realistic, adversarial, and handoff test scenario presets."""
    presets = AgentTestingService.get_presets(agent_type)
    return {
        "success": True,
        "presets": presets
    }


@router.post("/execute")
async def execute_agent_test(
    payload: AgentTestExecuteRequest,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """
    Directly execute an agent test through its real backend implementation.
    Enforces non-destructive dry-run execution, records LangGraph/service traces,
    and persists the session history.
    """
    _check_agent_permissions(payload.agent_type, current_user)

    try:
        result = await AgentTestingService.execute_agent_test(
            agent_type=payload.agent_type,
            message=payload.message,
            context=payload.context,
            test_mode=payload.test_mode,
            scenario_id=payload.scenario_id,
            user=current_user
        )
        return {
            "success": True,
            "data": result
        }
    except ValueError as ve:
        raise HTTPException(status_code=400, detail=str(ve))
    except Exception as e:
        logger.exception(f"Agent test execution error: {e}")
        return {
            "success": False,
            "error": str(e),
            "message": f"Execution failed for {payload.agent_type} agent."
        }


@router.get("/sessions")
async def list_test_sessions(
    agent_type: Optional[str] = Query(None),
    limit: int = Query(30, ge=1, le=100),
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve persisted past agent testing sessions and traces."""
    role = str(current_user.get("role", "")).lower()
    uid = current_user.get("user_id") or current_user.get("sub")
    user_id = uid if role != "admin" else None
    sessions = await AgentTestRepository.list_sessions(agent_type=agent_type, user_id=user_id, limit=limit)
    return {
        "success": True,
        "count": len(sessions),
        "sessions": sessions
    }


@router.get("/sessions/{session_id}")
async def get_test_session(
    session_id: str,
    current_user: Dict[str, Any] = Depends(get_current_user)
):
    """Retrieve full execution trace and telemetry for a specific test session."""
    session = await AgentTestRepository.get_by_id(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Test session not found")
    role = str(current_user.get("role", "")).lower()
    uid = str(current_user.get("user_id") or current_user.get("sub") or "")
    sess_uid = session.get("user_id")
    if role != "admin" and (not sess_uid or str(sess_uid) != uid):
        raise HTTPException(status_code=403, detail="Not authorized to view this test session")
    return {
        "success": True,
        "data": session
    }
