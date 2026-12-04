#检测方法启用判定与班组委托
"""验证逐范围启用、证据签收同步和班组回执隔离。

覆盖任务里的两段场景：
1. 提交缺少有效材料的 M7，核对空态；补入旧版/错误范围仍不能受理乙，
   只签收甲后甲可受理、乙待补，签收乙后恢复启用且历史可查。
2. 启用与证据同时提交、证据迟到、书面交接重试，都不能把甲的依据算到乙。
"""
import importlib
import os
import tempfile
import threading

import pytest


@pytest.fixture()
def domain(monkeypatch):
    """每个用例独立数据库，并重新装载领域服务和注册表。"""
    db = tempfile.mktemp(suffix=".sqlite3")
    monkeypatch.setenv("WORKBENCH_DB", db)
    import app.store as store_module
    import app.services as services_module
    import app.services.base as base_module
    import app.services.scope_support as scope_module
    import app.services.method as method_module
    import app.services.validation as validation_module
    import app.services.enablement as enablement_module
    import app.services.commission as commission_module

    modules = [scope_module, base_module, method_module, validation_module,
               enablement_module, commission_module, services_module, store_module]
    for module in reversed(modules):
        importlib.reload(module)
    services_module = importlib.reload(services_module)
    store_module = importlib.reload(store_module)
    yield services_module.SERVICES
    try:
        os.unlink(db)
    except FileNotFoundError:
        pass


def _method(services, code="M7", scopes="甲、乙", version="V2"):
    service = services["method"]
    entry, missing = service.create_entry({
        "方法编号": code, "方法来源": "内部", "适用范围": scopes,
        "负责人": "负责人", "版本": version,
    })
    assert entry is not None and not missing
    return entry


def _validation(services, name, scope, version="V2", conclusion="合格",
                parameter="回收率"):
    service = services["validation"]
    values = {
        "验证方法": name, "验证参数": parameter, "回收率值": "99%",
        "验证结论": conclusion, "证据版本": version, "负责人": "验证组",
    }
    if scope:
        values["覆盖范围"] = scope
    entry, missing = service.create_entry(values)
    assert entry is not None and not missing
    return entry


def _application(services, method, no):
    for row in services["enablement"].list_entries(size=200)[0]:
        if row.get("启用单号") == no and row.get("方法ID") == method.get("id"):
            return row
    raise AssertionError(f"启用单 {no} 未找到")


class TestEnablement:
    def test_missing_evidence_has_empty_state_and_scoped_gap(self, domain):
        method = _method(domain)
        assert method["启用状态"] == "待补"
        assert method["可受理范围"] == ""
        assert method["待补范围"] == "甲、乙"
        assert "甲：待补" in method["启用清单"]
        assert "乙：待补" in method["启用清单"]

        application = _application(domain, method, "EN-M7")
        assert application["status"] == "待补"
        assert "甲" in application["初次缺项"]
        assert "乙" in application["初次缺项"]

        results = domain["method"].enablement_view(method)["逐范围"]
        assert [item["范围"] for item in results] == ["甲", "乙"]
        assert all(item["可受理"] is False for item in results)

    def test_old_wrong_scope_cannot_accept_other_scope(self, domain):
        method = _method(domain)
        old = _validation(domain, "M7 丙", "丙", version="V0")
        entry, message = domain["validation"].run_action(old["id"], "签收证据")
        assert entry is not None
        assert "不属于 M7 的适用范围" in message or "不能签收" in message

        commission = domain["commission"]
        row, _ = commission.create_entry({
            "委托单号": "C-B", "方法编号": "M7", "适用范围内": "乙",
            "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        entry, message = commission.run_action(row["id"], "提交委托")
        assert entry["受理结果"] == "不能受理"
        assert entry["status"] == "待采纳"
        assert "乙" in entry["待补范围"]
        assert "丙" in message and "不属于" in message

    def test_sign_only_scope_a_then_b(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        entry, message = domain["validation"].run_action(a["id"], "签收证据")
        assert entry["签收状态"] == "已签收"
        assert "可受理范围：甲" in message
        assert "待补范围：乙" in message

        entry, message = domain["method"].run_action(method["id"], "继续办理")
        assert entry["启用状态"] == "启用中"
        assert entry["可受理范围"] == "甲"
        assert entry["待补范围"] == "乙"
        assert "乙" in entry["启用清单"]

        # 甲委托可受理，乙委托仍被点名拒绝。
        commission = domain["commission"]
        row_a, _ = commission.create_entry({
            "委托单号": "C-A", "方法编号": "M7", "适用范围内": "甲",
            "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        entry, message_a = commission.run_action(row_a["id"], "提交委托")
        assert entry["受理结果"] == "可以受理"
        assert entry["回执"]["可受理"] is True
        assert "乙" in entry["回执"]["待补范围"]

        row_b, _ = commission.create_entry({
            "委托单号": "C-B", "方法编号": "M7", "适用范围内": "乙",
            "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        entry, message_b = commission.run_action(row_b["id"], "提交委托")
        assert entry["受理结果"] == "不能受理"
        assert "乙" in message_b and "待补" in message_b

        b = _validation(domain, "M7 乙", "乙")
        entry, message = domain["validation"].run_action(b["id"], "签收证据")
        assert "可受理范围：甲、乙" in message
        entry, message = domain["method"].run_action(method["id"], "继续办理")
        assert entry["启用状态"] == "已启用"
        assert entry["可受理范围"] == "甲、乙"

    def test_first_gap_and_then_evidence_both_visible(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        domain["validation"].run_action(a["id"], "签收证据")
        domain["method"].run_action(method["id"], "继续办理")
        b = _validation(domain, "M7 乙", "乙")
        domain["validation"].run_action(b["id"], "签收证据")
        domain["method"].run_action(method["id"], "继续办理")

        application = _application(domain, method, "EN-M7")
        assert "甲" in application["初次缺项"] and "乙" in application["初次缺项"]
        assert "验证 #" in application["本次证据"] or "甲 ←" in application["本次证据"]
        evidence = {item["验证ID"] for item in application["证据记录"]}
        assert a["id"] in evidence and b["id"] in evidence
        assert application["status"] == "已启用"
        assert application["可受理范围"] == "甲、乙"

    def test_confirm_blocked_until_all_scopes_valid(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        domain["validation"].run_action(a["id"], "签收证据")
        entry, message = domain["method"].run_action(method["id"], "方法确认")
        assert entry["status"] == "待确认"
        assert "乙" in message and "不能确认" in message

        b = _validation(domain, "M7 乙", "乙")
        domain["validation"].run_action(b["id"], "签收证据")
        entry, message = domain["method"].run_action(method["id"], "方法确认")
        assert entry["status"] == "已确认"

    def test_withdraw_and_resume_original_application(self, domain):
        method = _method(domain)
        application = _application(domain, method, "EN-M7")
        domain["method"].run_action(method["id"], "撤回记录")
        assert _application(domain, method, "EN-M7")["status"] == "已暂停"

        entry, message = domain["enablement"].run_action(application["id"], "恢复申请")
        assert message
        assert entry["启用单号"] == "EN-M7"
        assert entry["初次缺项"]

        a = _validation(domain, "M7 甲", "甲")
        domain["validation"].run_action(a["id"], "签收证据")
        domain["method"].run_action(method["id"], "继续办理")
        application = _application(domain, method, "EN-M7")
        assert application["启用状态"] == "启用中"
        assert application["可受理范围"] == "甲"
        actions = [item["动作"] for item in application["尝试记录"]]
        assert "撤回记录" in actions and "恢复申请" in actions

    def test_enablement_and_evidence_together_do_not_overaccept(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        b = _validation(domain, "M7 乙", "乙")
        domain["commission"]
        # 同时提交：只签收甲，乙的证据迟到。
        domain["validation"].run_action(a["id"], "签收证据")

        domain["method"].run_action(method["id"], "继续办理")
        method_now = domain["method"].get_entry(method["id"])
        assert method_now["可受理范围"] == "甲"
        assert method_now["待补范围"] == "乙"

        row_b, _ = domain["commission"].create_entry({
            "委托单号": "C-B", "方法编号": "M7", "适用范围内": "乙",
            "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        entry, _ = domain["commission"].run_action(row_b["id"], "提交委托")
        assert entry["受理结果"] == "不能受理"

        domain["validation"].run_action(b["id"], "签收证据")
        method_now = domain["method"].get_entry(method["id"])
        assert method_now["可受理范围"] == "甲、乙"
        row_b = domain["commission"].get_entry(row_b["id"])
        assert row_b["status"] == "待采纳"
        assert row_b["重判结果"] == "可以受理"

    def test_scope_from_validation_parameter_is_recognized(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7", "", parameter="甲、回收率")
        assert a["关联范围"] == "甲"
        entry, message = domain["validation"].run_action(a["id"], "签收证据")
        assert entry["签收状态"] == "已签收"
        assert "可受理范围：甲" in message
        assert "待补范围：乙" in message

    def test_parameter_name_is_not_mistaken_for_scope(self, domain):
        method = _method(domain)
        row = _validation(domain, "M7", "", parameter="回收率")
        assert row["关联范围"] == ""
        entry, message = domain["validation"].run_action(row["id"], "签收证据")
        assert entry["签收状态"] == "未签收"
        assert "缺少明确覆盖范围" in message

    def test_old_version_evidence_is_named(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲", version="V1")
        entry, message = domain["validation"].run_action(a["id"], "签收证据")
        assert entry["签收状态"] == "未签收"
        assert "不能签收" in message and "V1" in message
        results = domain["method"].enablement_view(method)["逐范围"]
        assert results[0]["可受理"] is False
        assert any("V1" in item["原因"] for item in results[0]["未能使用资料"])

    def test_marked_old_evidence_is_rejected_as_expired(self, domain):
        method = _method(domain)
        old = _validation(domain, "M7 甲", "甲", version="V0旧版")
        entry, message = domain["validation"].run_action(old["id"], "签收证据")
        assert entry["签收状态"] == "未签收"
        assert "已过期" in message
        assert domain["method"].get_entry(method["id"])["可受理范围"] == ""


class TestChangeAndReturn:
    def test_change_scope_rejudges_pending_commission(self, domain):
        method = _method(domain)
        row, _ = domain["commission"].create_entry({
            "委托单号": "C-A", "方法编号": "M7", "适用范围内": "甲",
            "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        domain["commission"].run_action(row["id"], "提交委托")
        entry, message = domain["method"].run_action(
            method["id"], "变更范围", remark="范围：丙")
        assert entry["适用范围"] == "丙"
        assert "可受理范围：无" in message or "待补范围：丙" in message
        commission = domain["commission"].get_entry(row["id"])
        assert commission["status"] == "待采纳"
        assert commission["重判结果"] == "不能受理"
        assert "甲 不属于 M7 的适用范围" in commission["重判记录"][-1]["说明"]

    def test_scope_request_must_belong_to_method(self, domain):
        method = _method(domain)
        entry, message = domain["method"].run_action(
            method["id"], "继续办理", remark="范围：丙")
        assert "不属于检测方法 M7 的适用范围" in message
        assert entry["可受理范围"] == ""

    def test_revoked_evidence_drops_scope_acceptance(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        domain["validation"].run_action(a["id"], "签收证据")
        assert domain["method"].get_entry(method["id"])["可受理范围"] == "甲"
        entry, message = domain["validation"].run_action(
            a["id"], "驳回证据", remark="谱图与委托不符")
        assert "可受理范围：无" in message or "待补范围：甲、乙" in message
        assert domain["method"].get_entry(method["id"])["可受理范围"] == ""
        assert entry["签收状态"] == "驳回"

    def test_application_retains_first_gap_after_resume(self, domain):
        method = _method(domain)
        application = _application(domain, method, "EN-M7")
        first_gap = application["初次缺项"]
        domain["method"].run_action(method["id"], "撤回记录")
        application = _application(domain, method, "EN-M7")
        assert application["status"] == "已暂停"
        domain["enablement"].run_action(application["id"], "继续办理")
        application = _application(domain, method, "EN-M7")
        assert application["初次缺项"] == first_gap
        assert application["退回记录"]
        assert any(item["动作"] == "继续办理" for item in application["尝试记录"])


class TestCommissionHandoff:
    def test_retry_same_request_returns_original_receipt(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        domain["validation"].run_action(a["id"], "签收证据")
        domain["method"].run_action(method["id"], "继续办理")

        commission = domain["commission"]
        row, _ = commission.create_entry({
            "委托单号": "C-A", "请求号": "REQ-1", "方法编号": "M7",
            "适用范围内": "甲", "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        entry, _ = commission.run_action(row["id"], "提交委托")
        receipt = entry["回执号"]
        assert entry["受理结果"] == "可以受理"

        retry, missing = commission.create_entry({
            "委托单号": "C-A-retry", "请求号": "REQ-1", "方法编号": "M7",
            "适用范围内": "甲", "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        assert retry["id"] == row["id"]
        assert retry["回执号"] == receipt
        assert retry["重试记录"]

        # 同一请求号换到乙：新委托，不能把甲的依据算到乙。
        other, missing = commission.create_entry({
            "委托单号": "C-B", "请求号": "REQ-1", "方法编号": "M7",
            "适用范围内": "乙", "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        assert other["id"] != row["id"]
        entry, message = commission.run_action(other["id"], "提交委托")
        assert entry["受理结果"] == "不能受理"
        assert "甲" in message and "乙" in message

    def test_commission_requires_single_scope(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        domain["validation"].run_action(a["id"], "签收证据")
        domain["method"].run_action(method["id"], "继续办理")

        row, _ = domain["commission"].create_entry({
            "委托单号": "C-AB", "方法编号": "M7", "适用范围内": "甲、乙",
            "样本数量": "1", "班组": "班组", "负责人": "班组",
        })
        entry, message = domain["commission"].run_action(row["id"], "提交委托")
        assert entry["受理结果"] == "不能受理"
        assert "单一范围" in message
        assert entry["可受理范围"] == "甲"

    def test_concurrent_enable_and_sign_keep_scope_isolation(self, domain):
        method = _method(domain)
        a = _validation(domain, "M7 甲", "甲")
        b = _validation(domain, "M7 乙", "乙")
        errors = []

        def enable():
            try:
                domain["method"].run_action(method["id"], "继续办理")
            except Exception as exc:  # pragma: no cover - 失败信息用于断言
                errors.append(repr(exc))

        def sign_a():
            try:
                domain["validation"].run_action(a["id"], "签收证据")
            except Exception as exc:  # pragma: no cover
                errors.append(repr(exc))

        threads = [threading.Thread(target=enable), threading.Thread(target=sign_a)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        assert not errors

        method_now = domain["method"].get_entry(method["id"])
        assert method_now["可受理范围"] == "甲"
        assert method_now["待补范围"] == "乙"
        assert b["签收状态"] != "已签收"
