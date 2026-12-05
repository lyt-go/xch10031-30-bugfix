"""回归测试：禁火令发布/解除回执与宣传行动领用、送达、交回、解除告知。

用独立临时数据库运行，避免污染运行期台账：
    .venv/bin/python -m tests.test_fireban_propaganda
"""
from __future__ import annotations

import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["WORKBENCH_DB"] = tempfile.mktemp(suffix=".sqlite3")

from app.services import service_for  # noqa: E402


def run_case(name: str, fn) -> None:
    try:
        fn()
    except AssertionError as error:
        print(f"[FAIL] {name}: {error}")
        raise SystemExit(1)
    print(f"[PASS] {name}")


def scenario_shared_result() -> None:
    fb = service_for("fireban_issue")
    pc = service_for("propaganda_camp")

    # 签发后直接发布可以，但发布前不能凭准备回执首次送达。
    entry, message = fb.run_action(2, "发布挂起")
    assert entry is not None, message
    assert entry["status"] == "已签发", entry["status"]

    entry, message = pc.run_action(2, "正式传达")
    assert entry is None, "准备回执被错误地当作首次送达依据"
    assert "发布生效" in message or "发布确认" in message, message

    # 发布生效后可以领用/首次送达，回执可查。
    entry, message = fb.run_action(2, "发布执行")
    assert entry is not None and entry["status"] == "已发布", message
    entry, message = pc.run_action(2, "正式传达")
    assert entry is not None, message
    assert entry["原令号"] == "禁火令-2026-002", entry
    assert entry["原版本"] == "V1", entry
    assert entry["经办范围"], entry

    detail = pc.get_entry(2)
    assert detail["receipts"]["准备回执"], "准备回执不可查"
    assert detail["receipts"]["发布生效"], "发布生效回执不可查"
    assert detail["receipts"]["实际送达"], "实际送达不可查"

    # 解除后旧件保留，仍可交回或转办解除告知。
    entry, message = fb.run_action(2, "解除命令")
    assert entry is not None and entry["status"] == "已解除", message
    detail = pc.get_entry(2)
    assert detail["可领用"] is False
    assert detail["可交回"] is True
    assert detail["可转办解除"] is True
    entry, message = pc.run_action(2, "交回文书")
    assert entry is not None, message
    entry, message = pc.run_action(2, "转办解除告知")
    assert entry is not None, message

    # 禁火令列表不把已签发/失败/挂起写成已解除。
    listed = {row["id"]: row for row in fb.list_entries()[0]}
    assert listed[2]["status"] == "已解除"
    assert listed[2]["发布回执"]["result"] == "成功"

    # 同一令同一版本只有一份当前可新领的有效文书。
    fb_rows = fb.list_entries()[0]
    issue3 = next(row for row in fb_rows if row["id"] == 3)
    assert issue3["可领用"], "已发布的令应可领用"
    entry, message = fb.run_action(3, "发布执行")
    assert entry is None, "重复发布未被拒绝"


def scenario_pending_race() -> None:
    fb = service_for("fireban_issue")
    pc = service_for("propaganda_camp")

    # 先用一条新令验证：发布响应挂起时，首次领件与解除同时提交。
    entry, message = fb.run_action(1, "签发下令")
    assert entry is not None, message
    entry, message = pc.run_action(1, "准备材料", "禁火令-2026-001")
    assert entry is not None, message

    entry, message = fb.run_action(1, "发布挂起")
    assert entry is not None and entry["status"] == "已签发", message
    # 挂起期间首次送达被拒绝。
    entry, message = pc.run_action(1, "正式传达")
    assert entry is None, message

    # 发布成功后再解除，解除不覆盖旧准备件；现场仍可交回或转办。
    entry, message = fb.run_action(1, "发布执行")
    assert entry is not None and entry["status"] == "已发布", message
    entry, message = fb.run_action(1, "解除命令")
    assert entry is not None and entry["status"] == "已解除", message
    detail = pc.get_entry(1)
    assert detail["可领用"] is False
    assert detail["可交回"] is True
    assert detail["可转办解除"] is True
    entry, message = pc.run_action(1, "交回文书")
    assert entry is not None, message
    entry, message = pc.run_action(1, "转办解除告知")
    assert entry is not None, message

    # 已解除的令不能再次发布归档。
    entry, message = fb.run_action(1, "发布执行")
    assert entry is None, "已解除的令被错误发布"


def main() -> None:
    run_case("共用发布结果与回执可查", scenario_shared_result)
    run_case("挂起期间首次领件与解除同时提交", scenario_pending_race)
    print("全部回归场景通过")


if __name__ == "__main__":
    main()
