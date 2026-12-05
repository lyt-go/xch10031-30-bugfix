"""禁火令发布领域服务：签发、生效发布、解除与面向现场宣传的文书交寄。

状态流转只在本文件发生。核心规则：
- 签发后（已签发）不能直接归档为已解除，必须先有生效发布回执。
- 发布生效（已发布）后才允许首次送达/领用新版文书；准备回执只证明文书已备好，
  不是发布回执，不能作为首次送达依据。
- 解除（已解除）是终态，但不覆盖此前已领用的文书；解除后同一村组仍有经办人，
  可以交回旧文书或办理新版解除告知。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.services.base import BaseModuleService
from app.store import store

# 禁火令之外的业务表：宣传行动台账、现场送达/交回回执。
CAMPAIGN_MODULE = "propaganda_camp"
DELIVERY_MODULE = "fireban_delivery"
RECEIPT_MODULE = "fireban_receipt"

PUBLISH_ACTION = "发布执行"
PUBLISH_PENDING_ACTION = "发布挂起"
PUBLISH_FAILED_ACTION = "发布失败"
RELEASE_ACTION = "解除命令"
SIGN_ACTION = "签发下令"
PREPARE_ACTION = "准备材料"
DELIVER_ACTION = "正式传达"
HANDOVER_ACTION = "交回文书"
RELEASE_NOTICE_ACTION = "转办解除告知"


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def _upsert(module: str, match: dict[str, Any], values: dict[str, Any]) -> dict[str, Any]:
    """在独立业务表里登记一条回执；同键只保留最新一条，历史随行保存。"""
    rows = store.rows(module)
    row = next((item for item in rows if all(item.get(k) == v for k, v in match.items())), None)
    if row is None:
        row = {
            "id": max((int(item.get("id", 0)) for item in rows), default=0) + 1,
            **match,
        }
        rows.append(row)
    row.update(values)
    row["updated_at"] = _now()
    return row


def _append_history(row: dict[str, Any], event: dict[str, Any]) -> None:
    row.setdefault("history", []).append({"at": _now(), **event})


def _rows(module: str) -> list[dict[str, Any]]:
    return store.rows(module)


class FirebanIssueService(BaseModuleService):
    MODULE = "fireban_issue"
    ENTITY = "禁火令"
    OPERATION_TERM = "草拟文稿"
    ACTION_HOLD = None
    LIST_FIELDS = ["令号", "发布区域", "禁止行为", "生效时间", "截止时间", "发布机关", "签发人", "备注说明"]
    REQUIRED_FIELDS = ["令号", "发布区域", "禁止行为"]
    STATUS_ORDER = ["草拟中", "已签发", "已发布", "已解除", "已延期"]
    ACTION_RULES = {
        "草拟文稿": "已签发",
        "签发下令": "已签发",
        "发布执行": "已发布",
        "发布挂起": "已签发",
        "发布失败": "已签发",
        "解除命令": "已解除",
    }
    NEGATIVE_ACTIONS = []

    # 其他模块读取的共用发布结果：从这里派生，不再各自猜状态。
    def publication(self, entry: dict[str, Any]) -> dict[str, Any]:
        receipt = self.publish_receipt(entry)
        success = bool(receipt and receipt.get("result") == "成功")
        release = self.release_receipt(entry)
        return {
            "module": self.MODULE,
            "issue_id": entry.get("id"),
            "令号": entry.get("令号"),
            "version": entry.get("版本") or "V1",
            "status": entry.get("status"),
            "published": success,
            "released": bool(release and release.get("result") == "成功"),
            "issued": success or bool(release and release.get("result") == "成功"),
            "publish_receipt": receipt,
            "release_receipt": release,
            "等待原因": self.waiting_reason(entry),
        }

    def publish_receipt(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        issue_id = entry.get("id")
        return next(
            (r for r in _rows(RECEIPT_MODULE) if r.get("issue_id") == issue_id and r.get("kind") == PUBLISH_ACTION),
            None,
        )

    def release_receipt(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        issue_id = entry.get("id")
        return next(
            (r for r in _rows(RECEIPT_MODULE) if r.get("issue_id") == issue_id and r.get("kind") == RELEASE_ACTION),
            None,
        )

    def prepare_receipt(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """宣传人员为某份令领到的准备回执（预拟文书的领用凭据）。"""
        issue_no = entry.get("令号")
        return next(
            (
                r for r in _rows(DELIVERY_MODULE)
                if r.get("kind") == "准备" and r.get("令号") == issue_no
            ),
            None,
        )

    def deliveries(self, entry: dict[str, Any]) -> list[dict[str, Any]]:
        issue_no = entry.get("令号")
        return [r for r in _rows(DELIVERY_MODULE) if r.get("令号") == issue_no]

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = store.find(self.MODULE, entry_id)
        if entry is None:
            return None
        return {**entry, **self._receipts_view(entry)}

    def _receipts_view(self, entry: dict[str, Any]) -> dict[str, Any]:
        publish = self.publish_receipt(entry)
        release = self.release_receipt(entry)
        prepare = self.prepare_receipt(entry)
        return {
            "publication": self.publication(entry),
            "准备回执": prepare,
            "发布回执": publish,
            "解除回执": release,
            "送达回执": self.deliveries(entry),
        }

    def list_entries(self, *, filters=None, keyword=None, status=None, page=1, size=20):
        rows, total = super().list_entries(
            filters=filters, keyword=keyword, status=status, page=page, size=size)
        return [self._with_publication(row) for row in rows], total

    def _with_publication(self, entry: dict[str, Any]) -> dict[str, Any]:
        row = dict(entry)
        publication = self.publication(row)
        row["发布回执"] = publication["publish_receipt"]
        row["可领用"] = self.deliverable(row)
        row["等待原因"] = self.waiting_reason(row)
        return row

    def deliverable(self, entry: dict[str, Any]) -> dict[str, Any] | None:
        """只有已生效发布、且当前版本尚未解除的令才有可新领的有效文书。"""
        publication = self.publication(entry)
        if not publication["published"] or publication["released"]:
            return None
        issue_no = entry.get("令号")
        version = entry.get("版本") or "V1"
        active = [
            r for r in _rows(DELIVERY_MODULE)
            if r.get("令号") == issue_no and r.get("version") == version
            and r.get("kind") == "领用" and r.get("status") == "有效"
        ]
        return active[0] if active else None

    def waiting_reason(self, entry: dict[str, Any]) -> str | None:
        status = entry.get("status")
        if status in ("已解除", "已发布"):
            return None
        receipt = self.publish_receipt(entry)
        if status == "已签发" and not (receipt and receipt.get("result") == "成功"):
            reason = receipt.get("等待原因") if receipt else "发布确认尚未回执"
            return f"已签发但{reason or '发布确认尚未回执'}，等待发布席确认"
        if status == "已延期":
            return "已延期，等待解除复核"
        if status == "草拟中":
            return "草拟中，尚未进入签发"
        return None

    def _delivery_sequence(self, entry: dict[str, Any]) -> int:
        issue_no = entry.get("令号")
        version = entry.get("版本") or "V1"
        return sum(
            1 for r in _rows(DELIVERY_MODULE)
            if r.get("令号") == issue_no and r.get("version") == version
            and r.get("kind") == "领用"
        ) + 1

    def run_action(
        self, entry_id: int, action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str]:
        # 发布回执、领用登记与宣传行动台账必须与禁火令状态一次落库。
        with store.edit_many(self.MODULE, RECEIPT_MODULE, DELIVERY_MODULE, CAMPAIGN_MODULE):
            return self._run_action(entry_id, action, remark)

    def action_receipt(
        self, entry: dict[str, Any], action: str, remark: str | None = None
    ) -> tuple[dict[str, Any] | None, str] | None:
        if action == "草拟文稿":
            if entry.get("status") != "草拟中":
                return None, f"禁火令当前为「{entry.get('status')}」，不能重新草拟"
            entry["status"] = "已签发"
            entry["pending"] = True
            entry["abnormal"] = False
            entry.setdefault("版本", "V1")
            return entry, f"{self.ENTITY}已草拟并签发（版本 {entry['版本']}）"

        if action == SIGN_ACTION:
            if entry.get("status") != "草拟中":
                return None, f"禁火令当前为「{entry.get('status')}」，不能重复签发"
            entry["status"] = "已签发"
            entry["pending"] = True
            entry["abnormal"] = False
            entry.setdefault("版本", "V1")
            return entry, f"{self.ENTITY}已签发（版本 {entry['版本']}），待发布席确认"

        if action == PUBLISH_ACTION:
            return self._publish(entry)
        if action in (PUBLISH_PENDING_ACTION, PUBLISH_FAILED_ACTION):
            return self._publish_pending(entry, action)

        if action == RELEASE_ACTION:
            return self._release(entry, remark)

        return None

    def _publish_pending(self, entry, action: str):
        if entry.get("status") not in ("已签发", "已延期"):
            return None, f"禁火令当前为「{entry.get('status')}」，无法登记发布结果"
        result = "挂起" if action == PUBLISH_PENDING_ACTION else "失败"
        reason = "发布响应挂起，等待发布席确认" if result == "挂起" else "发布确认失败，待重试"
        receipt = _upsert(
            RECEIPT_MODULE,
            {"issue_id": entry.get("id"), "kind": PUBLISH_ACTION},
            {
                "issue_id": entry.get("id"),
                "令号": entry.get("令号"),
                "version": entry.get("版本") or "V1",
                "result": result,
                "published_at": None,
                "confirmed_by": "发布席",
                "等待原因": reason,
            },
        )
        _append_history(receipt, {"action": action, "result": result})
        # 挂起或失败只停留在已签发等待，不得写成已解除或已发布归档。
        entry["status"] = "已签发"
        entry["pending"] = True
        entry["abnormal"] = result == "失败"
        entry["版本"] = entry.get("版本") or "V1"
        return entry, f"{self.ENTITY}{action}已登记：{reason}，仍为已签发等待确认"

    def _publish(self, entry):
        if entry.get("status") == "已解除":
            return None, "禁火令已解除，不能再作为已发布归档"
        if entry.get("status") not in ("已签发", "已延期"):
            return None, f"禁火令当前为「{entry.get('status')}」，需先签发才能发布"
        version = entry.get("版本") or "V1"
        # 同一令同一版本，发布与解除同时受理时只允许一份当前可新领的文书。
        if any(
            r.get("令号") == entry.get("令号") and r.get("version") == version
            and r.get("kind") == "领用" and r.get("status") == "有效"
            for r in _rows(DELIVERY_MODULE)
        ):
            return None, "该令号该版本已有生效文书，禁止重复发布"
        receipt = _upsert(
            RECEIPT_MODULE,
            {"issue_id": entry.get("id"), "kind": PUBLISH_ACTION},
            {
                "issue_id": entry.get("id"),
                "令号": entry.get("令号"),
                "version": version,
                "result": "成功",
                "published_at": _now(),
                "confirmed_by": "发布席",
                "等待原因": None,
            },
        )
        _append_history(receipt, {"action": PUBLISH_ACTION, "result": "成功", "version": version})
        entry["status"] = "已发布"
        entry["pending"] = False
        entry["abnormal"] = False
        entry["版本"] = version
        _upsert(
            DELIVERY_MODULE,
            {"令号": entry.get("令号"), "version": version, "kind": "领用"},
            {
                "令号": entry.get("令号"),
                "version": version,
                "kind": "领用",
                "status": "有效",
                "available": True,
                "issued_at": _now(),
                "累计领用": self._delivery_sequence(entry),
            },
        )
        # 宣传行动的可领用状态由本回执派生，这里不写它的副本。
        return entry, f"{self.ENTITY}已发布生效，版本 {version} 可领用"

    def _release(self, entry, remark: str | None):
        if entry.get("status") != "已发布":
            return None, "只有已发布生效的禁火令才能解除"
        version = entry.get("版本") or "V1"
        release = _upsert(
            RECEIPT_MODULE,
            {"issue_id": entry.get("id"), "kind": RELEASE_ACTION},
            {
                "issue_id": entry.get("id"),
                "令号": entry.get("令号"),
                "version": version,
                "result": "成功",
                "released_at": _now(),
                "confirmed_by": "值守席",
                "note": remark,
            },
        )
        _append_history(release, {"action": RELEASE_ACTION, "version": version, "note": remark})
        entry["status"] = "已解除"
        entry["pending"] = False
        entry["abnormal"] = False
        # 解除只收回“可新领”的领用件；已准备、已送达的旧件保持原状，不覆盖。
        for row in _rows(DELIVERY_MODULE):
            if (
                row.get("令号") == entry.get("令号")
                and row.get("version") == version
                and row.get("kind") == "领用"
            ):
                row["status"] = "已解除"
                row["available"] = False
                row.setdefault("history", []).append(
                    {"at": _now(), "action": RELEASE_ACTION, "note": "停止可新领"}
                )
        # 解除以后同一村组仍有经办人，可交回文书或转办解除告知；状态由回执派生。
        return entry, f"{self.ENTITY}已解除，旧文书保留，请输入交回或转办解除告知"


def publish_issues() -> list[dict[str, Any]]:
    """供宣传行动读取的已进入发布的文书快照。"""
    service = FirebanIssueService()
    return [
        service.publication(row)
        for row in _rows(service.MODULE)
        if service.publication(row)["published"]
    ]
