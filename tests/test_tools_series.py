"""系列與組型號工具：get_series 與 resolve_part_number 的回應、規格驗證、剩餘選擇與不完整判定。

假服務依查詢字串回傳錄製的 MISUMI 回應（tests/fixtures/）。實際錄製的資料沒有部分情境的前提，
所以以錄製的回應為藍本衍生 *_synthetic.json，衍生方式寫在使用它的測試 docstring 中。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from mcp.server.fastmcp import FastMCP

from fakes import call_tool
from fakes.catalog import (
    PART_NUMBER_PATH,
    SERIES_PATH,
    fixture_json,
    has,
    make_catalog_api,
    make_series_mcp,
    query_is,
    serve,
)
from misumi_mcp.api.errors import ApiError
from misumi_mcp.tools.series import register_series_tools

WAIT = 10  # 單一呼叫的牆鐘上限（秒）；只用來避免測試卡住，不是被測的行為。
LHFRW = "110300027150"
SFJ = "110302634310"
DR4 = "mig00000000017876"
JP_NO_LUBE = "mig00000000000679"
SFJ_FC = "00000327985"  # 追加1處平面 [FC]
SFJ_A = "00000327984"  # [FC] A指定
SFJ_SC = "00000328002"  # 追加1處扳手槽 [SC]
SFJ_VC = "00000328003"  # 追加1處V溝槽 [VC]
ALTERATION_CODES = (SFJ_FC, SFJ_A, SFJ_SC, SFJ_VC)
SFJ_L = "00000004019"  # 長度 L：數值欄，範圍隨軸徑與其他輸入改變
SFJ_D = "00000004017"  # 軸徑 D：離散欄位
SFJ_D6 = "mig00000000016502"  # 軸徑 D 的值 6
SFJ_HOLE = "00000004018"  # 軸嵌合公差
SFJ_TYPE = "typeCode"
# 錄製的 SFJ6-100 完整型號所選的非加工選項（不含 FC、A）：材質、熱處理、表面處理、軸徑、長度、軸嵌合公差、硬度、類型
SFJ_EIGHT = {
    "00000004014": "00000004014.p!00003",
    "00000004015": "b",
    "00000004016": "a",
    "00000004017": SFJ_D6,
    "00000004019": "100",
    "00000004018": "d",
    "jp000000022": "202408061610126733536384",
    "typeCode": "SFJ",
}


async def _bounded(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, WAIT)


def _only_dr4(r: Any) -> bool:
    return r.query.get("00000004087") == DR4 and "typeCode" not in r.query


def _dr4_and_typelhfrw(r: Any) -> bool:
    return (
        r.query.get("typeCode") == "LHFRW"
        and "00000004087" in r.query
        and "jp000048431" not in r.query
    )


def _serve_lhfrw(upstream: Any, base: str = "part_number_search_lhfrw_base.json") -> None:
    """LHFRW 系列的路由：基礎回應、dr=4 縮小、dr=4+LHFRW、完整型號、無型號組合、子值縮小與系列詳情。"""
    serve(upstream, PART_NUMBER_PATH, base)
    serve(upstream, PART_NUMBER_PATH, "part_number_search_lhfrw_dr4.json", when=_only_dr4)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_dr4_typelhfrw.json",
        when=_dr4_and_typelhfrw,
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_complete.json",
        when=has("jp000048431"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_dr4_nomatch.json",
        when=query_is("typeCode", "LHFRWM"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_child_code.json",
        when=has("00000145925"),
    )
    serve(upstream, SERIES_PATH, "series_detail_lhfrw.json", when=query_is("field", "@detail"))


def _serve_sfj(upstream: Any) -> None:
    """SFJ6-100 系列的路由：無型號的基礎回應、SFJ6-100 基礎、FC／A／SC／VC 的各種縮小組合。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_base.json",
        when=lambda r: "partNumber" not in r.query,
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100.json",
        when=lambda r: "partNumber" in r.query and not any(c in r.query for c in ALTERATION_CODES),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc10.json",
        when=lambda r: (
            r.query.get(SFJ_FC) == "10" and SFJ_A not in r.query and SFJ_SC not in r.query
        ),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc10_a500.json",
        when=lambda r: (
            r.query.get(SFJ_FC) == "10" and r.query.get(SFJ_A) == "500" and SFJ_SC not in r.query
        ),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_a500_only.json",
        when=lambda r: r.query.get(SFJ_A) == "500" and SFJ_FC not in r.query,
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc1.json",
        when=query_is(SFJ_FC, "1"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc10_a500_sc10_vc5.json",
        when=has(SFJ_SC),
    )


def _spec_codes(fixture: str) -> set[str]:
    return {f["specCode"] for f in fixture_json(fixture)["partNumberSpecList"]}


@pytest.mark.case("T-26")
@pytest.mark.asyncio
async def test_get_series_returns_spec_columns_values_three_d_flag_and_plain_text_summary(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "get_series", {"series_code": LHFRW}))

    assert result["series_code"] == LHFRW
    assert result["brand_code"] == "MSM1"
    assert result["category_code"] == "M0104000000"
    assert result["has_3d_cad"] is True
    assert {s["spec_code"] for s in result["specs"]} == _spec_codes(
        "part_number_search_lhfrw_base.json"
    )
    spec = next(s for s in result["specs"] if s["spec_code"] == "00000144101")
    labels = [v["label"] for v in spec["values"]]
    assert "鐵 / 相當於SUJ2" in labels, "a child value must be labelled 父值 / 子值 in tool output"
    assert "鐵" not in labels, "a parent that has child values is not listed as a value of its own"
    assert "相當於SUS440C" in labels
    summary = result["spec_summary"]
    assert isinstance(summary, str) and "<" not in summary and ">" not in summary, (
        "the spec summary still contains HTML tags"
    )
    assert "型式" in summary, "the specification table text is missing from the summary"


@pytest.mark.case("T-26")
@pytest.mark.asyncio
async def test_get_series_for_a_nonexistent_series_returns_an_error_that_suggests_search_parts(
    built, data_dir, upstream, clock
):
    serve(
        upstream,
        SERIES_PATH,
        "series_detail_nonexistent.json",
        when=query_is("seriesCode", "110399999999"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_nonexistent_series.json",
        when=query_is("seriesCode", "110399999999"),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "get_series", {"series_code": "110399999999"}))

    assert isinstance(result.get("error"), str) and "search_parts" in result["error"], (
        "the error for a missing series does not suggest search_parts"
    )


@pytest.mark.case("T-27")
@pytest.mark.asyncio
async def test_specs_that_uniquely_determine_a_part_return_it_complete(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": LHFRW,
                "specs": {"00000004087": DR4, "typeCode": "LHFRW", "jp000048431": JP_NO_LUBE},
            },
        )
    )

    assert result["complete"] is True, f"a unique combination came back incomplete: {result}"
    assert result["part_number"] == "LHFRW4"
    assert result["brand_code"] == "MSM1", (
        "the brand is taken from the series detail when the part row lacks it"
    )


@pytest.mark.case("T-28")
@pytest.mark.asyncio
async def test_selected_spec_is_listed_as_selected_and_not_as_open_even_with_many_visible_values(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "specs": {"00000004087": DR4}})
    )

    assert result["complete"] is False
    selected = {s["spec_code"]: s for s in result["selected_specs"]}
    assert set(selected) == {"00000004087"}
    assert DR4 in [v["value"] for v in selected["00000004087"]["values"]], (
        "the chosen value is not attached"
    )
    open_specs = {s["spec_code"]: s for s in result["open_specs"]}
    assert set(open_specs) == {
        "SP851373",
        "jp000006623",
        "jp000006626",
        "jp000048431",
        "typeCode",
    }, "open specs are the remaining fields with two or more visible values"
    assert len(open_specs["typeCode"]["values"]) == 6, (
        "only the visible (hiddenFlag 0) values are listed as open"
    )
    fixed = {s["spec_code"] for s in result["fixed_specs"]}
    assert fixed == {
        "00000004089",
        "00000144101",
        "00000145925",
        "00000004088",
        "00000004094",
        "jp000006625",
        "jp000006627",
        "jp000006629",
    }, "fields with exactly one visible value are fixed"
    listed = set(selected) | set(open_specs) | fixed
    assert len(listed) == len(selected) + len(open_specs) + len(fixed), (
        "a field appears in more than one section"
    )


@pytest.mark.case("T-28")
@pytest.mark.asyncio
async def test_numeric_value_given_by_the_agent_is_listed_as_selected_and_not_as_open_or_fixed(
    built, data_dir, upstream, clock
):
    """Recorded response: part_number_search_sfj_l123_typecode.json (SFJ with L=123 and typeCode SFJ). L has three
    listed values and 123 is not one of them; MISUMI echoes 123 as the numeric value of L."""
    _serve_sfj(upstream)
    _serve_sfj_l123(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_L: "123", SFJ_TYPE: "SFJ"}},
        )
    )

    assert "error" not in result, f"the in-range numeric value was refused: {result}"
    assert result["complete"] is False
    selected = {s["spec_code"]: s for s in result["selected_specs"]}
    assert SFJ_L in selected, (
        "a numeric value the agent gave is not listed among the selected specs"
    )
    assert set(selected[SFJ_L]) == {"spec_code", "name", "values"}, (
        f"unexpected selected entry: {selected[SFJ_L]}"
    )
    assert selected[SFJ_L]["values"] == [{"value": "123", "label": "123"}], (
        "the given value is not attached as 123"
    )
    assert SFJ_L not in {s["spec_code"] for s in result["open_specs"]}, (
        "a numeric value the agent gave is still listed as open"
    )
    assert SFJ_L not in {s["spec_code"] for s in result["fixed_specs"]}, (
        "a numeric value the agent gave is listed as fixed"
    )
    assert upstream.count(PART_NUMBER_PATH) == 2, (
        "more than the base and narrowed requests were sent"
    )
    assert result.get("dependent_specs", []) == [], (
        "dependent specs were reported for a response the check did not run on"
    )
    numeric = next((n for n in result["numeric_specs"] if n["spec_code"] == SFJ_L), None)
    assert numeric is not None, "the numeric field given by the agent is missing from numeric_specs"
    assert str(numeric["value"]) == "123", "the given numeric value is not reported"


@pytest.mark.case("T-29")
@pytest.mark.asyncio
async def test_candidates_are_listed_when_ten_or_fewer_rows_remain(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000004087": DR4, "typeCode": "LHFRW"}},
        )
    )

    assert result["complete"] is False
    assert set(result["candidates"]) == {"LHFRW4", "LHFRW4G", "LHFRW4H", "LHFRW4L"}


@pytest.mark.case("T-29")
@pytest.mark.asyncio
async def test_candidates_key_is_absent_when_more_than_ten_rows_remain(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "specs": {"00000004087": DR4}})
    )

    assert result["complete"] is False
    assert "candidates" not in result, "candidates were listed although 24 rows remain"


@pytest.mark.case("T-30")
@pytest.mark.asyncio
async def test_open_spec_lists_at_most_thirty_values_and_counts_the_rest(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_lhfrw_typecode31_synthetic.json).

    No recorded series has a field with more than 30 listed values (the largest real field, typeCode of
    LHFRW, has 27). This fixture is the recorded LHFRW base response with four synthetic leaf values
    (SYNTHTYPE01..04, copies of the last real typeCode value) appended to typeCode, so typeCode has 31
    visible values. Only the count is synthetic; every other field is the recorded data.
    """
    _serve_lhfrw(upstream, base="part_number_search_lhfrw_typecode31_synthetic.json")
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "specs": {}})
    )

    assert result["complete"] is False
    type_code = next(s for s in result["open_specs"] if s["spec_code"] == "typeCode")
    assert len(type_code["values"]) == 30, "more than 30 visible values were listed"
    assert type_code["more_count"] == 1, "the 31st value is not counted in more_count"


@pytest.mark.case("T-31")
@pytest.mark.asyncio
async def test_numeric_field_reports_min_max_step_and_rejects_values_out_of_range_or_step(
    built, data_dir, upstream, clock
):
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))
    length = {"00000004019": "5"}

    base = await _bounded(call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {}}))
    numeric = next(n for n in base["numeric_specs"] if n["spec_code"] == "00000004019")
    assert numeric["ranges"] == [{"min": 10, "max": 1500, "step": 1}]

    below = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": length})
    )
    assert below["problem"] == "out_of_range" and below["spec_code"] == "00000004019"
    assert below["ranges"] == [{"min": 10, "max": 1500, "step": 1}], (
        "the error does not carry the allowed range"
    )

    off_step = await _bounded(
        call_tool(
            mcp, "resolve_part_number", {"series_code": SFJ, "specs": {"00000004019": "100.5"}}
        )
    )
    assert off_step["problem"] == "out_of_range", "a value off the step was accepted"


@pytest.mark.case("T-31")
@pytest.mark.asyncio
async def test_option_value_below_its_minimum_is_refused_before_any_part_is_returned(
    built, data_dir, upstream, clock
):
    # Below the option's min (2), MISUMI answers the complete SFJ6-100 with no FC applied (fixture
    # part_number_search_sfj6_100_fc1). The tool must refuse before it can return that part.
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_FC: "1"}, "part_number": "SFJ6-100"},
        )
    )

    assert "error" in result, "a silently ignored option value was accepted"
    assert result.get("complete") is not True and result.get("part_number") != "SFJ6-100"


@pytest.mark.case("T-32")
@pytest.mark.asyncio
async def test_display_text_resolves_to_the_same_result_as_the_value_code(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    by_code = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": LHFRW,
                "specs": {"00000004087": DR4, "typeCode": "LHFRW", "jp000048431": JP_NO_LUBE},
            },
        )
    )
    by_text = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": LHFRW,
                "specs": {"00000004087": "4", "typeCode": "LHFRW", "jp000048431": "無"},
            },
        )
    )

    assert by_text == by_code, (
        "a display-text spec did not resolve to the same result as its value code"
    )
    assert by_text["complete"] is True and by_text["part_number"] == "LHFRW4"


@pytest.mark.case("T-32")
@pytest.mark.asyncio
async def test_value_that_is_not_an_option_is_rejected_with_the_available_choices(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp, "resolve_part_number", {"series_code": LHFRW, "specs": {"typeCode": "NOSUCHTYPE"}}
        )
    )

    assert result["problem"] == "invalid_value"
    assert result["spec_code"] == "typeCode" and result["value"] == "NOSUCHTYPE"
    assert {"value": "LHFRW", "label": "LHFRW"} in result["choices"], (
        "the valid choices were not listed"
    )


@pytest.mark.case("T-34")
@pytest.mark.asyncio
async def test_incomplete_part_returns_incomplete_with_remaining_choices_and_complete_part_returns_complete(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    partial = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000004087": DR4, "typeCode": "LHFRW"}},
        )
    )
    complete = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": LHFRW,
                "specs": {"00000004087": DR4, "typeCode": "LHFRW", "jp000048431": JP_NO_LUBE},
            },
        )
    )

    assert partial["complete"] is False
    assert partial.get("candidates") or partial.get("open_specs") or partial.get("fixed_specs"), (
        "an incomplete part gives no remaining choices"
    )
    assert complete["complete"] is True and complete["part_number"] == "LHFRW4"


@pytest.mark.case("T-34")
@pytest.mark.asyncio
async def test_part_number_prefix_is_incomplete_and_a_complete_part_number_is_complete(
    built, data_dir, upstream, clock
):
    """Recorded responses: part_number_search_lhfrw_partnumber_prefix.json (partNumber LHFRW: 60 rows, not complete)
    and part_number_search_lhfrw4_complete.json (partNumber LHFRW4: one row, complete). The arrays of rows are
    trimmed to two rows and one row; every field and value list is recorded data."""
    _serve_lhfrw(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_partnumber_prefix.json",
        when=query_is("partNumber", "LHFRW"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw4_complete.json",
        when=query_is("partNumber", "LHFRW4"),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    partial = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "part_number": "LHFRW"})
    )
    complete = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "part_number": "LHFRW4"})
    )

    assert partial["complete"] is False
    assert partial.get("open_specs"), "an incomplete part number gives no remaining choices"
    assert complete["complete"] is True and complete["part_number"] == "LHFRW4"


@pytest.mark.case("T-92")
@pytest.mark.asyncio
async def test_each_value_valid_but_no_combination_returns_no_match_with_specs_and_choices(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000004087": DR4, "typeCode": "LHFRWM"}},
        )
    )

    assert result.get("problem") == "no_match", f"expected no_match, got {result}"
    assert "typeCode" in result["specs"] and "00000004087" in result["specs"]
    assert set(result["choices"]) >= {"00000004087", "typeCode"}, (
        "the choices are not keyed by spec code"
    )
    assert {"value": "LHFRWM", "label": "LHFRWM"} in result["choices"]["typeCode"]
    assert isinstance(result.get("error"), str) and result["error"].strip()


@pytest.mark.case("T-96")
@pytest.mark.asyncio
async def test_one_part_with_an_undetermined_option_is_incomplete_and_lists_the_missing_field(
    built, data_dir, upstream, clock
):
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_FC: "10"}, "part_number": "SFJ6-100"},
        )
    )

    assert result["complete"] is False
    assert result["total_count"] == 1
    missing = next(n for n in result["numeric_specs"] if n["spec_code"] == SFJ_A)
    assert missing["value"] is None, "the missing A option is not reported as unset"
    assert missing["optional"] is True, "an alteration option is reported as optional"


@pytest.mark.case("T-110")
@pytest.mark.asyncio
async def test_child_value_by_composite_label_or_own_text_gives_the_same_result_as_its_code(
    built, data_dir, upstream, clock
):
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    by_code = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000145925": "00000145925.b!00008"}},
        )
    )
    by_composite = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000145925": "有表面處理 / 鍍低溫黑色鉻"}},
        )
    )
    by_own_text = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000145925": "鍍低溫黑色鉻"}},
        )
    )

    assert by_composite == by_code
    assert by_own_text == by_code, "a child text unique in its field did not resolve to its code"


@pytest.mark.case("T-110")
@pytest.mark.asyncio
async def test_child_text_under_two_parents_is_ambiguous_and_lists_both_composite_labels(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_lhfrw_dupchild_synthetic.json).

    No recorded series repeats a child display text under two parents. This fixture is the recorded LHFRW
    base response with one synthetic child value, 鍍低溫黑色鉻, added under the existing parent 無表面處理
    (00000145925.a). The recorded parent 有表面處理 already has a child with that text, so the text now
    appears under two parents. Only that child entry is synthetic; every other value is recorded data.
    """
    _serve_lhfrw(upstream, base="part_number_search_lhfrw_dupchild_synthetic.json")
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "specs": {"00000145925": "鍍低溫黑色鉻"}},
        )
    )

    assert result.get("problem") == "ambiguous_value", f"expected ambiguous_value, got {result}"
    assert result["spec_code"] == "00000145925" and result["value"] == "鍍低溫黑色鉻"
    assert set(result["candidates"]) == {"無表面處理 / 鍍低溫黑色鉻", "有表面處理 / 鍍低溫黑色鉻"}


def _alteration_ranges(fixture: str) -> dict[str, list[tuple[int, int]]]:
    raw = fixture_json(fixture)
    return {
        a["specCode"]: [
            (r["minValue"], r["maxValue"]) for r in a["numericSpec"]["specValueRangeList"]
        ]
        for a in raw["alterationSpecList"]
        if a["specCode"] in ALTERATION_CODES
    }


@pytest.mark.case("T-112")
@pytest.mark.asyncio
async def test_option_out_of_range_under_another_option_is_refused_with_the_range_it_has_with_that_option(
    built, data_dir, upstream, clock
):
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_FC: "10", SFJ_A: "500"}, "part_number": "SFJ6-100"},
        )
    )

    assert result.get("problem") == "out_of_range", f"expected out_of_range, got {result}"
    assert result["spec_code"] == SFJ_A and result["value"] == "500"
    assert result["ranges"] == [{"min": 2, "max": 90, "step": 1}], (
        "the A option's allowed range under FC=10 is 2-90, not the unrestricted 2-898"
    )
    assert SFJ_FC in result["depends_on"], (
        "the refusal does not name the input the range depends on"
    )
    assert result.get("complete") is not True, "an over-range option produced a complete part"


@pytest.mark.case("T-113")
@pytest.mark.asyncio
async def test_more_numeric_inputs_than_the_check_limit_return_incomplete_with_a_hint_and_no_extra_requests(
    built, data_dir, upstream, clock
):
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))
    specs = {SFJ_FC: "10", SFJ_A: "500", SFJ_SC: "10", SFJ_VC: "5"}

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": specs, "part_number": "SFJ6-100"},
        )
    )

    assert result["complete"] is False
    hint = result.get("unaccepted_hint")
    assert isinstance(hint, str) and hint.strip(), "no unaccepted_hint for four numeric inputs"
    ranges = _alteration_ranges("part_number_search_sfj6_100_fc10_a500_sc10_vc5.json")
    for code, value in specs.items():
        assert value in hint, f"the hint does not mention the value {value} given for {code}"
        for low, high in ranges[code]:
            assert str(high) in hint, (
                f"the hint does not show the range of {code} in the narrowed response"
            )
    assert upstream.count(PART_NUMBER_PATH) <= 2, (
        "more than the base and narrowed requests were sent although the exclusion check was skipped"
    )


@pytest.mark.case("T-115")
@pytest.mark.asyncio
async def test_option_depending_on_another_input_is_reported_as_dependent_with_its_narrowed_range(
    built, data_dir, upstream, clock
):
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_FC: "10"}, "part_number": "SFJ6-100"},
        )
    )

    assert result["complete"] is False
    dependent = next((d for d in result["dependent_specs"] if d["spec_code"] == SFJ_A), None)
    assert dependent is not None, "the A option was not reported as dependent on FC"
    assert dependent["ranges"] == [{"min": 2, "max": 90, "step": 1}]
    assert dependent["depends_on"] == [SFJ_FC], "depends_on must list spec codes"
    assert upstream.count(PART_NUMBER_PATH) == 2, (
        "base and narrowed requests only: the exclusion for FC reuses the base response when no other input remains"
    )


NO_HIT_PART_NUMBER = "LHFRW999"  # 系列 LHFRW 之內沒有這個型號
MISSING_SERIES = "110399999999"
LIST_OPTION = (
    "00000328000"  # 變更L尺寸公差：清單選擇的加工選項（有 specValueList、沒有 numericSpec）
)
LIST_VALUE = "mig00000009001444"  # LKC


def _is_list_option_base_query(record: Any) -> bool:
    """基礎回應的查詢：帶型號、沒有任何規格值（包括清單選擇的加工選項）。"""
    return "partNumber" in record.query and not any(
        c in record.query for c in (*ALTERATION_CODES, LIST_OPTION)
    )


def _serve_list_option(upstream: Any) -> None:
    """SFJ6-100 帶清單選擇加工選項的路由：基礎回應，以及選了 LKC 的 FC=10 縮小回應。必須在 _serve_sfj 之後登記。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_listopt_synthetic.json",
        when=_is_list_option_base_query,
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc10_listopt_selected_synthetic.json",
        when=has(LIST_OPTION),
    )


@pytest.mark.case("T-131")
@pytest.mark.asyncio
async def test_part_number_with_no_hit_on_an_existing_series_returns_part_number_not_found(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_lhfrw_partnumber_nohit_synthetic.json).

    No recorded partNumber search returns zero hits for an existing series. This fixture is the recorded LHFRW
    complete response (part_number_search_lhfrw_complete.json) with the hit removed: totalCount 0, completeFlag
    and guide counts 0, partNumberList and cadIdList dropped (the no-match shape of the recorded
    part_number_search_lhfrw_dr4_nomatch.json). Everything else is the recorded data. The series exists, so
    series_detail_lhfrw.json answers the follow-up existence check.
    """
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_partnumber_nohit_synthetic.json",
        when=query_is("partNumber", NO_HIT_PART_NUMBER),
    )
    serve(upstream, SERIES_PATH, "series_detail_lhfrw.json", when=query_is("field", "@detail"))
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp, "resolve_part_number", {"series_code": LHFRW, "part_number": NO_HIT_PART_NUMBER}
        )
    )

    assert result.get("code") == "part_number_not_found", (
        f"expected part_number_not_found, got {result}"
    )
    assert isinstance(result.get("error"), str) and result["error"].strip()
    assert result.get("complete") is not True


@pytest.mark.case("T-131")
@pytest.mark.asyncio
async def test_part_number_on_a_missing_series_returns_series_not_found(
    built, data_dir, upstream, clock
):
    """The recorded responses for a nonexistent series (part_number_search_nonexistent_series.json and
    series_detail_nonexistent.json) are used unchanged; no synthetic fixture is needed for this case."""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_nonexistent_series.json",
        when=query_is("seriesCode", MISSING_SERIES),
    )
    serve(
        upstream,
        SERIES_PATH,
        "series_detail_nonexistent.json",
        when=query_is("seriesCode", MISSING_SERIES),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": MISSING_SERIES, "part_number": NO_HIT_PART_NUMBER},
        )
    )

    assert result.get("code") == "series_not_found", f"expected series_not_found, got {result}"
    message = result.get("error")
    assert isinstance(message, str) and ("search_parts" in message or "get_series" in message), (
        "the error for a missing series does not suggest confirming with search_parts or get_series"
    )


@pytest.mark.case("T-132")
@pytest.mark.asyncio
async def test_list_choice_option_is_listed_with_its_values_and_a_display_text_is_applied_as_selected(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURES (part_number_search_sfj6_100_listopt_synthetic.json and
    part_number_search_sfj6_100_fc10_listopt_selected_synthetic.json).

    No recorded response has a list-type alteration option (an alterationSpecList entry with specValueList and no
    numericSpec): every recorded SFJ6-100 alteration carries a numericSpec. This case uses the recorded entry
    00000328000 (變更L尺寸公差), which has one choice value (LKC) and an empty numericSpec shell, and removes its
    numericSpec so that it is a list-type option. The base response is derived from part_number_search_sfj6_100.json
    that way. The FC=10 narrowed response is derived from part_number_search_sfj6_100_fc10.json that way and also
    marks LKC and the option as selected, as MISUMI does for a chosen value. Everything else is the recorded data.
    """
    _serve_sfj(upstream)
    _serve_list_option(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": SFJ,
                "specs": {SFJ_FC: "10", LIST_OPTION: "LKC"},
                "part_number": "SFJ6-100",
            },
        )
    )

    assert result["complete"] is False
    option = next(
        (o for o in result.get("option_specs", []) if o["spec_code"] == LIST_OPTION), None
    )
    assert option is not None, f"the list option is missing from option_specs: {result}"
    assert option["name"] == "變更L尺寸公差"
    assert option["values"] == [{"value": LIST_VALUE, "label": "LKC"}], (
        "the choice values were not listed"
    )
    assert option["selected"] == LIST_VALUE, (
        "the display text LKC was not applied as the selected value"
    )


@pytest.mark.case("T-132")
@pytest.mark.asyncio
async def test_list_choice_value_given_by_code_gives_the_same_result_as_its_display_text(
    built, data_dir, upstream, clock
):
    """Uses the same SYNTHETIC FIXTURES as the test above; see its docstring."""
    _serve_sfj(upstream)
    _serve_list_option(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    by_text = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": SFJ,
                "specs": {SFJ_FC: "10", LIST_OPTION: "LKC"},
                "part_number": "SFJ6-100",
            },
        )
    )
    by_code = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": SFJ,
                "specs": {SFJ_FC: "10", LIST_OPTION: LIST_VALUE},
                "part_number": "SFJ6-100",
            },
        )
    )

    assert "error" not in by_code, f"the value given by code was refused: {by_code}"
    assert by_text == by_code, (
        "a display-text value did not resolve to the same result as its value code"
    )


@pytest.mark.case("T-132")
@pytest.mark.asyncio
async def test_list_choice_value_outside_the_options_is_rejected_with_the_choices(
    built, data_dir, upstream, clock
):
    """Uses the same SYNTHETIC FIXTURES as the first test above; see its docstring."""
    _serve_sfj(upstream)
    _serve_list_option(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {LIST_OPTION: "NOSUCH"}, "part_number": "SFJ6-100"},
        )
    )

    assert result.get("problem") == "invalid_value", f"expected invalid_value, got {result}"
    assert result["spec_code"] == LIST_OPTION and result["value"] == "NOSUCH"
    assert {"value": LIST_VALUE, "label": "LKC"} in result["choices"], (
        "the choices of the list option were not listed"
    )
    assert upstream.count(PART_NUMBER_PATH) == 1, (
        "a narrowed request was sent after the value was refused"
    )


@pytest.mark.case("T-133")
@pytest.mark.asyncio
async def test_in_range_value_the_narrowed_response_does_not_echo_returns_not_applied_with_its_range(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_sfj6_100_fc10_unechoed_synthetic.json).

    No recorded response silently ignores an in-range value: the recorded silent case
    (part_number_search_sfj6_100_fc1.json) uses FC=1, below the minimum, and is refused by the range check before any
    narrowed request. This fixture is the recorded FC=10 narrowed response (part_number_search_sfj6_100_fc10.json)
    with the echo of FC removed: numericSpec.specValue of FC (00000327985) is dropped, the shape the recorded FC=1
    response has for an ignored option. Its range stays 2-30. Everything else is the recorded data.
    """
    _serve_sfj(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc10_unechoed_synthetic.json",
        when=query_is(SFJ_FC, "10"),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_FC: "10"}, "part_number": "SFJ6-100"},
        )
    )

    assert result.get("problem") == "not_applied", f"expected not_applied, got {result}"
    assert result["spec_code"] == SFJ_FC and result["value"] == "10"
    assert result["ranges"] == [{"min": 2, "max": 30, "step": 1}], (
        "the error does not carry the range the narrowed response has for FC"
    )
    assert result.get("complete") is not True, "an unapplied option produced a complete part"
    assert upstream.count(PART_NUMBER_PATH) <= 2, (
        "requests were sent after the value was found unapplied"
    )


def _serve_sfj_l123(upstream: Any) -> None:
    """SFJ 的 L=123 與 typeCode=SFJ 的縮小回應（17 筆、未完整、L 有 echo）。必須在 _serve_sfj 之後登記。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_l123_typecode.json",
        when=lambda r: r.query.get(SFJ_L) == "123" and r.query.get(SFJ_TYPE) == "SFJ",
    )


def _serve_sfj_eight_narrow(upstream: Any) -> None:
    """只給非加工選項的 8 個輸入（不帶 partNumber）時完整的 SFJ6-100 縮小回應。必須在 _serve_sfj 之後登記。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_eight_narrow.json",
        when=lambda r: (
            "partNumber" not in r.query
            and r.query.get("00000004015") == "b"
            and r.query.get(SFJ_D) == SFJ_D6
        ),
    )


def _serve_sfj_fc10_a20(upstream: Any) -> None:
    """FC=10 與 A=20 的完整 SFJ6-100-FC10-A20 回應。必須在 _serve_sfj 之後登記。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_fc10_a20.json",
        when=lambda r: r.query.get(SFJ_FC) == "10" and r.query.get(SFJ_A) == "20",
    )


def _serve_sfj_detail(upstream: Any) -> None:
    """SFJ 系列的詳情（完整型號取得品牌代碼時使用）。"""
    serve(
        upstream,
        SERIES_PATH,
        "series_detail_sfj.json",
        when=lambda r: r.query.get("seriesCode") == SFJ and r.query.get("field") == "@detail",
    )


def _serve_sfj_out_of_range(upstream: Any) -> None:
    """L=1200 與 D=6 的縮小回應（0 筆），以及只給 D=6 時的回應（L 的範圍為 15–900）。必須在 _serve_sfj 之後登記。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_l1200_d6_nomatch.json",
        when=query_is(SFJ_L, "1200"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_d6_only.json",
        when=lambda r: (
            r.query.get(SFJ_D) == SFJ_D6 and SFJ_L not in r.query and SFJ_HOLE not in r.query
        ),
    )


def _serve_sfj_no_match(upstream: Any) -> None:
    """L=100、D=6、軸嵌合 b、類型 SFJ 的縮小回應（0 筆，L 沒有範圍），以及同組合不含 L 的回應（同樣 0 筆、
    沒有範圍）。必須在 _serve_sfj 之後登記。"""
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_l100_d6_f8_nomatch.json",
        when=lambda r: (
            r.query.get(SFJ_L) == "100"
            and r.query.get(SFJ_D) == SFJ_D6
            and r.query.get(SFJ_HOLE) == "b"
        ),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_d6_f8_nomatch.json",
        when=lambda r: (
            SFJ_L not in r.query and r.query.get(SFJ_D) == SFJ_D6 and r.query.get(SFJ_HOLE) == "b"
        ),
    )


@pytest.mark.case("T-134")
@pytest.mark.asyncio
async def test_option_code_given_without_part_number_is_applied_once_the_other_inputs_fix_the_part(
    built, data_dir, upstream, clock
):
    """Recorded responses: the SFJ base, the complete narrowing by the eight non-option inputs
    (part_number_search_sfj6_100_eight_narrow.json), the SFJ6-100 part response (part_number_search_sfj6_100.json),
    the complete SFJ6-100-FC10-A20 response (part_number_search_sfj6_100_fc10_a20.json), and the SFJ detail
    (series_detail_sfj.json). Everything is recorded data."""
    _serve_sfj(upstream)
    _serve_sfj_eight_narrow(upstream)
    _serve_sfj_fc10_a20(upstream)
    _serve_sfj_detail(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))
    options = {SFJ_FC: "10", SFJ_A: "20"}

    by_series = await _bounded(
        call_tool(
            mcp, "resolve_part_number", {"series_code": SFJ, "specs": {**SFJ_EIGHT, **options}}
        )
    )
    series_requests = upstream.requests(PART_NUMBER_PATH)
    by_part = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "part_number": "SFJ6-100", "specs": options},
        )
    )
    part_requests = upstream.requests(PART_NUMBER_PATH)[len(series_requests) :]

    deferred = [r for r in series_requests if "partNumber" in r.query and SFJ_FC in r.query]
    assert len(deferred) == 1, (
        "the option codes were not sent in exactly one request that names the part number"
    )
    assert deferred[0].query["partNumber"] == "SFJ6-100"
    assert SFJ_A in deferred[0].query, "the deferred request does not carry the second option code"
    repeated = set(SFJ_EIGHT) & set(deferred[0].query)
    assert not repeated, (
        f"the deferred request repeats dimension codes the part number already fixes: {repeated}"
    )
    assert len(series_requests) == len(part_requests) + 1, (
        "the option path does not cost exactly one request more"
    )

    assert "error" not in by_series, (
        f"an option code given without a part number was refused: {by_series}"
    )
    assert by_series["complete"] is True and by_series["part_number"] == "SFJ6-100-FC10-A20"
    assert by_series == by_part, (
        "the option did not resolve to the same result as when the part number is given"
    )
    applied = next(n for n in by_series["numeric_specs"] if n["spec_code"] == SFJ_FC)
    assert str(applied["value"]) == "10", "the applied option value is not reported"


@pytest.mark.case("T-134")
@pytest.mark.asyncio
async def test_unknown_option_code_given_without_part_number_is_refused_as_unknown_spec(
    built, data_dir, upstream, clock
):
    """Recorded responses: the SFJ base, the complete narrowing by the eight non-option inputs
    (part_number_search_sfj6_100_eight_narrow.json), the SFJ6-100 part response (part_number_search_sfj6_100.json),
    and the SFJ detail (series_detail_sfj.json). Everything is recorded data."""
    _serve_sfj(upstream)
    _serve_sfj_eight_narrow(upstream)
    _serve_sfj_detail(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {**SFJ_EIGHT, "99999999": "1"}},
        )
    )

    assert result.get("problem") == "unknown_spec", f"expected unknown_spec, got {result}"
    assert result["spec_code"] == "99999999"
    assert result.get("complete") is not True


@pytest.mark.case("T-134")
@pytest.mark.asyncio
async def test_option_code_for_a_part_without_alteration_options_is_refused_as_unknown_spec(
    built, data_dir, upstream, clock
):
    """Recorded responses: the LHFRW base, and the complete narrowing by the three non-option inputs
    (part_number_search_lhfrw_complete.json, whose alterationSpecList is empty). The option code is an SFJ alteration
    that the LHFRW series does not have, so it stays deferred until the narrowed response is complete; the empty
    alteration list then makes it unknown. Everything is recorded data."""
    _serve_lhfrw(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))
    specs = {"00000004087": DR4, "typeCode": "LHFRW", "jp000048431": JP_NO_LUBE, SFJ_FC: "10"}

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "specs": specs})
    )

    assert result.get("problem") == "unknown_spec", f"expected unknown_spec, got {result}"
    assert result["spec_code"] == SFJ_FC
    assert result.get("complete") is not True


@pytest.mark.case("T-134")
@pytest.mark.asyncio
async def test_option_code_given_while_the_other_inputs_are_incomplete_is_listed_as_deferred(
    built, data_dir, upstream, clock
):
    """Recorded response: part_number_search_sfj_l123_typecode.json (L=123 and typeCode SFJ, not complete). The
    option code FC is given with them and is not applied, so it is listed as deferred."""
    _serve_sfj(upstream)
    _serve_sfj_l123(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_L: "123", SFJ_TYPE: "SFJ", SFJ_FC: "10"}},
        )
    )

    assert "error" not in result, f"the incomplete inputs were refused: {result}"
    assert result["complete"] is False
    assert result["deferred_specs"] == [SFJ_FC], (
        "the option not yet applied is not listed as deferred"
    )


@pytest.mark.case("T-136")
@pytest.mark.asyncio
async def test_numeric_value_outside_its_range_under_another_input_is_out_of_range_with_that_range(
    built, data_dir, upstream, clock
):
    """Recorded responses: part_number_search_sfj_l1200_d6_nomatch.json (L=1200 with D=6: no rows) and
    part_number_search_sfj_d6_only.json (D=6 alone: L has the range 15 to 900 under that input)."""
    _serve_sfj(upstream)
    _serve_sfj_out_of_range(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_L: "1200", SFJ_D: SFJ_D6}},
        )
    )

    assert result.get("problem") == "out_of_range", f"expected out_of_range, got {result}"
    assert result["spec_code"] == SFJ_L and str(result["value"]) == "1200"
    assert result["ranges"] == [{"min": 15, "max": 900, "step": 1}], (
        "the range that L has under the other input is not reported"
    )
    assert SFJ_D in result["depends_on"], "the refusal does not name the input the range depends on"
    assert result.get("complete") is not True


@pytest.mark.case("T-136")
@pytest.mark.asyncio
async def test_value_inside_its_base_range_with_no_part_is_no_match_when_no_range_excludes_it(
    built, data_dir, upstream, clock
):
    """Recorded responses: part_number_search_sfj_l100_d6_f8_nomatch.json (L=100, D=6, 軸嵌合 b, typeCode SFJ: no
    rows) and part_number_search_sfj_d6_f8_nomatch.json (the same without L: also no rows). Both zero-row responses
    report an empty range for L, so no range excludes L and the answer is no_match."""
    _serve_sfj(upstream)
    _serve_sfj_no_match(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {
                "series_code": SFJ,
                "specs": {SFJ_L: "100", SFJ_D: SFJ_D6, SFJ_HOLE: "b", SFJ_TYPE: "SFJ"},
            },
        )
    )

    assert result.get("problem") == "no_match", f"expected no_match, got {result}"
    assert result.get("complete") is not True


@pytest.mark.case("T-137")
@pytest.mark.asyncio
async def test_json_number_and_padded_decimal_string_give_the_same_result_as_the_plain_value(
    built, data_dir, upstream, clock
):
    """Recorded response: part_number_search_sfj_l123_typecode.json (L=123 and typeCode SFJ)."""
    _serve_sfj(upstream)
    _serve_sfj_l123(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    plain = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "specs": {SFJ_L: "123", SFJ_TYPE: "SFJ"}},
        )
    )
    assert "error" not in plain, f"the plain value was refused: {plain}"
    for given in (123, 123.0, "123.0", "123.00"):
        result = await _bounded(
            call_tool(
                mcp,
                "resolve_part_number",
                {"series_code": SFJ, "specs": {SFJ_L: given, SFJ_TYPE: "SFJ"}},
            )
        )
        assert result == plain, f"{given!r} did not give the result of the plain value 123"


@pytest.mark.case("T-137")
@pytest.mark.asyncio
async def test_decimal_value_with_a_padded_zero_is_sent_as_its_normalized_string(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURES (part_number_search_sfj_base_halfstep_synthetic.json and
    part_number_search_sfj_l25_halfstep_synthetic.json).

    No recorded numeric field has a step other than 1, so a value with a decimal part is refused by the range check
    before any request is sent. The base response is the recorded SFJ base with L's range changed to min 2, max 1500,
    step 0.5. The narrowed response for L=2.5 is that base with L's numericSpec.specValue set to "2.5", the echo
    MISUMI gives for an applied value. Everything else is recorded data.
    """
    _serve_sfj(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_base_halfstep_synthetic.json",
        when=lambda r: "partNumber" not in r.query and SFJ_L not in r.query,
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_l25_halfstep_synthetic.json",
        when=query_is(SFJ_L, "2.5"),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    by_text = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {SFJ_L: "2.5"}})
    )
    by_padded = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {SFJ_L: "2.50"}})
    )
    by_number = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {SFJ_L: 2.5}})
    )

    assert "error" not in by_text, f"the value 2.5 was refused: {by_text}"
    sent = {r.query[SFJ_L] for r in upstream.requests(PART_NUMBER_PATH) if SFJ_L in r.query}
    assert "2.5" in sent, "the decimal value was not sent as 2.5"
    assert "2.50" not in sent, "the padded decimal string was sent without normalizing it"
    assert by_padded == by_text == by_number, (
        "the padded and numeric forms did not give the result of 2.5"
    )


@pytest.mark.case("T-138")
@pytest.mark.asyncio
async def test_list_option_with_an_empty_numeric_range_is_an_option_and_ranged_options_are_numeric(
    built, data_dir, upstream, clock
):
    """Recorded responses: part_number_search_sfj6_100.json (the complete SFJ6-100 part, whose list option
    00000328000 carries an empty numericSpec with one listed value) and the SFJ detail. Everything is recorded."""
    _serve_sfj(upstream)
    _serve_sfj_detail(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "part_number": "SFJ6-100"})
    )

    option = next(
        (o for o in result.get("option_specs", []) if o["spec_code"] == LIST_OPTION), None
    )
    assert option is not None, f"the list option is missing from option_specs: {result}"
    assert option["values"] == [{"value": LIST_VALUE, "label": "LKC"}]
    numeric_codes = {n["spec_code"] for n in result["numeric_specs"]}
    assert LIST_OPTION not in numeric_codes, "a list option was reported among the numeric specs"
    assert SFJ_FC in numeric_codes, (
        "an option with a numeric range was not reported among the numeric specs"
    )


@pytest.mark.case("T-138")
@pytest.mark.asyncio
async def test_option_specs_key_is_absent_when_the_complete_part_has_no_list_option(
    built, data_dir, upstream, clock
):
    """Recorded responses: part_number_search_lhfrw4_complete.json (the complete LHFRW4 part, whose alteration list is
    empty) and the LHFRW detail. Everything is recorded data."""
    _serve_lhfrw(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw4_complete.json",
        when=query_is("partNumber", "LHFRW4"),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "part_number": "LHFRW4"})
    )

    assert result["complete"] is True
    assert "option_specs" not in result, (
        "option_specs is present although the part has no list option"
    )


@pytest.mark.case("T-138")
@pytest.mark.asyncio
async def test_option_specs_key_is_absent_without_a_part_number(built, data_dir, upstream, clock):
    """Recorded response: part_number_search_sfj_base.json (the SFJ base without a part number)."""
    _serve_sfj(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {}})
    )

    assert "option_specs" not in result, "option_specs appeared without a part number"


@pytest.mark.case("T-34")
@pytest.mark.asyncio
async def test_single_template_row_with_complete_flag_set_is_not_reported_complete(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_sfj_d6_template_complete_synthetic.json).

    The only row is the template PSFJ6-[15-900/1], which needs a length before it is a part number. This fixture is the
    recorded D=6 response (part_number_search_sfj_d6_only.json) with partNumberList trimmed to that row, totalCount 1,
    and completeFlag forced to "1". Everything else is recorded data. The SFJ detail (series_detail_sfj.json) is
    registered as well, so the brand lookup that a complete row would trigger is answered.
    """
    _serve_sfj(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_d6_template_complete_synthetic.json",
        when=query_is(SFJ_D, SFJ_D6),
    )
    _serve_sfj_detail(upstream)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {SFJ_D: SFJ_D6}})
    )

    assert "error" not in result, (
        f"the template row was refused instead of reported as incomplete: {result}"
    )
    assert result["complete"] is False, f"a template row was reported as a complete part: {result}"
    assert "PSFJ6-[15-900/1]" not in result.get("candidates", []), (
        f"the template row was listed as a candidate: {result}"
    )
    assert result.get("part_number") != "PSFJ6-[15-900/1]"


@pytest.mark.case("T-29")
@pytest.mark.asyncio
async def test_candidates_are_listed_at_exactly_ten_remaining_rows(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_lhfrw_partnumber_prefix_ten_rows_synthetic.json).

    The recorded LHFRW partNumber prefix response has 60 rows. This fixture keeps its first ten partNumberList rows
    (LHFRW3 through LHFRW5G) and sets totalCount to 10. Everything else is recorded data. It answers the narrowed request
    by DR4 only.
    """
    fixture = "part_number_search_lhfrw_partnumber_prefix_ten_rows_synthetic.json"
    _serve_lhfrw(upstream)
    serve(upstream, PART_NUMBER_PATH, fixture, when=_only_dr4)
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": LHFRW, "specs": {"00000004087": DR4}})
    )

    names = [row["partNumber"] for row in fixture_json(fixture)["partNumberList"]]
    assert len(names) == 10
    assert result["complete"] is False
    assert "candidates" in result, "no candidates were listed with exactly ten rows remaining"
    assert set(result["candidates"]) == set(names), (
        f"the candidates are not the ten remaining part numbers: {result}"
    )


@pytest.mark.case("T-28")
@pytest.mark.asyncio
async def test_discrete_code_given_but_not_marked_selected_is_still_listed_as_selected(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_lhfrw_dr4_unselected_synthetic.json).

    The recorded DR4-only response (part_number_search_lhfrw_dr4.json) marks its DR4 value selected. This fixture is that
    response with the selectedFlag of the DR4 value (mig00000000017876) set to 0, the answer for a code MISUMI did not
    apply. It serves the narrowed request that names part number LHFRW and DR4; the base request for LHFRW is the recorded
    partNumber prefix response. Everything else is recorded data.
    """
    _serve_lhfrw(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_partnumber_prefix.json",
        when=query_is("partNumber", "LHFRW"),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_lhfrw_dr4_unselected_synthetic.json",
        when=lambda r: r.query.get("partNumber") == "LHFRW" and r.query.get("00000004087") == DR4,
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": LHFRW, "part_number": "LHFRW", "specs": {"00000004087": DR4}},
        )
    )

    assert "error" not in result, f"the given code was refused: {result}"
    selected = {s["spec_code"]: s for s in result["selected_specs"]}
    assert "00000004087" in selected, "a code the agent gave is not listed among the selected specs"
    assert DR4 in [v["value"] for v in selected["00000004087"]["values"]], (
        "the given value is not attached"
    )
    assert "00000004087" not in {s["spec_code"] for s in result["open_specs"]}, (
        "a code the agent gave is listed as open"
    )


@pytest.mark.case("T-139")
@pytest.mark.asyncio
async def test_list_option_misumi_does_not_apply_is_refused_as_not_applied_with_its_choices(
    built, data_dir, upstream, clock
):
    """Recorded responses: the SFJ6-100 part (part_number_search_sfj6_100.json, through the base route) and the answer
    MISUMI gives when a list option is not applied (part_number_search_sfj6_100_lkc_bogus_code.json: the part stays
    SFJ6-100 and LKC is not selected). The fake answers every request that carries the option with that response."""
    _serve_sfj(upstream)
    _serve_sfj_detail(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_lkc_bogus_code.json",
        when=has(LIST_OPTION),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "part_number": "SFJ6-100", "specs": {LIST_OPTION: "LKC"}},
        )
    )

    assert result.get("problem") == "not_applied", f"expected not_applied, got {result}"
    assert result["spec_code"] == LIST_OPTION
    assert result["value"] == LIST_VALUE, (
        "the not-applied answer does not carry the option value code that was sent"
    )
    assert {"value": LIST_VALUE, "label": "LKC"} in result["choices"], (
        "the choices of the option are not listed"
    )
    assert result.get("complete") is not True, (
        "an option MISUMI did not apply produced a complete part"
    )


@pytest.mark.case("T-139")
@pytest.mark.asyncio
async def test_list_option_misumi_applies_changes_the_part_number_to_include_it(
    built, data_dir, upstream, clock
):
    """Recorded responses: the SFJ6-100 part (part_number_search_sfj6_100.json, through the base route), the answer when
    the option's code is sent and applied (part_number_search_sfj6_100_lkc_code.json: SFJ6-100-LKC, complete), and the
    answer when the display text is sent as is (part_number_search_sfj6_100_lkc_label.json: the part stays SFJ6-100).
    The label answer is served for a raw LKC, so a tool that sends the text instead of the code fails here."""
    _serve_sfj(upstream)
    _serve_sfj_detail(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_lkc_code.json",
        when=query_is(LIST_OPTION, LIST_VALUE),
    )
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj6_100_lkc_label.json",
        when=query_is(LIST_OPTION, "LKC"),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(
            mcp,
            "resolve_part_number",
            {"series_code": SFJ, "part_number": "SFJ6-100", "specs": {LIST_OPTION: "LKC"}},
        )
    )

    assert "error" not in result, f"the applied option was refused: {result}"
    assert result["complete"] is True, f"the applied option did not complete the part: {result}"
    assert result["part_number"] == "SFJ6-100-LKC"


@pytest.mark.case("T-140")
@pytest.mark.asyncio
async def test_candidates_leave_out_template_rows_and_keep_the_concrete_part_numbers(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_sfj_d6_template_and_concrete_synthetic.json).

    No recorded response with at most ten remaining rows mixes a template row with a concrete one. This fixture is the
    recorded D=6 response (part_number_search_sfj_d6_only.json) with totalCount 2 and partNumberList holding its
    PSFJ6-[15-900/1] row and the recorded SFJ6-100 row from part_number_search_sfj6_100.json. Everything else is recorded
    data.
    """
    _serve_sfj(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_d6_template_and_concrete_synthetic.json",
        when=query_is(SFJ_D, SFJ_D6),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {SFJ_D: SFJ_D6}})
    )

    assert result["complete"] is False
    assert result.get("candidates") == ["SFJ6-100"], (
        f"template rows are listed as candidates: {result}"
    )


@pytest.mark.case("T-140")
@pytest.mark.asyncio
async def test_candidates_are_an_empty_list_when_only_template_rows_remain(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (part_number_search_sfj_d6_templates_only_synthetic.json).

    The recorded D=6 response (part_number_search_sfj_d6_only.json) has two rows, both templates, and totalCount 11. This
    fixture sets totalCount to 2 and keeps both rows, so the ten-row threshold applies and no concrete part number is left.
    Everything else is recorded data.
    """
    _serve_sfj(upstream)
    serve(
        upstream,
        PART_NUMBER_PATH,
        "part_number_search_sfj_d6_templates_only_synthetic.json",
        when=query_is(SFJ_D, SFJ_D6),
    )
    mcp = make_series_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "specs": {SFJ_D: SFJ_D6}})
    )

    assert result["complete"] is False
    assert result.get("candidates") == [], (
        f"template rows are listed, or the candidates key is missing: {result}"
    )


@pytest.mark.case("T-151")
@pytest.mark.asyncio
async def test_a_failed_availability_check_keeps_the_complete_part_and_reports_cad_as_unknown(
    built, data_dir, upstream, clock
):
    """可用性判斷丟出本專案的例外（替身以 ApiError 代替）。完整型號仍回傳，cad 為 unknown，回應沒有 error。"""
    _serve_sfj(upstream)
    serve(upstream, SERIES_PATH, "series_detail_sfj.json", when=query_is("field", "@detail"))
    api = make_catalog_api(built, data_dir, upstream, clock)

    async def unavailable(*args, **kwargs):
        raise ApiError("cad_preview_failed", "fixture: the CAD availability could not be read")

    mcp = FastMCP("misumi-mcp-test")
    register_series_tools(mcp, api, availability=unavailable)

    result = await _bounded(
        call_tool(mcp, "resolve_part_number", {"series_code": SFJ, "part_number": "SFJ6-100"})
    )

    assert "error" not in result
    assert result["complete"] is True
    assert result["part_number"] == "SFJ6-100"
    assert set(result["cad"]) == {"auto", "reason", "message"}
    assert result["cad"]["auto"] is None
    assert result["cad"]["reason"] == "unknown"
    assert isinstance(result["cad"]["message"], str) and result["cad"]["message"]
