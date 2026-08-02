"""Aggregator for every v1 route module.

main.py includes exactly ONE router. This file includes all the feature
routers. Adding an endpoint tomorrow means touching this file, not the
application entrypoint — that keeps main.py stable and merge-conflict free.
"""

from fastapi import APIRouter

from app.api.v1.routes import assets, auth, health, info

api_router = APIRouter()

# Order matters only when paths could overlap. Static paths like /health are
# listed before resource routers so a future /assets/{id} catch-all can never
# shadow them.
api_router.include_router(health.router)
api_router.include_router(info.router)
api_router.include_router(auth.router)
api_router.include_router(assets.router)
