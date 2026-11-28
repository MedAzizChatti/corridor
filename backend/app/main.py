from fastapi import APIRouter, FastAPI

from app.routers import health


def create_app() -> FastAPI:
    app = FastAPI(title="Corridor")

    api = APIRouter(prefix="/api")
    api.include_router(health.router)
    app.include_router(api)

    return app


app = create_app()
