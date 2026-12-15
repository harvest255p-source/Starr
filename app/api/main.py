from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from app.db import engine, SessionLocal
from app.models import Base
from app.config import settings
from app.services.platform import seed_defaults
from app.api.routes import router
import logging

@asynccontextmanager
async def lifespan(app:FastAPI):
    if settings.auto_create_tables:
        async with engine.begin() as conn: await conn.run_sync(Base.metadata.create_all)
    async with SessionLocal() as session:
        async with session.begin(): await seed_defaults(session)
    yield
    await engine.dispose()

app=FastAPI(title="BEKBUILDER ULTIMATE API",version="2.0.0",lifespan=lifespan)
app.add_middleware(CORSMiddleware,allow_origins=[settings.public_base_url],allow_credentials=False,allow_methods=["GET","POST","PATCH"],allow_headers=["*"])
app.include_router(router,prefix="/api")
@app.get("/health")
async def health():
    # Configuration strings alone are not proof that a provider adapter exists or works.
    return {"status":"ok","hosting":"NOT_CONFIGURED","payments":"NOT_CONFIGURED","database":"connected_at_startup"}
