"""借展登记与作品进场交接。

展览策划提交的展品编号清单，只有真实存在的作品才会进入有效借展登记；
不存在的编号既不写入展品列表，也不生成交接凭据。
作品创作侧办理进场交接时，必须依据当前有效的借展登记，并且只能使用
登记里实际准许出借的作品编号与有效展期。

清单与展期确认完成后，同一清单的重复送达只会命中原进场交接单，
不会让同一件作品在同一个展期里重复进场。

本模块的数据放在以下划线开头的内部表里，不对外暴露成业务模块。
"""
from __future__ import annotations

import hashlib
from datetime import datetime
from typing import Any, Iterable

from app.store import store

LOAN_TABLE = "_exhibition_loans"
HANDOVER_TABLE = "_exhibition_handovers"

VALID_LOAN_STATUS = "有效"
REPLACED_LOAN_STATUS = "已替代"
ACTIVE_HANDOVER_STATUSES = {"在途", "已进场"}


# ── 基础工具 ────────────────────────────────────────────────────

def _now() -> str:
    """签收时间：带时区的本地时间，精确到秒。"""
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _loans() -> list[dict[str, Any]]:
    return store.rows(LOAN_TABLE)


def _handovers() -> list[dict[str, Any]]:
    return store.rows(HANDOVER_TABLE)


def _next_id(rows: list[dict[str, Any]]) -> int:
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def normalize_ids(raw: Any) -> tuple[list[int], list[str]]:
    """把逗号分隔字符串 / 数字 / 列表统一成去重后的整数编号。

    返回 (整数编号, 非数字片段)。重复编号会被去掉，但不会被视为非法。
    """
    if raw is None:
        return [], []
    if isinstance(raw, str):
        tokens: Iterable[Any] = raw.replace("，", ",").split(",")
    elif isinstance(raw, (list, tuple, set)):
        tokens = raw
    else:
        tokens = [raw]

    ids: list[int] = []
    invalid: list[str] = []
    for token in tokens:
        text = str(token).strip()
        if not text:
            continue
        try:
            value = int(text)
        except (TypeError, ValueError):
            invalid.append(text)
            continue
        if value not in ids:
            ids.append(value)
    return ids, invalid


def _period_of(exhibition: dict[str, Any]) -> str:
    return str(exhibition.get("展期起止") or "").strip()


def _fingerprint(exhibition_id: int, period: str, work_ids: list[int]) -> str:
    canonical = "|".join(str(value) for value in sorted(work_ids))
    payload = f"{exhibition_id}|{period}|{canonical}".encode("utf-8")
    return hashlib.sha1(payload).hexdigest()[:16]


def _work_name(work_id: int) -> str | None:
    work = store.find("creation_work", work_id)
    if work is None:
        return None
    return str(work.get("作品名称", ""))


def _work_names(work_ids: list[int]) -> list[str]:
    names: list[str] = []
    for work_id in work_ids:
        name = _work_name(work_id)
        if name is not None:
            names.append(name)
    return names


def _has_active_handover(handover: dict[str, Any]) -> bool:
    return str(handover.get("状态", "")) in ACTIVE_HANDOVER_STATUSES


def _handover_contains(handover: dict[str, Any], work_ids: list[int]) -> bool:
    """交接单里是否出现了所列作品中的任意一件（多编号核对时逐一命中即可）。"""
    return any(work_id in handover.get("作品ID列表", []) for work_id in work_ids)


def _active_handovers(exhibition_id: int, period: str) -> list[dict[str, Any]]:
    """某展览、某展期下仍在途或已进场的交接单；按首次签收时间排序。"""
    items = [
        handover for handover in _handovers()
        if int(handover.get("展览ID", 0)) == exhibition_id
        and str(handover.get("展期起止", "")) == period
        and _has_active_handover(handover)
    ]
    items.sort(key=lambda item: (item["首次签收时间"], item["id"]))
    return items


def duplicate_entry_ids(exhibition_id: int, period: str) -> list[int]:
    """同一展期里出现在多张交接单中的作品编号；正常情况应为空。"""
    seen: dict[int, int] = {}
    for handover in _active_handovers(exhibition_id, period):
        for work_id in handover.get("作品ID列表", []):
            seen[work_id] = seen.get(work_id, 0) + 1
    return sorted(work_id for work_id, count in seen.items() if count > 1)


# ── 清单校验：只放行真实存在的作品 ──────────────────────────────

def validate_exhibition_list(
    exhibition_id: int,
    creation_work_ids: Any,
    artisan_ids: Any = None,
) -> dict[str, Any]:
    """校验展品清单和参展传承人清单，不改动任何数据。

    不存在的作品编号被识别为 ``rejected_work_ids``，不会进入返回的
    ``creation_work_ids``。只要还有至少一件真实作品，校验就继续；
    一件有效作品都没有时才算整体失败。
    """
    exhibition = store.find("exhibition", exhibition_id)
    if exhibition is None:
        return {
            "ok": False,
            "message": f"展览 {exhibition_id} 不存在",
            "creation_work_ids": [],
            "rejected_work_ids": [],
            "invalid_work_tokens": [],
            "artisan_ids": [],
            "rejected_artisan_ids": [],
            "invalid_artisan_tokens": [],
        }

    period = _period_of(exhibition)
    if not period:
        return {
            "ok": False,
            "message": f"展览 {exhibition_id} 缺少有效展期，不能登记借展",
            "creation_work_ids": [],
            "rejected_work_ids": [],
            "invalid_work_tokens": [],
            "artisan_ids": [],
            "rejected_artisan_ids": [],
            "invalid_artisan_tokens": [],
        }
    if exhibition.get("status") == "已撤回":
        return {
            "ok": False,
            "message": f"展览 {exhibition_id} 已撤回，不能再登记借展",
            "creation_work_ids": [],
            "rejected_work_ids": [],
            "invalid_work_tokens": [],
            "artisan_ids": [],
            "rejected_artisan_ids": [],
            "invalid_artisan_tokens": [],
        }

    work_ids, invalid_work_tokens = normalize_ids(creation_work_ids)
    accepted_work_ids = [wid for wid in work_ids if _work_name(wid) is not None]
    rejected_work_ids = [wid for wid in work_ids if _work_name(wid) is None]
    if not accepted_work_ids and (work_ids or invalid_work_tokens):
        rejected_text = "、".join(str(value) for value in rejected_work_ids)
        token_text = "、".join(invalid_work_tokens)
        parts: list[str] = []
        if rejected_text:
            parts.append(f"作品 {rejected_text} 不存在")
        if token_text:
            parts.append(f"编号 {token_text} 不是有效作品编号")
        return {
            "ok": False,
            "message": (
                f"{'，'.join(parts)}；本次借展清单未更新，"
                "原已确认的展品清单完整保留"
            ),
            "creation_work_ids": [],
            "rejected_work_ids": rejected_work_ids,
            "invalid_work_tokens": invalid_work_tokens,
            "artisan_ids": [],
            "rejected_artisan_ids": [],
            "invalid_artisan_tokens": [],
            "preserved_creation_work_ids": list(exhibition.get("展品ID列表") or []),
        }
    if not accepted_work_ids and not work_ids and not invalid_work_tokens:
        return {
            "ok": False,
            "message": "展品清单不能为空；借展清单未更新",
            "creation_work_ids": [],
            "rejected_work_ids": [],
            "invalid_work_tokens": [],
            "artisan_ids": [],
            "rejected_artisan_ids": [],
            "invalid_artisan_tokens": [],
        }

    artisan_list, invalid_artisan_tokens = normalize_ids(artisan_ids)
    accepted_artisan_ids = [
        aid for aid in artisan_list if store.find("artisan", aid) is not None
    ]
    rejected_artisan_ids = [
        aid for aid in artisan_list if store.find("artisan", aid) is None
    ]

    return {
        "ok": True,
        "message": "",
        "exhibition": exhibition,
        "creation_work_ids": accepted_work_ids,
        "rejected_work_ids": rejected_work_ids,
        "invalid_work_tokens": invalid_work_tokens,
        "artisan_ids": accepted_artisan_ids,
        "rejected_artisan_ids": rejected_artisan_ids,
        "invalid_artisan_tokens": invalid_artisan_tokens,
        "period": period,
    }


# ── 借展登记 ────────────────────────────────────────────────────

def current_loan_for_exhibition(
    exhibition_id: int,
    period: str | None = None,
) -> dict[str, Any] | None:
    """返回某展览当前有效的借展登记；已撤回展览视为没有有效登记。"""
    exhibition = store.find("exhibition", exhibition_id)
    if exhibition is None or exhibition.get("status") == "已撤回":
        return None
    expected_period = str(period).strip() if period is not None else _period_of(exhibition)
    for loan in reversed(_loans()):
        if int(loan.get("展览ID", 0)) != exhibition_id:
            continue
        if loan.get("状态") != VALID_LOAN_STATUS:
            continue
        if str(loan.get("展期起止", "")) != expected_period:
            continue
        return loan
    return None


def _register_loan(
    exhibition: dict[str, Any],
    work_ids: list[int],
    artisan_ids: list[int],
) -> tuple[dict[str, Any], bool]:
    """登记（或修订）一份借展登记。返回 (登记记录, 是否新建)。

    同一展览、同一展期的准许名单只会在原登记上补充，不会换一个新登记；
    这样先收件的作品仍挂在原登记和原交接单上。只有展期变化才会
    产生新登记，旧登记转为历史。
    """
    exhibition_id = int(exhibition["id"])
    period = _period_of(exhibition)
    fingerprint = _fingerprint(exhibition_id, period, work_ids)

    same_period_loan = next(
        (
            loan for loan in _loans()
            if int(loan.get("展览ID", 0)) == exhibition_id
            and loan.get("状态") == VALID_LOAN_STATUS
            and loan.get("展期起止") == period
        ),
        None,
    )
    if same_period_loan is not None:
        if same_period_loan.get("清单指纹") == fingerprint:
            # 同一清单重送：沿用原登记，不产生新登记。
            if not same_period_loan.get("传承人ID列表") and artisan_ids:
                same_period_loan["传承人ID列表"] = list(artisan_ids)
            return same_period_loan, False
        # 同展期补充新作品：在原登记上修订，原交接单不受影响。
        same_period_loan["准许出借作品ID列表"] = list(work_ids)
        same_period_loan["准许出借作品名称"] = _work_names(work_ids)
        same_period_loan["清单指纹"] = fingerprint
        same_period_loan["更新时间"] = _now()
        for artisan_id in artisan_ids:
            if artisan_id not in same_period_loan.setdefault("传承人ID列表", []):
                same_period_loan["传承人ID列表"].append(artisan_id)
        return same_period_loan, False

    for loan in _loans():
        if (
            int(loan.get("展览ID", 0)) == exhibition_id
            and loan.get("状态") == VALID_LOAN_STATUS
        ):
            # 旧展期的清单仍然可查，但不能再作为当前有效登记使用。
            loan["状态"] = REPLACED_LOAN_STATUS

    loan = {
        "id": _next_id(_loans()),
        "展览ID": exhibition_id,
        "展览主题": exhibition.get("展览主题", ""),
        "展期起止": period,
        "准许出借作品ID列表": list(work_ids),
        "准许出借作品名称": _work_names(work_ids),
        "传承人ID列表": list(artisan_ids),
        "清单指纹": fingerprint,
        "登记时间": _now(),
        "状态": VALID_LOAN_STATUS,
    }
    _loans().append(loan)
    return loan, True


# ── 进场交接 ────────────────────────────────────────────────────

def _create_handover(
    exhibition: dict[str, Any],
    loan: dict[str, Any],
    work_ids: list[int],
    *,
    supplement_of: dict[str, Any] | None = None,
) -> dict[str, Any]:
    exhibition_id = int(exhibition["id"])
    handovers = _handovers()
    signed_at = _now()
    handover = {
        "id": _next_id(handovers),
        "交接单编号": f"JJD-{exhibition_id:03d}-{_next_id(handovers):04d}",
        "借展登记ID": loan["id"],
        "展览ID": exhibition_id,
        "展览主题": exhibition.get("展览主题", ""),
        "展期起止": loan["展期起止"],
        "有效展期": loan["展期起止"],
        "作品ID列表": list(work_ids),
        "作品名称列表": _work_names(work_ids),
        "传承人ID列表": list(loan.get("传承人ID列表") or []),
        "交接类型": "补件" if supplement_of else "首次",
        "首次签收时间": signed_at,
        "签收时间": signed_at,
        "状态": "在途",
    }
    if supplement_of is not None:
        handover["关联交接单编号"] = supplement_of["交接单编号"]
    handovers.append(handover)

    for work_id in work_ids:
        work = store.find("creation_work", work_id)
        if work is None:
            continue
        work["借展登记ID"] = loan["id"]
        work["借展展览ID"] = exhibition_id
        work["借展展期"] = loan["展期起止"]
        work["进场交接单号"] = handover["交接单编号"]
        work["进场签收时间"] = handover["首次签收时间"]
        work["进场状态"] = handover["状态"]
    return handover


def _existing_handovers_for_works(
    exhibition_id: int,
    period: str,
    work_ids: list[int],
) -> dict[int, dict[str, Any]]:
    """按作品找到同展期里已经生成过的交接单；一件作品只会命中一张。"""
    found: dict[int, dict[str, Any]] = {}
    for handover in _active_handovers(exhibition_id, period):
        for work_id in handover.get("作品ID列表", []):
            if work_id in work_ids and work_id not in found:
                found[work_id] = handover
    return found


def ensure_handover(
    exhibition: dict[str, Any],
    loan: dict[str, Any],
    work_ids: list[int],
    *,
    requested_period: str | None = None,
) -> dict[str, Any]:
    """按有效借展登记办理进场交接，幂等。

    - 只允许借展登记里实际准许出借的作品编号；
    - 只允许登记的展期；
    - 同一清单在同一展期只生成一张交接单；
    - 同一件作品在同一展期只进场一次，补件单独生成交接单。
    """
    period = str(loan.get("展期起止", "")).strip()
    if requested_period and str(requested_period).strip() != period:
        return {
            "ok": False,
            "message": (
                f"展期 {requested_period} 与有效借展登记展期 {period} 不一致，"
                "不能办理进场交接"
            ),
            "handovers": [],
        }

    approved = list(loan.get("准许出借作品ID列表") or [])
    unapproved = [work_id for work_id in work_ids if work_id not in approved]
    if unapproved:
        unapproved_text = "、".join(str(work_id) for work_id in unapproved)
        return {
            "ok": False,
            "message": (
                f"作品 {unapproved_text} 不在有效借展登记 {loan['id']} 的准许出借名单中，"
                "不能生成交接凭据"
            ),
            "unapproved_creation_work_ids": unapproved,
            "handovers": [],
        }

    exhibition_id = int(exhibition["id"])
    active = _active_handovers(exhibition_id, period)
    exact = next(
        (h for h in active if sorted(h.get("作品ID列表", [])) == sorted(work_ids)),
        None,
    )
    if exact is not None:
        return {
            "ok": True,
            "created": False,
            "is_duplicate": True,
            "duplicate_entry": False,
            "handover": exact,
            "latest_handover": exact,
            "handovers": [exact],
            "first_signed_at": exact["首次签收时间"],
            "message": (
                f"清单已收件，沿用原进场交接单 {exact['交接单编号']}，"
                f"首次签收时间 {exact['首次签收时间']}"
            ),
        }

    existing = _existing_handovers_for_works(exhibition_id, period, work_ids)
    new_ids = [work_id for work_id in work_ids if work_id not in existing]
    originals = sorted(
        {id(item): item for item in existing.values()}.values(),
        key=lambda item: (item["首次签收时间"], item["id"]),
    )

    if not new_ids:
        first_signed_at = min(item["首次签收时间"] for item in originals)
        return {
            "ok": True,
            "created": False,
            "is_duplicate": True,
            "duplicate_entry": False,
            "handover": originals[0],
            "latest_handover": originals[-1],
            "handovers": originals,
            "first_signed_at": first_signed_at,
            "message": (
                f"清单所含作品均已按原进场交接单收件，首次签收时间 {first_signed_at}；"
                "未生成重复交接凭据"
            ),
        }

    # 新作品才需要凭据；同一清单里已经收件的作品保持原交接单不变。
    supplement_of = originals[-1] if originals else None
    handover = _create_handover(
        exhibition, loan, new_ids, supplement_of=supplement_of,
    )
    if supplement_of is not None:
        message = (
            f"补件作品 {('、'.join(str(value) for value in new_ids))} 已生成进场交接单 "
            f"{handover['交接单编号']}；原交接单 {supplement_of['交接单编号']} 保持不变"
        )
    else:
        message = f"已生成进场交接单 {handover['交接单编号']}"
    return {
        "ok": True,
        "created": True,
        "is_duplicate": False,
        "duplicate_entry": False,
        "handover": handover,
        "latest_handover": handover,
        "handovers": originals + [handover],
        "original_handovers": originals,
        "first_signed_at": min(
            [item["首次签收时间"] for item in originals] + [handover["首次签收时间"]]
        ),
        "message": message,
    }


def receive_handover(
    exhibition_id: int,
    creation_work_ids: Any = None,
    *,
    requested_period: str | None = None,
) -> dict[str, Any]:
    """作品创作侧依据有效借展登记办理进场交接。"""
    exhibition = store.find("exhibition", exhibition_id)
    if exhibition is None:
        return {"ok": False, "message": f"展览 {exhibition_id} 不存在"}

    loan = current_loan_for_exhibition(exhibition_id)
    if loan is None:
        return {
            "ok": False,
            "message": f"展览 {exhibition_id} 尚无有效借展登记，不能办理进场交接",
        }

    work_ids, invalid_tokens = normalize_ids(creation_work_ids)
    if invalid_tokens:
        return {
            "ok": False,
            "message": f"作品编号 {'、'.join(invalid_tokens)} 不是有效编号",
        }
    if not work_ids:
        work_ids = list(loan.get("准许出借作品ID列表") or [])

    approved = list(loan.get("准许出借作品ID列表") or [])
    missing_works = [work_id for work_id in work_ids if _work_name(work_id) is None]
    if missing_works:
        return {
            "ok": False,
            "message": (
                f"作品 {('、'.join(str(value) for value in missing_works))} 不存在，"
                "不能生成交接凭据"
            ),
            "invalid_creation_work_ids": missing_works,
        }
    unapproved = [work_id for work_id in work_ids if work_id not in approved]
    if unapproved:
        unapproved_text = "、".join(str(work_id) for work_id in unapproved)
        return {
            "ok": False,
            "message": (
                f"作品 {unapproved_text} 不在有效借展登记 {loan['id']} 的准许出借名单中，"
                "不能生成交接凭据"
            ),
            "unapproved_creation_work_ids": unapproved,
        }

    result = ensure_handover(
        exhibition, loan, work_ids, requested_period=requested_period,
    )
    result["loan"] = loan
    return result


# ── 对展览策划入口的完整处理 ────────────────────────────────────

def apply_exhibition_relations(
    exhibition_id: int,
    creation_work_ids: Any,
    artisan_ids: Any = None,
) -> dict[str, Any]:
    """展览策划关联入口：校验清单 → 登记借展 → 幂等生成进场交接。

    含不存在作品时，不存在的编号不会进入借展名单，也不会生成交接凭据；
    已确认的清单不会被这类提交冲掉。``ok`` 只有在整份清单都有效时才为真。
    """
    validation = validate_exhibition_list(
        exhibition_id, creation_work_ids, artisan_ids,
    )
    if not validation["ok"]:
        result = dict(validation)
        result["entry"] = store.find("exhibition", exhibition_id)
        result["accepted_creation_work_ids"] = []
        result["rejected_creation_work_ids"] = list(validation.get("rejected_work_ids", []))
        return result

    exhibition = validation["exhibition"]
    accepted_work_ids = validation["creation_work_ids"]
    rejected_work_ids = validation["rejected_work_ids"]
    invalid_work_tokens = validation["invalid_work_tokens"]
    accepted_artisan_ids = validation["artisan_ids"]
    rejected_artisan_ids = validation["rejected_artisan_ids"]
    invalid_artisan_tokens = validation["invalid_artisan_tokens"]
    period = validation["period"]

    # 同一展览、同一展期里已经确认的作品不会被一次补件或重送挤掉。
    previous = current_loan_for_exhibition(exhibition_id, period)
    previous_work_ids = list(previous.get("准许出借作品ID列表") or []) if previous else []
    previous_artisan_ids = list(previous.get("传承人ID列表") or []) if previous else []
    effective_work_ids = list(previous_work_ids)
    for work_id in accepted_work_ids:
        if work_id not in effective_work_ids:
            effective_work_ids.append(work_id)
    effective_artisan_ids = list(previous_artisan_ids)
    for artisan_id in accepted_artisan_ids:
        if artisan_id not in effective_artisan_ids:
            effective_artisan_ids.append(artisan_id)

    loan, loan_created = _register_loan(
        exhibition, effective_work_ids, effective_artisan_ids,
    )

    # 校验和登记都完成后才改动展览；此前任何失败都不会留下残留数据。
    exhibition["展品ID列表"] = list(effective_work_ids)
    exhibition["展品名称"] = _work_names(effective_work_ids)
    exhibition["传承人ID列表"] = list(effective_artisan_ids)
    exhibition["参展传承人"] = [
        str(store.find("artisan", artisan_id).get("姓名", ""))
        for artisan_id in effective_artisan_ids
        if store.find("artisan", artisan_id) is not None
    ]
    exhibition["参展作品数"] = len(effective_work_ids)
    exhibition["借展登记ID"] = loan["id"]
    exhibition["借展展期"] = period
    exhibition["借展登记时间"] = loan["登记时间"]
    exhibition["借展清单指纹"] = loan["清单指纹"]
    exhibition["借展状态"] = VALID_LOAN_STATUS

    handover_result = ensure_handover(exhibition, loan, effective_work_ids)
    all_handovers = sorted(
        handover_result.get("handovers", []),
        key=lambda item: (item["首次签收时间"], item["id"]),
    )
    first_handover = all_handovers[0] if all_handovers else None
    latest_handover = all_handovers[-1] if all_handovers else None
    if first_handover is not None:
        # 首次收件的交接单是该展览的原始凭据；补件单只作为最近交接记录。
        exhibition["进场交接单号"] = first_handover["交接单编号"]
        exhibition["首次签收时间"] = handover_result["first_signed_at"]
        exhibition["最近交接单号"] = latest_handover["交接单编号"]

    rejected_parts: list[str] = []
    if rejected_work_ids:
        rejected_parts.append("作品 " + "、".join(str(value) for value in rejected_work_ids) + " 不存在")
    if invalid_work_tokens:
        rejected_parts.append("编号 " + "、".join(invalid_work_tokens) + " 不是有效作品编号")
    if rejected_artisan_ids:
        rejected_parts.append("传承人 " + "、".join(str(value) for value in rejected_artisan_ids) + " 不存在")
    if invalid_artisan_tokens:
        rejected_parts.append("传承人编号 " + "、".join(invalid_artisan_tokens) + " 不是有效编号")

    has_rejected = bool(rejected_parts)
    if has_rejected:
        message = (
            f"{'；'.join(rejected_parts)}，未纳入成功借展名单，也未生成交接凭据；"
            f"有效作品 {len(effective_work_ids)} 件已登记"
        )
    else:
        message = (
            f"展览 {exhibition.get('展览主题')} 已关联 {len(effective_work_ids)} 件有效作品"
            f"与 {len(effective_artisan_ids)} 位传承人"
        )
    message += "；" + handover_result["message"]
    if has_rejected and previous_work_ids:
        message += "；原已确认的展品清单完整保留"
    elif has_rejected:
        message += "；无效编号未纳入成功借展名单"

    return {
        # 只要清单里混入了无效作品，就不算整单关联办成。
        "ok": not has_rejected,
        "partial": has_rejected,
        "message": message,
        "entry": exhibition,
        "loan": loan,
        "loan_created": loan_created,
        "preserved_creation_work_ids": list(previous_work_ids),
        "accepted_creation_work_ids": list(accepted_work_ids),
        "rejected_creation_work_ids": list(rejected_work_ids),
        "invalid_creation_work_tokens": list(invalid_work_tokens),
        "accepted_artisan_ids": list(accepted_artisan_ids),
        "rejected_artisan_ids": list(rejected_artisan_ids),
        "invalid_artisan_tokens": list(invalid_artisan_tokens),
        "handover": latest_handover,
        "latest_handover": latest_handover,
        "original_handover": first_handover if first_handover is not latest_handover else None,
        "handovers": handover_result.get("handovers", []),
        "first_signed_at": handover_result.get("first_signed_at"),
        "is_duplicate": handover_result.get("is_duplicate", False),
        "duplicate_entry": handover_result.get("duplicate_entry", False),
        # 中文别名，便于调用方直接从关联结果读取交接凭据。
        "进场交接单": latest_handover,
        "首次收件交接单": first_handover,
        "最近交接单": latest_handover,
        "进场交接单号": first_handover.get("交接单编号") if first_handover else None,
        "最近交接单号": latest_handover.get("交接单编号") if latest_handover else None,
        "首次签收时间": handover_result.get("first_signed_at"),
    }


# ── 查询 ────────────────────────────────────────────────────────

def _public_handover(
    handover: dict[str, Any],
    current_loan_ids: set[int] | None = None,
) -> dict[str, Any]:
    item = dict(handover)
    if current_loan_ids is not None:
        item["是否旧交接"] = int(item.get("借展登记ID", 0)) not in current_loan_ids
    return item


def _public_loan(loan: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": loan["id"],
        "借展登记ID": loan["id"],
        "展览ID": loan["展览ID"],
        "展览主题": loan["展览主题"],
        "展期起止": loan["展期起止"],
        "有效展期": loan["展期起止"],
        "准许出借作品ID列表": list(loan.get("准许出借作品ID列表") or []),
        "准许出借作品名称": list(loan.get("准许出借作品名称") or []),
        "传承人ID列表": list(loan.get("传承人ID列表") or []),
        "清单指纹": loan["清单指纹"],
        "登记时间": loan["登记时间"],
        "状态": loan["状态"],
    }


def work_loan_detail(creation_work_id: int) -> dict[str, Any] | None:
    """作品详情上的借展核对信息：有效展品、旧交接展期、在途交接等。"""
    work = store.find("creation_work", creation_work_id)
    if work is None:
        return None

    valid_loans: list[dict[str, Any]] = []
    for loan in _loans():
        if loan.get("状态") != VALID_LOAN_STATUS:
            continue
        if creation_work_id not in loan.get("准许出借作品ID列表", []):
            continue
        exhibition = store.find("exhibition", int(loan.get("展览ID", 0)))
        if exhibition is None or exhibition.get("status") == "已撤回":
            continue
        # 登记必须与展览当前展期一致才算有效；旧展期的登记只作为历史保留。
        if str(loan.get("展期起止", "")) != _period_of(exhibition):
            continue
        valid_loans.append(loan)

    loans_public = [_public_loan(loan) for loan in valid_loans]
    current_loan_ids = {int(loan["id"]) for loan in valid_loans}

    valid_exhibits: list[dict[str, Any]] = []
    seen_exhibits: set[tuple[int, int]] = set()
    for loan in valid_loans:
        exhibition_id = int(loan["展览ID"])
        for exhibit_id, exhibit_name in zip(
            loan.get("准许出借作品ID列表", []),
            loan.get("准许出借作品名称", []),
        ):
            key = (exhibition_id, int(exhibit_id))
            if key in seen_exhibits:
                continue
            seen_exhibits.add(key)
            valid_exhibits.append({
                "展览ID": exhibition_id,
                "作品ID": exhibit_id,
                "作品名称": exhibit_name,
                "有效展期": loan["展期起止"],
            })

    related = [
        handover for handover in _handovers()
        if creation_work_id in handover.get("作品ID列表", [])
    ]
    handovers_public = [
        _public_handover(handover, current_loan_ids)
        for handover in sorted(related, key=lambda item: (item["首次签收时间"], item["id"]))
    ]
    old_handovers = [item for item in handovers_public if item["是否旧交接"]]
    in_transit = [item for item in handovers_public if item["状态"] == "在途"]
    # 当前有效交接：属于当前有效借展登记、且作品确实在准许名单里的交接单。
    current = [
        item for item in handovers_public
        if not item["是否旧交接"]
        and creation_work_id in item.get("作品ID列表", [])
    ]

    return {
        "creation_work_id": creation_work_id,
        "作品ID": creation_work_id,
        "作品名称": work.get("作品名称", ""),
        "有效借展登记": loans_public,
        "借展登记": loans_public,
        "有效展品": valid_exhibits,
        "有效展品编号": sorted({item["作品ID"] for item in valid_exhibits}),
        "进场交接记录": handovers_public,
        "进场交接": current,
        "交接记录": handovers_public,
        "旧交接": old_handovers,
        "在途交接": in_transit,
        "有效展期": [loan["展期起止"] for loan in valid_loans],
        "旧交接展期": sorted({item["展期起止"] for item in old_handovers}),
        "首次签收时间": (
            min(item["首次签收时间"] for item in handovers_public)
            if handovers_public else None
        ),
        "是否已进场": bool(handovers_public),
    }


def enrich_creation_work(entry: dict[str, Any]) -> dict[str, Any]:
    """给作品详情补上借展核对字段（不改动仓库里的原记录）。"""
    detail = work_loan_detail(int(entry["id"]))
    enriched = dict(entry)
    if detail is None:
        return enriched
    for key in (
        "有效借展登记", "借展登记", "有效展品", "有效展品编号",
        "进场交接记录", "进场交接", "交接记录",
    ):
        enriched[key] = detail[key]
    enriched["旧交接"] = detail["旧交接"]
    enriched["在途交接"] = detail["在途交接"]
    enriched["有效展期"] = detail["有效展期"]
    enriched["旧交接展期"] = detail["旧交接展期"]
    enriched["首次签收时间"] = detail["首次签收时间"]
    enriched["是否已进场"] = detail["是否已进场"]
    return enriched


def query_handovers(
    exhibition_id: int | None = None,
    *,
    period: str | None = None,
    creation_work_ids: Any = None,
    handover_no: str | None = None,
    status: str | None = None,
    exact_list: bool = False,
) -> dict[str, Any]:
    """查询进场交接单，可按原展期和作品编号核对在途交接。"""
    work_ids, invalid_tokens = normalize_ids(creation_work_ids)
    if invalid_tokens:
        return {
            "ok": False,
            "message": f"作品编号 {'、'.join(invalid_tokens)} 不是有效编号",
            "items": [],
            "total": 0,
        }

    items = list(_handovers())
    if exhibition_id is not None:
        items = [h for h in items if int(h.get("展览ID", 0)) == exhibition_id]
    if period:
        items = [h for h in items if str(h.get("展期起止", "")) == str(period).strip()]
    if handover_no:
        items = [h for h in items if h.get("交接单编号") == handover_no]
    if status:
        items = [h for h in items if h.get("状态") == status]
    if work_ids:
        if exact_list:
            items = [
                h for h in items
                if sorted(h.get("作品ID列表", [])) == sorted(work_ids)
            ]
        else:
            items = [h for h in items if _handover_contains(h, work_ids)]

    items.sort(key=lambda h: (h["展览ID"], h["展期起止"], h["首次签收时间"], h["id"]))
    duplicate_ids: list[int] = []
    if exhibition_id is not None and period:
        duplicate_ids = duplicate_entry_ids(exhibition_id, str(period).strip())
    return {
        "ok": True,
        "items": [_public_handover(item) for item in items],
        "total": len(items),
        "重复进场作品ID": duplicate_ids,
        "has_duplicate_entry": bool(duplicate_ids),
    }


def exhibition_loan_detail(exhibition_id: int) -> dict[str, Any] | None:
    """展览详情上的当前借展登记和交接历史。"""
    exhibition = store.find("exhibition", exhibition_id)
    if exhibition is None:
        return None
    loan = current_loan_for_exhibition(exhibition_id)
    current_loan_ids = {int(loan["id"])} if loan else set()
    related = [
        handover for handover in _handovers()
        if int(handover.get("展览ID", 0)) == exhibition_id
    ]
    related.sort(key=lambda item: (item["首次签收时间"], item["id"]))
    return {
        "借展状态": VALID_LOAN_STATUS if loan else "无有效借展登记",
        "当前借展登记": _public_loan(loan) if loan else None,
        "借展登记历史": [
            _public_loan(item) for item in _loans()
            if int(item.get("展览ID", 0)) == exhibition_id
        ],
        "进场交接单": [
            _public_handover(item, current_loan_ids) for item in related
        ],
        "在途交接": [
            _public_handover(item, current_loan_ids)
            for item in related if item.get("状态") == "在途"
        ],
        "首批进场交接单": (
            _public_handover(related[0], current_loan_ids) if related else None
        ),
        "首次签收时间": related[0]["首次签收时间"] if related else None,
    }
