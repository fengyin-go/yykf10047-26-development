"""检测方法启用判定：按适用范围逐项核验方法验证证据。

这里的规则刻意放在一个独立模块里，因为“启用判定”“证据签收”“班组委托”
三个入口都要看到同一份逐范围结论：

* 检测方法有一个或多个适用范围（如 M7 的“甲、乙”），每个范围单独核验；
* 方法验证必须先签收，且证据版本、覆盖范围、验证结论都有效，才算“已签收”；
* 缺少有效验证时不能笼统地写“验证不足”，必须点名哪个范围、哪份资料不能用；
* 启用单、检测方法启用清单、班组委托回执都从同一份结论同步，避免
  书面交接中断后重试时把甲的依据算到乙。
"""
from __future__ import annotations

from datetime import datetime
import re
from typing import Any, Iterable

from app.store import store

# 中文顿号、逗号、斜杠、分号、空白，以及“和/与/及”都视为范围分隔符。
_SCOPE_SPLIT = re.compile(r"[、,，/／;；|]+|\s+|和|与|及")
_VERSION_OLD_MARKS = ("旧", "过期", "作废", "失效", "初版", "历史", "V0", "v0")
_BAD_CONCLUSION_MARKS = ("不合格", "不符合", "不通过", "失败", "无效", "异常")


def now_text() -> str:
    return datetime.now().isoformat(timespec="seconds")


def parse_scopes(value: Any) -> list[str]:
    """把“甲、乙”“甲/乙”“甲 乙”等写法拆成独立范围。"""
    if isinstance(value, (list, tuple, set)):
        raw_tokens = [str(item) for item in value]
    else:
        text = str(value or "")
        raw_tokens = _SCOPE_SPLIT.split(text)
    tokens: list[str] = []
    for raw in raw_tokens:
        token = str(raw).strip().strip("（）()【】[]")
        if token.startswith("范围"):
            token = token[2:].strip()
        if token.endswith("范围"):
            token = token[:-2].strip()
        if token and token not in tokens:
            tokens.append(token)
    return tokens


def format_scopes(scopes: Iterable[str]) -> str:
    return "、".join(scope for scope in scopes if scope)


def parse_scope_remark(remark: str | None) -> list[str]:
    """从办理备注里提取本次申请范围，例如“范围：甲”或直接写“甲、乙”。"""
    text = str(remark or "").strip()
    if not text:
        return []
    for prefix in ("范围：", "范围:", "申请范围：", "申请范围:", "范围 "):
        if text.startswith(prefix):
            return parse_scopes(text[len(prefix):])
    tokens = parse_scopes(text)
    if tokens and all(len(token) <= 8 for token in tokens):
        return tokens
    return []


def method_scopes(method: dict[str, Any]) -> list[str]:
    return parse_scopes(method.get("适用范围"))


def scope_in_method(scope: str, method: dict[str, Any]) -> bool:
    return scope in method_scopes(method)


def method_by_id(entry_id: int) -> dict[str, Any] | None:
    return store.find("method", entry_id)


def method_by_code(code: str) -> dict[str, Any] | None:
    wanted = str(code or "").strip().casefold()
    if not wanted:
        return None
    return next(
        (row for row in store.rows("method")
         if str(row.get("方法编号", "")).strip().casefold() == wanted),
        None,
    )


def current_version(method: dict[str, Any]) -> str:
    for field in ("版本", "方法版本", "现行版本", "启用版本"):
        value = str(method.get(field) or "").strip()
        if value:
            return value
    return ""


def normalize_version(value: str) -> str:
    text = str(value or "").strip().upper()
    text = re.sub(r"(版本|版)$", "", text).strip()
    text = re.sub(r"^V", "", text).strip()
    return text.lstrip("0") or "0"


def version_problem(evidence_version: str, method: dict[str, Any]) -> str:
    """返回证据版本问题；空字符串表示版本可用。"""
    evidence = str(evidence_version or "").strip()
    current = current_version(method)
    if any(mark in evidence for mark in _VERSION_OLD_MARKS):
        if current:
            return f"证据版本 {evidence} 已过期（现行版本 {current}）"
        return f"证据版本 {evidence} 已过期，未使用该资料"
    if current:
        if not evidence:
            return f"缺少证据版本（现行版本 {current}）"
        if normalize_version(evidence) != normalize_version(current):
            return f"证据版本 {evidence} 与现行版本 {current} 不一致"
    return ""


def _text_fields(row: dict[str, Any]) -> str:
    fields = (
        "关联方法", "关联方法编号", "方法编号", "验证方法",
        "验证参数", "适用范围", "覆盖范围", "验证范围", "附注",
    )
    return " ".join(str(row.get(field) or "") for field in fields)


def _text_mentions_code(text: str, code: str) -> bool:
    if not code:
        return False
    pattern = rf"(?<![A-Za-z0-9]){re.escape(code)}(?![A-Za-z0-9])"
    return re.search(pattern, text, flags=re.IGNORECASE) is not None


def validation_links_to_method(row: dict[str, Any], method: dict[str, Any]) -> bool:
    """判断一条方法验证是否属于某个检测方法。

    兼容两种常见写法：显式的“关联方法/方法编号”，以及“验证方法 M7 甲”
    这类把方法编号写在验证方法或验证参数里的写法。
    """
    code = str(method.get("方法编号") or "").strip()
    for field in ("关联方法", "关联方法编号", "方法编号"):
        value = str(row.get(field) or "").strip()
        if value and value.casefold() == code.casefold():
            return True
    return _text_mentions_code(_text_fields(row), code)


def evidence_scopes(row: dict[str, Any], method: dict[str, Any]) -> list[str]:
    """取出证据覆盖的范围；返回空列表表示证据没有写明覆盖范围。

    只把显式范围字段直接当范围；如果范围写在“验证方法：M7 甲”或
    “验证参数：甲”里，只认属于该方法适用范围的那些词，避免把“回收率”
    这类参数名误当成范围。
    """
    code = str(method.get("方法编号") or "").strip()
    method_scope_list = method_scopes(method)
    for field in ("覆盖范围", "验证范围", "适用范围", "适用范围内"):
        raw = row.get(field)
        if not raw:
            continue
        tokens = [token for token in parse_scopes(raw)
                  if token.casefold() != code.casefold()]
        if tokens:
            return tokens

    embedded: list[str] = []
    for field in ("验证方法", "验证参数", "附注", "验证依据"):
        for token in parse_scopes(row.get(field)):
            if token.casefold() == code.casefold():
                continue
            if token in method_scope_list and token not in embedded:
                embedded.append(token)
    if embedded:
        return embedded

    # 只有一个适用范围的方法允许不带范围字段，默认覆盖该唯一范围。
    if len(method_scope_list) == 1:
        return method_scope_list
    return []


def is_signed(row: dict[str, Any]) -> bool:
    state = str(row.get("签收状态") or "").strip()
    if state in {"已签收", "签收", "已接收", "证据已签收"}:
        return True
    if state in {"未签收", "待签收", "驳回", "拒收", "已撤回"}:
        return False
    if row.get("status") == "已撤回":
        return False
    return row.get("status") == "已确认" or bool(row.get("签收时间"))


def conclusion_problem(row: dict[str, Any]) -> str:
    conclusion = str(row.get("验证结论") or "").strip()
    if any(mark in conclusion for mark in _BAD_CONCLUSION_MARKS):
        return f"验证结论「{conclusion}」不合格"
    return ""


def evidence_version(row: dict[str, Any]) -> str:
    for field in ("证据版本", "版本", "验证版本"):
        value = str(row.get(field) or "").strip()
        if value:
            return value
    return ""


def validation_problems(row: dict[str, Any], method: dict[str, Any]) -> list[str]:
    problems: list[str] = []
    if not is_signed(row):
        problems.append("证据未签收")
    version = evidence_version(row)
    version_issue = version_problem(version, method)
    if version_issue:
        problems.append(version_issue)
    conclusion_issue = conclusion_problem(row)
    if conclusion_issue:
        problems.append(conclusion_issue)
    return problems


def _evidence_snapshot(row: dict[str, Any], method: dict[str, Any]) -> dict[str, Any]:
    return {
        "验证ID": row.get("id"),
        "证据版本": evidence_version(row),
        "覆盖范围": format_scopes(evidence_scopes(row, method)),
        "验证结论": row.get("验证结论", ""),
        "签收时间": row.get("签收时间", ""),
        "签收状态": "已签收" if is_signed(row) else "未签收",
    }


def scope_result(method: dict[str, Any], scope: str) -> dict[str, Any]:
    """返回某个适用范围当前的核验结论。"""
    code = str(method.get("方法编号") or "该检测方法")
    linked = [row for row in store.rows("validation")
              if validation_links_to_method(row, method)]
    covered: list[dict[str, Any]] = []
    other_scopes: list[dict[str, Any]] = []
    for row in linked:
        if scope in evidence_scopes(row, method):
            covered.append(row)
        else:
            other_scopes.append(row)

    valid: list[dict[str, Any]] = []
    unusable: list[dict[str, Any]] = []
    covered_reasons: list[str] = []
    for row in covered:
        problems = validation_problems(row, method)
        if problems:
            reason = "；".join(problems)
            covered_reasons.append(f"证据 #{row.get('id')}：{reason}")
            unusable.append({**_evidence_snapshot(row, method), "原因": reason})
        else:
            valid.append(row)

    if valid:
        best = valid[0]
        return {
            "范围": scope,
            "状态": "已签收",
            "可受理": True,
            "原因": "",
            "证据": _evidence_snapshot(best, method),
            "可用证据": [_evidence_snapshot(row, method) for row in valid],
            "未能使用资料": unusable,
            "待补原因": "",
        }

    reasons = list(covered_reasons)
    for row in other_scopes:
        row_scopes = evidence_scopes(row, method)
        if not row_scopes:
            reasons.append(f"证据 #{row.get('id')} 缺少覆盖范围")
        elif any(item in method_scopes(method) for item in row_scopes):
            reasons.append(
                f"证据 #{row.get('id')} 覆盖范围 {format_scopes(row_scopes)}，未覆盖{scope}")
        else:
            reasons.append(
                f"证据 #{row.get('id')} 覆盖范围 {format_scopes(row_scopes)}，"
                f"不属于 {code} 适用范围（{format_scopes(method_scopes(method))}）")
        problems = validation_problems(row, method)
        if problems:
            unusable.append({**_evidence_snapshot(row, method), "原因": "；".join(problems)})

    if not reasons:
        reasons.append(f"未提交覆盖{scope}的验证")
    unique_reasons = list(dict.fromkeys(reasons))
    return {
        "范围": scope,
        "状态": "待补",
        "可受理": False,
        "原因": "；".join(unique_reasons),
        "证据": None,
        "可用证据": [],
        "未能使用资料": unusable,
        "待补原因": "；".join(unique_reasons),
    }


def evaluate_method(method: dict[str, Any]) -> list[dict[str, Any]]:
    scopes = method_scopes(method)
    return [scope_result(method, scope) for scope in scopes]


def checklist_text(results: list[dict[str, Any]]) -> str:
    if not results:
        return "缺少适用范围，无法启用"
    parts = []
    for result in results:
        if result["可受理"]:
            evidence = result.get("证据") or {}
            version = evidence.get("证据版本") or "未标注版本"
            parts.append(f"{result['范围']}：已签收（验证 #{evidence.get('验证ID')}，{version}）")
        else:
            parts.append(f"{result['范围']}：待补（{result['原因']}）")
    return "；".join(parts)


def summary_message(results: list[dict[str, Any]], prefix: str = "") -> str:
    acceptable = [result["范围"] for result in results if result["可受理"]]
    missing = [result["范围"] for result in results if not result["可受理"]]
    pieces = []
    if acceptable:
        pieces.append(f"可受理范围：{format_scopes(acceptable)}")
    if missing:
        pieces.append(f"待补范围：{format_scopes(missing)}")
    detail = checklist_text(results)
    message = "；".join(pieces) + (f"。逐范围结论：{detail}" if detail else "")
    return f"{prefix}{message}" if prefix else message


def sync_method_fields(
    method: dict[str, Any],
    results: list[dict[str, Any]],
    application: dict[str, Any] | None = None,
) -> None:
    acceptable = [result["范围"] for result in results if result["可受理"]]
    missing = [result["范围"] for result in results if not result["可受理"]]
    if not results:
        status = "待补"
    elif not missing:
        status = "已启用"
    elif acceptable:
        status = "启用中"
    else:
        status = "待补"

    method["启用状态"] = status
    method["启用结果"] = status
    method["已签范围"] = format_scopes(acceptable)
    method["可受理范围"] = format_scopes(acceptable)
    method["可办理范围"] = format_scopes(acceptable)
    method["待补范围"] = format_scopes(missing)
    method["启用清单"] = checklist_text(results)
    method["启用核验"] = checklist_text(results)
    method["待补原因"] = "；".join(
        f"{result['范围']}：{result['原因']}" for result in results if not result["可受理"]
    )
    method["最近核验"] = now_text()
    if application:
        method["启用单号"] = application.get("启用单号", "")


def ensure_application(
    method: dict[str, Any],
    *,
    actor: str | None = None,
    requested_scopes: str | None = None,
    application_no: str | None = None,
) -> dict[str, Any]:
    """取得该检测方法的启用单；已存在就复用，保证“恢复原申请”不丢历史。"""
    rows = store.rows("enablement")
    method_id = method.get("id")
    code = str(method.get("方法编号") or "")
    wanted_no = str(application_no or "").strip()

    existing = None
    if wanted_no:
        existing = next(
            (row for row in rows
             if str(row.get("启用单号", "")).strip() == wanted_no), None)
    if existing is None:
        for row in rows:
            if row.get("方法ID") == method_id or (
                not row.get("方法ID")
                and str(row.get("方法编号", "")).strip() == code
            ):
                existing = row
                break
    if existing is not None:
        if actor:
            existing["负责人"] = actor
        if requested_scopes:
            existing["申请范围"] = requested_scopes
        return existing

    scopes = requested_scopes or format_scopes(method_scopes(method))
    entry = {
        "id": max((int(row.get("id", 0)) for row in rows), default=0) + 1,
        "status": "待补",
        "pending": True,
        "abnormal": False,
        "启用单号": wanted_no or f"EN-{code}",
        "方法编号": code,
        "方法ID": method_id,
        "申请范围": scopes,
        "待补范围": scopes,
        "可受理范围": "",
        "已签范围": "",
        "启用状态": "待补",
        "启用清单": "",
        "负责人": actor or method.get("负责人", ""),
        "附注": "负责人可继续办理并补齐验证",
        "缺项记录": [],
        "尝试记录": [],
        "证据记录": [],
        "初次缺项": "",
        "本次缺项": "",
        "首次缺项范围": "",
        "本次证据": "",
        "最近结果": "",
        "回执号": "",
        "回执": {},
        "创建时间": now_text(),
        "最近核验": "",
    }
    rows.append(entry)
    return entry


def _append_attempt(
    application: dict[str, Any],
    method: dict[str, Any],
    results: list[dict[str, Any]],
    event: str,
    message: str,
) -> dict[str, Any]:
    missing = [result["范围"] for result in results if not result["可受理"]]
    acceptable = [result["范围"] for result in results if result["可受理"]]
    missing_detail = "；".join(
        f"{result['范围']}：{result['原因']}" for result in results if not result["可受理"]
    )
    usable = [
        {"范围": result["范围"], **(result.get("证据") or {})}
        for result in results if result["可受理"]
    ]
    unusable = [
        {"范围": result["范围"], **item}
        for result in results for item in result.get("未能使用资料", [])
    ]

    attempt = {
        "序号": len(application.get("尝试记录", [])) + 1,
        "时间": now_text(),
        "动作": event,
        "待补范围": format_scopes(missing),
        "可受理范围": format_scopes(acceptable),
        "缺项原因": missing_detail,
        "可用证据": usable,
        "未能使用资料": unusable,
        "结论": message,
    }
    application.setdefault("尝试记录", []).append(attempt)
    application.setdefault("缺项记录", []).append(
        f"{attempt['时间']} {event}：待补 {format_scopes(missing) or '无'}；{missing_detail or '无缺项'}"
    ) if missing else None

    if missing and not application.get("初次缺项"):
        application["初次缺项"] = missing_detail
        application["首次缺项范围"] = format_scopes(missing)
        application["初次缺项时间"] = attempt["时间"]
        application["初次缺项动作"] = event
    application["本次缺项"] = missing_detail
    application["本次证据"] = "；".join(
        f"{item['范围']} ← 验证 #{item.get('验证ID')}（{item.get('证据版本') or '未标注版本'}）"
        for item in usable
    ) or "无有效证据"
    if usable:
        for item in usable:
            signature = (item.get("范围"), item.get("验证ID"), item.get("证据版本"))
            already = any(
                (old.get("范围"), old.get("验证ID"), old.get("证据版本")) == signature
                for old in application.setdefault("证据记录", [])
            )
            if not already:
                application["证据记录"].append({**item, "同步时间": attempt["时间"]})

    application["最近结果"] = message
    application["最近核验"] = attempt["时间"]
    application["回执号"] = f"RCPT-{application.get('启用单号', 'EN')}-{attempt['序号']}"
    application["回执"] = {
        "回执号": application["回执号"],
        "启用单号": application.get("启用单号", ""),
        "方法编号": method.get("方法编号", ""),
        "申请范围": application.get("申请范围", ""),
        "可受理范围": format_scopes(acceptable),
        "待补范围": format_scopes(missing),
        "待补原因": missing_detail,
        "逐范围": results,
        "生成时间": attempt["时间"],
    }

    if not missing and results:
        application["启用状态"] = "已启用"
        application["status"] = "已启用"
        application["pending"] = False
        application["启用时间"] = attempt["时间"]
    elif acceptable:
        application["启用状态"] = "启用中"
        application["status"] = "启用中"
        application["pending"] = True
    else:
        application["启用状态"] = "待补"
        application["status"] = "待补"
        application["pending"] = True
    application["待补范围"] = format_scopes(missing)
    application["可受理范围"] = format_scopes(acceptable)
    application["已签范围"] = format_scopes(acceptable)
    application["启用清单"] = checklist_text(results)
    application["未使用资料"] = "；".join(
        f"验证 #{item.get('验证ID')}（{item.get('原因')}）" for item in unusable
    ) or "无"
    return application


def apply_enablement(
    method: dict[str, Any],
    event: str,
    *,
    actor: str | None = None,
    requested_scopes: str | None = None,
    application_no: str | None = None,
    create_application: bool = True,
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
    """执行一次启用判定，并把结论同步到启用单和检测方法启用清单。"""
    application = ensure_application(
        method,
        actor=actor,
        requested_scopes=requested_scopes,
        application_no=application_no,
    ) if create_application else None

    results = evaluate_method(method)
    message = summary_message(results, prefix=f"启用判定（{event}）：")
    sync_method_fields(method, results, application)

    if application is not None:
        _append_attempt(application, method, results, event, message)
        if any(not result["可受理"] for result in results):
            application["退回原因"] = "；".join(
                f"{result['范围']}：{result['原因']}"
                for result in results if not result["可受理"])
            application["退回时间"] = application.get("最近核验", now_text())
            application["退回记录"] = application.get("退回记录", []) + [
                {"时间": now_text(), "动作": event,
                 "待补范围": application.get("待补范围", ""),
                 "原因": application["退回原因"]}]
        if application.get("启用状态") == "已启用":
            message = f"{message}。启用单 {application.get('启用单号')} 已启用"
        else:
            message = (
                f"{message}。启用单 {application.get('启用单号')} "
                f"仍待补：{application.get('待补范围') or '无'}"
            )
        sync_method_fields(method, results, application)

    rejudge_pending_commissions("启用判定或证据变更")
    return application, results, message


def sync_after_evidence_change(
    method: dict[str, Any],
    event: str = "证据签收",
) -> tuple[dict[str, Any] | None, list[dict[str, Any]], str]:
    """方法验证签收/撤回后，把结果同步到检测方法启用清单和启用单。"""
    application = next(
        (row for row in store.rows("enablement")
         if row.get("方法ID") == method.get("id")
         or (not row.get("方法ID")
             and str(row.get("方法编号", "")) == str(method.get("方法编号", "")))),
        None,
    )
    results = evaluate_method(method)
    message = summary_message(results, prefix=f"{method.get('方法编号')} 证据同步：")
    sync_method_fields(method, results, application)
    if application is not None:
        _append_attempt(application, method, results, event, message)
        sync_method_fields(method, results, application)
    rejudge_pending_commissions("证据签收或撤回")
    return application, results, message


def rejudge_pending_commissions(reason: str) -> list[dict[str, Any]]:
    """按当前证据和现行范围重判“待采纳”的委托。"""
    from app.services.commission import evaluate_commission

    changed: list[dict[str, Any]] = []
    for row in store.rows("commission"):
        if row.get("status") != "待采纳":
            continue
        before = row.get("受理结果")
        # 重判只更新核验结论和回执，不擅自替班组把“待采纳”改成“可办理”；
        # 班组仍按回执和各自范围继续处置。
        _, message, _ = evaluate_commission(row, reason=reason, persist=False)
        row["重判结果"] = row.get("受理结果")
        row.setdefault("重判记录", []).append(
            {"时间": now_text(), "原因": reason, "原结果": before,
             "新结果": row.get("受理结果"), "可受理范围": row.get("可受理范围"),
             "待补范围": row.get("待补范围"), "说明": message}
        )
        changed.append(row)
    return changed
