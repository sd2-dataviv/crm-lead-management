from fastapi import APIRouter

from app.api.v1 import admin, ai, intake, leads, users

api_router = APIRouter()
api_router.include_router(leads.router)
api_router.include_router(users.router)
api_router.include_router(intake.router)
api_router.include_router(admin.router)
api_router.include_router(ai.router)
