"""启用核验视图：逐范围结论、启用清单、委托回执。

这几个是只读视图，不改变状态；真正写回仍通过资源路由的动作接口，
所有跨模块写入由领域服务在同一事务里完成。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.services import service_for
from app.services.scope_support import (
    evaluate_method,
    method_by_code,
    parse_scopes,
)
from app.store import store

router = APIRouter(prefix="/api", tags=["启用核验"])


def _method_or_404(entry_id: int) -> dict[str, Any]:
    method = store.find("method", entry_id)
    if method is None:
        raise HTTPException(status_code=404, detail=f"检测方法 {entry_id} 不存在或已归档")
    return method


@router.get("/method/{entry_id}/enablement")
def method_enablement(entry_id: int) -> dict[str, Any]:
    """检测方法的启用清单与逐范围核验结论。"""
    method = _method_or_404(entry_id)
    service = service_for("method")
    if service is not None and hasattr(service, "enablement_view"):
        return service.enablement_view(method)
    application = next(
        (row for row in store.rows("enablement")
         if row.get("方法ID") == method.get("id")
         or (not row.get("方法ID")
             and str(row.get("方法编号")) == str(method.get("方法编号")))), None)
    results = evaluate_method(method)
    return {
        "方法编号": method.get("方法编号"),
        "适用范围": parse_scopes(method.get("适用范围")),
        "启用状态": method.get("启用状态") or "待补",
        "可受理范围": method.get("可受理范围", ""),
        "待补范围": method.get("待补范围", ""),
        "启用清单": method.get("启用清单", ""),
        "逐范围": results,
        "空态": not any(result["可受理"] for result in results),
        "启用单": application,
        "启用单号": method.get("启用单号", ""),
    }


@router.get("/method/by-code/{code}/enablement")
def method_enablement_by_code(code: str) -> dict[str, Any]:
    method = method_by_code(code)
    if method is None:
        raise HTTPException(status_code=404, detail=f"检测方法 {code} 未登记")
    return method_enablement(int(method.get("id")))


@router.get("/enablement/{entry_id}/summary")
def enablement_summary(entry_id: int) -> dict[str, Any]:
    """启用单的当前结论、初次缺项和历次证据。"""
    application = store.find("enablement", entry_id)
    if application is None:
        raise HTTPException(status_code=404, detail=f"启用单 {entry_id} 不存在或已归档")
    method = next(
        (row for row in store.rows("method")
         if row.get("id") == application.get("方法ID")
         or str(row.get("方法编号")) == str(application.get("方法编号"))), None)
    return {
        "启用单": application,
        "检测方法": method,
        "逐范围": evaluate_method(method) if method else [],
        "初次缺项": application.get("初次缺项", ""),
        "本次缺项": application.get("本次缺项", ""),
        "本次证据": application.get("本次证据", ""),
        "证据记录": application.get("证据记录", []),
        "尝试记录": application.get("尝试记录", []),
        "回执": application.get("回执", {}),
    }


@router.get("/commission/{entry_id}/receipt")
def commission_receipt(entry_id: int) -> dict[str, Any]:
    """班组回执：这笔委托实际可以办理的范围。"""
    commission = store.find("commission", entry_id)
    if commission is None:
        raise HTTPException(status_code=404, detail=f"班组委托 {entry_id} 不存在或已归档")
    return {
        "委托": commission,
        "回执": commission.get("回执", {}),
        "回执号": commission.get("回执号", ""),
        "受理结果": commission.get("受理结果", "未核验"),
        "可受理范围": commission.get("可受理范围", ""),
        "待补范围": commission.get("待补范围", ""),
        "待补原因": commission.get("待补原因", ""),
        "重试记录": commission.get("重试记录", []),
        "重判记录": commission.get("重判记录", []),
    }


@router.get("/commission/by-no/{no}/receipt")
def commission_receipt_by_no(no: str) -> dict[str, Any]:
    commission = next(
        (row for row in store.rows("commission")
         if str(row.get("委托单号", "")).strip() == no.strip()), None)
    if commission is None:
        raise HTTPException(status_code=404, detail=f"班组委托 {no} 不存在或已归档")
    return commission_receipt(int(commission.get("id")))
