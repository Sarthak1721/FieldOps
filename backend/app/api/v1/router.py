"""Aggregator for every v1 route module.

main.py includes exactly ONE router. This file includes all the feature
routers. Adding an endpoint tomorrow means touching this file, not the
application entrypoint — that keeps main.py stable and merge-conflict free.
"""

from fastapi import APIRouter

from app.api.v1.routes import health, info

api_router = APIRouter()

# Order matters only when paths could overlap; here they do not.
api_router.include_router(health.router)
api_router.include_router(info.router)
