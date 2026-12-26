"""Aggregator for every v1 route module.

main.py includes exactly ONE router. This file includes all the feature
routers. Adding an endpoint tomorrow means touching this file, not the
application entrypoint — that keeps main.py stable and merge-conflict free.
"""

from fastapi import APIRouter

from app.api.v1.routes import (
    alerts,
    ask,
    auth,
    guides,
    health,
    incidents,
    info,
    services,
)

api_router = APIRouter()

# Order matters only when paths could overlap. Static paths like /health are
# listed before resource routers so a future /services/{id} catch-all can never
# shadow them.
api_router.include_router(health.router)
api_router.include_router(info.router)
api_router.include_router(auth.router)
api_router.include_router(services.router)
# Incidents declare their own full paths (/services/{id}/incidents and
# /incidents/{id}), so this router carries no prefix. Registered AFTER the
# services router purely for readability; Starlette matches on the full path,
# so /services/{service_id}/incidents cannot be shadowed by
# /services/{service_id}.
api_router.include_router(incidents.router)
api_router.include_router(alerts.router)
api_router.include_router(guides.router)
api_router.include_router(ask.router)
