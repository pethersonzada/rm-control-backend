import logging
import time
import threading
from collections import Counter
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.exc import ArgumentError, SQLAlchemyError

from app.config import load_settings
from app.database import connect
from app.models import InstitutionalTemplate, InstitutionalDocument, DailyReceipt, OccurrenceItem, AccessRequest, FirebaseMembership, FinancialReview, NativeTicket, Occurrence, OperationalPolicy, Store, SupplierCheck, UnitReference
from app.routers import templates, daily, admin, catalog, imports, operations, policies, stores, supplier_checks, tickets, units
from app.security import RateLimiter, RequestLimits

logger = logging.getLogger("rm_control")


def create_app(settings=None, engine=None):
    settings = settings or load_settings()
    app = FastAPI(redirect_slashes=False, title="RM Control API", version="0.3.0", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.settings = settings
    if engine is None and settings.enabled:
        try:
            engine = connect(settings.database_url)
        except (ArgumentError, ValueError):
            logger.error("database_configuration_invalid")
    app.state.engine = engine
    app.state.limiter = RateLimiter()
    metrics_lock = threading.Lock()
    metrics = Counter()
    uptime_start = time.monotonic()
    app.add_middleware(RequestLimits)
    app.add_middleware(
        CORSMiddleware, allow_origins=list(settings.origins),
        allow_methods=["GET", "POST", "PATCH", "PUT"],
        allow_headers=["Authorization", "Content-Type", "Idempotency-Key"],
        expose_headers=["X-RM-Account-Denied", "Retry-After", "X-Request-ID"],
    )

    @app.middleware("http")
    async def observe(request: Request, call_next):
        started = time.monotonic()
        # Never trust or log an identifier supplied by an external client.
        request_id = uuid4().hex
        request.state.request_id = request_id
        try:
            response = await call_next(request)
        except Exception:
            with metrics_lock:
                metrics["requests"] += 1
                metrics["server_errors"] += 1
            logger.error("unhandled_request_error request_id=%s route=%s", request_id, getattr(request.scope.get("route"), "path", "unmatched"))
            duration_ms = (time.monotonic() - started) * 1000
            with metrics_lock:
                metrics["duration_ms"] += duration_ms
                metrics["slow_requests"] += int(duration_ms >= 5000)
            headers = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff", "X-Request-ID": request_id}
            origin = request.headers.get("origin")
            if origin in settings.origins:
                headers.update({"Access-Control-Allow-Origin": origin, "Access-Control-Expose-Headers": "X-Request-ID", "Vary": "Origin"})
            return JSONResponse({"detail": "Erro interno. Tente novamente."}, 500, headers=headers)
        duration_ms = (time.monotonic() - started) * 1000
        with metrics_lock:
            metrics["requests"] += 1
            metrics["duration_ms"] += duration_ms
            metrics["server_errors"] += int(response.status_code >= 500)
            metrics["client_errors"] += int(400 <= response.status_code < 500)
            metrics["rate_limited"] += int(response.status_code == 429)
            metrics["slow_requests"] += int(duration_ms >= 5000)
        response.headers["X-Request-ID"] = request_id
        route = request.scope.get("route")
        logger.info(
            "http_request request_id=%s route=%s method=%s status=%d duration_ms=%.1f",
            request_id, getattr(route, "path", "unmatched"), request.method, response.status_code,
            (time.monotonic() - started) * 1000,
        )
        return response

    @app.exception_handler(RequestValidationError)
    async def invalid_input(_request, error):
        fields = [{"field": ".".join(str(part) for part in item["loc"]), "type": item["type"]}
                  for item in error.errors()[:20]]
        return JSONResponse({"detail": "Campos inválidos.", "fields": fields}, 422)

    @app.exception_handler(SQLAlchemyError)
    async def database_error(_request, _error):
        logger.warning("database_operation_failed")
        return JSONResponse({"detail": "Banco indisponível ou operação interrompida. Tente novamente."}, 503)

    from app.routers.stores import Admin

    @app.get("/admin/diagnostics")
    def diagnostics(principal: Admin):
        if not principal.can_delegate_admin:
            raise HTTPException(403, "Acesso restrito ao responsável.")
        with metrics_lock:
            values = dict(metrics)
        count = values.get("requests",0)
        return {"uptime_seconds":int(time.monotonic()-uptime_start),"requests":count,
                "server_errors":values.get("server_errors",0),"client_errors":values.get("client_errors",0),
                "rate_limited":values.get("rate_limited",0),"slow_requests":values.get("slow_requests",0),
                "mean_duration_ms":round(values.get("duration_ms",0)/max(count,1),1),
                "scope":"process-local"}

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/ready")
    def ready():
        if not settings.enabled or engine is None:
            raise HTTPException(503, "Ambiente operacional indisponível.")
        with engine.connect() as connection:
            connection.execute(select(Occurrence.id,Occurrence.generation_invoice,Occurrence.official_status).limit(1))
            connection.execute(select(OccurrenceItem.official_approval).limit(1))
            connection.execute(select(DailyReceipt.id).limit(1))
            connection.execute(select(InstitutionalTemplate.id).limit(1))
            connection.execute(select(InstitutionalDocument.id).limit(1))
            connection.execute(select(NativeTicket.occurrence_id).limit(1))
            connection.execute(select(SupplierCheck.id).limit(1))
            connection.execute(select(OperationalPolicy.organization).limit(1))
            connection.execute(select(FinancialReview.occurrence_id).limit(1))
            connection.execute(select(UnitReference.id).limit(1))
            if settings.firebase_project_id:
                connection.execute(select(Store.id).limit(1))
                connection.execute(select(AccessRequest.id).limit(1))
                connection.execute(select(FirebaseMembership.id).limit(1))
        return {"status": "ready"}

    app.include_router(templates.router)
    app.include_router(daily.router)
    app.include_router(units.router)
    app.include_router(policies.router)
    app.include_router(supplier_checks.router)
    app.include_router(catalog.router)
    app.include_router(stores.router)
    app.include_router(tickets.router)
    app.include_router(admin.router)
    app.include_router(operations.router)
    app.include_router(imports.router)
    return app


app = create_app()
