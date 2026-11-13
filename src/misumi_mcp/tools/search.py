"""搜尋與分類的 MCP 工具：search_parts、browse_categories。"""

from __future__ import annotations

import unicodedata

from mcp.server.fastmcp import FastMCP

from misumi_mcp.api.errors import MisumiMcpError
from misumi_mcp.api.misumi import MisumiApi
from misumi_mcp.api.models import Category, SeriesPage, SeriesQuery, SeriesSummary
from misumi_mcp.api.spec_choices import spec_filter_entries, validate_filters
from misumi_mcp.config import StateBusy
from misumi_mcp.tools.errors import error_response

# 每頁的系列數；has_next_page = page * SERIES_PAGE_SIZE < total_count。
SERIES_PAGE_SIZE = 20
# 型號建議的數量；只用來找「完全命中」的型號。
SUGGEST_COUNT = 10


def _normalize(text: str) -> str:
    """型號比對用的正規化：全形轉半形、去掉空白、不分大小寫。"""
    return "".join(unicodedata.normalize("NFKC", text).split()).upper()


def _series_dict(series: SeriesSummary) -> dict:
    return {
        "series_code": series.series_code,
        "series_name": series.series_name,
        "brand_code": series.brand_code,
        "brand_name": series.brand_name,
        "category_code": series.category_code,
        "category_name": series.category_name,
        "min_days_to_ship": series.min_days_to_ship,
        "max_days_to_ship": series.max_days_to_ship,
        "has_3d_cad": series.has_3d_cad,
    }


def _child_dict(category: Category) -> dict:
    return {"category_code": category.category_code, "category_name": category.category_name}


def register_search_tools(mcp: FastMCP, api: MisumiApi) -> None:
    """註冊 search_parts 與 browse_categories。"""

    @mcp.tool()
    async def search_parts(
        keyword: str | None = None,
        category_code: str | None = None,
        specs: dict[str, list[str]] | None = None,
        page: int = 1,
    ) -> dict:
        """以關鍵字、型號或分類代碼搜尋 MISUMI 台灣的零件系列。

        keyword 是型號或關鍵字（MISUMI 用語，例如「線性襯套」而不是「線性軸承」）；
        category_code 是 browse_categories 取得的分類代碼，可以和 keyword 擇一或並用。
        specs 是規格篩選：規格欄代碼對應可選值代碼的清單（同欄多值是 OR，不同欄是 AND）。
        代碼只能用前一次 search_parts 回應中 spec_filters 列出的欄位與值（不是 get_series 的
        規格代碼）；不在其中的代碼會回傳錯誤。page 從 1 開始。

        keyword 剛好是 MISUMI 的完整型號時，回傳 part_numbers（型號與品牌）和它所屬的
        series；否則回傳 series 清單、total_count、page、has_next_page 與可用的篩選 spec_filters。找到系列後，
        用 get_series 看規格欄，用 resolve_part_number 組出完整型號。
        """
        keyword = (keyword or "").strip() or None
        category_code = (category_code or "").strip() or None
        if keyword is None and category_code is None:
            return {"error": "請提供 keyword（關鍵字或型號）或 category_code（分類代碼）。"}
        if page < 1:
            return {"error": "page 必須是 1 以上的整數。"}
        filters = {code: tuple(values) for code, values in (specs or {}).items() if values}

        try:
            if keyword is not None:
                hits = await api.suggest_part_numbers(keyword, SUGGEST_COUNT)
                wanted = _normalize(keyword)
                exact = [h for h in hits if _normalize(h.part_number) == wanted]
                if exact:
                    series = await api.search_types(exact[0].part_number)
                    return {
                        "part_numbers": [
                            {
                                "part_number": h.part_number,
                                "series_code": h.series_code,
                                "brand_code": h.brand_code,
                                "brand_name": h.brand_name,
                            }
                            for h in exact
                        ],
                        "series": [_series_dict(s) for s in series],
                    }
            query = SeriesQuery(
                keyword=keyword,
                category_code=category_code,
                specs=filters,
                page=page,
                page_size=SERIES_PAGE_SIZE,
            )
            result = await api.search_series(query)
            if filters:
                await _validate_filters(api, query, result)
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)

        response: dict = {
            "series": [_series_dict(s) for s in result.series],
            "total_count": result.total_count,
            "page": result.page,
            "has_next_page": result.has_next_page,
            "spec_filters": spec_filter_entries(result.spec_filters),
        }
        if not result.series:
            response["suggestion"] = _empty_suggestion(result.total_count, page, bool(filters))
        return response

    @mcp.tool()
    async def browse_categories(category_code: str | None = None) -> dict:
        """瀏覽 MISUMI 的分類樹，找到 search_parts 要用的分類代碼。

        不帶參數：回傳大分類，各自附上下一層的子分類（代碼與名稱）。
        指定分類代碼：回傳該分類的直接子分類（代碼與名稱）和 is_leaf。is_leaf 只對你指定的
        這個分類有意義；子分類是不是最底層，要以它的代碼再呼叫一次才知道。
        is_leaf 為 true 的分類是最底層，可以直接當 search_parts 的 category_code。
        """
        category_code = (category_code or "").strip() or None
        try:
            tree = await api.category_tree(category_code)
        except (MisumiMcpError, StateBusy) as exc:
            return error_response(exc)

        if category_code is None:
            return {
                "categories": [
                    {**_child_dict(c), "children": [_child_dict(k) for k in c.children]}
                    for c in tree
                ]
            }
        node = next((c for c in tree if c.category_code == category_code), tree[0])
        if node.is_leaf:
            message = (
                f"{node.category_code} 是最底層的分類，沒有子分類，可以直接當 search_parts 的 "
                "category_code。"
            )
        else:
            message = (
                f"{node.category_code} 還有下一層子分類，不是最底層。子分類是否為最底層要以"
                "它的代碼再呼叫 browse_categories 確認；這個分類本身也可以當 search_parts 的 "
                "category_code，會彙總底下所有子分類的系列。"
            )
        return {
            "category_code": node.category_code,
            "category_name": node.category_name,
            "is_leaf": node.is_leaf,
            "children": [_child_dict(k) for k in node.children],
            "message": message,
        }


async def _validate_filters(api: MisumiApi, query: SeriesQuery, result: SeriesPage) -> None:
    """篩選的代碼與值要出現在回應的 facet；MISUMI 對未知的篩選不報錯而是忽略。

    篩選後的回應仍帶完整的 facet，所以一般不需要額外請求。有結果卻沒有任何 facet 表示這裡不
    支援規格篩選（例如上層分類），直接回 unknown_spec。只有結果為 0 筆而且回應沒有 facet 時，
    才以同一個關鍵字或分類、不帶篩選再查一次取得 facet 來驗證。
    """
    if result.spec_filters or result.total_count > 0:
        validate_filters(result.spec_filters, query.specs, applied=True)
        return
    unfiltered = await api.search_series(
        SeriesQuery(query.keyword, query.category_code, {}, 1, query.page_size)
    )
    validate_filters(unfiltered.spec_filters, query.specs, applied=False)


def _empty_suggestion(total_count: int, page: int, filtered: bool) -> str:
    if total_count > 0:
        return f"第 {page} 頁超過範圍，總共 {total_count} 筆。請改用較小的 page。"
    hints = [
        "請改用其他關鍵字（MISUMI 的用語，例如「線性襯套」而不是「線性軸承」）或型號前綴",
        "或用 browse_categories 找分類代碼，再以 category_code 搜尋",
    ]
    if filtered:
        hints.insert(1, "或放寬 specs 的規格篩選")
    return "沒有符合的系列。" + "，".join(hints) + "。"
