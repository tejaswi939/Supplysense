from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api import alerts, assistant, auth, catalog, company, events, forecasts, health, imports, inventory, performance, profit, purchasing, replenishment, routes, sales, supplier_portal, transfers
from .core import errors, logging
from .core.config import settings
from .core.db import SessionLocal
from .services import timer


@asynccontextmanager
async def lifespan(_: FastAPI):
    stop = timer.start(SessionLocal, settings.alert_minutes) if settings.alert_minutes > 0 else None
    yield
    if stop:
        stop.set()


def create_app() -> FastAPI:
    dev = settings.environment == "development"
    app = FastAPI(title="SupplySense AI", version="0.1.0", docs_url="/api/docs" if dev else None, redoc_url=None, lifespan=lifespan,
                  openapi_url="/api/openapi.json" if dev else None)
    logging.install(app)
    errors.install(app)
    if settings.cors_origins:
        app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
                           allow_methods=["*"], allow_headers=["Authorization", "Content-Type"])
    for module in (health, auth, company, catalog, inventory, sales, imports, forecasts, events, purchasing,
                   transfers, replenishment, routes, profit, performance, alerts, assistant, supplier_portal):
        app.include_router(module.router, prefix="/api/v1")
    return app


app = create_app()
