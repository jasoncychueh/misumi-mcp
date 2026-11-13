"""TermsStore：CAD 條款同意紀錄的唯一擁有者，涵蓋使用者之間的隔離、紀錄的累加與跨行程的即時可見。"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from fakes import make_terms_store
from fakes.auth_children import accept_terms_child
from fakes.processes import Child, new_event, wait_for_event
from misumi_mcp.auth.terms import TermId

ACCEPTED_AT = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)


@pytest.mark.case("T-64")
@pytest.mark.asyncio
async def test_accepted_contains_a_term_right_after_it_is_accepted(built, settings):
    terms = make_terms_store(built, settings)
    assert await terms.accepted("FIXUSRA") == frozenset(), "a new data dir already has consent"

    await terms.accept("FIXUSRA", {TermId.MISUMI_CAD}, ACCEPTED_AT)

    assert TermId.MISUMI_CAD in await terms.accepted("FIXUSRA")


@pytest.mark.case("T-64")
@pytest.mark.asyncio
async def test_accepting_another_term_later_keeps_the_earlier_one(built, settings):
    terms = make_terms_store(built, settings)
    await terms.accept("FIXUSRA", {TermId.MISUMI_CAD}, ACCEPTED_AT)

    await terms.accept("FIXUSRA", {TermId.CADENAS}, ACCEPTED_AT)

    assert await terms.accepted("FIXUSRA") == frozenset({TermId.MISUMI_CAD, TermId.CADENAS}), (
        "a later acceptance overwrote an earlier one for the same user"
    )


@pytest.mark.case("T-64")
@pytest.mark.asyncio
async def test_consent_of_one_user_code_does_not_affect_another(built, settings):
    terms = make_terms_store(built, settings)

    await terms.accept("FIXUSRA", {TermId.MISUMI_CAD, TermId.SMC_EULA}, ACCEPTED_AT)

    assert await terms.accepted("FIXUSRB") == frozenset(), (
        "another user code inherited consent it never gave"
    )


@pytest.mark.case("T-64")
@pytest.mark.asyncio
async def test_consent_survives_reopening_the_terms_file(built, settings):
    await make_terms_store(built, settings).accept("FIXUSRA", {TermId.CADENAS}, ACCEPTED_AT)

    reopened = make_terms_store(built, settings)

    assert await reopened.accepted("FIXUSRA") == frozenset({TermId.CADENAS}), (
        "consent was not kept after the terms file was reopened"
    )


@pytest.mark.case("T-91")
@pytest.mark.asyncio
async def test_consent_recorded_by_another_process_is_visible_immediately(built, settings):
    terms = make_terms_store(built, settings)
    assert await terms.accepted("FIXUSRA") == frozenset()

    worker = Child(
        accept_terms_child,
        settings.data_dir,
        [("FIXUSRA", ["misumi_cad"], ACCEPTED_AT)],
    ).start()
    assert await worker.result() == 1

    assert TermId.MISUMI_CAD in await terms.accepted("FIXUSRA"), (
        "consent recorded by another process was not visible to this process"
    )


@pytest.mark.case("T-91")
@pytest.mark.asyncio
async def test_simultaneous_consents_from_two_processes_all_survive(built, settings):
    first_records = [
        (f"FIXUSRA{index:02d}", ["misumi_cad"], ACCEPTED_AT) for index in range(15)
    ] + [("FIXUSRSHR", ["misumi_cad"], ACCEPTED_AT)]
    second_records = [
        (f"FIXUSRB{index:02d}", ["cadenas", "smc_eula"], ACCEPTED_AT) for index in range(15)
    ] + [("FIXUSRSHR", ["cadenas"], ACCEPTED_AT)]

    # 兩個行程都就緒後才同時開始寫入，讓它們真的在競爭同一個條款檔。
    ready_a, ready_b, go = new_event(), new_event(), new_event()
    workers = [
        Child(accept_terms_child, settings.data_dir, first_records, ready_a, go).start(),
        Child(accept_terms_child, settings.data_dir, second_records, ready_b, go).start(),
    ]
    await wait_for_event(ready_a)
    await wait_for_event(ready_b)
    go.set()

    assert await workers[0].result() == len(first_records)
    assert await workers[1].result() == len(second_records)

    expected: dict[str, set[TermId]] = {}
    for user_code, values, _ in first_records + second_records:
        expected.setdefault(user_code, set()).update(TermId(value) for value in values)

    terms = make_terms_store(built, settings)
    for user_code, term_ids in expected.items():
        assert await terms.accepted(user_code) == frozenset(term_ids), (
            f"a consent record for {user_code} was lost in the concurrent writes"
        )
