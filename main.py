
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text

from auth import router as auth_router
from items import router as items_router
from claims import router as claims_router
from handover import router as handover_router
from audit_logs import router as audit_logs_router
from database import Base, engine
import models


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    yield


app = FastAPI(
    title="FindIt API",
    description="Smart Ownership Verification and Recovery System",
    version="1.0.0",
    lifespan=lifespan,
)

# Serve uploaded item photos
UPLOAD_DIR = Path(__file__).resolve().parent / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

app.mount(
    "/uploads",
    StaticFiles(directory=str(UPLOAD_DIR)),
    name="uploads",
)

# Register routers
app.include_router(auth_router)
app.include_router(items_router)
app.include_router(claims_router)
app.include_router(handover_router)
app.include_router(audit_logs_router)

# CORS configuration
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/")
def home():
    return {
        "message": "Welcome to FindIt API",
        "status": "running",
    }


@app.get("/health")
def health_check():
    return {"status": "healthy"}


@app.get("/database-status")
def database_status():
    with engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT name FROM sqlite_master "
                "WHERE type='table' ORDER BY name"
            )
        ).scalars().all()

    return {
        "database": "connected",
        "tables": tables,
    }
