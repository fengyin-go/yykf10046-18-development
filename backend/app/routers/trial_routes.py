"""模型试算凭单接口：工件上传、试算派单、执行侧回执、导入登记与对比重跑。

这些路由必须先于通用资源路由（resource.router）注册，否则
``/api/model/trials`` 这类两段路径会被 ``/api/{module}/{entry_id}`` 抢先匹配。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, File, Form, UploadFile
from pydantic import BaseModel, Field

from app.services.model_trial import TrialError, trial_service

router = APIRouter(prefix="/api", tags=["模型试算"])


# ---------------------------------------------------------------------------
# 请求体契约
# ---------------------------------------------------------------------------

class TextArtifactPayload(BaseModel):
    filename: str = "parameter-package.json"
    content: str
    package_name: str
    team: str = ""
    version: str = ""
    uploaded_by: str = "发布负责人"


class TrialCreatePayload(BaseModel):
    artifact_id: str
    sample_ids: list[str] | None = None
    owner: str = "发布负责人"
    auto_deliver: bool = True


class ExecutionControlPayload(BaseModel):
    online: bool
    reason: str = ""


class ReceiptPayload(BaseModel):
    voucher_code: str | None = None
    voucher: str | None = None
    trial_id: int | str | None = None
    job_id: str | None = None
    artifact_id: str | None = None
    artifact_sha256: str | None = None
    kind: str | None = None
    late: bool = False
    note: str = ""
    auto_compute: bool = False
    results: list[dict[str, Any]] | None = None


class ImportPayload(BaseModel):
    owner: str | None = None
    负责人: str | None = None
    版本号: str | None = None
    训练样本数: str | int | None = None
    remark: str | None = None


class ClosePayload(BaseModel):
    reason: str = ""


class ComparisonCreatePayload(BaseModel):
    name: str = ""
    voucher_codes: list[str] = Field(default_factory=list)
    owner: str = "发布负责人"


class VoucherRerunPayload(BaseModel):
    voucher_codes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# 固定样例与执行侧控制
# ---------------------------------------------------------------------------

@router.get("/model/trial-samples")
def list_trial_samples() -> dict[str, Any]:
    return {"items": trial_service.list_samples(), "total": len(trial_service.list_samples())}


@router.get("/model/execution/status")
def execution_status() -> dict[str, Any]:
    return trial_service.execution_status()


@router.post("/model/execution/control")
def execution_control(payload: ExecutionControlPayload) -> dict[str, Any]:
    return {"ok": True, "execution": trial_service.set_execution_online(payload.online, payload.reason)}


# ---------------------------------------------------------------------------
# 工件上传与清单
# ---------------------------------------------------------------------------

@router.post("/model/trial-artifacts/text")
def create_text_artifact(payload: TextArtifactPayload) -> dict[str, Any]:
    artifact = trial_service.create_artifact(
        filename=payload.filename,
        content=payload.content.encode("utf-8"),
        package_name=payload.package_name,
        team=payload.team,
        version=payload.version,
        uploaded_by=payload.uploaded_by,
    )
    return {"ok": True, "artifact": artifact, "message": f"工件 {artifact['id']} 已落盘并计算指纹"}


@router.post("/model/trial-artifacts")
async def upload_artifact(
    file: UploadFile = File(...),
    package_name: str = Form(...),
    team: str = Form(""),
    version: str = Form(""),
    uploaded_by: str = Form("发布负责人"),
) -> dict[str, Any]:
    content = await file.read()
    artifact = trial_service.create_artifact(
        filename=file.filename or "parameter-package.json",
        content=content,
        package_name=package_name,
        team=team,
        version=version,
        uploaded_by=uploaded_by,
    )
    return {"ok": True, "artifact": artifact, "message": f"工件 {artifact['id']} 已上传，SHA256 已登记"}


@router.post("/model/trial-artifacts/seed-demo")
def seed_demo_artifacts() -> dict[str, Any]:
    return trial_service.ensure_demo_seed()


@router.get("/model/trial-artifacts")
def list_artifacts(package_name: str | None = None) -> dict[str, Any]:
    items = trial_service.list_artifacts(package_name=package_name)
    return {"items": items, "total": len(items)}


@router.get("/model/trial-artifacts/{artifact_id}")
def get_artifact(artifact_id: str) -> dict[str, Any]:
    return {"artifact": trial_service.get_artifact(artifact_id)}


# ---------------------------------------------------------------------------
# 试算凭单
# ---------------------------------------------------------------------------

@router.post("/model/trials")
def create_trial(payload: TrialCreatePayload) -> dict[str, Any]:
    trial = trial_service.create_trial(
        artifact_id=payload.artifact_id,
        sample_ids=payload.sample_ids,
        owner=payload.owner,
        auto_deliver=payload.auto_deliver,
    )
    return {"ok": True, "trial": trial, "voucher_code": trial["voucher_code"],
            "message": f"试算凭单 {trial['voucher_code']} 已创建"}


@router.get("/model/trials")
def list_trials(
    package_name: str | None = None,
    artifact_id: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    items = trial_service.list_trials(package_name=package_name, artifact_id=artifact_id, status=status)
    return {"items": items, "total": len(items)}


@router.get("/model/trials/{trial_ref}")
def get_trial(trial_ref: str) -> dict[str, Any]:
    return {"trial": trial_service.get_trial(trial_ref)}


@router.get("/model/vouchers/{voucher_code}")
def get_voucher(voucher_code: str) -> dict[str, Any]:
    return {"trial": trial_service.get_trial(voucher_code)}


@router.post("/model/trials/{trial_ref}/close")
def close_trial(trial_ref: str, payload: ClosePayload) -> dict[str, Any]:
    trial = trial_service.close_trial(trial_ref, payload.reason)
    return {"ok": True, "trial": trial, "message": f"凭单 {trial['voucher_code']} 已办结留档"}


# ---------------------------------------------------------------------------
# 执行侧：领走作业与交回回执（含断线恢复后的迟到证明归属）
# ---------------------------------------------------------------------------

@router.post("/model/execution/jobs/{job_id}/claim")
def claim_job(job_id: str) -> dict[str, Any]:
    return trial_service.claim_job(job_id)


@router.post("/model/execution/receipts")
def submit_receipt(payload: ReceiptPayload) -> dict[str, Any]:
    return trial_service.submit_receipt(payload.model_dump(exclude_none=True))


@router.post("/model/trials/{trial_ref}/receipts")
def submit_trial_receipt(trial_ref: str, payload: ReceiptPayload) -> dict[str, Any]:
    data = payload.model_dump(exclude_none=True)
    data.setdefault("voucher_code", trial_ref)
    data["trial_id"] = trial_ref
    return trial_service.submit_receipt(data)


@router.get("/model/receipts")
def list_receipts() -> dict[str, Any]:
    items = trial_service.list_receipts()
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# 确认导入：通过凭单 → 正式模型登记（幂等，绑定同一工件指纹）
# ---------------------------------------------------------------------------

@router.post("/model/vouchers/{voucher_code}/import")
def import_voucher(voucher_code: str, payload: ImportPayload) -> dict[str, Any]:
    return trial_service.import_voucher(voucher_code, payload.model_dump(exclude_none=True))


@router.get("/model/trial-registrations")
def list_registrations() -> dict[str, Any]:
    items = trial_service.list_registrations()
    return {"items": items, "total": len(items)}


# ---------------------------------------------------------------------------
# 对比视图：用导入凭单重跑实际工件，逐侧对证
# ---------------------------------------------------------------------------

@router.post("/comparison/trial-comparisons")
def create_comparison(payload: ComparisonCreatePayload) -> dict[str, Any]:
    comp = trial_service.create_comparison(
        name=payload.name, voucher_codes=payload.voucher_codes, owner=payload.owner)
    return {"ok": True, "comparison": comp, "message": f"试算对比 {comp['code']} 已建立"}


@router.get("/comparison/trial-comparisons")
def list_comparisons() -> dict[str, Any]:
    items = trial_service.list_comparisons()
    return {"items": items, "total": len(items)}


@router.get("/comparison/trial-comparisons/{comp_id}")
def get_comparison(comp_id: str) -> dict[str, Any]:
    return {"comparison": trial_service.get_comparison(comp_id)}


@router.post("/comparison/trial-comparisons/{comp_id}/rerun")
def rerun_comparison(comp_id: str) -> dict[str, Any]:
    return trial_service.rerun_comparison(comp_id)


@router.post("/comparison/trial-rerun")
def rerun_vouchers(payload: VoucherRerunPayload) -> dict[str, Any]:
    return trial_service.rerun_vouchers(payload.voucher_codes)
