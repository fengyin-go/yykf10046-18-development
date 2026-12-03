"""业务路由汇总：试算凭单路由先于通用资源路由注册，避免两段路径被动态路由吞掉。

ROUTERS 保存路由模块，入口按 ``module.router`` 挂载；顺序即匹配顺序。
"""
from __future__ import annotations

from app.routers import resource, trial_routes

ROUTERS = [trial_routes, resource]
