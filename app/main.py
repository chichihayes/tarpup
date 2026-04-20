import logging
import os
from contextlib import asynccontextmanager
from uuid import uuid4

from dotenv import load_dotenv
import structlog
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.manager import router as manager_router
from app.api.negotiation import router as negotiation_router
from app.api.negotiation import shutdown_round_executor
from app.middleware.auth import verify_jwt
from app.negotiation_engine import term_extractor
from app.negotiation_engine.agents import match_agent, seeker_agent
from app.negotiation_engine.tools import register_all_tools

load_dotenv(override=True)

# Suppress verbose HTTP/2 debug output from Supabase SDK calls
logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("httpcore").setLevel(logging.WARNING)
logging.getLogger("hpack").setLevel(logging.WARNING)
logging.getLogger("h2").setLevel(logging.WARNING)
_logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Initialize shared application resources at startup and clean them up on shutdown."""

    # Register negotiation-engine tools and eagerly build shared LLM clients so
    # the first real request does not pay the cold-start cost.
    register_all_tools()
    if not os.getenv("ANTHROPIC_API_KEY"):
        _logger.warning("anthropic_api_key_missing_at_startup")
    else:
        seeker_agent._get_anthropic_client()
        match_agent._get_anthropic_client()
        term_extractor._get_anthropic_client()
    yield
    # Shut down the shared round executor so queued negotiation work cannot
    # outlive the FastAPI process.
    shutdown_round_executor()


app = FastAPI(
    title="Tarpspace Negotiation Engine",
    description="Social activity matching POC — agent-to-agent alignment",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:3014",
        "http://127.0.0.1:3014",
        "http://localhost:3015",
        "http://127.0.0.1:3015",
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Existing-Thread-Id", "X-Trace-Id"],
)

# JWT middleware applies to all routes except explicit public paths (e.g. /health).
app.middleware("http")(verify_jwt)


@app.middleware("http")
async def add_trace_id(request: Request, call_next):
    """Attach a unique trace ID to every request for log correlation."""
    trace_id = str(uuid4())
    with structlog.contextvars.bound_contextvars(
        trace_id=trace_id,
        path=request.url.path,
        method=request.method,
    ):
        response = await call_next(request)
        response.headers["X-Trace-Id"] = trace_id
        return response


# Mount routers
app.include_router(negotiation_router, prefix="/api/v1/negotiation")
app.include_router(manager_router, prefix="/api/v1/manager")


@app.get("/health", tags=["health"])
async def health():
    return {"status": "ok"}
