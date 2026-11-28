import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .security_middleware import SecurityMiddleware
from .services.marketing_publisher import run_worker
from .routers import (
    agency,
    agent_tools,
    agents,
    auth,
    calendar,
    catalog,
    clients,
    conversations,
    dashboard,
    domains,
    leads,
    legal,
    marketing,
    portal,
    providers,
    reports,
    restaurants,
    stationery,
    stationery_sellers,
    stationery_public,
    orders,
    subscriptions,
    promotions,
    whatsapp,
    whatsapp_cloud,
    whatsapp_cloud_webhook,
    widget,
)
settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    task = None
    stop = None
    if settings.social_worker_enabled:
        stop = asyncio.Event()
        task = asyncio.create_task(run_worker(stop))
    try:
        yield
    finally:
        if task and stop:
            stop.set()
            await task


app = FastAPI(
    title="OpenLivery API",
    description="API to manage agencies, clients and AI agents.",
    version="0.3.0",
    lifespan=lifespan,
)
app.add_middleware(
    CORSMiddleware,
    # The configured frontend origin (a real domain in production) plus any
    # localhost/127.0.0.1 port, so changing WEB_PORT never breaks local dev.
    allow_origins=[settings.frontend_url],
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Authorization", "Content-Type", "X-Bridge-Token", "X-Requested-With"],
)
app.add_middleware(SecurityMiddleware)


@app.get("/health", tags=["System"])
def health():
    return {"status": "ok"}


app.include_router(auth.router, prefix="/api")
app.include_router(agency.router, prefix="/api")
app.include_router(clients.router, prefix="/api")
app.include_router(calendar.router, prefix="/api")
app.include_router(agents.router, prefix="/api")
app.include_router(agent_tools.router, prefix="/api")
app.include_router(providers.router, prefix="/api")
app.include_router(restaurants.router, prefix="/api")
app.include_router(orders.router, prefix="/api")
app.include_router(stationery.router, prefix="/api")
app.include_router(stationery_sellers.router, prefix="/api")
app.include_router(stationery_public.router, prefix="/api")
app.include_router(reports.router, prefix="/api")
app.include_router(catalog.router, prefix="/api")
app.include_router(conversations.router, prefix="/api")
app.include_router(leads.router, prefix="/api")
app.include_router(legal.router, prefix="/api")
app.include_router(marketing.router, prefix="/api")
app.include_router(dashboard.router, prefix="/api")
app.include_router(portal.router, prefix="/api")
app.include_router(whatsapp.router, prefix="/api")
app.include_router(whatsapp.internal_router, prefix="/api")
app.include_router(whatsapp_cloud.router, prefix="/api")
app.include_router(whatsapp_cloud_webhook.public_router, prefix="/api")
app.include_router(widget.router, prefix="/api")
app.include_router(domains.public_router, prefix="/api")

app.include_router(subscriptions.router, prefix="/api")

app.include_router(promotions.router, prefix="/api")
