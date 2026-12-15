import pytest, pytest_asyncio
from sqlalchemy.ext.asyncio import create_async_engine,async_sessionmaker
from app.models import Base

@pytest_asyncio.fixture
async def session():
    engine=create_async_engine("sqlite+aiosqlite:///:memory:",connect_args={"check_same_thread":False})
    async with engine.begin() as c: await c.run_sync(Base.metadata.create_all)
    factory=async_sessionmaker(engine,expire_on_commit=False)
    async with factory() as s:
        yield s
    await engine.dispose()
