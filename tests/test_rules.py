"""規則沙盒：以錄下的 CADENAS 規則檔計算 vars，並確認子行程的隔離與回收。

所有規則 JS 都經由 RuleEvaluator 在子行程中執行；測試本身不求值任何規則程式碼。
lookup（只保留三個樣本的型別）與 expected_vars.json（錄製時在伺服器驗證通過的 vars）在
tests/fixtures/cadenas/；service 與規則檔是 CADENAS 的程式碼，不放進 repo，由
fakes.cadenas_assets 下載到本機快取，下載不到時整個模組略過。引擎缺少時測試失敗，不略過。
"""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import pytest

from fakes import settings_for
from fakes.cadenas_assets import vona_path
from misumi_mcp.cad.models import (
    RuleEngineUnavailable,
    RuleEvaluationFailed,
    RulesFormatChanged,
)
from misumi_mcp.cad.rules import RuleEvaluator

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "cadenas"
SERVICE = vona_path("find_type/find_type_service.js")
LOOKUP_FILES = {
    "MGCLB": vona_path("lookup/m.js"),
    "C-VUF": vona_path("lookup/c.js"),
    "C-UH": vona_path("lookup/c.js"),
}
RULE_FILES = {
    "MGCLB12-10": vona_path("rules/metric/34_cylinders/mgclf_asmtab.prj.js"),
    "C-VUF5-15": vona_path("rules/metric/29_springs/c_vur.prj.js"),
    "C-UH4-5": vona_path("rules/metric/29_springs/c_um.prj.js"),
}
SAMPLES = [("MGCLB12-10", "MGCLB"), ("C-VUF5-15", "C-VUF"), ("C-UH4-5", "C-UH")]
EXPECTED = json.loads((FIXTURES / "expected_vars.json").read_text(encoding="utf-8"))

# 子行程內的探測：型別 T 的兩個字串分別記錄 require 與三個網路／行程相關全域的型別。
PROBE_SOURCE = (
    'var LOOKUP = {"T": [typeof require, '
    '[typeof process, typeof fetch, typeof XMLHttpRequest].join("|")]};'
)
INFINITE_LOOP_SOURCE = "while (true) {}\nvar LOOKUP = {};"
MEMORY_GROWTH_SOURCE = (
    'var keep = [];\nwhile (true) { keep.push("x".repeat(1 << 20)); }\nvar LOOKUP = {};'
)
TIME_LIMIT_SECONDS = 1.0
TIME_LIMIT_GRACE_SECONDS = 2.0
MACHINE_SLACK_SECONDS = 8.0


def read_text(path: Path) -> str:
    return path.read_bytes().decode("utf-8")


def make_rules(data_dir: Path, **overrides: object) -> RuleEvaluator:
    return RuleEvaluator(settings_for(data_dir, **overrides))


def service_whose_find_type_returns_two_mebibytes() -> str:
    """錄下的 service，另加一個 findType，其回傳值是 2 MiB 的字串（只有回應本身大，請求很小）。"""
    source = read_text(SERVICE)
    cut = source.rindex("if(window.HOSTNAME")
    override = "function findType(pn){ return 'x'.repeat(2 << 20); }\r\n"
    return source[:cut] + override + source[cut:]


# ---- 錄製的規則：找型別、查 LOOKUP、計算 vars ---------------------------------


@pytest.mark.case("T-70")
@pytest.mark.asyncio
async def test_recorded_service_resolves_the_type_of_each_sample_part_number(data_dir):
    rules = make_rules(data_dir)
    service = read_text(SERVICE)

    async with rules.session() as session:
        await session.load_service(service)
        found = {part: await session.find_type(part) for part, _ in SAMPLES}

    assert found == {part: type_name for part, type_name in SAMPLES}


@pytest.mark.case("T-70")
@pytest.mark.asyncio
async def test_lookup_returns_the_recorded_prj_and_rule_name_for_each_sample_type(data_dir):
    rules = make_rules(data_dir)

    async with rules.session() as session:
        for part, type_name in SAMPLES:
            result = await session.lookup(read_text(LOOKUP_FILES[type_name]), type_name)
            expected = EXPECTED[part]
            assert result == (expected["prj"], expected["rule_file"])


@pytest.mark.case("T-70")
@pytest.mark.asyncio
async def test_lookup_returns_none_for_a_type_that_is_not_in_the_table(data_dir):
    rules = make_rules(data_dir)

    async with rules.session() as session:
        result = await session.lookup(read_text(LOOKUP_FILES["MGCLB"]), "MZZZ9")

    assert result is None


@pytest.mark.case("T-70")
@pytest.mark.asyncio
async def test_run_rule_computes_the_vars_the_validation_service_accepted(data_dir):
    rules = make_rules(data_dir)
    service = read_text(SERVICE)

    for part, type_name in SAMPLES:
        async with rules.session() as session:
            await session.load_service(service)
            resolved = await session.find_type(part)
            assert resolved == type_name
            prj, _rule_name = await session.lookup(read_text(LOOKUP_FILES[type_name]), type_name)
            vars_ = await session.run_rule(read_text(RULE_FILES[part]), part, type_name, prj)

        assert vars_ == EXPECTED[part]["vars"], part


@pytest.mark.case("T-70")
@pytest.mark.asyncio
async def test_a_service_without_the_jquery_banner_is_a_format_change(data_dir):
    rules = make_rules(data_dir)
    service = read_text(SERVICE)
    without_banner = "".join(
        line for line in service.splitlines(keepends=True) if "/*! jQuery v" not in line
    )
    assert without_banner != service

    async with rules.session() as session:
        with pytest.raises(RulesFormatChanged) as info:
            await session.load_service(without_banner)

    assert info.value.marker == "jquery_banner"


@pytest.mark.case("T-70")
@pytest.mark.asyncio
async def test_a_service_without_the_trailing_autostart_is_a_format_change(data_dir):
    rules = make_rules(data_dir)
    service = read_text(SERVICE)
    without_autostart = service[: service.rindex("if(window.HOSTNAME")]
    assert "if(window.HOSTNAME" not in without_autostart
    assert without_autostart.rstrip().endswith("}")

    async with rules.session() as session:
        with pytest.raises(RulesFormatChanged) as info:
            await session.load_service(without_autostart)

    assert info.value.marker == "onpn_autostart"


# ---- 沙盒：全域、時限、記憶體、失敗後的狀態與回收 ----------------------------------


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_rule_code_sees_no_module_loader_process_or_network_globals(data_dir):
    rules = make_rules(data_dir)

    async with rules.session() as session:
        result = await session.lookup(PROBE_SOURCE, "T")

    assert result == ("undefined", "undefined|undefined|undefined")


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_an_infinite_loop_ends_within_the_time_limit_plus_grace_as_evaluation_failure(
    data_dir,
):
    rules = make_rules(data_dir, rules_eval_timeout_seconds=TIME_LIMIT_SECONDS)

    started = time.monotonic()
    with pytest.raises(RuleEvaluationFailed) as info:
        async with rules.session() as session:
            await session.lookup(INFINITE_LOOP_SOURCE, "T")
    elapsed = time.monotonic() - started

    assert info.value.reason == "timeout"
    assert elapsed < TIME_LIMIT_SECONDS + TIME_LIMIT_GRACE_SECONDS + MACHINE_SLACK_SECONDS
    assert rules.active_workers == 0


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_unbounded_memory_growth_ends_as_evaluation_failure_with_no_worker_left(data_dir):
    rules = make_rules(data_dir, rules_memory_limit_mb=32, rules_eval_timeout_seconds=5)

    with pytest.raises(RuleEvaluationFailed) as info:
        async with rules.session() as session:
            await session.lookup(MEMORY_GROWTH_SOURCE, "T")

    assert info.value.reason in {"out_of_memory", "worker_exited"}
    assert rules.active_workers == 0


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_a_failed_session_refuses_further_calls_and_a_new_session_works(data_dir):
    rules = make_rules(data_dir, rules_eval_timeout_seconds=TIME_LIMIT_SECONDS)

    async with rules.session() as session:
        with pytest.raises(RuleEvaluationFailed):
            await session.lookup(INFINITE_LOOP_SOURCE, "T")
        with pytest.raises(RuleEvaluationFailed):
            await session.lookup(PROBE_SOURCE, "T")

    assert rules.active_workers == 0

    async with rules.session() as fresh:
        assert await fresh.lookup(PROBE_SOURCE, "T") == (
            "undefined",
            "undefined|undefined|undefined",
        )


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_a_normal_exit_from_the_session_leaves_no_worker_running(data_dir):
    rules = make_rules(data_dir)

    async with rules.session() as session:
        assert rules.active_workers == 1
        await session.lookup(PROBE_SOURCE, "T")

    assert rules.active_workers == 0


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_cancelling_the_caller_during_an_evaluation_leaves_no_worker_running(data_dir):
    """呼叫者的 task 在規則求值進行中被取消：取消傳出之後，子行程已經結束並回收。

    規則是無窮迴圈，時限設成遠大於測試的等待時間，所以結束只可能來自取消。
    """
    rules = make_rules(data_dir, rules_eval_timeout_seconds=30)
    entered = asyncio.Event()

    async def evaluate() -> None:
        async with rules.session() as session:
            entered.set()
            await session.lookup(INFINITE_LOOP_SOURCE, "T")

    caller = asyncio.ensure_future(evaluate())
    await asyncio.wait_for(entered.wait(), timeout=30)
    caller.cancel()

    with pytest.raises(asyncio.CancelledError):
        await caller
    assert rules.active_workers == 0


@pytest.mark.case("T-71")
@pytest.mark.asyncio
async def test_a_reply_line_over_one_mebibyte_is_a_protocol_failure_and_no_worker_is_left(
    data_dir,
):
    """規則回傳的字串超過一 MiB，回應的單行超過父行程的讀取上限：失敗的原因是協定錯誤，子行程已回收。

    請求行很小（service 原始碼只多一個小函式），超過上限的只有回應。
    """
    rules = make_rules(data_dir)
    service = service_whose_find_type_returns_two_mebibytes()

    with pytest.raises(RuleEvaluationFailed) as info:
        async with rules.session() as session:
            await session.load_service(service)
            await session.find_type("MGCLB12-10")

    assert info.value.reason == "protocol"
    assert rules.active_workers == 0


# ---- 引擎無法載入 -------------------------------------------------------------


@pytest.mark.case("T-72")
@pytest.mark.asyncio
async def test_an_engine_module_that_cannot_be_imported_refuses_the_session(data_dir):
    unavailable = RuleEvaluator(
        settings_for(data_dir), engine_module="misumi_mcp_no_such_js_engine_module"
    )

    with pytest.raises(RuleEngineUnavailable):
        async with unavailable.session():
            pass

    assert unavailable.active_workers == 0
