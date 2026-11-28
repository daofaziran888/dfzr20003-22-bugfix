"""借展登记与作品进场交接的回归测试。

覆盖：含不存在作品的清单被拒绝且无残留、有效补件单独收件、
已确认清单重送命中原文接单与首次签收时间、在途交接按原展期和编号核对、
同一作品在同一展期只进场一次。
"""
from __future__ import annotations

import pytest

from app.services import exhibition_loan, pipeline
from app.store import store

PERIOD = "2026-12-01 至 2026-12-31"


@pytest.fixture(autouse=True)
def clean_loan_tables():
    """每个用例从干净的内部流水表开始，避免用例之间互相污染。"""
    snapshot = dict(store.find("exhibition", 2) or {})
    store.rows("_exhibition_loans").clear()
    store.rows("_exhibition_handovers").clear()
    yield
    store.rows("_exhibition_loans").clear()
    store.rows("_exhibition_handovers").clear()
    exhibition = store.find("exhibition", 2)
    if exhibition is not None:
        exhibition.clear()
        exhibition.update(snapshot)


@pytest.fixture
def exhibition_id() -> int:
    """用展览 2 作为策展人甲提交借展清单的展览，展期写清楚便于核对。"""
    exhibition = store.find("exhibition", 2)
    exhibition["展期起止"] = PERIOD
    exhibition["status"] = "已确认"
    exhibition["参展作品数"] = ""
    for field in ("展品ID列表", "展品名称", "进场交接单号", "首次签收时间", "最近交接单号"):
        exhibition.pop(field, None)
    return 2


def _handovers_for(exhibition_id: int) -> list[dict]:
    return [h for h in store.rows("_exhibition_handovers") if h["展览ID"] == exhibition_id]


class TestRejectNonexistentWork:
    """含不存在作品的清单：不能办成，也不能残留 ? 展品。"""

    def test_mixed_list_is_not_reported_as_success(self, exhibition_id):
        result = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")

        assert result["ok"] is False, "清单含不存在的作品，不能返回关联办成"
        assert result["rejected_creation_work_ids"] == [999]
        assert result["accepted_creation_work_ids"] == [1]

        exhibition = store.find("exhibition", exhibition_id)
        assert exhibition["展品ID列表"] == [1]
        assert 999 not in exhibition["展品ID列表"]
        assert "?" not in exhibition["展品名称"]
        assert exhibition["展品名称"] == ["作品创作样例1"]

    def test_nonexistent_work_gets_no_handover(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")

        for handover in _handovers_for(exhibition_id):
            assert 999 not in handover["作品ID列表"]
            assert 999 not in handover.get("作品名称列表", [])

    def test_full_missing_list_keeps_previous_list_intact(self, exhibition_id):
        # 先确认一份完整清单，再送只含不存在作品的清单。
        assert exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")["ok"] is True
        before = dict(store.find("exhibition", exhibition_id))

        result = exhibition_loan.apply_exhibition_relations(exhibition_id, "999", "")

        assert result["ok"] is False
        exhibition = store.find("exhibition", exhibition_id)
        assert exhibition["展品ID列表"] == before["展品ID列表"] == [1, 2]
        assert exhibition["展品名称"] == before["展品名称"]
        assert exhibition["进场交接单号"] == before["进场交接单号"]
        assert result["preserved_creation_work_ids"] == [1, 2]

    def test_previous_list_survives_rejection_with_mixed_invalid(self, exhibition_id):
        assert exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")["ok"] is True
        previous = list(store.find("exhibition", exhibition_id)["展品ID列表"])

        result = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")

        assert result["ok"] is False
        assert store.find("exhibition", exhibition_id)["展品ID列表"] == previous

    def test_pipeline_route_refuses_instead_of_writing_question_mark(self, exhibition_id):
        result = pipeline.set_exhibition_relations(exhibition_id, [1, 999], [])

        assert result["ok"] is False
        exhibition = store.find("exhibition", exhibition_id)
        assert "?" not in str(exhibition.get("展品名称", []))
        assert 999 not in exhibition.get("展品ID列表", [])


class TestValidSupplement:
    """同事送来的 2 号补件可以单独收件，不影响 1 号原交接。"""

    def test_first_work_can_be_received_alone_then_supplement(self, exhibition_id):
        # 策展人甲填了 1 号和不存在的 999 号：1 号为有效作品，今天可以先收 1 号。
        first = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")
        assert first["ok"] is False
        first_handover = first["handover"]
        assert first_handover["作品ID列表"] == [1]
        first_signed = first["first_signed_at"]

        # 名单还未全部核清也能等：1 号的交接单已经存在并且是在途。
        assert first_handover["状态"] == "在途"
        in_transit = exhibition_loan.query_handovers(exhibition_id, period=PERIOD, status="在途")
        assert in_transit["total"] == 1

        # 负责作品的同事送来 2 号补件。
        second = exhibition_loan.apply_exhibition_relations(exhibition_id, "2", "")
        assert second["ok"] is True
        supplement = second["handover"]
        assert supplement["作品ID列表"] == [2]
        assert supplement["交接类型"] == "补件"
        assert supplement["关联交接单编号"] == first_handover["交接单编号"]

        # 1 号的原交接单和首次签收时间不被补件改写。
        stored_first = [
            h for h in _handovers_for(exhibition_id) if h["交接单编号"] == first_handover["交接单编号"]
        ][0]
        assert stored_first["首次签收时间"] == first_signed
        assert stored_first["作品ID列表"] == [1]

        # 展览的有效清单是 1 和 2，不含 999。
        exhibition = store.find("exhibition", exhibition_id)
        assert exhibition["展品ID列表"] == [1, 2]
        assert 999 not in exhibition["展品ID列表"]

    def test_supplement_does_not_replace_original_loan(self, exhibition_id):
        first = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")
        first_handover = first["handover"]
        first_loan_id = first["loan"]["id"]

        exhibition_loan.apply_exhibition_relations(exhibition_id, "2", "")

        # 同展期补件在原登记上修订，1 号的交接仍属于当前有效登记，不是旧交接。
        detail = exhibition_loan.work_loan_detail(1)
        assert detail["有效展品编号"] == [1, 2]
        assert detail["旧交接"] == []
        assert detail["在途交接"][0]["交接单编号"] == first_handover["交接单编号"]
        assert detail["在途交接"][0]["借展登记ID"] == first_loan_id
        assert len([
            loan for loan in store.rows("_exhibition_loans")
            if loan["展览ID"] == exhibition_id and loan["状态"] == "有效"
        ]) == 1


        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")
        supplement = exhibition_loan.apply_exhibition_relations(exhibition_id, "2", "")
        assert supplement["ok"] is True

        # 2 号已进入有效准许名单，作品创作侧可以按有效登记为它办理交接。
        result = exhibition_loan.receive_handover(exhibition_id, [2])

        assert result["ok"] is True
        assert result["is_duplicate"] is True
        assert result["handover"]["作品ID列表"] == [2]
        assert result["handover"]["交接类型"] == "补件"

    def test_work_side_cannot_pull_in_works_not_yet_confirmed(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")

        # 2 号还没通过补件进入准许名单时，作品侧不能擅自收它。
        result = exhibition_loan.receive_handover(exhibition_id, [2])

        assert result["ok"] is False
        assert "不在有效借展登记" in result["message"]


class TestResendConfirmedList:
    """已经确认的相同清单重送：返回原交接单与首次签收时间。"""

    def test_resend_same_list_hits_original_handover(self, exhibition_id):
        first = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        assert first["ok"] is True
        first_handover = first["handover"]
        first_signed = first["first_signed_at"]

        second = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")

        assert second["is_duplicate"] is True
        assert second["handover"]["交接单编号"] == first_handover["交接单编号"]
        assert second["first_signed_at"] == first_signed
        assert second["进场交接单号"] == first_handover["交接单编号"]
        # 只有一张交接单，首次签收时间没有被重写。
        assert len(_handovers_for(exhibition_id)) == 1
        assert _handovers_for(exhibition_id)[0]["首次签收时间"] == first_signed

    def test_resend_after_curator_follows_up_does_not_enter_twice(self, exhibition_id):
        first = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        first_handover = first["handover"]

        # 策展方补发响应：同一清单再送一次。
        follow_up = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        assert follow_up["is_duplicate"] is True

        # 作品创作侧再次办理：仍然命中原交接单。
        received = exhibition_loan.receive_handover(exhibition_id, [1, 2])
        assert received["ok"] is True
        assert received["created"] is False
        assert received["is_duplicate"] is True
        assert received["handover"]["交接单编号"] == first_handover["交接单编号"]

        # 同一展期里 1、2 各自只出现在一张交接单里，没有重复进场。
        all_handovers = _handovers_for(exhibition_id)
        assert len(all_handovers) == 1
        for work_id in (1, 2):
            assert sum(
                1 for h in all_handovers if work_id in h["作品ID列表"]
            ) == 1

    def test_exhibition_detail_exposes_first_signed_time(self, exhibition_id):
        first = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")

        detail = exhibition_loan.exhibition_loan_detail(exhibition_id)
        assert detail["首次签收时间"] == first["first_signed_at"]
        assert detail["当前借展登记"]["准许出借作品ID列表"] == [1, 2]
        assert detail["进场交接单"][0]["交接单编号"] == first["handover"]["交接单编号"]


class TestWorkSideChecks:
    """作品创作只能按有效借展登记的准许编号和有效展期办理交接。"""

    def test_work_outside_approved_list_is_refused(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1", "1")

        result = exhibition_loan.receive_handover(exhibition_id, [2])

        assert result["ok"] is False
        assert "不在有效借展登记" in result["message"]
        assert _handovers_for(exhibition_id) and all(
            2 not in h["作品ID列表"] for h in _handovers_for(exhibition_id)
        )

    def test_wrong_period_is_refused(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")

        result = exhibition_loan.receive_handover(
            exhibition_id, [1, 2], requested_period="2027-01-01 至 2027-01-31",
        )

        assert result["ok"] is False
        assert PERIOD in result["message"]

    def test_handover_requires_valid_loan(self, exhibition_id):
        result = exhibition_loan.receive_handover(exhibition_id, [1])

        assert result["ok"] is False
        assert "尚无有效借展登记" in result["message"]

    def test_received_works_only_use_approved_ids_and_period(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "1,2")

        result = exhibition_loan.receive_handover(exhibition_id, [], requested_period=PERIOD)

        assert result["ok"] is True
        assert result["handover"]["作品ID列表"] == [1, 2]
        assert result["handover"]["展期起止"] == PERIOD
        # 准许名单里不含的编号永远不会被办理。
        rejected = exhibition_loan.receive_handover(exhibition_id, [999], requested_period=PERIOD)
        assert rejected["ok"] is False


class TestWorkLoanDetail:
    """作品详情能核对有效展品、旧交接和在途交接的展期。"""

    def test_detail_lists_valid_exhibits_and_period(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "1,2")

        detail = exhibition_loan.work_loan_detail(1)

        assert detail["有效展品编号"] == [1, 2]
        assert detail["有效展期"] == [PERIOD]
        assert detail["是否已进场"] is True
        assert detail["在途交接"][0]["展期起止"] == PERIOD

    def test_detail_marks_old_handover_and_old_period(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        old_handover_no = store.find("exhibition", exhibition_id)["进场交接单号"]

        # 展览改期后重新确认，旧的交接成为历史，需要按原展期核对。
        exhibition = store.find("exhibition", exhibition_id)
        exhibition["展期起止"] = "2027-02-01 至 2027-02-28"
        new = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,3", "")

        detail = exhibition_loan.work_loan_detail(1)
        assert new["handover"]["展期起止"] == "2027-02-01 至 2027-02-28"
        assert detail["有效展期"] == ["2027-02-01 至 2027-02-28"]
        assert "2027-02-01 至 2027-02-28" not in detail["旧交接展期"]
        old = [
            h for h in detail["进场交接记录"] if h["交接单编号"] == old_handover_no
        ][0]
        assert old["是否旧交接"] is True
        # 旧交接仍保留原展期和原编号，可按原值核对。
        assert old["展期起止"] == PERIOD
        assert old["作品ID列表"] == [1, 2]

        old_query = exhibition_loan.query_handovers(
            exhibition_id, period=PERIOD, creation_work_ids=[1],
        )
        assert old_query["total"] == 1
        assert old_query["items"][0]["交接单编号"] == old_handover_no

    def test_creation_work_detail_endpoint_payload(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        entry = __import__("app.services", fromlist=["service_for"]).service_for(
            "creation_work"
        ).get_entry(1)

        assert entry["有效展品编号"] == [1, 2]
        assert entry["有效展期"] == [PERIOD]
        assert entry["是否已进场"] is True
        assert "?" not in str(entry.get("展品名称", []))


class TestWithdrawnExhibition:
    """已撤回展览的旧登记不再有效，也不能再生成交接。"""

    def test_withdrawn_exhibition_has_no_valid_loan(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        store.find("exhibition", exhibition_id)["status"] = "已撤回"

        assert exhibition_loan.current_loan_for_exhibition(exhibition_id) is None
        result = exhibition_loan.receive_handover(exhibition_id, [1])

        assert result["ok"] is False
        assert "尚无有效借展登记" in result["message"]

    def test_withdrawn_exhibition_rejects_new_list(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        store.find("exhibition", exhibition_id)["status"] = "已撤回"

        result = exhibition_loan.apply_exhibition_relations(exhibition_id, "3", "")

        assert result["ok"] is False
        assert "已撤回" in result["message"]
        assert store.find("exhibition", exhibition_id)["展品ID列表"] == [1, 2]


class TestEarlierValidListInTransit:
    """上一份有效清单产生的在途交接可按原展期和编号核对。"""

    def test_in_transit_handover_keeps_original_period(self, exhibition_id):
        # 先送含不存在实物的清单：1 号单独生成在途交接。
        first = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")
        assert first["handover"]["作品ID列表"] == [1]
        original_period = first["handover"]["展期起止"]
        original_no = first["handover"]["交接单编号"]

        # 再送可用补件 2。
        exhibition_loan.apply_exhibition_relations(exhibition_id, "2", "")

        check = exhibition_loan.query_handovers(
            exhibition_id, period=original_period, creation_work_ids=[1],
        )
        assert check["total"] == 1
        assert check["items"][0]["交接单编号"] == original_no
        assert check["items"][0]["状态"] == "在途"
        assert check["items"][0]["作品ID列表"] == [1]

    def test_combination_lenient_and_exact_queries(self, exhibition_id):
        exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")
        exhibition_loan.apply_exhibition_relations(exhibition_id, "2", "")

        combined = exhibition_loan.query_handovers(
            exhibition_id, period=PERIOD, creation_work_ids=[1, 2],
        )
        exact = exhibition_loan.query_handovers(
            exhibition_id, period=PERIOD, creation_work_ids=[1, 2], exact_list=True,
        )

        assert combined["total"] == 2, "按编号逐个核对应能找到 1 和 2 的原交接"
        assert exact["total"] == 0, "不存在同时收 1、2 的单张交接单"
        assert combined["重复进场作品ID"] == []
        assert combined["has_duplicate_entry"] is False


class TestNoDuplicateEntryAcrossEntrances:
    """从展览策划入口和作品创作入口来回操作，也不会重复进场。"""

    def test_full_round_trip(self, exhibition_id):
        bad = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,999", "")
        assert bad["ok"] is False
        first_handover_no = bad["handover"]["交接单编号"]

        good = exhibition_loan.apply_exhibition_relations(exhibition_id, "2", "")
        assert good["ok"] is True

        detail = exhibition_loan.work_loan_detail(1)
        assert detail["有效展期"] == [PERIOD]

        resent = exhibition_loan.apply_exhibition_relations(exhibition_id, "1,2", "")
        assert resent["is_duplicate"] is True
        assert resent["duplicate_entry"] is False

        # 1 号仍然只在原交接单里，2 号只在补件单里。
        rows = _handovers_for(exhibition_id)
        assert len(rows) == 2
        assert rows[0]["交接单编号"] == first_handover_no
        assert [h["作品ID列表"] for h in rows] == [[1], [2]]
