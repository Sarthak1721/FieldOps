"""Aggregator for every v1 route module.

main.py includes exactly ONE router. This file includes all the feature
routers. Adding an endpoint tomorrow means touching this file, not the
application entrypoint — that keeps main.py stable and merge-conflict free.
"""

from fastapi import APIRouter

from app.api.v1.routes import (
    ask,
    assets,
    auth,
    health,
    info,
    inspections,
    manuals,
)

api_router = APIRouter()

# Order matters only when paths could overlap. Static paths like /health are
# listed before resource routers so a future /assets/{id} catch-all can never
# shadow them.
api_router.include_router(health.router)
api_router.include_router(info.router)
api_router.include_router(auth.router)
api_router.include_router(assets.router)
# Inspections declare their own full paths (/assets/{id}/inspections and
# /inspections/{id}), so this router carries no prefix. Registered AFTER the
# asset router purely for readability; Starlette matches on the full path, so
# /assets/{asset_id}/inspections cannot be shadowed by /assets/{asset_id}.
api_router.include_router(inspections.router)
api_router.include_router(manuals.router)
api_router.include_router(ask.router)
