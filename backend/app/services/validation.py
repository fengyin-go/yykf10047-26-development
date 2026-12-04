"""方法验证领域服务：签收证据时必须落到具体方法范围。

验证记录不再只是“确认/撤回”一条状态。签收时记录签收人、签收时间和
证据版本，并把结果同步到检测方法的启用清单和启用单；撤回或驳回证据
后同样重算，范围互不串用。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.scope_support import (
    evidence_scopes,
    evidence_version,
    format_scopes,
    is_signed,
    method_by_code,
    method_scopes,
    now_text,
    parse_scopes,
    validation_links_to_method,
    validation_problems,
)
from app.store import store

LIST_FIELDS = ["验证方法", "验证参数", "回收率值", "验证结论", "负责人",
               "覆盖范围", "证据版本", "签收状态", "关联范围", "附注"]
REQUIRED_FIELDS = ["验证方法", "验证参数", "回收率值"]
STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
ACTION_RULES = {"验证确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
SIGN_ACTIONS = {"签收证据", "签收验证", "证据签收", "签收", "验证签收"}
REJECT_ACTIONS = {"驳回证据", "拒收证据", "证据驳回", "退回证据"}


class ValidationService(BaseModuleService):
    MODULE = "validation"
    ENTITY = "方法验证"
    OPERATION_TERM = "验证确认"
    ACTION_HOLD = None
    MUTATES_MODULES = ("validation", "method", "enablement", "commission")
    LIST_FIELDS = LIST_FIELDS
    REQUIRED_FIELDS = REQUIRED_FIELDS
    STATUS_ORDER = STATUS_ORDER
    ACTION_RULES = ACTION_RULES
    NEGATIVE_ACTIONS = ["撤回记录"]

    # ------------------------------------------------------------------ create
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing
        method = self._entry_method(entry)
        if method is None:
            entry["关联方法"] = ""
            entry["关联范围"] = format_scopes(parse_scopes(
                values.get("覆盖范围") or values.get("验证范围") or ""))
            entry["签收状态"] = "未签收"
            return entry, []
        entry["关联方法"] = method.get("方法编号")
        entry["关联方法ID"] = method.get("id")
        entry["关联范围"] = format_scopes(evidence_scopes(entry, method))
        entry["签收状态"] = "未签收"
        entry["关联方法"] = method.get("方法编号")
        entry["证据版本"] = evidence_version(entry) or self._default_version(method)
        sync_message = self.sync_after_evidence(method, "验证登记")
        entry["同步结论"] = sync_message
        return entry, []

    # ------------------------------------------------------------------ action
    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action in SIGN_ACTIONS:
            return self._sign(entry, remark)
        if action in REJECT_ACTIONS:
            return self._reject(entry, remark)
        if action in ("验证确认", "验证批准", "提交确认"):
            return self._confirm(entry, action, remark)

        if action == "撤回记录":
            result_entry, message = super()._run_action(entry_id, action, remark)
            if result_entry is not None:
                result_entry["签收状态"] = "已撤回"
                self._sync_linked(result_entry, "验证撤回")
            return result_entry, message

        return super()._run_action(entry_id, action, remark)

    def _sign(self, entry: dict[str, Any], remark: str | None) -> tuple[dict[str, Any], str]:
        method = self._entry_method(entry)
        if method is None:
            return entry, (
                f"验证 {entry.get('id')} 未关联可核验的检测方法，"
                "无法确定签收范围，不能同步到启用清单")
        scopes = evidence_scopes(entry, method)
        if not scopes:
            return entry, (
                f"验证 {entry.get('id')} 缺少明确覆盖范围，"
                f"不能签收；请补入 {method.get('方法编号')} 的适用范围后重试")
        invalid = [scope for scope in scopes if scope not in method_scopes(method)]
        if invalid:
            return entry, (
                f"验证 {entry.get('id')} 覆盖范围 {format_scopes(invalid)} "
                f"不属于 {method.get('方法编号')} 的适用范围"
                f"（{format_scopes(method_scopes(method))}），不能签收")
        problems = validation_problems(
            {**entry, "签收状态": "已签收"}, method)
        if problems:
            return entry, f"验证 {entry.get('id')} 不能签收：{'；'.join(problems)}"

        entry["status"] = "已确认"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["签收状态"] = "已签收"
        entry["签收时间"] = now_text()
        entry["签收人"] = self._actor(remark) or entry.get("负责人", "")
        entry["签收回执"] = f"SIGN-{method.get('方法编号')}-{entry.get('id')}-{format_scopes(scopes)}"
        entry["关联范围"] = format_scopes(scopes)
        entry["关联方法"] = method.get("方法编号")
        entry["关联方法ID"] = method.get("id")
        sync_message = self.sync_after_evidence(method, "证据签收")
        entry["同步结论"] = sync_message
        entry["启用同步时间"] = now_text()
        return entry, (
            f"验证 {entry.get('id')} 已签收（范围 {format_scopes(scopes)}，"
            f"{entry.get('证据版本') or '未标注版本'}）。{sync_message}")

    def _reject(self, entry: dict[str, Any], remark: str | None) -> tuple[dict[str, Any], str]:
        method = self._entry_method(entry)
        entry["status"] = "待确认"
        entry["pending"] = True
        entry["abnormal"] = True
        entry["签收状态"] = "驳回"
        entry["签收时间"] = ""
        entry["驳回原因"] = str(remark or "").strip() or "证据不符合要求"
        entry["驳回时间"] = now_text()
        if method is None:
            return entry, f"验证 {entry.get('id')} 已驳回，但未关联检测方法，未同步清单"
        sync_message = self.sync_after_evidence(method, "证据驳回")
        entry["同步结论"] = sync_message
        return entry, (
            f"验证 {entry.get('id')} 已驳回（{entry['驳回原因']}）。{sync_message}")

    def _confirm(
        self, entry: dict[str, Any], action: str, remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        """验证确认等同于签收证据：必须把范围写清楚，否则退回。"""
        if action == "提交确认":
            return super()._run_action(entry["id"], action, remark)
        return self._sign(entry, remark)

    # ------------------------------------------------------------------ sync
    def _sync_linked(self, entry: dict[str, Any], event: str) -> None:
        method = self._entry_method(entry)
        if method is None:
            entry["同步结论"] = "未关联检测方法，未同步"
            return
        entry["同步结论"] = self.sync_after_evidence(method, event)

    def sync_after_evidence(self, method: dict[str, Any], event: str = "证据变动") -> str:
        message = super().sync_after_evidence(method, event)
        # MethodService 覆盖了同步；通过服务注册表取到它，避免循环导入。
        from app.services import SERVICE_REGISTRY
        method_service = SERVICE_REGISTRY.get("method")
        if method_service is not None and method_service is not self:
            return method_service.sync_after_evidence(method, event)
        return message

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _entry_method(entry: dict[str, Any]) -> dict[str, Any] | None:
        method_id = entry.get("关联方法ID")
        if method_id:
            found = next((row for row in store.rows("method")
                          if row.get("id") == method_id), None)
            if found is not None:
                return found
        for field in ("关联方法", "关联方法编号", "方法编号"):
            code = str(entry.get(field) or "").strip()
            if code:
                found = method_by_code(code)
                if found is not None:
                    return found
        # 没有显式关联时，用“验证方法 M7 甲”里的方法编号兜底匹配。
        text = " ".join(str(entry.get(field) or "") for field in
                        ("验证方法", "验证参数", "附注"))
        for method in store.rows("method"):
            code = str(method.get("方法编号") or "").strip()
            if code and code in text:
                return method
        return None

    @staticmethod
    def _default_version(method: dict[str, Any]) -> str:
        for field in ("版本", "方法版本", "现行版本"):
            value = str(method.get(field) or "").strip()
            if value:
                return value
        return ""

    @staticmethod
    def _actor(remark: str | None) -> str:
        text = str(remark or "").strip()
        for prefix in ("签收人：", "签收人:", "签收："):
            if text.startswith(prefix):
                return text[len(prefix):].strip()
        return ""

    def extra_list_fields(self) -> tuple[str, ...]:
        return ("覆盖范围", "证据版本", "签收状态", "关联范围", "签收时间")

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        signed = [row for row in store.rows(self.MODULE) if is_signed(row)]
        snapshot["signed"] = len(signed)
        snapshot["scopes"] = [row.get("关联范围", "") for row in signed]
        return snapshot
