from fastapi import APIRouter

from app.api.v1 import admin, ai, finder, intake, leads, marketing_os, reports, tasks, users

api_router = APIRouter()
api_router.include_router(leads.router)
api_router.include_router(users.router)
api_router.include_router(intake.router)
api_router.include_router(admin.router)
api_router.include_router(ai.router)
api_router.include_router(tasks.router)
api_router.include_router(reports.router)
api_router.include_router(marketing_os.router)
api_router.include_router(finder.router)
