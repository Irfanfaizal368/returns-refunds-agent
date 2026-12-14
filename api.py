"""Single-process teaching sandbox. A visitor plays both customer and reviewer."""

import hashlib
import os
import sqlite3
import threading
import time
from collections import deque
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException, Path as PathParam, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

from intake import analyze
from ledger import Conflict, Ledger, Missing
from stripe_test import ProviderError, StripeFixture, StripeTest

STATIC = Path(__file__).parent / "static"


class Intake(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)
    message: str = Field(min_length=3, max_length=500)
    use_ai: bool = False


class Review(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    decision: Literal["approve", "reject"]
    reviewer: str = Field(min_length=1, max_length=40)


class Limit:
    def __init__(self, maximum, seconds):
        self.maximum = maximum
        self.seconds = seconds
        self.calls = deque()
        self.lock = threading.Lock()

    def allow(self):
        with self.lock:
            now = time.monotonic()
            while self.calls and self.calls[0] <= now - self.seconds:
                self.calls.popleft()
            if len(self.calls) >= self.maximum:
                return False
            self.calls.append(now)
            return True


def create_app():
    app = FastAPI(title="Returns desk · simulation", version="1.0")
    stripe_key = os.getenv("RELAY_STRIPE_TEST_KEY")
    provider = StripeTest(stripe_key) if stripe_key else StripeFixture()
    ledger = Ledger(os.getenv("RETURNS_DB", "returns.db"), provider)
    key = os.getenv("GROQ_API_KEY")
    writes = Limit(100, 60)
    ai_minute, ai_day = Limit(6, 60), Limit(100, 86400)

    @app.middleware("http")
    async def headers(request, call_next):
        if request.method == "POST":
            length = request.headers.get("content-length", "")
            if not length.isdigit() or len(length) > 5 or int(length) > 4096:
                return JSONResponse({"detail": "Send at most 4 KB."}, status_code=413)
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.url.path == "/":
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; object-src 'none'; base-uri 'none'"
            )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        return JSONResponse(
            {"detail": "Check the workspace, message or review fields."},
            status_code=422,
        )

    @app.exception_handler(sqlite3.Error)
    async def unavailable(request, exc):
        return JSONResponse(
            {"detail": "Storage unavailable. Refresh before retrying."}, status_code=503
        )

    @app.exception_handler(ProviderError)
    async def provider_unavailable(request, exc):
        return JSONResponse(
            {
                "detail": "Stripe test result unavailable. Retry this case, not a new one."
            },
            status_code=502,
        )

    @app.exception_handler(Conflict)
    @app.exception_handler(Missing)
    async def rejected(request, exc):
        return JSONResponse(
            {"detail": str(exc)}, status_code=404 if isinstance(exc, Missing) else 409
        )

    def workspace(
        request: Request, x_workspace: Annotated[str, Header(pattern="^[0-9a-f]{64}$")]
    ):
        if request.method == "POST" and not writes.allow():
            raise HTTPException(429, "Busy. Retry in a minute.")
        return hashlib.sha256(x_workspace.encode()).hexdigest()

    Space = Annotated[str, Depends(workspace)]

    @app.get("/health")
    def health():
        with ledger.connection() as db:
            db.execute("SELECT 1 FROM cases LIMIT 1")
        return {
            "status": "ok",
            "payments": "simulated",
            "a110": provider.mode,
            "ai_available": bool(key),
        }

    @app.get("/api/cases")
    def cases(space: Space):
        return ledger.cases(space)

    @app.post("/api/intake")
    def intake(body: Intake, space: Space):
        use_ai = body.use_ai and key and ai_minute.allow() and ai_day.allow()
        result = analyze(body.message, key if use_ai else None)
        if body.use_ai and not use_ai:
            result.source = "fallback"
        case_id = None
        explanation = result.explain()
        if result.status == "pending_human_approval":
            result.status, case_id = ledger.request(
                space, result.order_id, result.reason, result.source, result.amount
            )
            explanation = result.explain()
            if result.status == "existing_case":
                result.amount = None
        elif result.status == "status" and result.order_id:
            case = next(
                (c for c in ledger.cases(space) if c["order_id"] == result.order_id),
                None,
            )
            if case:
                case_id = case["id"]
                explanation = (
                    f"{case['order_id']}: {case['status']} in this simulation."
                )
            else:
                explanation = "No return for this order in this workspace."
        return {**vars(result), "explanation": explanation, "case_id": case_id}

    CaseID = Annotated[str, PathParam(pattern="^[0-9a-f]{32}$")]

    @app.post("/api/cases/{case_id}/review")
    def review(case_id: CaseID, body: Review, space: Space):
        return {"status": ledger.review(space, case_id, body.decision, body.reviewer)}

    @app.post("/api/cases/{case_id}/process")
    def process(case_id: CaseID, space: Space):
        return {"status": ledger.process(space, case_id)}

    @app.post("/api/cases/{case_id}/notification")
    def notification(case_id: CaseID, space: Space):
        return {"status": ledger.notification(space, case_id)}

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(STATIC / "index.html")

    app.mount("/static", StaticFiles(directory=STATIC))
    return app
