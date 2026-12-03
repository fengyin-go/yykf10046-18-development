#!/usr/bin/env python3
"""S11 模型试算凭单 —— 端到端场景验收驱动（仅使用 Python 标准库）。

完整复现题面场景：
  1. 两份同名参数包（不同团队）对同一条固定样例各取一次类别与得分；
  2. 模拟执行侧断线，登记前后交回迟到的通过证明与另一份同名试算；
  3. 选中通过凭单并确认导入（重试幂等、工件指纹一致），另一项办结留档；
  4. 未被选的工件（含后到同名包）一律不得获得发布资格；
  5. 两份试算独立回查，回执可按凭单归属；
  6. 对比视图用凭单重跑实际工件，每侧报告可对证执行端采用的工件指纹。

用法：
    python3 scripts/acceptance_scenario.py [BASE_URL]
默认 BASE_URL=http://127.0.0.1:8000
退出码 0 表示全部断言通过。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
import uuid
from typing import Any

BASE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "http://127.0.0.1:8000"
RUN = uuid.uuid4().hex[:8]
PACKAGE = f"客服文本分类参数包-同名并发-{RUN}"
SAMPLE = "S-001"

checks: list[tuple[str, bool, str]] = []


def check(name: str, condition: bool, detail: str = "") -> bool:
    checks.append((name, bool(condition), detail))
    mark = "PASS" if condition else "FAIL"
    print(f"[{mark}] {name}" + (f" —— {detail}" if detail and not condition else ""))
    if not condition and detail:
        print(f"        细节: {detail}")
    return bool(condition)


def call(method: str, path: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(f"{BASE}{path}", data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            return exc.code, json.loads(raw)
        except json.JSONDecodeError:
            return exc.code, {"raw": raw}


def rules_a() -> dict[str, Any]:
    """通过包：规则与 S-001（退货退款）严格对齐。"""
    return {
        "package_name": PACKAGE, "team": f"星辰团队-{RUN}", "version": "2.4.1",
        "temperature": 1.0, "default_category": "售后退换",
        "categories": ["售后退换", "物流咨询", "账单费用", "技术故障"],
        "keyword_rules": [
            {"category": "售后退换", "keywords": [
                {"word": "退货", "weight": 1.2}, {"word": "退款", "weight": 1.3},
                {"word": "寄回", "weight": 1.1}, {"word": "到账", "weight": 0.9},
                {"word": "售后", "weight": 1.0}, {"word": "换货", "weight": 1.1}]},
            {"category": "物流咨询", "keywords": ["物流", "快递", "发货", "订单", "单号", "签收"]},
            {"category": "账单费用", "keywords": ["账单", "发票", "扣费", "费用", "报销"]},
            {"category": "技术故障", "keywords": ["登录", "报错", "崩溃", "密码"]},
        ],
    }


def rules_b() -> dict[str, Any]:
    """未通过包：同名但规则错配，把退款/到账挂到账单费用且缺少退货规则。"""
    return {
        "package_name": PACKAGE, "team": f"云帆团队-{RUN}", "version": "0.9.3-beta",
        "temperature": 1.0, "default_category": "优惠活动",
        "categories": ["优惠活动", "会员积分", "账单费用", "配送时效"],
        "keyword_rules": [
            {"category": "优惠活动", "keywords": ["促销", "满减", "优惠券", "折扣", "秒杀"]},
            {"category": "会员积分", "keywords": ["积分", "会员", "等级", "兑换"]},
            {"category": "账单费用", "keywords": [
                {"word": "退款", "weight": 1.4}, {"word": "到账", "weight": 1.2},
                {"word": "账单", "weight": 1.0}, {"word": "扣费", "weight": 1.0}]},
            {"category": "配送时效", "keywords": ["配送", "时效", "送达", "快递", "物流"]},
        ],
    }


def rules_c() -> dict[str, Any]:
    """迟到的第三份同名工件：内容也能通过 S-001，但资格归属先入选凭单。"""
    return {
        "package_name": PACKAGE, "team": f"疾风团队-{RUN}", "version": "1.0.0-late",
        "temperature": 1.0, "default_category": "售后退换",
        "categories": ["售后退换", "物流咨询", "账单费用"],
        "keyword_rules": [
            {"category": "售后退换", "keywords": [
                {"word": "退货", "weight": 1.3}, {"word": "退款", "weight": 1.3},
                {"word": "寄回", "weight": 1.1}, {"word": "到账", "weight": 1.0}]},
            {"category": "物流咨询", "keywords": ["物流", "快递", "发货", "单号"]},
            {"category": "账单费用", "keywords": ["账单", "发票", "扣费"]},
        ],
    }


def upload_artifact(tag: str, package: dict[str, Any]) -> dict[str, Any]:
    status, payload = call("POST", "/api/model/trial-artifacts/text", {
        "filename": f"param-pack-{tag}-{RUN}.json",
        "content": json.dumps(package, ensure_ascii=False, indent=2),
        "package_name": PACKAGE,
        "team": package["team"],
        "version": package["version"],
        "uploaded_by": "发布负责人",
    })
    assert status == 200 and payload.get("ok"), f"上传 {tag} 失败: {status} {payload}"
    return payload["artifact"]


def create_trial(artifact_id: str, sample_ids: list[str] | None = None,
                 auto_deliver: bool = True) -> dict[str, Any]:
    status, payload = call("POST", "/api/model/trials", {
        "artifact_id": artifact_id, "sample_ids": sample_ids,
        "owner": "发布负责人", "auto_deliver": auto_deliver,
    })
    assert status == 200 and payload.get("ok"), f"创建试算失败: {status} {payload}"
    return payload["trial"]


def get_trial(code: str) -> dict[str, Any]:
    status, payload = call("GET", f"/api/model/trials/{code}")
    assert status == 200, f"回查凭单 {code} 失败: {status} {payload}"
    return payload["trial"]


def main() -> int:
    print(f"== 场景验收开始 BASE={BASE} RUN={RUN} ==")

    # 0. 健康检查
    status, health = call("GET", "/api/health")
    check("后端健康检查", status == 200 and health.get("ok") is True, str(health))

    # 1. 固定样例契约
    status, samples_resp = call("GET", "/api/model/trial-samples")
    samples = samples_resp.get("items", [])
    sample = next((s for s in samples if s["sample_id"] == SAMPLE), None)
    check("存在核心固定样例 S-001（期望类别 售后退换）",
          sample is not None and sample["expected_category"] == "售后退换"
          and sample["pass_threshold"] > 0, str(sample))

    # 2. 两份同名包上传，指纹不同
    art_a = upload_artifact("A-星辰", rules_a())
    art_b = upload_artifact("B-云帆", rules_b())
    check("两份参数包名称完全相同", art_a["package_name"] == art_b["package_name"] == PACKAGE,
          f"{art_a['package_name']} vs {art_b['package_name']}")
    check("两份同名工件是不同实际文件（SHA256 不同）",
          art_a["sha256"] != art_b["sha256"] and art_a["id"] != art_b["id"],
          f"A={art_a['sha256'][:16]} B={art_b['sha256'][:16]}")
    check("工件已落盘并解析出参数规则",
          art_a["inspection"]["rule_count"] > 0 and art_b["inspection"]["rule_count"] > 0,
          str(art_a["inspection"]))

    # 3. 同一条样例各取一次类别与得分
    ta = create_trial(art_a["id"], [SAMPLE])
    tb = create_trial(art_b["id"], [SAMPLE])
    ra = ta["results"][0] if ta.get("results") else {}
    rb = tb["results"][0] if tb.get("results") else {}
    print(f"   A {ta['voucher_code']} {ta['team']}: 类别={ra.get('category')} 得分={ra.get('score')} "
          f"期望={ra.get('expected_category')}/{ra.get('expected_score')} 通过={ta.get('passed')}")
    print(f"   B {tb['voucher_code']} {tb['team']}: 类别={rb.get('category')} 得分={rb.get('score')} "
          f"期望={rb.get('expected_category')}/{rb.get('expected_score')} 通过={tb.get('passed')}")
    check("A 包对 S-001 给出类别与得分且通过固定样例",
          ta["passed"] is True and ra.get("category") == sample["expected_category"]
          and isinstance(ra.get("score"), (int, float)) and ra["score"] >= sample["pass_threshold"],
          json.dumps(ra, ensure_ascii=False))
    check("B 包对 S-001 给出类别与得分且未通过（类别错配或得分不足）",
          tb["passed"] is False and (rb.get("category") != sample["expected_category"]
                                     or rb.get("score") < sample["pass_threshold"]),
          json.dumps(rb, ensure_ascii=False))
    code_a, code_b = ta["voucher_code"], tb["voucher_code"]

    # 4. 登记前模拟执行侧断线
    status, ctrl = call("POST", "/api/model/execution/control",
                        {"online": False, "reason": f"场景 {RUN}：登记前模拟执行侧断线"})
    check("执行侧断线控制生效", status == 200 and ctrl["execution"]["online"] is False, str(ctrl))
    status, ex = call("GET", "/api/model/execution/status")
    check("执行侧状态可读为离线", ex.get("online") is False, str(ex))

    # 5. 断线期间另一份同名工件迟到上传并派单
    art_c = upload_artifact("C-疾风-迟到", rules_c())
    tc = create_trial(art_c["id"], [SAMPLE], auto_deliver=True)
    code_c = tc["voucher_code"]
    check("迟到的第三份同名工件登记成功且指纹独立",
          art_c["package_name"] == PACKAGE and art_c["sha256"] not in {art_a["sha256"], art_b["sha256"]},
          f"C={art_c['sha256'][:16]}")
    check("断线期间新建试算停留在等待执行侧状态（未凭空出证）",
          tc["status"] in {"已派单", "已领走"} and not tc.get("results"),
          f"status={tc['status']}")

    # 6. 正式登记：选中通过的 A 凭单；重试幂等，期间迟到同名工件不顶替
    status, imp1 = call("POST", f"/api/model/vouchers/{code_a}/import",
                        {"负责人": "发布负责人", "备注": "场景确认导入"})
    check("确认导入 A 凭单成功并登记为可用模型",
          status == 200 and imp1.get("ok") and imp1.get("model_entry", {}).get("status") == "已确认",
          f"{status} {imp1}")
    model1 = imp1.get("model_entry") or {}
    reg1 = imp1.get("registration") or {}
    check("正式登记工件与通过试算工件指纹完全一致",
          model1.get("工件SHA256") == art_a["sha256"] == ta["artifact_sha256"]
          and reg1.get("artifact_sha256") == art_a["sha256"],
          f"model={model1.get('工件SHA256')} trial={ta['artifact_sha256']} upload={art_a['sha256']}")
    check("登记行回写试算凭单号与工件编号",
          model1.get("试算凭单") == code_a and model1.get("工件ID") == art_a["id"], str(model1)[:300])

    status, imp2 = call("POST", f"/api/model/vouchers/{code_a}/import", {"负责人": "发布负责人"})
    model2 = (imp2.get("model_entry") or {})
    check("登记侧重试幂等：返回同一条正式模型、同一工件",
          status == 200 and imp2.get("already_registered") is True
          and model2.get("id") == model1.get("id")
          and model2.get("工件SHA256") == art_a["sha256"],
          f"{status} {imp2.get('message')} modelId={model2.get('id')}")

    tb_after = get_trial(code_b)
    check("通过项选中后，另一项（B 同名试算）被办结但记录保留",
          tb_after["status"] == "已办结" and tb_after.get("close_reason")
          and code_a in tb_after["close_reason"],
          f"status={tb_after['status']} reason={tb_after.get('close_reason')}")

    # 7. 接口恢复，交回迟到的通过证明（A 的补交通明）与另一份同名试算（C）
    status, ctrl = call("POST", "/api/model/execution/control",
                        {"online": True, "reason": f"场景 {RUN}：接口恢复"})
    check("执行侧接口恢复", status == 200 and ctrl["execution"]["online"] is True, str(ctrl))

    status, rcp_a = call("POST", "/api/model/execution/receipts", {
        "voucher_code": code_a, "kind": "passing_proof", "late": True,
        "note": f"场景 {RUN}：断线恢复后交回 A 的迟到通过证明", "auto_compute": True,
    })
    corr_a = rcp_a.get("correlation") or {}
    check("迟到的 A 通过证明能确认归属到原试算",
          status == 200 and rcp_a.get("matched") and corr_a.get("voucher_code") == code_a
          and corr_a.get("trial_id") == ta["id"] and corr_a.get("artifact_sha256") == art_a["sha256"],
          f"{status} {rcp_a}")
    ta_after_late = get_trial(code_a)
    check("迟到证明并入后 A 仍指向原工件且保持已导入",
          ta_after_late["status"] == "已导入"
          and ta_after_late["artifact_sha256"] == art_a["sha256"]
          and len(ta_after_late.get("receipts", [])) >= 2,
          f"status={ta_after_late['status']} receipts={len(ta_after_late.get('receipts', []))}")

    status, rcp_c = call("POST", "/api/model/execution/receipts", {
        "voucher_code": code_c, "auto_compute": True,
        "note": f"场景 {RUN}：另一份同名试算 C 的迟到结果交回",
    })
    corr_c = rcp_c.get("correlation") or {}
    check("另一份同名试算 C 的回执归属到 C 自己的凭单与工件",
          status == 200 and rcp_c.get("matched") and corr_c.get("voucher_code") == code_c
          and corr_c.get("artifact_sha256") == art_c["sha256"], f"{status} {rcp_c}")
    tc_after = get_trial(code_c)
    check("C 虽通过固定样例，但因同名包已有入选凭单而自动办结为未入选",
          tc_after["passed"] is True and tc_after["status"] == "已办结"
          and code_a in (tc_after.get("close_reason") or ""),
          f"passed={tc_after.get('passed')} status={tc_after['status']} reason={tc_after.get('close_reason')}")

    # B 的迟到回执也独立归属
    status, rcp_b = call("POST", "/api/model/execution/receipts", {
        "voucher_code": code_b, "kind": "late_replay", "late": True, "auto_compute": True,
        "note": f"场景 {RUN}：B 试算的迟到回执，独立回查",
    })
    check("B 的迟到回执独立归属 B 凭单，不影响 A",
          rcp_b.get("matched") and (rcp_b.get("correlation") or {}).get("voucher_code") == code_b
          and rcp_b["trial"]["artifact_sha256"] == art_b["sha256"], str(rcp_b)[:400])

    # 8. 未被选工件不得获得发布资格
    status, imp_c = call("POST", f"/api/model/vouchers/{code_c}/import", {"负责人": "发布负责人"})
    check("后到的通过同名包 C 导入被拒（409，已有入选凭单）",
          status == 409 and imp_c.get("ok") is False and code_a in imp_c.get("message", ""),
          f"{status} {imp_c}")
    status, imp_b = call("POST", f"/api/model/vouchers/{code_b}/import", {"负责人": "发布负责人"})
    check("未通过的 B 导入被拒（409）",
          status == 409 and imp_b.get("ok") is False, f"{status} {imp_b}")

    # 9. 正式登记清单与模型列表：只有 A 一条带试算来源的登记
    status, regs = call("GET", "/api/model/trial-registrations")
    run_regs = [r for r in regs.get("items", []) if r.get("voucher_code") in {code_a, code_b, code_c}]
    check("试算登记清单中本次场景仅 A 一条注册记录",
          len(run_regs) == 1 and run_regs[0]["voucher_code"] == code_a
          and run_regs[0]["artifact_sha256"] == art_a["sha256"], str(run_regs))
    status, models = call("GET", "/api/model?size=200")
    run_models = [m for m in models.get("items", []) if m.get("试算凭单") in {code_a, code_b, code_c}]
    check("模型版本列表中仅 A 对应一条已确认模型，B/C 无发布记录",
          len(run_models) == 1 and run_models[0]["试算凭单"] == code_a
          and run_models[0]["status"] == "已确认"
          and run_models[0]["工件SHA256"] == art_a["sha256"],
          json.dumps([{k: m.get(k) for k in ("id", "status", "试算凭单", "工件SHA256")} for m in run_models], ensure_ascii=False))

    # 10. 回执归属总览
    status, receipts = call("GET", "/api/model/receipts")
    run_rcps = [r for r in receipts.get("items", []) if r.get("voucher_code") in {code_a, code_b, code_c}]
    check("本次场景全部回执均已归属到对应试算",
          len(run_rcps) >= 4 and all(r.get("correlation_status") == "已归属" for r in run_rcps)
          and {r["voucher_code"] for r in run_rcps} == {code_a, code_b, code_c},
          json.dumps([(r["receipt_id"], r["voucher_code"], r["correlation_status"]) for r in run_rcps], ensure_ascii=False))

    # 11. 两份试算独立回查（含结果、回执、流转事件）
    ta_q = get_trial(code_a)
    tb_q = get_trial(code_b)
    tc_q = get_trial(code_c)
    check("A/B/C 三份凭单均可独立回查且各自带结果与事件时间线",
          all(t.get("results") and t.get("events") for t in (ta_q, tb_q, tc_q))
          and ta_q["voucher_code"] == code_a and tb_q["voucher_code"] == code_b,
          f"A events={len(ta_q.get('events', []))} B events={len(tb_q.get('events', []))}")
    check("B 回查结论仍为未通过，未被 A 的选择改写",
          tb_q["passed"] is False and tb_q["results"][0]["category"] != sample["expected_category"],
          str(tb_q["results"][0]))

    # 12. 对比视图：用导入凭单建立 A/B 对比并重跑实际工件
    cid = ccode = None
    try:
        status, comp = call("POST", "/api/comparison/trial-comparisons", {
            "name": f"同名包对比-{RUN}（星辰 vs 云帆）",
            "voucher_codes": [code_a, code_b],
            "owner": "发布负责人",
        })
        check("对比视图建立 A/B 试算对比", status == 200 and comp.get("ok") and comp["comparison"]["id"], str(comp)[:300])
        cid = comp["comparison"]["id"]
        ccode = comp["comparison"]["code"]

        status, comp_list = call("GET", "/api/comparison?size=200")
        mirrored = [r for r in comp_list.get("items", []) if r.get("试算对比编号") == ccode]
        check("对比模块列表出现镜像对比记录", len(mirrored) == 1 and code_a in mirrored[0].get("版本A", ""),
              str(mirrored)[:300])

        status, rerun = call("POST", f"/api/comparison/trial-comparisons/{cid}/rerun")
        sides = rerun.get("sides", [])
        check("对比重跑返回两侧报告", status == 200 and len(sides) == 2, f"{status} {rerun}")
        by_code = {s["voucher_code"]: s for s in sides}
        sa, sb = by_code.get(code_a, {}), by_code.get(code_b, {})
        check("A 侧重跑可对证实际工件：磁盘 SHA256 = 凭单快照 = 上传指纹，结果可复现",
              sa.get("artifact_consistent") is True and sa.get("results_consistent") is True
              and sa["executed_artifact"]["sha256"] == art_a["sha256"]
              and sa["original_artifact"]["sha256"] == ta["artifact_sha256"]
              and sa["executed_artifact"]["filename"] == art_a["filename"]
              and sa.get("team") == art_a["team"],
              json.dumps(sa, ensure_ascii=False)[:600])
        check("B 侧重跑可对证实际工件：指纹一致且仍为错配类别",
              sb.get("artifact_consistent") is True and sb.get("results_consistent") is True
              and sb["executed_artifact"]["sha256"] == art_b["sha256"]
              and sb["results"][0]["category"] == rb.get("category"),
              json.dumps(sb, ensure_ascii=False)[:600])
        check("对比汇总确认两侧工件指纹全部一致、结果全部可复现",
              rerun.get("summary", {}).get("all_artifacts_consistent") is True
              and rerun.get("summary", {}).get("all_results_reproducible") is True,
              str(rerun.get("summary")))

        # 13. 用导入时给出的凭单直接重跑 A/C（含迟到未选包），同样可对证
        status, rerun_ac = call("POST", "/api/comparison/trial-rerun",
                                {"voucher_codes": [code_a, code_c]})
        sides_ac = {s["voucher_code"]: s for s in rerun_ac.get("sides", [])}
        check("按凭单直接重跑 A/C：每侧均报告实际采用工件且指纹一致",
              status == 200 and len(sides_ac) == 2
              and sides_ac[code_a]["executed_artifact"]["sha256"] == art_a["sha256"]
              and sides_ac[code_c]["executed_artifact"]["sha256"] == art_c["sha256"]
              and all(s["artifact_consistent"] for s in rerun_ac["sides"]),
              str(rerun_ac)[:400])

        status, comp_detail = call("GET", f"/api/comparison/trial-comparisons/{cid}")
        check("对比详情保留最近一次重跑报告（刷新/回查可见）",
              comp_detail.get("comparison", {}).get("last_rerun") is not None
              and comp_detail["comparison"]["rerun_count"] >= 1, str(comp_detail)[:200])
    except Exception as exc:  # noqa: BLE001 - 验收脚本需要输出全部断言结果
        check("对比视图重跑段落执行无异常", False, repr(exc))

    # 汇总
    total = len(checks)
    failed = [c for c in checks if not c[1]]
    print(f"\n== 场景验收结果：{total - len(failed)}/{total} 通过 ==")
    if failed:
        print("失败项：")
        for name, _, detail in failed:
            print(f"  - {name} {detail}")
        return 1
    print("全部断言通过：同名并发试装、断线迟到回执归属、唯一入选登记、独立回查与对比工件对证均符合预期。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
