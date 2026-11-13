"""搜尋與分類工具：search_parts 與 browse_categories 的回應形狀、分頁、篩選驗證、空結果與分類的葉判斷。

假服務回傳錄製的 MISUMI 回應。search_parts 每頁固定 20 筆，has_next_page 依 page × 20 < total_count 判斷。
"""

from __future__ import annotations

import asyncio
from typing import Any

import pytest

from fakes import call_tool
from fakes.catalog import (
    CATEGORY_PATH,
    SERIES_PATH,
    SUGGEST_PATH,
    TYPE_SEARCH_PATH,
    fixture_json,
    make_catalog_api,
    make_search_mcp,
    query_is,
    serve,
)

WAIT = 10  # 單一呼叫的牆鐘上限（秒）；只用來避免測試卡住，不是被測的行為。
PAGE_SIZE = 20  # search_parts 每頁固定 20 筆
M0104 = "M0104000000"
M0104_TOTAL = 117
M0107 = "M0107000000"  # 父分類：系列有，規格 facet 沒有
SPEC_B_CODE = "00000285454"  # 類型 欄位


async def _bounded(awaitable: Any) -> Any:
    return await asyncio.wait_for(awaitable, WAIT)


def _codes(fixture: str) -> list[str]:
    return [row["seriesCode"] for row in fixture_json(fixture)["seriesList"]]


def _unfiltered_page(page: int):
    return lambda r: (
        r.query.get("categoryCode") == M0104
        and r.query.get("page") == str(page)
        and SPEC_B_CODE not in r.query
    )


def _filtered_page(page: int):
    return lambda r: (
        r.query.get("categoryCode") == M0104
        and r.query.get("page") == str(page)
        and r.query.get(SPEC_B_CODE) == "b"
    )


def _serve_m0104_listing(upstream: Any) -> None:
    for page in range(1, 7):
        serve(
            upstream, SERIES_PATH, f"series_search_m0104_p{page}.json", when=_unfiltered_page(page)
        )
    for page in (1, 2):
        serve(
            upstream,
            SERIES_PATH,
            f"series_search_m0104_spec_b_p{page}.json",
            when=_filtered_page(page),
        )


@pytest.mark.case("T-20")
@pytest.mark.asyncio
async def test_full_part_number_keyword_returns_the_part_and_the_series_it_belongs_to(
    built, data_dir, upstream, clock
):
    serve(upstream, SUGGEST_PATH, "suggest_sfj6_100_hit.json", when=query_is("keyword", "SFJ6-100"))
    serve(
        upstream,
        TYPE_SEARCH_PATH,
        "type_search_sfj6_100.json",
        when=query_is("partNumber", "SFJ6-100"),
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "search_parts", {"keyword": "SFJ6-100"}))

    assert [p["part_number"] for p in result["part_numbers"]] == ["SFJ6-100"]
    assert result["part_numbers"][0]["series_code"] == "110302634310"
    assert "110302634310" in [s["series_code"] for s in result["series"]], (
        "the series the part belongs to is missing from the result"
    )


@pytest.mark.case("T-21")
@pytest.mark.asyncio
async def test_keyword_without_a_part_hit_returns_series_rows_with_summary_fields_and_total(
    built, data_dir, upstream, clock
):
    fixture = "series_search_linear_keyword_p1.json"
    serve(
        upstream, SUGGEST_PATH, "suggest_linear_no_hit.json", when=query_is("keyword", "線性軸承")
    )
    serve(upstream, SERIES_PATH, fixture, when=query_is("keyword", "線性軸承"))
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))
    raw = fixture_json(fixture)

    result = await _bounded(call_tool(mcp, "search_parts", {"keyword": "線性軸承"}))

    assert result["total_count"] == raw["totalCount"]
    assert result["page"] == 1
    rows = result["series"]
    assert [row["series_code"] for row in rows] == [r["seriesCode"] for r in raw["seriesList"]]
    row, source = rows[0], raw["seriesList"][0]
    assert set(row) >= {
        "series_code",
        "series_name",
        "brand_code",
        "brand_name",
        "category_code",
        "category_name",
        "min_days_to_ship",
        "max_days_to_ship",
        "has_3d_cad",
    }
    assert (row["series_name"], row["brand_name"], row["category_name"]) == (
        source["seriesName"],
        source["brandName"],
        source["categoryName"],
    )
    assert (row["min_days_to_ship"], row["max_days_to_ship"]) == (
        source["minStandardDaysToShip"],
        source["maxStandardDaysToShip"],
    )
    assert row["has_3d_cad"] is any(c["cadType"] == "2" for c in source["cadTypeList"])


@pytest.mark.case("T-22")
@pytest.mark.asyncio
async def test_category_code_returns_the_series_in_that_category(built, data_dir, upstream, clock):
    _serve_m0104_listing(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "search_parts", {"category_code": M0104}))

    assert [s["series_code"] for s in result["series"]] == _codes("series_search_m0104_p1.json")
    assert all(s["category_code"] == M0104 for s in result["series"])
    assert result.get("spec_filters"), "the category listing carries no spec filters"


@pytest.mark.case("T-22")
@pytest.mark.asyncio
async def test_spec_filter_codes_taken_from_the_first_response_return_the_fixture_group(
    built, data_dir, upstream, clock
):
    _serve_m0104_listing(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    first = await _bounded(call_tool(mcp, "search_parts", {"category_code": M0104}))
    facet = next((f for f in first.get("spec_filters", []) if f["name"] == "類型"), None)
    assert facet is not None, "the category listing does not offer the 類型 spec filter"
    assert facet["spec_code"] == SPEC_B_CODE
    value = next((v["value"] for v in facet["values"] if v["value"] == "b"), None)
    assert value is not None, (
        "the value offered by the first response is missing from its spec filter"
    )

    result = await _bounded(
        call_tool(
            mcp, "search_parts", {"category_code": M0104, "specs": {facet["spec_code"]: [value]}}
        )
    )

    filtered = [s["series_code"] for s in result["series"]]
    assert filtered == _codes("series_search_m0104_spec_b_p1.json"), (
        "the filtered page is not the fixture's filtered group"
    )
    assert result["total_count"] == 38
    selected = next(
        (f for f in result.get("spec_filters", []) if f["spec_code"] == SPEC_B_CODE), {}
    )
    assert value in selected.get("selected", []), (
        "the applied filter value is not reported as selected"
    )
    unfiltered = set()
    for page in range(1, 7):
        unfiltered.update(_codes(f"series_search_m0104_p{page}.json"))
    assert set(filtered) <= unfiltered, (
        "a series returned under the spec filter is not in the unfiltered listing"
    )


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_filter_code_the_first_response_does_not_offer_is_refused_as_unknown_spec(
    built, data_dir, upstream, clock
):
    """Recorded response: series_search_m0104_unknown_spec_ignored.json (MISUMI ignores the unknown code and answers the
    unfiltered category listing, 117 rows; the seriesList array is trimmed to two rows)."""
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0104_unknown_spec_ignored.json",
        when=lambda r: "99999999" in r.query,
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0104, "specs": {"99999999": ["b"]}})
    )

    assert result.get("problem") == "unknown_spec", f"expected unknown_spec, got {result}"
    assert result["spec_code"] == "99999999"
    assert SPEC_B_CODE in result["spec_codes"], (
        "the spec codes the agent may filter by are not listed"
    )
    assert "series" not in result, "an unfiltered listing was returned for an unknown filter code"


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_filter_value_the_field_does_not_offer_is_refused_with_the_choices(
    built, data_dir, upstream, clock
):
    """Recorded response: series_search_m0104_invalid_value.json (the value zzz: no rows, and the spec filters of the
    category are still present)."""
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0104_invalid_value.json",
        when=query_is(SPEC_B_CODE, "zzz"),
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0104, "specs": {SPEC_B_CODE: ["zzz"]}})
    )

    assert result.get("problem") == "invalid_value", f"expected invalid_value, got {result}"
    assert result["spec_code"] == SPEC_B_CODE and result["value"] == "zzz"
    assert "b" in {choice["value"] for choice in result["choices"]}, (
        "the valid choices of the field are not listed"
    )
    assert "series" not in result, "an unfiltered listing was returned for an invalid filter value"


def _unfiltered_category_requests(upstream: Any) -> list[Any]:
    """M0104 的系列查詢中不帶篩選欄的請求。"""
    return [
        record
        for record in upstream.requests(SERIES_PATH)
        if record.query.get("categoryCode") == M0104 and SPEC_B_CODE not in record.query
    ]


def _serve_zero_rows_without_facets(upstream: Any) -> None:
    """M0104 帶 SPEC_B 篩選時的 0 筆、無 facet 回應（衍生），以及不帶篩選的第一頁（錄製）。"""
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0104_zero_rows_no_facets_synthetic.json",
        when=lambda r: r.query.get("categoryCode") == M0104 and SPEC_B_CODE in r.query,
    )
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0104_p1.json",
        when=lambda r: r.query.get("categoryCode") == M0104 and SPEC_B_CODE not in r.query,
    )


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_filter_on_a_category_with_series_but_no_spec_facets_is_refused_as_unknown_spec_with_no_codes(
    built, data_dir, upstream, clock
):
    """Recorded response: series_search_m0107_spec_b_no_facets.json (categoryCode M0107000000, a parent category, filtered
    by 00000285454=b). MISUMI ignores the filter and answers the unfiltered 122 rows; the response has series, while its
    seriesSpecList and specList are empty. The seriesList array is trimmed to two rows."""
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0107_spec_b_no_facets.json",
        when=lambda r: r.query.get("categoryCode") == M0107 and SPEC_B_CODE in r.query,
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0107, "specs": {SPEC_B_CODE: ["b"]}})
    )

    assert result.get("problem") == "unknown_spec", f"expected unknown_spec, got {result}"
    assert result["spec_code"] == SPEC_B_CODE
    assert result["spec_codes"] == [], (
        "the category offers no filter codes, yet spec_codes is not empty"
    )
    assert "series" not in result, (
        "a listing was returned for a filter the category does not support"
    )


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_filter_value_offered_but_not_selected_in_the_filtered_response_is_refused_as_invalid_value(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (series_search_m0104_spec_b_unselected_synthetic.json).

    No recorded filtered response offers a value in spec_filters without marking it selected: MISUMI marks the value it
    filtered by. This fixture is the recorded spec-b filtered response (series_search_m0104_spec_b_p1.json) with the
    selectedFlag of value b, and of its child values, set to 0; spec_filters still lists b. The seriesList array is
    trimmed to two rows. Everything else is recorded data.
    """
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0104_spec_b_unselected_synthetic.json",
        when=lambda r: r.query.get("categoryCode") == M0104 and r.query.get(SPEC_B_CODE) == "b",
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0104, "specs": {SPEC_B_CODE: ["b"]}})
    )

    assert result.get("problem") == "invalid_value", f"expected invalid_value, got {result}"
    assert result["spec_code"] == SPEC_B_CODE and result["value"] == "b"
    assert "b" in {choice["value"] for choice in result["choices"]}, (
        "the valid choices of the field are not listed"
    )
    assert "series" not in result, (
        "a listing was returned for a filter value the response does not show as applied"
    )


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_zero_rows_without_spec_facets_reissues_the_unfiltered_listing_once_and_accepts_an_offered_value(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (series_search_m0104_zero_rows_no_facets_synthetic.json).

    No recorded filtered response has zero rows and no facets together: an empty filtered response still carries its
    facets (series_search_m0104_invalid_value.json). This fixture is that recorded response with seriesSpecList and
    specList emptied. The unfiltered re-query is the recorded first page series_search_m0104_p1.json.
    """
    _serve_zero_rows_without_facets(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0104, "specs": {SPEC_B_CODE: ["b"]}})
    )

    assert "error" not in result, (
        f"an offered value was refused after the unfiltered re-query: {result}"
    )
    assert result["series"] == []
    assert result["total_count"] == 0
    assert isinstance(result.get("suggestion"), str) and result["suggestion"].strip(), (
        "an empty result gives the agent no suggestion"
    )
    assert len(_unfiltered_category_requests(upstream)) == 1, (
        "the unfiltered listing was not requested exactly once"
    )


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_zero_rows_without_spec_facets_checks_the_value_against_the_unfiltered_facets(
    built, data_dir, upstream, clock
):
    """Uses the same SYNTHETIC FIXTURE and recorded re-query as the test above; see its docstring."""
    _serve_zero_rows_without_facets(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0104, "specs": {SPEC_B_CODE: ["zzz"]}})
    )

    assert result.get("problem") == "invalid_value", f"expected invalid_value, got {result}"
    assert result["spec_code"] == SPEC_B_CODE and result["value"] == "zzz"
    assert "b" in {choice["value"] for choice in result["choices"]}, (
        "the choices are not the valid values of the unfiltered facets"
    )
    assert "series" not in result, (
        "a listing was returned for a value the unfiltered facets do not offer"
    )
    assert len(_unfiltered_category_requests(upstream)) == 1, (
        "the unfiltered listing was not requested exactly once"
    )


@pytest.mark.case("T-135")
@pytest.mark.asyncio
async def test_zero_rows_and_no_facets_on_the_unfiltered_relist_too_is_refused_as_unknown_spec_with_no_codes(
    built, data_dir, upstream, clock
):
    """SYNTHETIC FIXTURE (series_search_m0107_zero_rows_no_facets_synthetic.json).

    No recorded response is empty and has no facets, and the parent category M0107000000 offers no facets at all.
    This fixture is the recorded M0107000000 response filtered by 00000285454=b (series_search_m0107_spec_b_no_facets.json)
    with totalCount 0 and an empty seriesList; its seriesSpecList and specList stay empty. The unfiltered re-query is the
    recorded M0107000000 listing from the same file (MISUMI answers the unfiltered listing for the ignored filter). It
    carries no facets either, so the re-query cannot validate the code.
    """
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0107_zero_rows_no_facets_synthetic.json",
        when=lambda r: r.query.get("categoryCode") == M0107 and SPEC_B_CODE in r.query,
    )
    serve(
        upstream,
        SERIES_PATH,
        "series_search_m0107_spec_b_no_facets.json",
        when=lambda r: r.query.get("categoryCode") == M0107 and SPEC_B_CODE not in r.query,
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(
        call_tool(mcp, "search_parts", {"category_code": M0107, "specs": {SPEC_B_CODE: ["b"]}})
    )

    assert result.get("problem") == "unknown_spec", f"expected unknown_spec, got {result}"
    assert result["spec_code"] == SPEC_B_CODE
    assert result["spec_codes"] == [], (
        "the re-query offers no filter codes, yet spec_codes is not empty"
    )
    assert "series" not in result, "a listing was returned for a filter the category does not offer"
    unfiltered = [
        record
        for record in upstream.requests(SERIES_PATH)
        if record.query.get("categoryCode") == M0107 and SPEC_B_CODE not in record.query
    ]
    assert len(unfiltered) == 1, "the unfiltered listing was not requested exactly once"


@pytest.mark.case("T-23")
@pytest.mark.asyncio
async def test_requested_page_is_returned_and_has_next_page_follows_page_times_20_against_total(
    built, data_dir, upstream, clock
):
    _serve_m0104_listing(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    for page in (2, 6):
        expect_next = page * PAGE_SIZE < M0104_TOTAL
        result = await _bounded(
            call_tool(mcp, "search_parts", {"category_code": M0104, "page": page})
        )

        assert result["page"] == page
        assert result["total_count"] == M0104_TOTAL
        assert result["has_next_page"] is expect_next, (
            f"has_next_page is wrong for page {page} of {M0104_TOTAL} at {PAGE_SIZE} per page"
        )
        assert [s["series_code"] for s in result["series"]] == _codes(
            f"series_search_m0104_p{page}.json"
        )


@pytest.mark.case("T-24")
@pytest.mark.asyncio
async def test_no_result_returns_an_empty_series_list_with_a_suggestion(
    built, data_dir, upstream, clock
):
    serve(
        upstream,
        SUGGEST_PATH,
        "suggest_nomatch_no_hit.json",
        when=query_is("keyword", "zzqxnomatch"),
    )
    serve(
        upstream,
        SERIES_PATH,
        "series_search_nomatch_keyword.json",
        when=query_is("keyword", "zzqxnomatch"),
    )
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "search_parts", {"keyword": "zzqxnomatch"}))

    assert result["series"] == []
    assert result["total_count"] == 0
    assert result["has_next_page"] is False
    assert isinstance(result.get("suggestion"), str) and result["suggestion"].strip(), (
        "an empty result gives the agent no suggestion for another keyword or category"
    )


def _serve_categories(upstream: Any) -> None:
    serve(
        upstream,
        CATEGORY_PATH,
        "category_search_top.json",
        when=lambda r: "categoryCode" not in r.query,
    )
    serve(
        upstream,
        CATEGORY_PATH,
        "category_search_m0100000000.json",
        when=query_is("categoryCode", "M0100000000"),
    )
    serve(
        upstream,
        CATEGORY_PATH,
        "category_search_m0104000000.json",
        when=query_is("categoryCode", M0104),
    )
    serve(
        upstream,
        CATEGORY_PATH,
        "category_search_nonexistent.json",
        when=query_is("categoryCode", "M0107010000"),
    )


@pytest.mark.case("T-25")
@pytest.mark.asyncio
async def test_browse_without_arguments_lists_top_categories_with_children_and_no_leaf_flag(
    built, data_dir, upstream, clock
):
    _serve_categories(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "browse_categories", {}))

    categories = result["categories"]
    assert len(categories) == 9
    for top in categories:
        assert top["children"], f"{top['category_code']} should list its child categories"
        assert "is_leaf" not in top, "the no-argument listing does not carry is_leaf"


@pytest.mark.case("T-25")
@pytest.mark.asyncio
async def test_browse_a_non_leaf_node_says_it_is_not_leaf_and_never_calls_a_child_a_leaf(
    built, data_dir, upstream, clock
):
    _serve_categories(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "browse_categories", {"category_code": "M0100000000"}))

    assert result["category_code"] == "M0100000000"
    assert result["is_leaf"] is False
    assert "M0107000000" in [c["category_code"] for c in result["children"]]
    assert all("is_leaf" not in c or c["is_leaf"] is not True for c in result["children"]), (
        "a child category was labelled leaf although the response depth cannot show it"
    )
    assert isinstance(result.get("message"), str) and result["message"].strip(), (
        "the non-leaf answer carries no explanation for the agent"
    )


@pytest.mark.case("T-25")
@pytest.mark.asyncio
async def test_browse_a_leaf_node_reports_leaf_and_says_it_can_be_used_for_search(
    built, data_dir, upstream, clock
):
    _serve_categories(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "browse_categories", {"category_code": M0104}))

    assert result["category_code"] == M0104
    assert result["is_leaf"] is True
    assert result["children"] == []
    assert isinstance(result.get("message"), str) and result["message"].strip(), (
        "the leaf answer carries no explanation that it can be used as a category_code"
    )


@pytest.mark.case("T-25")
@pytest.mark.asyncio
async def test_browse_an_unknown_category_code_returns_an_error_dict(
    built, data_dir, upstream, clock
):
    _serve_categories(upstream)
    mcp = make_search_mcp(make_catalog_api(built, data_dir, upstream, clock))

    result = await _bounded(call_tool(mcp, "browse_categories", {"category_code": "M0107010000"}))

    assert result.get("code") == "category_not_found", f"expected category_not_found, got {result}"
    message = result.get("error")
    assert isinstance(message, str) and message.strip(), (
        "an unknown category code did not return an error message"
    )
    assert "browse_categories" in message, (
        "the error does not suggest browsing with browse_categories"
    )
    assert "不帶" in message or "without" in message.lower(), (
        "the error does not suggest browsing without arguments"
    )
