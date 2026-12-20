"""
backend/middleware/exception_handler.py

Global exception handler returning standardized JSON error responses.
"""

import logging
import os
from fastapi import Request
from fastapi.responses import JSONResponse

logger = logging.getLogger("GlobalExceptionHandler")


async def global_exception_handler(request: Request, exc: Exception):
    logger.error(f"Unhandled exception on {request.url.path}: {exc}", exc_info=True)
    expose_detail = (
        os.getenv("DEBUG", "false").lower() in ("1", "true", "yes")
        or os.getenv("ENVIRONMENT", "production").lower() in ("dev", "development", "local", "test")
    )
    return JSONResponse(
        status_code=500,
        content={
            "success": False,
            "error": "Internal server error",
            "detail": str(exc) if expose_detail else "An unexpected internal error occurred.",
            "path": request.url.path,
        },
    )

