"""班组委托领域服务：委托只能落在一个明确的适用范围上。

班组凭回执核验“实际可以办理的范围”。委托受理不只看检测方法主状态，
还要看委托自己的范围是否有已签收且版本有效的验证；书面交接中断后重试
（同一请求号）返回原回执，不能把甲的依据算到乙。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.scope_support import (
    evaluate_method,
    method_by_code,
    now_text,
    parse_scopes,
    scope_result,
)
from app.store import store

LIST_FIELDS = ["委托单号", "方法编号", "适用范围内", "样本数量", "班组", "负责人",
               "请求号", "受理结果", "可受理范围", "待补范围", "回执号", "附注"]
REQUIRED_FIELDS = ["委托单号", "方法编号", "适用范围内"]
STATUS_ORDER = ["待提交", "待采纳", "可办理", "待补", "已回退"]
ACTION_RULES = {"提交委托": "待采纳", "发出委托": "待采纳", "委托提交": "待采纳",
                "受理委托": "可办理", "回退委托": "已回退",
                "恢复委托": "待采纳"}
ACCEPT_ACTIONS = {"提交委托", "发出委托", "委托提交", "受理委托",
                 "核验委托", "班组核验", "核验回执", "核验"}


def _receipt_no(commission: dict[str, Any]) -> str:
    scopes = parse_scopes(commission.get("适用范围内"))
    scope_text = scopes[0] if scopes else "未定"
    return f"RCPT-{commission.get('委托单号', '')}-{scope_text}"


def evaluate_commission(
    commission: dict[str, Any],
    *,
    reason: str = "委托核验",
    persist: bool = True,
) -> tuple[dict[str, Any] | None, str, dict[str, Any]]:
    """核验一笔委托在它自己的范围上是否可以受理，并写入回执。

    ``persist=False`` 只计算结论、不改写委托状态；用于“待采纳”委托在证据
    变更后的重判，重判记录由调用方重新挂上，状态由既有采纳结果决定。
    """
    original_status = commission.get("status")
    original_pending = commission.get("pending")
    original_abnormal = commission.get("异常")
    code = str(commission.get("方法编号") or "").strip()
    method = method_by_code(code) if code else None
    scopes = parse_scopes(commission.get("适用范围内") or commission.get("适用范围"))
    receipt: dict[str, Any] = {
        "委托单号": commission.get("委托单号", ""),
        "方法编号": code,
        "核验时间": now_text(),
        "核验依据": reason,
    }
    commission["适用范围内"] = "、".join(scopes)

    if method is None:
        message = f"检测方法 {code or '（未填写）'} 未登记，无法核验范围"
        commission.update({
            "status": "待补", "pending": True, "异常": True,
            "受理结果": "不能受理", "待补原因": message,
            "可受理范围": "", "待补范围": "、".join(scopes) or "未填写",
        })
        receipt.update({
            "结论": message, "可受理": False,
            "可受理范围": "", "待补范围": commission["待补范围"],
            "待补原因": message,
        })
        receipt["回执号"] = _receipt_no(commission)
        commission["回执号"] = receipt["回执号"]
        commission["回执"] = receipt
        commission["最近核验"] = receipt["核验时间"]
        _restore_status(commission, original_status, original_pending, original_abnormal, persist)
        return commission, message, receipt

    if len(scopes) != 1:
        results = evaluate_method(method)
        accepted = [result["范围"] for result in results if result["可受理"]]
        missing = [result["范围"] for result in results if not result["可受理"]]
        message = (
            f"委托 {commission.get('委托单号')} 的适用范围内必须写单一范围；"
            f"{method.get('方法编号')} 当前可受理：{'、'.join(accepted) or '无'}，"
            f"待补：{'、'.join(missing) or '无'}。"
            "请把甲、乙拆成两笔委托分别核验"
        )
        commission.update({
            "status": "待补", "pending": True, "异常": True,
            "受理结果": "不能受理", "待补原因": "适用范围内未写成单一范围",
            "可受理范围": "、".join(accepted), "待补范围": "、".join(missing),
        })
        receipt.update({
            "结论": message, "可受理": False,
            "可受理范围": "、".join(accepted), "待补范围": "、".join(missing),
            "待补原因": "适用范围内未写成单一范围",
            "逐范围": results,
        })
        receipt["回执号"] = _receipt_no(commission)
        commission["回执号"] = receipt["回执号"]
        commission["回执"] = receipt
        commission["最近核验"] = receipt["核验时间"]
        _restore_status(commission, original_status, original_pending, original_abnormal, persist)
        return commission, message, receipt

    scope = scopes[0]
    result = scope_result(method, scope)
    commission["当前核验结论"] = result
    commission["可受理范围"] = method.get("可受理范围", "")
    commission["待补范围"] = method.get("待补范围", "")
    commission["启用状态"] = method.get("启用状态", "")
    commission["启用清单"] = method.get("启用清单", "")
    receipt.update({
        "范围": scope,
        "可受理范围": method.get("可受理范围", ""),
        "待补范围": method.get("待补范围", ""),
        "启用清单": method.get("启用清单", ""),
    })

    if not result["可受理"]:
        reason_text = result.get("待补原因") or result["原因"]
        scope_in_method = scope in parse_scopes(method.get("适用范围"))
        if not scope_in_method:
            reason_text = (
                f"{scope} 不属于 {method.get('方法编号')} 的适用范围"
                f"（{method.get('适用范围')}）：{reason_text}")
        message = (
            f"委托 {commission.get('委托单号')}（范围 {scope}）当前不能受理：{reason_text}。"
            f"{method.get('方法编号')} 可受理范围：{method.get('可受理范围') or '无'}；"
            f"待补范围：{method.get('待补范围') or '无'}"
        )
        commission.update({
            "status": "待补", "pending": True, "异常": True,
            "受理结果": "不能受理", "待补原因": reason_text,
        })
        receipt.update({
            "结论": message, "可受理": False, "待补原因": reason_text,
            "未能使用资料": result.get("未能使用资料", []),
        })
    else:
        evidence = result.get("证据") or {}
        message = (
            f"委托 {commission.get('委托单号')}（范围 {scope}）可以受理："
            f"已签收验证 #{evidence.get('验证ID')}"
            f"（{evidence.get('证据版本') or '未标注版本'}）。"
        )
        others = [item for item in evaluate_method(method) if not item["可受理"]]
        if others:
            message += "该方法的其他范围仍待补：" + "；".join(
                f"{item['范围']}（{item.get('待补原因') or item['原因']}）"
                for item in others)
            receipt.update({
                "其他待补范围": "、".join(item["范围"] for item in others),
                "其他待补原因": "；".join(
                    item.get("待补原因") or item["原因"] for item in others),
            })
        commission.update({
            "status": "可办理", "pending": False, "异常": False,
            "受理结果": "可以受理", "待补原因": "",
            "受理依据": (
                f"验证 #{evidence.get('验证ID')}，"
                f"{evidence.get('证据版本') or '未标注版本'}，覆盖 {scope}"),
        })
        receipt.update({"结论": message, "可受理": True, "证据": evidence})

    # 回执编号带上范围，甲、乙各自独立，重试时不能把甲的依据算到乙。
    receipt["回执号"] = _receipt_no(commission)
    commission["回执号"] = receipt["回执号"]
    commission["回执"] = receipt
    commission["最近核验"] = receipt["核验时间"]
    _restore_status(commission, original_status, original_pending, original_abnormal, persist)
    return commission, message, receipt


def _restore_status(
    commission: dict[str, Any],
    status: str | None,
    pending: bool | None,
    abnormal: bool | None,
    persist: bool,
) -> None:
    if persist:
        return
    commission["status"] = status or "待采纳"
    commission["pending"] = True if pending is None else pending
    commission["异常"] = bool(abnormal)


class CommissionService(BaseModuleService):
    MODULE = "commission"
    ENTITY = "班组委托"
    OPERATION_TERM = "委托受理"
    ACTION_HOLD = None
    MUTATES_MODULES = ("commission", "method", "enablement", "validation")
    LIST_FIELDS = LIST_FIELDS
    REQUIRED_FIELDS = REQUIRED_FIELDS
    STATUS_ORDER = STATUS_ORDER
    ACTION_RULES = ACTION_RULES
    NEGATIVE_ACTIONS = ["回退委托", "退回委托"]

    # ------------------------------------------------------------------ create
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        # 同一请求号重试要返回原回执，因此先查重，不能再追加一条新委托。
        candidate = {
            "请求号": str(values.get("请求号") or "").strip(),
            "委托单号": str(values.get("委托单号") or "").strip(),
            "方法编号": str(values.get("方法编号") or "").strip(),
            "适用范围内": "、".join(parse_scopes(
                values.get("适用范围内") or values.get("适用范围") or "")),
        }
        retry = self._find_retry(candidate)
        if retry is not None:
            retry["重试次数"] = int(retry.get("重试次数", 0)) + 1
            _, message, receipt = evaluate_commission(retry, reason="书面交接重试")
            retry["重试回执"] = receipt
            retry["最近核验"] = receipt["核验时间"]
            return retry, []

        missing = []
        for field in self.REQUIRED_FIELDS:
            raw = values.get(field)
            if field == "适用范围内":
                raw = raw or values.get("适用范围")
            if not str(raw or "").strip():
                missing.append(field)
        if missing:
            return None, missing

        entry = {
            "id": max((int(row.get("id", 0)) for row in store.rows(self.MODULE)), default=0) + 1
        }
        entry.update({field: values.get(field) for field in self.LIST_FIELDS})
        for field, value in values.items():
            if field not in entry and field not in ("id", "status", "pending", "abnormal"):
                entry[field] = value
        entry["委托单号"] = candidate["委托单号"]
        entry["方法编号"] = candidate["方法编号"]
        entry["适用范围内"] = candidate["适用范围内"]
        entry["请求号"] = candidate["请求号"]
        entry["status"] = "待提交"
        entry["pending"] = True
        entry["abnormal"] = False
        entry["受理结果"] = "未核验"
        entry["待补原因"] = ""
        entry["回执号"] = ""
        entry["回执"] = {}
        entry["重试记录"] = []
        entry["重判记录"] = []

        store.rows(self.MODULE).append(entry)
        return entry, []

    def _find_retry(self, candidate: dict[str, Any]) -> dict[str, Any] | None:
        request_no = candidate.get("请求号", "")
        if not request_no:
            return None
        for row in store.rows(self.MODULE):
            if str(row.get("请求号") or "").strip() != request_no:
                continue
            # 重试必须还落在同一方法、同一范围；换了范围就是另一笔委托。
            if (parse_scopes(row.get("适用范围内")) != parse_scopes(candidate["适用范围内"])
                    or str(row.get("方法编号")) != candidate["方法编号"]):
                row.setdefault("重试记录", []).append({
                    "时间": now_text(),
                    "请求号": request_no,
                    "说明": "同一请求号落在不同范围或方法，按新委托处理",
                    "原范围": row.get("适用范围内"),
                    "本次范围": candidate["适用范围内"],
                })
                continue
            _, message, receipt = evaluate_commission(row, reason="书面交接重试")
            row.setdefault("重试记录", []).append({
                "时间": now_text(),
                "请求号": request_no,
                "说明": "同一请求号重复提交，返回原委托及其回执",
                "回执号": receipt.get("回执号"),
                "结论": message,
            })
            return row
        return None

    # ------------------------------------------------------------------ action
    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action in ACCEPT_ACTIONS:
            if action in ("班组核验", "核验委托"):
                self._method_recheck(entry)
            # 只有“受理委托”才把委托推进到可办理；提交/核验只给结论和回执，
            # 保持待采纳，避免负责人还没办完就被自动放行。
            accepted = action in ("受理委托", "确认受理", "采纳委托")
            _, message, receipt = evaluate_commission(
                entry, reason=action, persist=accepted)
            entry["回执"] = receipt
            entry["回执号"] = receipt.get("回执号", "")
            if not accepted:
                entry["status"] = "待采纳"
                entry["pending"] = True
                entry["异常"] = False
            entry.setdefault("尝试记录", []).append({
                "时间": receipt["核验时间"],
                "动作": action,
                "受理结果": entry.get("受理结果"),
                "可受理范围": entry.get("可受理范围"),
                "待补范围": entry.get("待补范围"),
                "待补原因": entry.get("待补原因"),
                "回执号": entry.get("回执号"),
            })
            return entry, message

        if action in ("恢复委托", "恢复办理"):
            entry["status"] = "待采纳"
            entry["pending"] = True
            entry["异常"] = False
            _, message, receipt = evaluate_commission(entry, reason="恢复委托", persist=False)
            entry["status"] = "待采纳"
            entry["pending"] = True
            entry["回执"] = receipt
            entry["回执号"] = receipt.get("回执号", "")
            return entry, message

        if action in ("回退委托", "退回委托"):
            result_entry, message = super()._run_action(entry_id, action, remark)
            if result_entry is not None:
                result_entry["受理结果"] = "已回退"
                result_entry["pending"] = True
                result_entry["回退原因"] = str(remark or "").strip() or "班组回退"
            return result_entry, message

        return super()._run_action(entry_id, action, remark)

    def detail_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        # 详情附带这笔委托自己的回执，不拿方法整体的清单顶替。
        return {**entry, "回执": entry.get("回执", {}),
                "重试回执": entry.get("重试回执", {})}

    @staticmethod
    def _method_recheck(entry: dict[str, Any]) -> None:
        method = method_by_code(str(entry.get("方法编号") or ""))
        if method is None:
            return
        from app.services.scope_support import sync_after_evidence_change
        sync_after_evidence_change(method, "班组核验")

    def detail_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        return {**entry, "回执": entry.get("回执", {})}

    def extra_list_fields(self) -> tuple[str, ...]:
        return ("请求号", "受理结果", "可受理范围", "待补范围", "回执号")

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        by_result: dict[str, int] = {}
        for row in store.rows(self.MODULE):
            key = str(row.get("受理结果") or "未核验")
            by_result[key] = by_result.get(key, 0) + 1
        snapshot["by_result"] = by_result
        return snapshot
