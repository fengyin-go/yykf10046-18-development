"""模型试算领域服务：工件登记、试算凭单、执行侧回执、导入登记与对比重跑。

一致性主线：
  上传工件（落盘 + SHA256）→ 发起试算时把工件指纹快照进凭单
  → 执行侧领走/交回证明（回执按凭单号/作业号归属）
  → 负责人只对通过固定样例的凭单确认导入（幂等，绑定同一指纹）
  → 同名其他试算办结留档、永不获得发布资格
  → 对比视图按凭单重新读取磁盘工件重跑，逐侧对证实际采用的工件。

所有试算子系统状态存放在 SQLite modules 表的 ``model_trial`` 文档键中，
导入时与 ``model`` 正式登记行在同一个写事务内提交。
"""
from __future__ import annotations

from typing import Any

from app import trial_engine as engine
from app.store import store

DOC_KEY = "model_trial"
MODEL_MODULE = "model"
COMPARISON_MODULE = "comparison"


class TrialError(Exception):
    """业务校验失败；status 决定 HTTP 状态码。"""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.message = message
        self.status = status


def _empty_state() -> dict[str, Any]:
    return {
        "version": 1,
        "execution": {"online": True, "updated_at": engine.now_iso(), "note": "执行侧接口在线"},
        "artifacts": [],
        "vouchers": [],
        "jobs": [],
        "receipts": [],
        "comparisons": [],
        "registrations": [],
        "events": [],
        "seq": {"voucher": 0, "receipt": 0, "job": 0, "comparison": 0},
        "demo_seeded": False,
    }


class ModelTrialService:
    # ------------------------------------------------------------------ 基础

    def _peek_state(self) -> dict[str, Any] | None:
        rows = store.rows(DOC_KEY)
        return rows[0] if rows else None

    @staticmethod
    def _state(records_map: dict[str, list]) -> dict[str, Any]:
        rows = records_map[DOC_KEY]
        if not rows:
            state = _empty_state()
            rows.append(state)
        state = rows[0]
        for key, default in _empty_state().items():
            state.setdefault(key, default)
        state.setdefault("seq", {}).update(
            {k: state.get("seq", {}).get(k, 0) for k in ("voucher", "receipt", "job", "comparison")}
        )
        return state

    @staticmethod
    def _event(state: dict[str, Any], event_type: str, detail: str, *, target: str | None = None,
               actor: str = "发布负责人") -> None:
        state["events"].append({
            "at": engine.now_iso(), "actor": actor, "type": event_type,
            "target": target, "detail": detail,
        })
        if len(state["events"]) > 500:
            del state["events"][: len(state["events"]) - 500]

    @staticmethod
    def _find_artifact(state: dict[str, Any], artifact_id: str) -> dict[str, Any]:
        artifact = next((a for a in state["artifacts"] if a["id"] == artifact_id), None)
        if artifact is None:
            raise TrialError(f"模型工件 {artifact_id} 不存在，请先上传工件文件", 404)
        return artifact

    @staticmethod
    def _find_voucher(state: dict[str, Any], code_or_id: str | int) -> dict[str, Any]:
        if isinstance(code_or_id, int) or str(code_or_id).isdigit():
            voucher = next((v for v in state["vouchers"] if v["id"] == int(code_or_id)), None)
        else:
            voucher = next((v for v in state["vouchers"] if v["voucher_code"] == code_or_id), None)
        if voucher is None:
            raise TrialError(f"模型试算凭单 {code_or_id} 不存在", 404)
        return voucher

    @staticmethod
    def _validate_sample_ids(sample_ids: list[str] | None) -> list[str]:
        if not sample_ids:
            return [s["sample_id"] for s in engine.FIXED_SAMPLES]
        ids = [sid for sid in sample_ids if sid]
        unknown = [sid for sid in ids if sid not in engine.SAMPLE_BY_ID]
        if unknown:
            raise TrialError(f"未知固定样例：{'、'.join(unknown)}", 400)
        # 去重并保持固定样例顺序
        return [s["sample_id"] for s in engine.FIXED_SAMPLES if s["sample_id"] in set(ids)]

    def _trial_view(self, voucher: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        receipts = [r for r in state["receipts"] if r.get("trial_id") == voucher["id"]]
        events = [e for e in state["events"] if e.get("target") == voucher["voucher_code"]]
        artifact = next((a for a in state["artifacts"] if a["id"] == voucher["artifact_id"]), None)
        view = dict(voucher)
        view["receipts"] = receipts
        view["events"] = events
        view["artifact"] = artifact
        return view

    # ------------------------------------------------------------------ 样例/执行侧

    @staticmethod
    def list_samples() -> list[dict[str, Any]]:
        return [dict(s) for s in engine.FIXED_SAMPLES]

    def execution_status(self) -> dict[str, Any]:
        state = self._peek_state() or _empty_state()
        return dict(state["execution"])

    def set_execution_online(self, online: bool, reason: str = "") -> dict[str, Any]:
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            state["execution"] = {
                "online": bool(online),
                "updated_at": engine.now_iso(),
                "note": reason or ("执行侧接口已恢复" if online else "执行侧模拟断线，回执将延迟到达"),
            }
            self._event(
                state, "execution_toggle",
                f"执行侧接口{'恢复在线' if online else '模拟断线'}：{reason or state['execution']['note']}",
                target="execution", actor="发布负责人",
            )
            return dict(state["execution"])

    # ------------------------------------------------------------------ 工件

    def create_artifact(
        self,
        *,
        filename: str,
        content: bytes,
        package_name: str,
        team: str = "",
        version: str = "",
        uploaded_by: str = "发布负责人",
        source: str = "upload",
        demo_key: str | None = None,
    ) -> dict[str, Any]:
        package_name = (package_name or "").strip()
        if not package_name:
            raise TrialError("参数包名称必填：两份同名包请填写完全一致的参数包名称")
        if not content:
            raise TrialError("上传的模型工件文件为空")
        artifact_id = engine.new_artifact_id()
        storage_path, _ = engine.store_artifact_file(artifact_id, filename, content)
        digest = engine.sha256_bytes(content)
        inspection = engine.inspect_package(content)
        artifact = {
            "id": artifact_id,
            "package_name": package_name,
            "team": (team or "").strip(),
            "version": (version or "").strip(),
            "filename": engine.safe_filename(filename),
            "content_type": "application/octet-stream",
            "size": len(content),
            "sha256": digest,
            "storage_path": storage_path,
            "uploaded_at": engine.now_iso(),
            "uploaded_by": uploaded_by,
            "source": source,
            "demo_key": demo_key,
            "inspection": inspection,
        }
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            state["artifacts"].append(artifact)
            self._event(
                state, "artifact_uploaded",
                f"工件 {artifact_id} 登记：同名包「{package_name}」/{team or '未填团队'}，"
                f"文件 {artifact['filename']}，SHA256 {engine.short_hash(digest, 16)}",
                target=artifact_id, actor=uploaded_by,
            )
        return artifact

    def list_artifacts(self, *, package_name: str | None = None) -> list[dict[str, Any]]:
        state = self._peek_state()
        if state is None:
            return []
        items = state["artifacts"]
        if package_name:
            needle = package_name.strip().casefold()
            items = [a for a in items if needle in a["package_name"].casefold()]
        return sorted(items, key=lambda a: a["uploaded_at"], reverse=True)

    def get_artifact(self, artifact_id: str) -> dict[str, Any]:
        state = self._peek_state()
        if state is None:
            raise TrialError(f"模型工件 {artifact_id} 不存在", 404)
        return self._find_artifact(state, artifact_id)

    def ensure_demo_seed(self) -> dict[str, Any]:
        """幂等载入两份同名演示参数包（星辰 A 通过 / 云帆 B 错配）。"""
        state = self._peek_state()
        existing_keys = {a.get("demo_key") for a in (state["artifacts"] if state else [])}
        specs = [
            ("demo-a", engine.DEMO_PACKAGE_A, "text-classifier-星辰团队-A.json"),
            ("demo-b", engine.DEMO_PACKAGE_B, "text-classifier-云帆团队-B.json"),
        ]
        created: list[dict[str, Any]] = []
        for demo_key, package, filename in specs:
            if demo_key in existing_keys:
                continue
            content = engine.package_bytes(package)
            created.append(self.create_artifact(
                filename=filename,
                content=content,
                package_name=engine.DEMO_PACKAGE_NAME,
                team=package["team"],
                version=package["version"],
                uploaded_by="系统演示数据",
                source="demo",
                demo_key=demo_key,
            ))
        with store.edit_many([DOC_KEY]) as records:
            st = self._state(records)
            st["demo_seeded"] = True
            if created:
                self._event(st, "demo_seeded",
                            "已载入两份同名演示参数包：星辰团队 A（通过固定样例）与云帆团队 B（类别错配）",
                            target=engine.DEMO_PACKAGE_NAME, actor="系统")
        all_demo = [a for a in self.list_artifacts(package_name=engine.DEMO_PACKAGE_NAME)
                    if a.get("demo_key") in {"demo-a", "demo-b"}]
        return {"ok": True, "created": [a["id"] for a in created], "artifacts": all_demo}

    # ------------------------------------------------------------------ 派单/领走

    def create_trial(
        self,
        *,
        artifact_id: str,
        sample_ids: list[str] | None = None,
        owner: str = "发布负责人",
        auto_deliver: bool = True,
    ) -> dict[str, Any]:
        samples = self._validate_sample_ids(sample_ids)
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            artifact = self._find_artifact(state, artifact_id)
            seq = state["seq"]["voucher"] + 1
            state["seq"]["voucher"] = seq
            voucher_code = engine.new_voucher_code()
            while any(v["voucher_code"] == voucher_code for v in state["vouchers"]):
                voucher_code = engine.new_voucher_code()
            trial = {
                "id": seq,
                "voucher_code": voucher_code,
                "artifact_id": artifact["id"],
                "package_name": artifact["package_name"],
                "team": artifact.get("team", ""),
                "artifact_version": artifact.get("version", ""),
                "artifact_filename": artifact["filename"],
                "artifact_sha256": artifact["sha256"],
                "artifact_size": artifact["size"],
                "sample_ids": samples,
                "owner": owner,
                "status": "已派单",
                "passed": None,
                "results": [],
                "overall_reason": "",
                "job_id": None,
                "receipt_ids": [],
                "selected": False,
                "registered_model_id": None,
                "note": "",
                "created_at": engine.now_iso(),
                "dispatched_at": engine.now_iso(),
                "picked_up_at": None,
                "completed_at": None,
                "imported_at": None,
                "closed_at": None,
                "close_reason": None,
                "reruns": [],
            }
            job = {
                "job_id": engine.new_job_id(),
                "trial_id": seq,
                "voucher_code": voucher_code,
                "artifact_id": artifact["id"],
                "artifact_sha256": artifact["sha256"],
                "status": "queued",
                "created_at": engine.now_iso(),
                "claimed_at": None,
                "delivered_at": None,
            }
            trial["job_id"] = job["job_id"]
            state["jobs"].append(job)
            state["vouchers"].append(trial)
            self._event(
                state, "trial_dispatched",
                f"试算凭单 {voucher_code} 已派单：同名包「{trial['package_name']}」/{trial['team']}，"
                f"锁定工件 {artifact['id']}（{engine.short_hash(artifact['sha256'], 16)}），样例 {'、'.join(samples)}",
                target=voucher_code, actor=owner,
            )
            if state["execution"]["online"] and auto_deliver:
                self._claim_job(state, job, actor="执行侧（在线自动领走）")
                self._deliver_auto(state, trial, job, note="在线发起，执行侧自动试算并交回证明")
            return self._trial_view(trial, state)

    def claim_job(self, job_id: str) -> dict[str, Any]:
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            job = next((j for j in state["jobs"] if j["job_id"] == job_id), None)
            if job is None:
                raise TrialError(f"执行作业 {job_id} 不存在", 404)
            self._claim_job(state, job, actor="执行侧")
            trial = next((v for v in state["vouchers"] if v["id"] == job["trial_id"]), None)
            return {"ok": True, "job": dict(job), "trial": self._trial_view(trial, state) if trial else None}

    @staticmethod
    def _claim_job(state: dict[str, Any], job: dict[str, Any], *, actor: str) -> None:
        if job["status"] == "queued":
            job["status"] = "claimed"
            job["claimed_at"] = engine.now_iso()
            trial = next((v for v in state["vouchers"] if v["id"] == job["trial_id"]), None)
            if trial and trial["status"] == "已派单":
                trial["status"] = "已领走"
                trial["picked_up_at"] = job["claimed_at"]
            ModelTrialService._event(
                state, "job_claimed",
                f"执行侧已领走作业 {job['job_id']}（凭单 {job['voucher_code']}），"
                f"采用工件指纹 {engine.short_hash(job['artifact_sha256'], 16)}",
                target=job["voucher_code"], actor=actor,
            )

    # ------------------------------------------------------------------ 回执

    @staticmethod
    def _normalize_client_results(raw_results: list[dict[str, Any]], sample_ids: list[str]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for item in raw_results or []:
            sid = str(item.get("sample_id") or "").strip()
            sample = engine.SAMPLE_BY_ID.get(sid)
            if sample is None:
                continue
            category = str(item.get("category") or item.get("predicted_category") or "").strip()
            try:
                score = float(item.get("score", item.get("confidence", 0.0)))
            except (TypeError, ValueError):
                score = 0.0
            score = max(0.0, min(1.0, score))
            category_ok = category == sample["expected_category"]
            score_ok = score >= float(sample["pass_threshold"])
            normalized.append({
                "sample_id": sid,
                "sample_title": sample["title"],
                "sample_text": sample["text"],
                "expected_category": sample["expected_category"],
                "expected_score": sample["expected_score"],
                "pass_threshold": sample["pass_threshold"],
                "category": category,
                "score": round(score, 4),
                "probabilities": item.get("probabilities") or {},
                "category_match": category_ok,
                "score_pass": score_ok,
                "passed": category_ok and score_ok,
                "reasons": ([
                    f"类别不符：期望「{sample['expected_category']}」，实际「{category or '无'}」"
                ] if not category_ok else []) + ([
                    f"得分 {score:.2f} 低于合格线 {float(sample['pass_threshold']):.2f}"
                ] if not score_ok else ["回执结果满足固定样例要求"]),
                "evidence": str(item.get("evidence") or "执行侧回执上报"),
                "engine_mode": str(item.get("engine_mode") or "execution_receipt"),
                "hit_counts": item.get("hit_counts") or {},
            })
        # 补齐凭单要求但回执缺失的样例（按未通过处理，保证判定完整）
        present = {r["sample_id"] for r in normalized}
        for sid in sample_ids:
            if sid not in present:
                sample = engine.SAMPLE_BY_ID[sid]
                normalized.append({
                    "sample_id": sid, "sample_title": sample["title"], "sample_text": sample["text"],
                    "expected_category": sample["expected_category"],
                    "expected_score": sample["expected_score"], "pass_threshold": sample["pass_threshold"],
                    "category": "", "score": 0.0, "probabilities": {},
                    "category_match": False, "score_pass": False, "passed": False,
                    "reasons": ["回执缺少该样例结果"], "evidence": "回执不完整",
                    "engine_mode": "execution_receipt", "hit_counts": {},
                })
        return normalized

    def _compute_results(self, state: dict[str, Any], trial: dict[str, Any]) -> list[dict[str, Any]]:
        artifact = self._find_artifact(state, trial["artifact_id"])
        try:
            content = engine.read_artifact_file(artifact["storage_path"])
        except OSError as exc:
            raise TrialError(f"凭单 {trial['voucher_code']} 对应的工件文件已丢失：{exc}", 409) from exc
        return engine.classify_samples(content, trial["sample_ids"])

    def _deliver_auto(self, state: dict[str, Any], trial: dict[str, Any], job: dict[str, Any], *,
                      note: str, kind: str = "trial_result", late: bool = False) -> dict[str, Any]:
        """执行侧在服务端用锁定工件完成计算并生成证明回执（在线自动路径）。"""
        results = self._compute_results(state, trial)
        return self._append_receipt(
            state, trial, job,
            results=results,
            kind=kind,
            late=late,
            note=note,
            reported_sha=trial["artifact_sha256"],
            auto_compute=True,
            actor="执行侧",
        )

    def submit_receipt(self, payload: dict[str, Any]) -> dict[str, Any]:
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            trial, job, match_key = self._correlate(state, payload)
            arrived = engine.now_iso()

            if trial is None:
                receipt = {
                    "receipt_id": engine.new_receipt_id(),
                    "job_id": payload.get("job_id"),
                    "voucher_code": payload.get("voucher_code") or payload.get("voucher"),
                    "trial_id": payload.get("trial_id"),
                    "artifact_id": payload.get("artifact_id"),
                    "artifact_sha256": payload.get("artifact_sha256"),
                    "reported_artifact_sha256": payload.get("artifact_sha256"),
                    "artifact_mismatch": False,
                    "proof_hash": None,
                    "kind": str(payload.get("kind") or "unmatched"),
                    "results": payload.get("results") or [],
                    "auto_compute": False,
                    "late": bool(payload.get("late")),
                    "note": str(payload.get("note") or "无法归属的迟到回执"),
                    "arrived_at": arrived,
                    "correlation_status": "未匹配",
                    "correlation_key": None,
                }
                state["receipts"].append(receipt)
                self._event(state, "receipt_unmatched",
                            f"收到无法归属的回执 {receipt['receipt_id']}："
                            f"voucher={receipt['voucher_code']} job={receipt['job_id']}",
                            target=str(receipt["receipt_id"]), actor="执行侧")
                return {"ok": False, "matched": False, "receipt": receipt, "trial": None,
                        "correlation": {"matched": False}}

            auto_compute = bool(payload.get("auto_compute")) or not payload.get("results")
            if auto_compute:
                results = self._compute_results(state, trial)
            else:
                results = self._normalize_client_results(payload.get("results") or [], trial["sample_ids"])

            receipt = self._append_receipt(
                state, trial, job, results=results,
                kind=str(payload.get("kind") or ""),
                late=bool(payload.get("late")),
                note=str(payload.get("note") or ""),
                reported_sha=payload.get("artifact_sha256"),
                auto_compute=auto_compute,
                actor="执行侧",
                arrived=arrived,
                correlation_key=match_key,
            )
            view = self._trial_view(trial, state)
            return {
                "ok": True, "matched": True,
                "receipt": receipt, "trial": view,
                "correlation": {
                    "matched": True,
                    "receipt_id": receipt["receipt_id"],
                    "trial_id": trial["id"],
                    "voucher_code": trial["voucher_code"],
                    "correlation_key": match_key,
                    "artifact_id": trial["artifact_id"],
                    "artifact_sha256": trial["artifact_sha256"],
                    "artifact_mismatch": receipt["artifact_mismatch"],
                    "trial_status": trial["status"],
                },
            }

    def _correlate(self, state: dict[str, Any], payload: dict[str, Any]):
        code = payload.get("voucher_code") or payload.get("voucher")
        if code:
            trial = next((v for v in state["vouchers"] if v["voucher_code"] == str(code)), None)
            if trial:
                job = next((j for j in state["jobs"] if j["job_id"] == trial.get("job_id")), None)
                return trial, job, "voucher_code"
        trial_id = payload.get("trial_id")
        if trial_id is not None and str(trial_id).isdigit():
            trial = next((v for v in state["vouchers"] if v["id"] == int(trial_id)), None)
            if trial:
                job = next((j for j in state["jobs"] if j["job_id"] == trial.get("job_id")), None)
                return trial, job, "trial_id"
        job_id = payload.get("job_id")
        if job_id:
            job = next((j for j in state["jobs"] if j["job_id"] == str(job_id)), None)
            if job:
                trial = next((v for v in state["vouchers"] if v["id"] == job["trial_id"]), None)
                return trial, job, "job_id"
        return None, None, None

    def _append_receipt(self, state: dict[str, Any], trial: dict[str, Any], job: dict[str, Any] | None,
                        *, results: list[dict[str, Any]], kind: str, late: bool, note: str,
                        reported_sha: str | None, auto_compute: bool, actor: str,
                        arrived: str | None = None, correlation_key: str | None = None) -> dict[str, Any]:
        arrived = arrived or engine.now_iso()
        already_done = bool(trial.get("results")) or trial["status"] == "已出证"
        if not kind:
            if already_done or late:
                kind = "late_replay"
            elif all(r["passed"] for r in results):
                kind = "passing_proof"
            else:
                kind = "trial_result"
        mismatch = bool(reported_sha and reported_sha != trial["artifact_sha256"])
        digest = engine.proof_digest(
            voucher_code=trial["voucher_code"],
            artifact_sha256=trial["artifact_sha256"],
            results=results,
        )
        receipt = {
            "receipt_id": engine.new_receipt_id(),
            "job_id": (job or {}).get("job_id") or trial.get("job_id"),
            "voucher_code": trial["voucher_code"],
            "trial_id": trial["id"],
            "artifact_id": trial["artifact_id"],
            "package_name": trial["package_name"],
            "artifact_sha256": trial["artifact_sha256"],
            "reported_artifact_sha256": reported_sha,
            "artifact_mismatch": mismatch,
            "proof_hash": digest,
            "kind": kind,
            "results": results,
            "auto_compute": auto_compute,
            "late": bool(late or kind == "late_replay"),
            "note": note,
            "arrived_at": arrived,
            "correlation_status": "已归属",
            "correlation_key": correlation_key or "voucher_code",
        }
        state["receipts"].append(receipt)
        trial["receipt_ids"].append(receipt["receipt_id"])
        trial["results"] = results
        trial["completed_at"] = trial.get("completed_at") or arrived
        trial["passed"] = all(r["passed"] for r in results)
        failed = [r for r in results if not r["passed"]]
        trial["overall_reason"] = (
            f"全部 {len(results)} 条固定样例通过" if not failed
            else "；".join(f"{r['sample_id']}：{r['reasons'][0]}" for r in failed)
        )
        if trial["status"] in ("已派单", "已领走"):
            trial["status"] = "已出证"
        if job is not None:
            job["status"] = "delivered"
            job["delivered_at"] = arrived
        self._event(
            state, "receipt_arrived",
            f"回执 {receipt['receipt_id']}（{receipt['kind']}）已归属凭单 {trial['voucher_code']}："
            f"结论={'通过' if trial['passed'] else '未通过'}；"
            + (f"上报工件指纹与凭单快照不一致（{engine.short_hash(str(reported_sha), 16)}）" if mismatch
               else f"采用工件 {engine.short_hash(trial['artifact_sha256'], 16)} 与凭单快照一致"),
            target=trial["voucher_code"], actor=actor,
        )

        # 同名包已有入选并登记的凭单：后到的同名试算/回执独立留档，
        # 自动办结为「未入选」，永远不获得发布资格。
        imported = next(
            (v for v in state["vouchers"]
             if v["package_name"] == trial["package_name"]
             and v["status"] == "已导入" and v["voucher_code"] != trial["voucher_code"]),
            None,
        )
        if imported is not None and trial["status"] not in ("已导入", "已办结"):
            trial["status"] = "已办结"
            trial["closed"] = True
            trial["closed_at"] = arrived
            trial["close_reason"] = (
                f"同名参数包已由入选凭单 {imported['voucher_code']}（工件 {engine.short_hash(imported['artifact_sha256'], 12)}）"
                f"登记为可用模型；本次后到试算凭单 {trial['voucher_code']} 独立回查留档，不授予发布资格"
            )
            self._event(state, "trial_closed_unselected", trial["close_reason"],
                        target=trial["voucher_code"], actor="发布负责人")
        return receipt

    # ------------------------------------------------------------------ 回查/办结

    def list_trials(self, *, package_name: str | None = None, artifact_id: str | None = None,
                     status: str | None = None) -> list[dict[str, Any]]:
        state = self._peek_state()
        if state is None:
            return []
        items = state["vouchers"]
        if package_name:
            needle = package_name.strip().casefold()
            items = [v for v in items if needle in v["package_name"].casefold()]
        if artifact_id:
            items = [v for v in items if v["artifact_id"] == artifact_id]
        if status:
            items = [v for v in items if v["status"] == status]
        return [self._trial_view(v, state) for v in sorted(items, key=lambda v: v["id"])]

    def get_trial(self, code_or_id: str | int) -> dict[str, Any]:
        state = self._peek_state()
        if state is None:
            raise TrialError(f"模型试算凭单 {code_or_id} 不存在", 404)
        return self._trial_view(self._find_voucher(state, code_or_id), state)

    def list_receipts(self) -> list[dict[str, Any]]:
        state = self._peek_state()
        if state is None:
            return []
        return sorted(state["receipts"], key=lambda r: r.get("arrived_at", ""), reverse=True)

    def close_trial(self, code_or_id: str | int, reason: str = "") -> dict[str, Any]:
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            trial = self._find_voucher(state, code_or_id)
            if trial["status"] == "已导入":
                raise TrialError("已导入登记的凭单不能办结；如需下架请在模型版本中执行撤回", 409)
            if trial["status"] != "已办结":
                trial["status"] = "已办结"
                trial["closed"] = True
                trial["closed_at"] = engine.now_iso()
                trial["close_reason"] = reason or "发布负责人办结该试算（未入选同名包），记录保留可独立回查"
                self._event(state, "trial_closed", trial["close_reason"],
                            target=trial["voucher_code"], actor="发布负责人")
            return self._trial_view(trial, state)

    def list_registrations(self) -> list[dict[str, Any]]:
        state = self._peek_state()
        return list(state["registrations"]) if state else []

    # ------------------------------------------------------------------ 导入登记

    def import_voucher(self, code: str, body: dict[str, Any] | None = None) -> dict[str, Any]:
        body = body or {}
        with store.edit_many([DOC_KEY, MODEL_MODULE]) as records:
            state = self._state(records)
            voucher = self._find_voucher(state, code)

            if voucher["status"] == "已导入" and voucher.get("registered_model_id"):
                model_rows = records[MODEL_MODULE]
                entry = next((r for r in model_rows if r.get("id") == voucher["registered_model_id"]), None)
                self._event(state, "import_retry",
                            f"凭单 {code} 导入重试：返回已登记模型 {voucher['registered_model_id']}（幂等）",
                            target=code, actor=body.get("负责人") or "发布负责人")
                return {
                    "ok": True, "already_registered": True,
                    "message": f"凭单 {code} 已导入，重试返回同一条正式模型登记，工件指纹不变",
                    "trial": self._trial_view(voucher, state),
                    "model_entry": entry,
                    "registration": next((r for r in state["registrations"]
                                          if r["voucher_code"] == code), None),
                }

            if not voucher.get("results") or voucher.get("passed") is not True:
                raise TrialError(
                    f"凭单 {code} 尚未交回通过固定样例的证明，不能登记为可用模型", 409)

            existing = next(
                (v for v in state["vouchers"]
                 if v["package_name"] == voucher["package_name"]
                 and v["status"] == "已导入" and v["voucher_code"] != code),
                None,
            )
            if existing is not None:
                raise TrialError(
                    f"同名参数包「{voucher['package_name']}」已由凭单 {existing['voucher_code']} 登记，"
                    f"负责人只选择通过固定样例的一份，凭单 {code} 不得再获得发布资格", 409)

            model_rows = records[MODEL_MODULE]
            model_id = max((int(r.get("id", 0)) for r in model_rows), default=0) + 1
            avg_score = round(sum(r["score"] for r in voucher["results"]) / len(voucher["results"]), 4)
            today = engine.now_iso()[:10]
            owner = str(body.get("负责人") or body.get("owner") or "发布负责人")
            version = str(body.get("版本号") or voucher.get("artifact_version") or "1.0.0")
            entry = {
                "id": model_id,
                "status": "已确认",
                "pending": False,
                "abnormal": False,
                "版本号": version,
                "训练日期": today,
                "训练样本数": str(body.get("训练样本数") or len(voucher["sample_ids"])),
                "准确率": f"{avg_score * 100:.1f}%",
                "登记编号": f"MODE-{model_id:04d}",
                "负责人": owner,
                "附注": (
                    f"模型试算凭单 {code} 确认导入；实际工件 {voucher['artifact_id']} "
                    f"{voucher['artifact_filename']}；SHA256 {voucher['artifact_sha256']}"
                ),
                "来源": "模型试算导入",
                "参数包名称": voucher["package_name"],
                "团队": voucher.get("team", ""),
                "试算凭单": code,
                "试算编号": voucher["id"],
                "工件ID": voucher["artifact_id"],
                "工件文件名": voucher["artifact_filename"],
                "工件SHA256": voucher["artifact_sha256"],
                "工件大小": voucher.get("artifact_size", 0),
                "试算平均分": avg_score,
                "导入时间": engine.now_iso(),
                "导入负责人": owner,
            }
            model_rows.append(entry)

            voucher["status"] = "已导入"
            voucher["selected"] = True
            voucher["registered_model_id"] = model_id
            voucher["imported_at"] = engine.now_iso()
            voucher["owner"] = owner
            registration = {
                "model_id": model_id,
                "model_no": entry["登记编号"],
                "voucher_code": code,
                "trial_id": voucher["id"],
                "package_name": voucher["package_name"],
                "team": voucher.get("team", ""),
                "artifact_id": voucher["artifact_id"],
                "artifact_filename": voucher["artifact_filename"],
                "artifact_sha256": voucher["artifact_sha256"],
                "avg_score": avg_score,
                "owner": owner,
                "registered_at": voucher["imported_at"],
            }
            state["registrations"].append(registration)
            self._event(
                state, "voucher_imported",
                f"凭单 {code} 通过核对并确认导入：正式模型 {entry['登记编号']}（id={model_id}），"
                f"登记工件指纹 {engine.short_hash(voucher['artifact_sha256'], 16)} 与试算快照一致",
                target=code, actor=owner,
            )

            # 通过项被选中：同名的其他试算一并办结（独立回查数据全部保留）。
            for sibling in state["vouchers"]:
                if sibling["package_name"] != voucher["package_name"]:
                    continue
                if sibling["voucher_code"] == code or sibling["status"] == "已导入":
                    continue
                if sibling["status"] != "已办结":
                    sibling["status"] = "已办结"
                    sibling["closed"] = True
                    sibling["closed_at"] = engine.now_iso()
                    sibling["close_reason"] = (
                        f"同名参数包仅入选凭单 {code}（工件 {engine.short_hash(voucher['artifact_sha256'], 12)}）；"
                        f"本试算 {sibling['voucher_code']} 办结留档，可独立回查，不授予发布资格"
                    )
                    self._event(state, "trial_closed_unselected", sibling["close_reason"],
                                target=sibling["voucher_code"], actor=owner)

            return {
                "ok": True,
                "already_registered": False,
                "message": f"已按试算凭单 {code} 把通过核对的工件登记为可用模型 {entry['登记编号']}",
                "trial": self._trial_view(voucher, state),
                "model_entry": entry,
                "registration": registration,
            }

    def list_registration_models(self) -> list[dict[str, Any]]:
        """正式登记侧视角：model 模块中由试算导入的模型行。"""
        rows = store.rows(MODEL_MODULE)
        return [r for r in rows if r.get("来源") == "模型试算导入" or r.get("试算凭单")]

    # ------------------------------------------------------------------ 对比重跑

    def create_comparison(self, *, name: str = "", voucher_codes: list[str],
                          owner: str = "发布负责人") -> dict[str, Any]:
        codes = [str(c).strip() for c in voucher_codes if str(c).strip()]
        if len(codes) < 2:
            raise TrialError("试算对比至少需要两份凭单（两个同名试装各一条凭单）")
        if len(set(codes)) != len(codes):
            raise TrialError("对比两侧不能使用同一条凭单")
        with store.edit_many([DOC_KEY, COMPARISON_MODULE]) as records:
            state = self._state(records)
            vouchers = [self._find_voucher(state, code) for code in codes]
            seq = state["seq"]["comparison"] + 1
            state["seq"]["comparison"] = seq
            comp_code = engine.new_comparison_code(seq)
            comp = {
                "id": seq,
                "code": comp_code,
                "name": name.strip() or (
                    f"同名参数包试算对比（{vouchers[0].get('team') or '团队A'} "
                    f"vs {vouchers[1].get('team') or '团队B'}）"
                ),
                "voucher_codes": codes,
                "package_name": vouchers[0]["package_name"],
                "created_at": engine.now_iso(),
                "created_by": owner,
                "mirror_row_id": None,
                "rerun_count": 0,
                "last_rerun": None,
            }
            comp_rows = records[COMPARISON_MODULE]
            row_id = max((int(r.get("id", 0)) for r in comp_rows), default=0) + 1
            comp["mirror_row_id"] = row_id
            comp_rows.append({
                "id": row_id,
                "status": "草稿",
                "pending": True,
                "abnormal": False,
                "对比名称": comp["name"],
                "版本A": f"{codes[0]} / {vouchers[0].get('team', '')}".strip(" /"),
                "版本B": f"{codes[1]} / {vouchers[1].get('team', '')}".strip(" /"),
                "指标差异": "已建对比，待重跑凭单核对工件",
                "登记编号": f"COMP-{row_id:04d}",
                "负责人": owner,
                "附注": f"模型试算对比 {comp_code}；凭单 {' vs '.join(codes)}",
                "试算对比编号": comp_code,
            })
            state["comparisons"].append(comp)
            self._event(state, "comparison_created",
                        f"建立试算对比 {comp_code}：{' vs '.join(codes)}",
                        target=comp_code, actor=owner)
            return self._comparison_view(comp, state)

    def list_comparisons(self) -> list[dict[str, Any]]:
        state = self._peek_state()
        if state is None:
            return []
        return [self._comparison_view(c, state) for c in sorted(state["comparisons"], key=lambda c: c["id"], reverse=True)]

    def get_comparison(self, comp_id: str | int) -> dict[str, Any]:
        state = self._peek_state()
        if state is None:
            raise TrialError(f"试算对比 {comp_id} 不存在", 404)
        comp = self._find_comparison(state, comp_id)
        return self._comparison_view(comp, state)

    @staticmethod
    def _find_comparison(state: dict[str, Any], comp_id: str | int) -> dict[str, Any]:
        if isinstance(comp_id, int) or str(comp_id).isdigit():
            comp = next((c for c in state["comparisons"] if c["id"] == int(comp_id)), None)
        else:
            comp = next((c for c in state["comparisons"] if c["code"] == comp_id), None)
        if comp is None:
            raise TrialError(f"试算对比 {comp_id} 不存在", 404)
        return comp

    def _comparison_view(self, comp: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        view = dict(comp)
        view["sides"] = None
        if comp.get("last_rerun"):
            view["sides"] = comp["last_rerun"]["sides"]
        return view

    def rerun_comparison(self, comp_id: str | int) -> dict[str, Any]:
        with store.edit_many([DOC_KEY, COMPARISON_MODULE]) as records:
            state = self._state(records)
            comp = self._find_comparison(state, comp_id)
            sides = [self._rerun_side(state, code) for code in comp["voucher_codes"]]
            report = {"rerun_at": engine.now_iso(), "sides": sides}
            comp["last_rerun"] = report
            comp["rerun_count"] += 1
            self._sync_comparison_row(records[COMPARISON_MODULE], comp, sides)
            self._event(state, "comparison_rerun",
                        f"对比 {comp['code']} 重跑凭单 {len(sides)} 侧："
                        + "；".join(f"{s['voucher_code']} 工件{'一致' if s['artifact_consistent'] else '不一致'}"
                                    for s in sides),
                        target=comp["code"], actor="发布负责人")
            return {
                "ok": True,
                "comparison": self._comparison_view(comp, state),
                "sides": sides,
                "summary": self._diff_summary(sides),
            }

    def rerun_vouchers(self, voucher_codes: list[str]) -> dict[str, Any]:
        codes = [str(c).strip() for c in voucher_codes if str(c).strip()]
        if not codes:
            raise TrialError("请提供至少一条试算凭单号")
        with store.edit_many([DOC_KEY]) as records:
            state = self._state(records)
            sides = [self._rerun_side(state, code) for code in codes]
            self._event(state, "voucher_rerun",
                        f"按凭单重跑实际工件：{'、'.join(codes)}",
                        target=codes[0], actor="发布负责人")
            return {"ok": True, "rerun_at": engine.now_iso(), "sides": sides,
                    "summary": self._diff_summary(sides)}

    def _rerun_side(self, state: dict[str, Any], code: str) -> dict[str, Any]:
        voucher = self._find_voucher(state, code)
        artifact = self._find_artifact(state, voucher["artifact_id"])
        try:
            content = engine.read_artifact_file(artifact["storage_path"])
        except OSError as exc:
            raise TrialError(f"凭单 {code} 的实际工件文件缺失，无法重跑：{exc}", 409) from exc
        current_sha = engine.sha256_bytes(content)
        results = engine.classify_samples(content, voucher["sample_ids"])
        artifact_consistent = current_sha == voucher["artifact_sha256"] == artifact["sha256"]
        results_consistent = self._results_equal(voucher.get("results") or [], results)
        rerun_at = engine.now_iso()
        voucher.setdefault("reruns", []).append({
            "at": rerun_at,
            "sha256": current_sha,
            "artifact_consistent": artifact_consistent,
            "results_consistent": results_consistent,
        })
        return {
            "voucher_code": code,
            "trial_id": voucher["id"],
            "trial_status": voucher["status"],
            "passed": voucher.get("passed"),
            "package_name": voucher["package_name"],
            "team": voucher.get("team", ""),
            "rerun_at": rerun_at,
            "original_artifact": {
                "artifact_id": voucher["artifact_id"],
                "filename": voucher["artifact_filename"],
                "sha256": voucher["artifact_sha256"],
                "size": voucher.get("artifact_size", artifact.get("size")),
            },
            "executed_artifact": {
                "artifact_id": artifact["id"],
                "filename": artifact["filename"],
                "sha256": current_sha,
                "size": len(content),
                "stored_on_disk": True,
            },
            "artifact_consistent": artifact_consistent,
            "results_consistent": results_consistent,
            "results": results,
            "original_results": voucher.get("results") or [],
        }

    @staticmethod
    def _results_equal(original: list[dict[str, Any]], rerun: list[dict[str, Any]]) -> bool:
        if len(original) != len(rerun):
            return False
        for old, new in zip(original, rerun):
            if old.get("sample_id") != new.get("sample_id"):
                return False
            if old.get("category") != new.get("category"):
                return False
            if abs(float(old.get("score", 0)) - float(new.get("score", 0))) > 1e-4:
                return False
        return True

    @staticmethod
    def _diff_summary(sides: list[dict[str, Any]]) -> dict[str, Any]:
        by_sample: dict[str, dict[str, Any]] = {}
        for side in sides:
            for result in side["results"]:
                slot = by_sample.setdefault(result["sample_id"], {
                    "sample_id": result["sample_id"],
                    "expected_category": result["expected_category"],
                    "entries": [],
                })
                slot["entries"].append({
                    "voucher_code": side["voucher_code"],
                    "team": side.get("team", ""),
                    "category": result["category"],
                    "score": result["score"],
                    "passed": result["passed"],
                    "artifact_sha256": side["executed_artifact"]["sha256"],
                    "artifact_consistent": side["artifact_consistent"],
                })
        return {
            "samples": list(by_sample.values()),
            "all_artifacts_consistent": all(s["artifact_consistent"] for s in sides),
            "all_results_reproducible": all(s["results_consistent"] for s in sides),
        }

    @staticmethod
    def _sync_comparison_row(comp_rows: list[dict[str, Any]], comp: dict[str, Any],
                             sides: list[dict[str, Any]]) -> None:
        row = next((r for r in comp_rows if r.get("id") == comp.get("mirror_row_id")), None)
        if row is None:
            return
        parts: list[str] = []
        for side in sides:
            core = next((r for r in side["results"] if r["sample_id"] == "S-001"), side["results"][0] if side["results"] else None)
            if core:
                parts.append(
                    f"{side['voucher_code']}({side.get('team') or '团队'}): "
                    f"{core['sample_id']}→{core['category']} {core['score']:.2f}"
                    f"{'✓' if core['passed'] else '✗'}"
                )
        consistent = "；工件指纹全部一致" if all(s["artifact_consistent"] for s in sides) else "；存在工件指纹不一致"
        row["指标差异"] = " / ".join(parts) + consistent
        row["附注"] = f"模型试算对比 {comp['code']} 已重跑 {comp['rerun_count']} 次；凭单 {' vs '.join(comp['voucher_codes'])}"


trial_service = ModelTrialService()
