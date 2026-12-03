"""案例归因台 后端服务入口。

启动：uvicorn app.main:app --host 127.0.0.1 --port 8000
健康检查：GET /api/health
"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.routers import ROUTERS
from app.services.model_trial import TrialError, trial_service
from app.store import store


@asynccontextmanager
async def lifespan(app: FastAPI):
    # 首次启动幂等载入两份同名演示参数包，便于模型版本页直接核对完整链路。
    trial_service.ensure_demo_seed()
    yield


app = FastAPI(title="案例归因台", version="1.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(TrialError)
async def trial_error_handler(request: Request, exc: TrialError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"ok": False, "message": exc.message})


@app.get("/api/health")
def health() -> dict[str, object]:
    """健康检查：确认服务已经监听、示例数据已经就绪。"""
    return {"ok": True, "app": settings.app_name, "modules": len(store.module_names())}


@app.get("/api/overview")
def overview() -> dict[str, object]:
    """运营概览：把各业务模块的待处理量汇总成看板卡片。"""
    return store.overview()


# 资源路由含 /api/{module}，必须放在 health / overview 之后注册；
# 试算路由在 ROUTERS 中排在通用资源路由之前，保证 /api/model/trials 等
# 两段路径命中专用接口而不是 /api/{module}/{entry_id}。
for module in ROUTERS:
    app.include_router(module.router)
