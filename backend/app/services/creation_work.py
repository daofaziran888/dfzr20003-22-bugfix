"""作品创作领域服务：在通用骨架之上，作品详情带出借展与进场核对信息。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services import exhibition_loan


class CreationWorkService(BaseModuleService):
    MODULE = "creation_work"
    ENTITY = "作品"
    OPERATION_TERM = "登记作品"
    LIST_FIELDS = ["作品名称", "所用技艺", "创作周期", "尺寸规格", "登记编号", "负责人", "生效版本", "备注说明"]
    REQUIRED_FIELDS = ["作品名称", "所用技艺", "创作周期"]
    STATUS_ORDER = ["草稿", "待确认", "已确认", "已撤回"]
    ACTION_RULES = {"登记作品": "已确认", "提交确认": "待确认", "撤回记录": "已撤回"}
    NEGATIVE_ACTIONS = []

    def get_entry(self, entry_id: int) -> dict[str, Any] | None:
        entry = super().get_entry(entry_id)
        if entry is None:
            return None
        return exhibition_loan.enrich_creation_work(entry)
