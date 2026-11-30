"""Mount the tactile exhibit version, trace and declaration APIs."""
from fastapi import APIRouter

from domain import calibration_routes, card_routes, declaration_routes, exhibit_routes, trace_routes

router = APIRouter()
for section in (exhibit_routes, card_routes, trace_routes, calibration_routes, declaration_routes):
    router.include_router(section.router)
