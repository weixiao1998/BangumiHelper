import asyncio
import subprocess
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from loguru import logger

from app.api import api_router
from app.core.scheduler import start_scheduler, stop_scheduler
from app.services.data_sources.base import DataSourceError


def run_migrations():
    result = subprocess.run(
        [".venv/bin/alembic", "upgrade", "head"],
        capture_output=True,
        text=True
    )
    if result.returncode != 0:
        logger.error(f"Migration failed: {result.stderr}")
        raise RuntimeError(f"Migration failed: {result.stderr}")


@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_event_loop()
    await loop.run_in_executor(None, run_migrations)

    await start_scheduler()
    logger.info("Scheduler started")

    yield

    await stop_scheduler()
    logger.info("Scheduler stopped")


app = FastAPI(
    title="BangumiHelper API",
    description="A modern bangumi tracking and downloading assistant",
    version="1.0.0",
    lifespan=lifespan,
)


@app.exception_handler(DataSourceError)
async def data_source_error_handler(_request, exc: DataSourceError) -> JSONResponse:
    """外部数据源网络/超时/非 2xx 错误统一返回 502，避免泄漏为 500。"""
    logger.warning(f"DataSource request failed: {exc}")
    return JSONResponse(status_code=502, content={"detail": str(exc)})


app.include_router(api_router, prefix="/api")
