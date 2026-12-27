import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import models  # noqa: F401  (registers tables on Base.metadata)
from .api import auth as auth_api
from .api import cart as cart_api
from .api import catalog as catalog_api
from .api import eval_token as eval_api
from .api import orders as orders_api
from .config import get_settings
from .db import Base, engine
from .errors import DomainError
from .mcp_server import BearerAuthMiddleware, build_mcp_server
from .services import simulator


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = get_settings()
    if settings.auto_create_tables:
        Base.metadata.create_all(engine)
    task = asyncio.create_task(simulator.run_loop()) if settings.simulator_enabled else None
    try:
        # The MCP session manager must be running for /mcp to serve requests (mounted apps do not
        # get their own lifespan from FastAPI).
        async with app.state.mcp.session_manager.run():
            yield
    finally:
        if task:
            task.cancel()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Twiggy Commerce API", version="0.3.0", lifespan=lifespan)

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(DomainError)
    async def _domain_error(_: Request, exc: DomainError) -> JSONResponse:
        return JSONResponse(status_code=exc.status, content=exc.to_dict())

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [{"loc": list(e["loc"]), "msg": e["msg"], "type": e["type"]} for e in exc.errors()]
        return JSONResponse(
            status_code=422,
            content={"error": {"code": "VALIDATION_ERROR", "message": "Invalid request.", "details": {"errors": details}}},
        )

    @app.get("/healthz", tags=["meta"])
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    app.include_router(auth_api.router)
    app.include_router(eval_api.router)
    app.include_router(catalog_api.router)
    app.include_router(cart_api.router)
    app.include_router(orders_api.router)

    # MCP endpoint at /mcp, mounted last so every REST route above takes priority.
    app.state.mcp = build_mcp_server()
    app.mount("/", BearerAuthMiddleware(app.state.mcp.streamable_http_app()))
    return app


app = create_app()
