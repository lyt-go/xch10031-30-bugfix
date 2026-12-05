"""宣传行动领域服务：宣传人员领取禁火令文书、现场传达、交回与解除告知。

宣传行动不自行判断禁火令是否已发布，只读取禁火令模块的发布回执：
- 领取/首次正式传达必须看到「发布生效」回执，准备回执不能作为首次送达凭据。
- 每张传达文书保留原令号、版本和经办范围；解除只停止可新领，不覆盖旧件。
- 解除后同一村组仍保留经办人，可以交回旧文书或转办解除告知。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.services.fireban_issue import (
    CAMPAIGN_MODULE,
    DELIVERY_MODULE,
    PUBLISH_ACTION,
    RELEASE_ACTION,
)
from app.store import store

PREPARE_ACTION = "准备材料"
DELIVER_ACTION = "正式传达"
HANDOVER_ACTION = "交回文书"
RELEASE_NOTICE_ACTION = "转办解除告知"
RELEASE_NOTICE_ALIASES = ("解除通知", "转办解除通知", "解除告知")

ISSUE_MODULE = "fireban_issue"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _issue_for(issue_no: str | None) -> dict[str, Any] | None:
    if not issue_no:
        return None
    return next(
        (row for row in store.rows(ISSUE_MODULE) if row.get("令号") == issue_no),
        None,
    )


def _publish_receipt(issue: dict[str, Any] | None) -> dict[str, Any] | None:
    if not issue:
        return None
    return next(
        (
            row for row in store.rows("fireban_receipt")
            if row.get("issue_id") == issue.get("id") and row.get("kind") == PUBLISH_ACTION
            and row.get("result") == "成功"
        ),
        None,
    )


def _release_receipt(issue: dict[str, Any] | None) -> dict[str, Any] | None:
    if not issue:
        return None
    return next(
        (
            row for row in store.rows("fireban_receipt")
            if row.get("issue_id") == issue.get("id") and row.get("kind") == RELEASE_ACTION
            and row.get("result") == "成功"
        ),
        None,
    )


def _delivery_rows(issue_no: str | None, version: str | None = None) -> list[dict[str, Any]]:
    rows = store.rows(DELIVERY_MODULE)
    return [
        row for row in rows
        if row.get("令号") == issue_no
        and (version is None or row.get("version") == version)
    ]


class PropagandaCampService(BaseModuleService):
    MODULE = "propaganda_camp"
    ENTITY = "宣传活动"
    OPERATION_TERM = "策划方案"
    ACTION_HOLD = None
    LIST_FIELDS = [
        "活动主题", "宣传方式", "覆盖村组", "参与人数", "宣传材料",
        "负责人", "活动日期", "备注说明",
        "原令号", "原版本", "经办范围", "经办人",
    ]
    REQUIRED_FIELDS = ["活动主题", "宣传方式", "覆盖村组"]
    STATUS_ORDER = ["策划中", "已准备", "已开展", "已总结", "已取消"]
    ACTION_RULES = {
        "策划方案": "已准备",
        "准备材料": "已准备",
        "开展宣传": "已开展",
        "总结归档": "已总结",
        "正式传达": "已开展",
        "交回文书": "已总结",
        "转办解除告知": "已总结",
        "解除通知": "已总结",
    }
    NEGATIVE_ACTIONS = []

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        with store.edit_many(self.MODULE, DELIVERY_MODULE, "fireban_receipt"):
            return self._run_action(entry_id, action, remark)

    # ---- 供工作台和禁火令读取的共用结果 ---------------------------------
    def claim_status(self, entry: dict[str, Any]) -> dict[str, Any]:
        issue_no = entry.get("原令号")
        version = entry.get("原版本") or "V1"
        issue = _issue_for(issue_no)
        publish = _publish_receipt(issue)
        release = _release_receipt(issue)
        # 是否实际领有文书：交回只能针对已准备/已送达的旧件。
        held = any(
            row.get("kind") in ("准备", "送达") and row.get("campaign_id") == entry.get("id")
            for row in _delivery_rows(issue_no, version)
        )
        if release:
            return {
                "令号": issue_no,
                "版本": version,
                "可领取": False,
                "可交回": held,
                "可转办解除": True,
                "当前状态": "已解除",
                "等待原因": None,
                "解除回执": release,
            }
        if publish and issue and issue.get("status") == "已发布":
            claimable = next(
                (
                    r for r in _delivery_rows(issue_no, version)
                    if r.get("kind") == "领用"
                ),
                None,
            )
            return {
                "令号": issue_no,
                "版本": version,
                "可领取": claimable is not None,
                "可交回": held,
                "可转办解除": False,
                "当前状态": "已发布",
                "等待原因": None,
                "发布回执": publish,
            }
        if not issue:
            return {
                "令号": issue_no,
                "版本": version,
                "可领取": False,
                "可交回": False,
                "可转办解除": False,
                "当前状态": "未登记",
                "等待原因": "原令号未在禁火令台账登记，等待核对",
            }
        reason = (
            "已签发但发布确认尚未回执，等待发布席确认"
            if issue.get("status") in ("已签发", "已延期")
            else "等待解除复核"
            if issue.get("status") == "已延期"
            else "禁火令尚未进入发布"
        )
        return {
            "令号": issue_no,
            "版本": version,
            "可领取": False,
            "可交回": False,
            "可转办解除": False,
            "当前状态": issue.get("status"),
            "等待原因": reason,
        }

    def receipts(self, entry: dict[str, Any]) -> dict[str, Any]:
        issue = _issue_for(entry.get("原令号"))
        version = entry.get("原版本") or "V1"
        all_rows = _delivery_rows(entry.get("原令号"))
        return {
            "准备回执": self._preparation_receipt(entry),
            "发布生效": _publish_receipt(issue),
            "解除回执": _release_receipt(issue),
            "实际送达": [
                row for row in all_rows
                if row.get("version") == version and row.get("kind") == "送达"
            ],
            "历史版本": [
                row for row in all_rows
                if row.get("version") != version
            ],
            # 台账只追加不覆盖：旧领用、旧送达、交回、解除告知都保留。
            "历史回执": all_rows,
            "原领用": entry.get("原领用") or entry.get("original_claim") or [],
        }

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return self._with_status(entry)

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        rows, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
        return [self._with_status(row) for row in rows], total

    def _with_status(self, entry: dict[str, Any]) -> dict[str, Any]:
        row = dict(entry)
        claim = self.claim_status(row)
        row["可领用"] = claim["可领取"]
        row["可交回"] = claim["可交回"]
        row["可转办解除"] = claim["可转办解除"]
        row["等待原因"] = claim["等待原因"]
        row["当前状态"] = claim["当前状态"]
        row["receipts"] = self.receipts(row)
        return row

    # ---- 动作 ---------------------------------------------------------
    def action_receipt(
        self, entry: dict[str, Any], action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str] | None:
        if action == PREPARE_ACTION:
            return self._prepare(entry, remark)
        if action == DELIVER_ACTION:
            return self._deliver(entry, remark)
        if action == HANDOVER_ACTION:
            return self._handover(entry, remark)
        if action in (RELEASE_NOTICE_ACTION, *RELEASE_NOTICE_ALIASES):
            return self._release_notice(entry, remark)
        return None

    def _issue_no(self, entry: dict[str, Any], remark: str | None) -> str | None:
        return str(entry.get("原令号") or "").strip() or (remark or "").strip() or None

    def _version(self, entry: dict[str, Any]) -> str:
        return str(entry.get("原版本") or "V1")

    def _scope(self, entry: dict[str, Any]) -> str:
        return str(entry.get("经办范围") or entry.get("覆盖村组") or "")

    def _handler(self, entry: dict[str, Any]) -> str:
        return str(entry.get("经办人") or entry.get("负责人") or "")

    def _preparation_receipt(self, entry: dict[str, Any], issue_no: str | None = None) -> dict[str, Any] | None:
        number = entry.get("准备回执号")
        rows = _delivery_rows(issue_no or entry.get("原令号"), self._version(entry))
        # 准备回执按宣传活动归属：只能引用本活动领到的预拟件。
        owned = [
            row for row in rows
            if row.get("kind") == "准备"
            and row.get("campaign_id") in (None, entry.get("id"))
        ]
        if number:
            match = next((row for row in owned if row.get("id") == number), None)
            if match:
                return match
        return next((row for row in owned if row.get("kind") == "准备"), None)

    def _prepare(self, entry, remark):
        issue_no = self._issue_no(entry, remark)
        if not issue_no:
            return None, "缺少原令号，无法核对要准备的禁火令文书"
        issue = _issue_for(issue_no)
        if issue is None:
            return None, f"禁火令 {issue_no} 未登记，不能领取预拟文书"
        version = self._version(entry)
        if issue.get("版本") and issue.get("版本") != version:
            return None, f"原令号 {issue_no} 当前版本为 {issue.get('版本')}，与准备版本 {version} 不一致"
        existing = self._preparation_receipt(entry, issue_no)
        if existing:
            return None, f"已领用准备回执 {existing['id']}，不能重复领取"
        row = {
            "id": max((int(item.get("id", 0)) for item in store.rows(DELIVERY_MODULE)), default=0) + 1,
            "kind": "准备",
            "status": "预拟",
            "available": False,
            "令号": issue_no,
            "version": version,
            "经办范围": self._scope(entry),
            "经办人": self._handler(entry),
            "campaign_id": entry.get("id"),
            "issued_at": _now(),
            "history": [{"at": _now(), "action": PREPARE_ACTION, "version": version}],
        }
        store.rows(DELIVERY_MODULE).append(row)
        entry["原令号"] = issue_no
        entry["原版本"] = version
        entry["准备回执号"] = row["id"]
        entry["经办范围"] = self._scope(entry)
        entry["status"] = "已准备"
        entry["pending"] = True
        entry.setdefault("原领用", []).append(
            {"准备回执号": row["id"], "令号": issue_no, "版本": version,
             "经办范围": self._scope(entry), "领用时间": row["issued_at"]}
        )
        return entry, f"已领取准备回执 {row['id']}（令号 {issue_no}，版本 {version}），发布生效前不能首次送达"

    def _valid_claim(self, issue_no: str, version: str) -> dict[str, Any] | None:
        return next(
            (
                row for row in _delivery_rows(issue_no, version)
                if row.get("kind") == "领用" and row.get("status") == "有效"
                and row.get("version") == version
            ),
            None,
        )

    def _deliver(self, entry, remark):
        issue_no = self._issue_no(entry, remark)
        if not issue_no:
            return None, "缺少原令号或原准备号，无法办理正式传达"
        # 发布席的确认可能仍在路上：先按发布回执判断，没有回执一律不首次送达。
        issue = _issue_for(issue_no)
        publish = _publish_receipt(issue)
        release = _release_receipt(issue)
        if release:
            return None, f"禁火令 {issue_no} 已解除，旧文书只能交回或转办解除告知，不能再首次送达"
        if issue is None or not publish or issue.get("status") != "已发布":
            return None, (
                f"禁火令 {issue_no} 尚无发布生效回执，准备回执不能作为首次送达凭据"
            )
        version = self._version(entry)
        # 发布与解除同时受理时，只允许一份当前可新领的有效文书；解除已靠回执判定。
        claim = self._valid_claim(issue_no, version)
        if claim is None:
            return None, f"令号 {issue_no} 版本 {version} 没有当前可新领的有效文书，等待发布或复核"
        preparation = self._preparation_receipt(entry, issue_no)
        delivery = {
            "id": max((int(item.get("id", 0)) for item in store.rows(DELIVERY_MODULE)), default=0) + 1,
            "kind": "送达",
            "status": "已送达",
            "令号": issue_no,
            "version": version,
            "经办范围": self._scope(entry),
            "经办人": self._handler(entry),
            "campaign_id": entry.get("id"),
            "准备回执号": preparation.get("id") if preparation else None,
            "送达时间": _now(),
            "领用文书号": claim.get("id"),
            "history": [{"at": _now(), "action": DELIVER_ACTION, "version": version}],
        }
        store.rows(DELIVERY_MODULE).append(delivery)
        entry["原令号"] = issue_no
        entry["原版本"] = version
        entry["经办范围"] = self._scope(entry)
        entry.setdefault("原领用", []).append(
            {"送达回执号": delivery["id"], "令号": issue_no, "版本": version,
             "经办范围": self._scope(entry), "领用时间": delivery["送达时间"]}
        )
        entry["status"] = "已开展"
        entry["pending"] = False
        return entry, (
            f"已按原准备号 {preparation['id'] if preparation else '—'} 办理正式传达，"
            f"令号 {issue_no}，版本 {version}，经办范围 {self._scope(entry)}"
        )

    def _handover(self, entry, remark):
        issue_no = self._issue_no(entry, remark)
        if not issue_no:
            return None, "缺少原令号，无法交回文书"
        rows = _delivery_rows(issue_no, self._version(entry))
        held = [row for row in rows if row.get("kind") in ("送达", "准备")]
        if not held:
            return None, f"令号 {issue_no} 没有已领用的传达文书，无需交回"
        row = {
            "id": max((int(item.get("id", 0)) for item in store.rows(DELIVERY_MODULE)), default=0) + 1,
            "kind": "交回",
            "status": "已交回",
            "令号": issue_no,
            "version": self._version(entry),
            "经办范围": self._scope(entry),
            "经办人": self._handler(entry),
            "campaign_id": entry.get("id"),
            "送达文书号": held[-1].get("id"),
            "交回时间": _now(),
            "history": [{"at": _now(), "action": HANDOVER_ACTION, "version": self._version(entry)}],
        }
        store.rows(DELIVERY_MODULE).append(row)
        entry["status"] = "已总结"
        entry["pending"] = False
        entry["交接状态"] = "已交回"
        return entry, (
            f"已交回文书（#{row['送达文书号']}），保留原令号 {issue_no}，版本 {self._version(entry)}，"
            f"经办范围 {self._scope(entry)}"
        )

    def _release_notice(self, entry, remark):
        issue_no = self._issue_no(entry, remark)
        if not issue_no:
            return None, "缺少原令号，无法转办解除告知"
        issue = _issue_for(issue_no)
        release = _release_receipt(issue)
        if not release:
            return None, f"禁火令 {issue_no} 尚未解除，不能转办解除告知"
        if self._handler(entry) == "":
            return None, "缺少经办人，无法转办解除告知"
        row = {
            "id": max((int(item.get("id", 0)) for item in store.rows(DELIVERY_MODULE)), default=0) + 1,
            "kind": "解除告知",
            "status": "已转办",
            "令号": issue_no,
            "version": release.get("version") or self._version(entry),
            "经办范围": self._scope(entry),
            "经办人": self._handler(entry),
            "campaign_id": entry.get("id"),
            "解除回执号": release.get("id"),
            "转办时间": _now(),
            "history": [{"at": _now(), "action": RELEASE_NOTICE_ACTION,
                        "version": release.get("version") or self._version(entry)}],
        }
        store.rows(DELIVERY_MODULE).append(row)
        entry["status"] = "已总结"
        entry["pending"] = False
        return entry, (
            f"已转办解除告知，原令号 {issue_no}，版本 {row['version']}，"
            f"经办范围 {self._scope(entry)}"
        )
