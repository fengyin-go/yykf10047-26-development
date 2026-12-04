"""检测方法领域服务：逐范围启用判定，缺有效验证时退回并点名缺项。

原有状态（草稿/待确认/已确认/已撤回）保留，新增独立的“启用状态”
（待补/启用中/已启用）。方法确认前必须先有启用判定，且不能在没有
有效验证依据时静默通过：

* 负责人点“继续办理”时，沿用同一张启用单，不新建申请，不丢初次缺项；
* 逐范围核验 M7 的甲、乙；只签收甲时，乙必须明确列出待补原因；
* 缺少有效验证时，指出未能使用的范围或资料（旧版、范围不符、未签收）；
* 签收证据后同步检测方法启用清单，并重判待采纳的班组委托。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.scope_support import (
    apply_enablement,
    checklist_text,
    evaluate_method,
    format_scopes,
    method_by_code,
    method_scopes,
    now_text,
    parse_scope_remark,
    sync_after_evidence_change,
)
from app.store import store

LIST_FIELDS = ["方法编号", "方法来源", "适用范围", "检出限值", "负责人",
               "启用状态", "可受理范围", "待补范围", "启用清单", "附注"]
REQUIRED_FIELDS = ["方法编号", "方法来源", "适用范围"]
STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
ACTION_RULES = {"方法确认": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
ENABLE_STATUSES = ["待补", "启用中", "已启用"]

# 启用判定相关动作；这些动作不改主状态，只产生启用结论与回执。
ENABLE_ACTIONS = {"登记启用", "继续办理", "恢复启用", "恢复办理", "恢复申请",
                  "启用核验", "启用判定", "重新核验", "核验启用", "补齐启用"}
CHANGE_ACTIONS = {"变更范围", "变更适用范围", "调整范围", "变更版本"}


class MethodService(BaseModuleService):
    MODULE = "method"
    ENTITY = "检测方法"
    OPERATION_TERM = "方法确认"
    ACTION_HOLD = None
    MUTATES_MODULES = ("method", "enablement", "commission", "validation")
    LIST_FIELDS = LIST_FIELDS
    REQUIRED_FIELDS = REQUIRED_FIELDS
    STATUS_ORDER = STATUS_ORDER
    ACTION_RULES = ACTION_RULES
    NEGATIVE_ACTIONS = ["撤回记录"]

    def after_write(self):
        pass

    def supports_scope(self, method: dict[str, Any], scope: str) -> tuple[bool, str]:
        return True, "按检测方法的适用范围逐项核验"

    def method_for_code(self, code: str) -> dict[str, Any] | None:
        return method_by_code(code)

    def sync_after_evidence(self, method: dict[str, Any], event: str = "证据变动") -> str:
        _, _, message = sync_after_evidence_change(method, event)
        return message

    # ------------------------------------------------------------------ create
    def _create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super()._create_entry(values)
        if entry is None:
            return entry, missing

        actor = str(values.get("负责人") or "").strip() or None
        requested = str(values.get("申请范围") or entry.get("申请范围") or "").strip()
        # 登记检测方法即登记启用申请：即使材料不齐，也要留下待补空态和缺项。
        application, results, message = self._apply(
            entry,
            "登记启用",
            actor=actor,
            requested_scopes=requested or None,
        )
        entry["启用单号"] = application.get("启用单号") if application else ""
        entry["启用状态"] = entry.get("启用状态") or "待补"
        entry["登记结论"] = message
        return entry, []

    # ------------------------------------------------------------------ action
    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action in ENABLE_ACTIONS:
            return self._enablement_action(entry, action, remark)

        if action in CHANGE_ACTIONS:
            return self._change_scope_or_version(entry, action, remark)

        if action == "方法确认":
            # 状态流转之外，先做一次当前证据核验；只要还有范围缺有效验证，
            # 不把方法推进到“已确认”，而是退回启用单并点名缺项。
            application, results, message = self._apply(
                entry, "方法确认前核验", remark=remark)
            missing = [result for result in results if not result["可受理"]]
            if not results:
                return entry, f"{message}；缺少适用范围，无法确认"
            if missing:
                entry["status"] = "待确认"
                entry["pending"] = True
                entry["abnormal"] = False
                scope_text = format_scopes(result["范围"] for result in missing)
                return entry, f"{message}；不能确认：{scope_text} 缺少有效验证"
            return super()._run_action(entry_id, action, remark)

        if action == "撤回记录":
            result_entry, message = super()._run_action(entry_id, action, remark)
            if result_entry is not None:
                result_entry["启用状态"] = "已撤回"
                result_entry["待补范围"] = format_scopes(method_scopes(result_entry))
                result_entry["启用清单"] = "检测方法已撤回，启用单暂停"
                if result_entry.get("启用单号"):
                    for app in store.rows("enablement"):
                        if app.get("启用单号") == result_entry["启用单号"]:
                            app["status"] = "已暂停"
                            app["启用状态"] = "已暂停"
                            app["pending"] = True
                            app.setdefault("尝试记录", []).append(
                                {"序号": len(app.get("尝试记录", [])) + 1,
                                 "时间": now_text(), "动作": "撤回记录",
                                 "待补范围": app.get("待补范围", ""),
                                 "可受理范围": app.get("可受理范围", ""),
                                 "缺项原因": "检测方法已撤回，启用暂停",
                                 "可用证据": [], "未能使用资料": [],
                                 "结论": "启用中断，恢复时按原启用单继续"})
                            app["最近结果"] = "检测方法已撤回，启用暂停"
            return result_entry, message

        result_entry, message = super()._run_action(entry_id, action, remark)
        if result_entry is None:
            return result_entry, message
        # 提交确认等其他动作也同步启用清单，避免清单停留在旧证据。
        application, results, sync_message = self._apply(
            result_entry, f"{action}后同步", remark=remark, create_application=False)
        result_entry["最近结论"] = sync_message
        return result_entry, message

    def _change_scope_or_version(
        self, entry: dict[str, Any], action: str, remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        text = str(remark or "").strip()
        if not text:
            return entry, f"{action}需要在备注里写明新值，例如“范围：甲、乙”或“版本：V3”"
        if action == "变更版本":
            value = text
            for prefix in ("版本：", "版本:", "证据版本：", "证据版本:"):
                if value.startswith(prefix):
                    value = value[len(prefix):].strip()
            if not value:
                return entry, "变更版本缺少新版本"
            old = entry.get("版本") or entry.get("方法版本") or ""
            entry["版本"] = value
            event = f"变更版本（{old or '未标注'}→{value}）"
        else:
            value = text
            for prefix in ("范围：", "范围:", "申请范围：", "申请范围:"):
                if value.startswith(prefix):
                    value = value[len(prefix):].strip()
            from app.services.scope_support import parse_scopes
            scopes = parse_scopes(value)
            if not scopes:
                return entry, f"变更范围缺少新范围：{value}"
            old = str(entry.get("适用范围") or "")
            entry["适用范围"] = "、".join(scopes)
            event = f"变更范围（{old or '空'}→{'、'.join(scopes)}）"

        application, results, message = self._apply(entry, event, remark=None)
        # 变更后按新范围重判所有“待采纳”的委托。
        from app.services.scope_support import rejudge_pending_commissions
        rejudge_pending_commissions(event)
        entry["最近结论"] = message
        return entry, message

    def _enablement_action(
        self, entry: dict[str, Any], action: str, remark: str | None
    ) -> tuple[dict[str, Any] | None, str]:
        requested_scope = self._remark_scope(remark)
        results = evaluate_method(entry)
        if requested_scope:
            invalid = [scope for scope in requested_scope
                       if scope not in method_scopes(entry)]
            if invalid:
                return entry, (
                    f"申请范围 {format_scopes(invalid)} 不属于检测方法 "
                    f"{entry.get('方法编号')} 的适用范围（{format_scopes(method_scopes(entry))}），"
                    f"不能登记为启用范围")

        application, results, message = apply_enablement(
            entry,
            action,
            actor=remark if action == "登记启用" else None,
            requested_scopes=format_scopes(requested_scope) if requested_scope else None,
        )
        entry["启用单号"] = application.get("启用单号") if application else ""
        entry["最近结论"] = message
        header = (
            f"启用单 {application.get('启用单号')} 继续办理" if action == "继续办理"
            else f"启用判定（{action}）"
        ) if application else action
        if application and application.get("启用状态") == "已启用":
            return entry, f"{header}：全部范围已启用。{message}"
        if application:
            receipt = application.get("回执号") or ""
            return entry, (
                f"{header}：{message}。回执 {receipt}，"
                f"可受理范围：{application.get('可受理范围') or '无'}；"
                f"待补范围：{application.get('待补范围') or '无'}"
            )
        return entry, message

    def _apply(
        self,
        method: dict[str, Any],
        event: str,
        *,
        actor: str | None = None,
        requested_scopes: str | None = None,
        remark: str | None = None,
        create_application: bool = True,
    ):
        application, results, message = apply_enablement(
            method, event, actor=actor, requested_scopes=requested_scopes,
            create_application=create_application)
        if application:
            method["启用单号"] = application.get("启用单号", "")
        return application, results, message

    @staticmethod
    def _remark_scope(remark: str | None) -> list[str]:
        """备注里写“范围：甲”或“甲、乙”时，作为本次申请范围。"""
        return parse_scope_remark(remark)

    # ------------------------------------------------------------------ views
    def list_entries(self, **kwargs):
        items, total = super().list_entries(**kwargs)
        # 只有列表页需要即时核验的展示列；page/size 等分页参数沿用父类。
        # 旧样例数据没有启用字段时，列表也按当前证据即时核验，避免显示空值。
        for item in items:
            if not item.get("启用状态"):
                results = evaluate_method(item)
                item["启用状态"] = (
                    "已启用" if results and all(r["可受理"] for r in results)
                    else "启用中" if any(r["可受理"] for r in results)
                    else "待补")
                item["可受理范围"] = format_scopes(
                    r["范围"] for r in results if r["可受理"])
                item["待补范围"] = format_scopes(
                    r["范围"] for r in results if not r["可受理"])
                item["启用清单"] = checklist_text(results)
        return items, total

    def detail_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        """检测方法详情附带逐范围核验和启用单，方便负责人说明缺哪一项。"""
        return {**entry, "启用核验": self.enablement_view(entry)}

    def extra_list_fields(self) -> tuple[str, ...]:
        return ("启用状态", "可受理范围", "待补范围", "启用清单")

    def enablement_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        results = evaluate_method(entry)
        application = next(
            (row for row in store.rows("enablement")
             if row.get("方法ID") == entry.get("id")
             or (not row.get("方法ID")
                 and str(row.get("方法编号")) == str(entry.get("方法编号")))), None)
        return {
            "方法编号": entry.get("方法编号"),
            "适用范围": method_scopes(entry),
            "启用状态": entry.get("启用状态") or "待补",
            "可受理范围": entry.get("可受理范围", ""),
            "待补范围": entry.get("待补范围", ""),
            "启用清单": entry.get("启用清单", ""),
            "逐范围": results,
            "空态": not any(result["可受理"] for result in results),
            "启用单": application,
        }
