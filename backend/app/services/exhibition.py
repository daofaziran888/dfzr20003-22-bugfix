"""展览策划领域服务：除了通用骨架，展览详情带出借展登记与进场交接历史。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import exhibition_loan


class ExhibitionService(BaseModuleService):
    MODULE = "exhibition"
    ENTITY = "展览活动"
    OPERATION_TERM = "审批展览"
    LIST_FIELDS = ["展览主题", "展出地点", "展期起止", "参展作品数", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["展览主题", "展出地点", "展期起止"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"审批展览": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is None:
            return None
        detail = exhibition_loan.exhibition_loan_detail(entry_id)
        if detail is None:
            return entry
        enriched = dict(entry)
        enriched["借展登记"] = detail["当前借展登记"]
        enriched["当前借展登记"] = detail["当前借展登记"]
        enriched["借展登记历史"] = detail["借展登记历史"]
        enriched["进场交接单"] = detail["进场交接单"]
        enriched["在途交接"] = detail["在途交接"]
        enriched["首批进场交接单"] = detail["首批进场交接单"]
        enriched["首次签收时间"] = detail["首次签收时间"]
        return enriched
