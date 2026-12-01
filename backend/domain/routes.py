"""Assemble book, timing, permission and publication endpoints."""
from fastapi import APIRouter
from domain import (
    chapter_ticket_routes,
    patch_routes,
    recording_routes,
    timing_routes,
)

router=APIRouter()
for module in (recording_routes,timing_routes,patch_routes,chapter_ticket_routes):
    router.include_router(module.router)
