"""启用单领域服务：负责人可说明哪一项方法条件尚无验证结果。

启用单本身只读展示，核验和写回由检测方法与方法验证在同一个事务里完成；
这里提供列表查询和“继续办理/恢复原申请”入口，保证中断后仍对着原单据。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.scope_support import (
    apply_enablement,
    format_scopes,
    method_by_code,
    now_text,
    parse_scope_remark,
)
from app.store import store

LIST_FIELDS = ["启用单号", "方法编号", "申请范围", "启用状态", "待补范围",
               "可受理范围", "启用清单", "负责人", "附注"]
REQUIRED_FIELDS = ["启用单号", "方法编号"]
STATUS_ORDER = ["待补", "启用中", "已启用", "已暂停"]
ACTION_RULES = {"继续办理": "待补", "恢复申请": "待补", "启用核验": "待补",
                "重新核验": "待补", "暂停启用": "已暂停"}
ACTIONS_THAT_RECHECK = {"继续办理", "恢复申请", "恢复启用", "恢复办理",
                        "启用核验", "重新核验", "核验启用"}


class EnablementService(BaseModuleService):
    MODULE = "enablement"
    ENTITY = "启用单"
    OPERATION_TERM = "启用核验"
    ACTION_HOLD = None
    MUTATES_MODULES = ("enablement", "method", "commission", "validation")
    LIST_FIELDS = LIST_FIELDS
    REQUIRED_FIELDS = REQUIRED_FIELDS
    STATUS_ORDER = STATUS_ORDER
    ACTION_RULES = ACTION_RULES

    def _run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None, f"{self.ENTITY} {entry_id} 不存在或已归档"

        if action == "暂停启用":
            entry["status"] = "已暂停"
            entry["启用状态"] = "已暂停"
            entry["pending"] = True
            entry["暂停原因"] = str(remark or "").strip() or "负责人暂停启用"
            entry.setdefault("尝试记录", []).append({
                "序号": len(entry.get("尝试记录", [])) + 1,
                "时间": now_text(),
                "动作": "暂停启用",
                "待补范围": entry.get("待补范围", ""),
                "可受理范围": entry.get("可受理范围", ""),
                "缺项原因": entry["暂停原因"],
                "可用证据": [],
                "未能使用资料": [],
                "结论": "启用中断，可按原启用单恢复申请",
            })
            entry["最近结果"] = "启用中断，可按原启用单恢复申请"
            return entry, "启用单已暂停，恢复时按原启用单继续"

        if action in ACTIONS_THAT_RECHECK:
            method = method_by_code(str(entry.get("方法编号") or ""))
            if method is None:
                return entry, f"启用单 {entry.get('启用单号')} 关联的检测方法不存在"
            if action in ("恢复申请", "恢复启用", "恢复办理"):
                entry["status"] = "待补"
                entry["启用状态"] = "待补"
                entry["pending"] = True
                entry["恢复时间"] = now_text()
            requested_scopes = parse_scope_remark(remark)
            requested = format_scopes(requested_scopes) if requested_scopes else None
            _, results, message = apply_enablement(
                method, action, application_no=entry.get("启用单号"),
                requested_scopes=requested,
            )
            # apply_enablement 找到的是同号启用单，确保返回的就是这一张。
            entry["最近结果"] = message
            if entry.get("启用状态") == "已启用":
                return entry, f"启用单 {entry.get('启用单号')} 已启用。{message}"
            return entry, (
                f"启用单 {entry.get('启用单号')} 继续办理：{message}。"
                f"待补范围：{entry.get('待补范围') or '无'}；"
                f"可受理范围：{entry.get('可受理范围') or '无'}；"
                f"回执：{entry.get('回执号') or '无'}")

        result_entry, message = super()._run_action(entry_id, action, remark)
        return result_entry, message

    def extra_list_fields(self) -> tuple[str, ...]:
        return ("申请范围", "启用状态", "待补范围", "可受理范围", "启用清单")

    def domain_snapshot(self) -> dict[str, Any]:
        snapshot = super().domain_snapshot()
        snapshot["applications"] = [
            {"启用单号": row.get("启用单号"),
             "方法编号": row.get("方法编号"),
             "启用状态": row.get("启用状态"),
             "待补范围": row.get("待补范围"),
             "可受理范围": row.get("可受理范围")}
            for row in store.rows(self.MODULE)
        ]
        return snapshot
