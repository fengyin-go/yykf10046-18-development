"""模型试算引擎：固定样例、工件解析、确定性分类与工件指纹。

试算不是凭空生成结论：每次试算都读取上传的参数包工件字节，解析其中的
关键词规则/默认类别等参数，对固定样例做加权匹配；工件的 SHA256 会随
凭单快照保存，对比视图重跑时重新读取磁盘工件并核对指纹，保证
「试算采用的工件 → 通过检查的工件 → 正式登记的工件」三者一致。
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
from datetime import datetime
from pathlib import Path
from typing import Any

# 固定样例：所有同名参数包都用同一批样例核对，结论才可横向比较。
FIXED_SAMPLES: list[dict[str, Any]] = [
    {
        "sample_id": "S-001",
        "title": "退货退款咨询",
        "text": "我上周申请的退货已经寄回，请问退款什么时候到账？",
        "expected_category": "售后退换",
        "expected_score": 0.90,
        "pass_threshold": 0.80,
    },
    {
        "sample_id": "S-002",
        "title": "物流进度咨询",
        "text": "我的订单已经发货三天了，快递单号查不到物流信息。",
        "expected_category": "物流咨询",
        "expected_score": 0.90,
        "pass_threshold": 0.80,
    },
    {
        "sample_id": "S-003",
        "title": "账单费用咨询",
        "text": "这个月的账单里多了一笔我不认识的扣费，发票也没有开。",
        "expected_category": "账单费用",
        "expected_score": 0.88,
        "pass_threshold": 0.80,
    },
]

SAMPLE_BY_ID = {sample["sample_id"]: sample for sample in FIXED_SAMPLES}

# 平台内置基线规则：仅当参数包没有携带任何可用规则时兜底，并在报告里标注
# engine_mode=baseline_fallback，说明本次结论并非来自参数包自身参数。
BASELINE_RULES: dict[str, list[str]] = {
    "售后退换": ["退货", "退款", "退换", "售后", "寄回", "换货", "到账"],
    "物流咨询": ["物流", "快递", "发货", "订单", "签收", "包裹", "单号", "配送"],
    "账单费用": ["账单", "发票", "扣费", "费用", "报销", "扣款", "金额"],
    "技术故障": ["登录", "报错", "崩溃", "无法打开", "密码", "故障", "异常"],
}


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def today_compact() -> str:
    return datetime.now().strftime("%Y%m%d")


def new_voucher_code() -> str:
    return f"TV-{today_compact()}-{secrets.token_hex(3).upper()}"


def new_artifact_id() -> str:
    return f"ART-{secrets.token_hex(4).upper()}"


def new_job_id() -> str:
    return f"JOB-{secrets.token_hex(4).upper()}"


def new_receipt_id() -> str:
    return f"RCP-{secrets.token_hex(4).upper()}"


def new_comparison_code(seq: int) -> str:
    return f"TC-{seq:04d}"


def sha256_bytes(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def short_hash(digest: str, length: int = 12) -> str:
    return digest[:length]


def artifact_dir() -> Path:
    override = os.environ.get("TRIAL_ARTIFACT_DIR")
    if override:
        path = Path(override)
    else:
        # backend/app/trial_engine.py → backend/runtime/artifacts
        path = Path(__file__).resolve().parent.parent / "runtime" / "artifacts"
    path.mkdir(parents=True, exist_ok=True)
    return path


def safe_filename(filename: str) -> str:
    name = Path(filename or "parameter-package.json").name
    name = re.sub(r"[\\/]+", "_", name)
    name = re.sub(r"[\x00-\x1f]", "_", name).strip()
    if not name or name in {".", ".."}:
        name = "parameter-package.json"
    return name[:120]


def store_artifact_file(artifact_id: str, filename: str, content: bytes) -> tuple[str, Path]:
    """把工件字节落到独立目录，返回 (相对/绝对存储路径字符串, Path)。

    每次上传都使用新的 artifact_id 目录，同名文件也不会覆盖旧工件，
    这样迟到的同名工件永远不会顶替试算凭单快照里的那份。
    """
    target_dir = artifact_dir() / artifact_id
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / safe_filename(filename)
    target.write_bytes(content)
    return str(target), target


def read_artifact_file(storage_path: str) -> bytes:
    return Path(storage_path).read_bytes()


# ---------------------------------------------------------------------------
# 参数包解析与确定性分类
# ---------------------------------------------------------------------------

def _normalize_rules(package: Any) -> tuple[dict[str, list[tuple[str, float]]], list[str], dict[str, Any]]:
    """从参数包中提取 类别 -> [(关键词, 权重)] 规则。"""
    rules: dict[str, list[tuple[str, float]]] = {}
    meta: dict[str, Any] = {"rule_source": None, "temperature": 1.0, "default_category": None}

    if not isinstance(package, dict):
        return rules, [], meta

    temperature = package.get("temperature") or package.get("score_temperature")
    if isinstance(temperature, (int, float)) and temperature > 0:
        meta["temperature"] = float(temperature)

    default_category = package.get("default_category") or package.get("fallback_category")
    if isinstance(default_category, str) and default_category.strip():
        meta["default_category"] = default_category.strip()

    raw_rules = package.get("keyword_rules")
    if raw_rules is None and isinstance(package.get("rules"), list):
        raw_rules = package["rules"]
    if isinstance(raw_rules, list):
        meta["rule_source"] = "keyword_rules"
        for item in raw_rules:
            if not isinstance(item, dict):
                continue
            category = str(item.get("category") or item.get("类别") or "").strip()
            if not category:
                continue
            words = item.get("keywords") or item.get("关键词") or []
            entries: list[tuple[str, float]] = []
            if isinstance(words, list):
                for word in words:
                    if isinstance(word, dict):
                        text = str(word.get("word") or word.get("关键词") or "").strip()
                        weight = float(word.get("weight") or word.get("权重") or 1.0)
                    else:
                        text = str(word).strip()
                        weight = 1.0
                    if text:
                        entries.append((text, max(0.0, weight)))
            if isinstance(item.get("weight"), (int, float)):
                entries = [(text, weight * float(item["weight"])) for text, weight in entries]
            rules.setdefault(category, []).extend(entries)

    keyword_map = package.get("keywords")
    if isinstance(keyword_map, dict):
        meta["rule_source"] = meta["rule_source"] or "keywords"
        for category, words in keyword_map.items():
            if not isinstance(words, list):
                continue
            entries = []
            for word in words:
                if isinstance(word, dict):
                    text = str(word.get("word") or "").strip()
                    weight = float(word.get("weight") or 1.0)
                else:
                    text, weight = str(word).strip(), 1.0
                if text:
                    entries.append((text, max(0.0, weight)))
            rules.setdefault(str(category).strip(), []).extend(entries)

    categories = package.get("categories")
    category_list: list[str] = []
    if isinstance(categories, list):
        category_list = [str(c).strip() for c in categories if str(c).strip()]
    for category in rules:
        if category not in category_list:
            category_list.append(category)
    if meta["default_category"] and meta["default_category"] not in category_list:
        category_list.append(meta["default_category"])
    return rules, category_list, meta


def inspect_package(content: bytes) -> dict[str, Any]:
    """解析工件，返回参数包自检信息（不做分类）。"""
    text = content.decode("utf-8", errors="replace")
    try:
        package = json.loads(text)
    except (json.JSONDecodeError, UnicodeDecodeError):
        return {
            "ok": False,
            "kind": "non-json",
            "engine_mode": "baseline_fallback",
            "categories": [],
            "rule_count": 0,
            "message": "工件不是 JSON 参数包，试算将使用平台基线分类器并标注兜底",
        }
    rules, categories, meta = _normalize_rules(package) if isinstance(package, dict) else ({}, [], {})
    rule_count = sum(len(entries) for entries in rules.values())
    if rule_count == 0:
        mode = "baseline_fallback"
        message = "参数包未携带关键词规则，使用平台基线规则试算"
    else:
        mode = "package_rules"
        message = f"已载入参数包规则 {rule_count} 条，覆盖 {len(categories)} 个类别"
    return {
        "ok": True,
        "kind": "json-parameter-package",
        "engine_mode": mode,
        "categories": categories,
        "rule_count": rule_count,
        "temperature": meta.get("temperature", 1.0),
        "default_category": meta.get("default_category"),
        "message": message,
    }


def _weighted_hits(text: str, rules: dict[str, list[tuple[str, float]]]) -> dict[str, float]:
    haystack = text.casefold()
    hits: dict[str, float] = {}
    for category, entries in rules.items():
        total = 0.0
        for word, weight in entries:
            if not word:
                continue
            total += weight * haystack.count(word.casefold())
        if total > 0:
            hits[category] = total
    return hits


def _softmax_score(logits: dict[str, float], temperature: float) -> tuple[str, float, dict[str, float]]:
    if not logits:
        return "", 0.0, {}
    scaled = {category: value / max(temperature, 1e-6) for category, value in logits.items()}
    peak = max(scaled.values())
    exps = {category: pow(2.718281828459045, value - peak) for category, value in scaled.items()}
    denom = sum(exps.values())
    probs = {category: value / denom for category, value in exps.items()}
    winner = max(probs, key=probs.get)
    return winner, round(probs[winner], 4), {k: round(v, 4) for k, v in probs.items()}


def classify_sample(content: bytes, sample: dict[str, Any]) -> dict[str, Any]:
    """用工件参数对单条固定样例分类，返回可核对的类别、得分与判定。"""
    inspection = inspect_package(content)
    package: dict[str, Any] = {}
    try:
        package = json.loads(content.decode("utf-8", errors="replace"))
    except Exception:  # noqa: BLE001 - 任何解析失败都走基线兜底
        package = {}

    rules, categories, meta = _normalize_rules(package)
    engine_mode = inspection["engine_mode"]

    hits = _weighted_hits(sample["text"], rules)
    if not hits and engine_mode == "package_rules":
        # 参数包有规则但对本样例零命中：采用包内默认类别 + 低置信分，
        # 这仍是参数包自身参数驱动的结果。
        default_category = meta.get("default_category") or (categories[0] if categories else "")
        if default_category:
            category = default_category
            score = 0.35
            probabilities = {c: round(0.35 if c == category else 0.1, 4) for c in categories}
            evidence = "参数包规则对样例零命中，采用 default_category 兜底"
        else:
            category, score, probabilities = "", 0.0, {}
            evidence = "参数包规则对样例零命中且未配置默认类别"
    elif not hits:
        baseline_rules = {c: [(w, 1.0) for w in words] for c, words in BASELINE_RULES.items()}
        hits = _weighted_hits(sample["text"], baseline_rules)
        universe = list(BASELINE_RULES.keys())
        logits = {c: float(hits.get(c, 0.0)) for c in universe}
        category, score, probabilities = _softmax_score(logits, 1.0)
        evidence = "使用平台基线关键词规则计算"
    else:
        # 全部候选类别都进入 softmax，零命中类别 logit=0，得分才有区分度。
        universe = list(dict.fromkeys([*categories, *hits.keys()]))
        logits = {c: float(hits.get(c, 0.0)) for c in universe}
        category, score, probabilities = _softmax_score(logits, meta.get("temperature", 1.0))
        evidence = "参数包关键词加权命中后 softmax 归一"

    expected_category = sample["expected_category"]
    threshold = float(sample["pass_threshold"])
    category_ok = category == expected_category
    score_ok = score >= threshold
    passed = category_ok and score_ok
    reasons: list[str] = []
    if not category_ok:
        reasons.append(f"类别不符：期望「{expected_category}」，实际「{category or '无'}」")
    if not score_ok:
        reasons.append(f"得分 {score:.2f} 低于合格线 {threshold:.2f}")
    if passed:
        reasons.append(f"类别与得分均满足固定样例要求（标定预期分 {sample['expected_score']:.2f}）")

    return {
        "sample_id": sample["sample_id"],
        "sample_title": sample["title"],
        "sample_text": sample["text"],
        "expected_category": expected_category,
        "expected_score": sample["expected_score"],
        "pass_threshold": threshold,
        "category": category,
        "score": score,
        "probabilities": probabilities,
        "category_match": category_ok,
        "score_pass": score_ok,
        "passed": passed,
        "reasons": reasons,
        "evidence": evidence,
        "engine_mode": engine_mode,
        "hit_counts": {k: round(v, 3) for k, v in hits.items()},
    }


def classify_samples(content: bytes, sample_ids: list[str] | None = None) -> list[dict[str, Any]]:
    if sample_ids:
        samples = [SAMPLE_BY_ID[sid] for sid in sample_ids if sid in SAMPLE_BY_ID]
    else:
        samples = list(FIXED_SAMPLES)
    return [classify_sample(content, sample) for sample in samples]


def proof_digest(*, voucher_code: str, artifact_sha256: str, results: list[dict[str, Any]]) -> str:
    canonical = json.dumps(
        {"voucher_code": voucher_code, "artifact_sha256": artifact_sha256, "results": results},
        ensure_ascii=False,
        sort_keys=True,
    )
    return sha256_bytes(canonical.encode("utf-8"))


# ---------------------------------------------------------------------------
# 演示用的两份同名参数包（不同团队、不同参数质量）
# ---------------------------------------------------------------------------

DEMO_PACKAGE_NAME = "客服文本分类参数包"

DEMO_PACKAGE_A: dict[str, Any] = {
    "package_name": DEMO_PACKAGE_NAME,
    "team": "星辰团队",
    "version": "2.4.1",
    "description": "星辰团队按客服工单标注语料调优的分类参数包",
    "temperature": 1.0,
    "default_category": "售后退换",
    "categories": ["售后退换", "物流咨询", "账单费用", "技术故障"],
    "keyword_rules": [
        {"category": "售后退换", "keywords": [
            {"word": "退货", "weight": 1.2}, {"word": "退款", "weight": 1.3},
            {"word": "退换", "weight": 1.2}, {"word": "售后", "weight": 1.0},
            {"word": "寄回", "weight": 1.1}, {"word": "到账", "weight": 0.9},
            {"word": "换货", "weight": 1.1},
        ]},
        {"category": "物流咨询", "keywords": [
            {"word": "物流", "weight": 1.2}, {"word": "快递", "weight": 1.2},
            {"word": "发货", "weight": 1.1}, {"word": "订单", "weight": 0.9},
            {"word": "单号", "weight": 1.1}, {"word": "签收", "weight": 1.0},
            {"word": "包裹", "weight": 1.0}, {"word": "配送", "weight": 1.0},
        ]},
        {"category": "账单费用", "keywords": [
            {"word": "账单", "weight": 1.2}, {"word": "发票", "weight": 1.2},
            {"word": "扣费", "weight": 1.3}, {"word": "费用", "weight": 0.9},
            {"word": "报销", "weight": 1.0}, {"word": "扣款", "weight": 1.2},
            {"word": "金额", "weight": 0.8},
        ]},
        {"category": "技术故障", "keywords": [
            {"word": "登录", "weight": 1.1}, {"word": "报错", "weight": 1.2},
            {"word": "崩溃", "weight": 1.3}, {"word": "无法打开", "weight": 1.2},
            {"word": "密码", "weight": 1.0}, {"word": "异常", "weight": 0.9},
        ]},
    ],
}

DEMO_PACKAGE_B: dict[str, Any] = {
    "package_name": DEMO_PACKAGE_NAME,
    "team": "云帆团队",
    "version": "0.9.3-beta",
    "description": "云帆团队复用旧版电商促销规则改的同名参数包，类别映射错配",
    "temperature": 1.0,
    "default_category": "优惠活动",
    "categories": ["优惠活动", "会员积分", "账单费用", "配送时效"],
    "keyword_rules": [
        {"category": "优惠活动", "keywords": ["促销", "满减", "优惠券", "折扣", "秒杀", "活动"]},
        {"category": "会员积分", "keywords": ["积分", "会员", "等级", "兑换", "成长值"]},
        # 错配：把退款/到账类词挂到了账单费用，且缺少「退货/售后」规则
        {"category": "账单费用", "keywords": [
            {"word": "退款", "weight": 1.4}, {"word": "到账", "weight": 1.2},
            {"word": "账单", "weight": 1.0}, {"word": "扣费", "weight": 1.0},
            {"word": "发票", "weight": 0.9},
        ]},
        {"category": "配送时效", "keywords": ["配送", "时效", "送达", "快递", "物流"]},
    ],
}

# 第三份迟到的同名工件：另一团队补交，内容同样能通过 S-001，
# 但因为发布资格已归属先入选的凭单，它只能留档回查，不能获得发布资格。
DEMO_PACKAGE_C: dict[str, Any] = {
    "package_name": DEMO_PACKAGE_NAME,
    "team": "疾风团队",
    "version": "1.0.0-late",
    "description": "疾风团队断线恢复后迟到补交的同名参数包",
    "temperature": 1.0,
    "default_category": "售后退换",
    "categories": ["售后退换", "物流咨询", "账单费用"],
    "keyword_rules": [
        {"category": "售后退换", "keywords": [
            {"word": "退货", "weight": 1.3}, {"word": "退款", "weight": 1.3},
            {"word": "寄回", "weight": 1.1}, {"word": "到账", "weight": 1.0},
            {"word": "售后", "weight": 1.0},
        ]},
        {"category": "物流咨询", "keywords": ["物流", "快递", "发货", "单号"]},
        {"category": "账单费用", "keywords": ["账单", "发票", "扣费", "费用"]},
    ],
}


def package_bytes(package: dict[str, Any]) -> bytes:
    return json.dumps(package, ensure_ascii=False, indent=2).encode("utf-8")
