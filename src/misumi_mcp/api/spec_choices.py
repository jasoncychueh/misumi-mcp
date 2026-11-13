"""規格對照、驗證與剩餘選擇的純函式。

MISUMI 不驗證規格輸入（不合法的值只得到 `totalCount:0`，越界的加工選項被靜默忽略），所以
驗證依據未縮小的基礎回應在這裡做。這個模組不發請求，也不 import 上層，可以直接用值測試。
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from misumi_mcp.api.errors import SpecInputError
from misumi_mcp.api.models import (
    NumericRange,
    NumericSpec,
    PartNumberPage,
    SpecField,
    SpecValue,
)
from misumi_mcp.config import SPEC_ELIMINATION_MAX_INPUTS

# 剩餘選擇的回應上限：每欄最多列出的值，與列出候選型號的筆數上限。
SPEC_VALUE_LIMIT = 30
CANDIDATE_LIMIT = 10

LABEL_SEPARATOR = " / "

# 未確定的可變尺寸型號的範本字樣，例如 `SENAS3-[50-200/1]`。
_PART_TEMPLATE = re.compile(r"\[[\d.]+-[\d.]+/[\d.]+\]")


@dataclass(frozen=True)
class SpecTable:
    """基礎回應的「欄位 → 值與數值範圍」對照表（含加工選項）。"""

    fields: Mapping[str, SpecField]
    # `alterationSpecList` 來源的欄位代碼（加工選項）。
    alteration_codes: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Leaf:
    """一個可選的值：有子值的父值只有它的子值是 Leaf。label 子值是「父值 / 子值」。"""

    value: str
    label: str
    hidden: bool
    selected: bool


# -- 值的走訪 ---------------------------------------------------------------------------


def _walk(
    values: Sequence[SpecValue], path: tuple[str, ...] = ()
) -> Iterator[tuple[SpecValue, tuple[str, ...]]]:
    for value in values:
        here = (*path, value.label)
        yield value, here
        yield from _walk(value.children, here)


def leaves(field: SpecField) -> list[Leaf]:
    """欄位中可選的值（子值取代它的父值）。"""
    return [
        Leaf(v.value, LABEL_SEPARATOR.join(path), v.hidden, v.selected)
        for v, path in _walk(field.values)
        if not v.children
    ]


def visible_leaves(field: SpecField) -> list[Leaf]:
    """目前還有零件的值；全部都被隱藏時回傳全部。"""
    items = leaves(field)
    return [leaf for leaf in items if not leaf.hidden] or items


def value_dicts(items: Sequence[Leaf]) -> list[dict[str, str]]:
    return [{"value": leaf.value, "label": leaf.label} for leaf in items]


def _selected_leaves(field: SpecField) -> list[Leaf]:
    selected: list[Leaf] = []
    for value in field.values:
        if value.children:
            chosen = [c for c in value.children if c.selected]
            if chosen:
                selected.extend(
                    Leaf(c.value, f"{value.label}{LABEL_SEPARATOR}{c.label}", c.hidden, True)
                    for c in chosen
                )
            elif value.selected:
                selected.append(Leaf(value.value, value.label, value.hidden, True))
        elif value.selected:
            selected.append(Leaf(value.value, value.label, value.hidden, True))
    return selected


# -- 數值 -------------------------------------------------------------------------------


def _decimal(text: str) -> Decimal | None:
    try:
        number = Decimal(text)
    except InvalidOperation:
        return None
    return number if number.is_finite() else None


def canonical_number(number: Decimal) -> str:
    """送給 MISUMI 的數值字串：沒有多餘的小數零與前導零、不用指數（100.0 與 100 都是 `100`）。

    MISUMI 以字串比對數值，`4.0`、`04` 都得到 0 筆，所以送出前一律正規化。
    """
    text = format(number.normalize(), "f")
    return "0" if text in ("-0", "") else text


def _input_text(raw: str | int | float) -> str:
    """agent 給的值轉成文字：字串去掉前後空白，JSON 數字轉成正規化的十進位字串。"""
    if isinstance(raw, str):
        return raw.strip()
    number = _decimal(str(raw))
    return canonical_number(number) if number is not None else str(raw)


def numeric_of(field: SpecField | None) -> NumericSpec | None:
    """欄位的數值輸入設定；`numericSpec` 的範圍清單為空時不是數值欄。"""
    if field is None or field.numeric is None or not field.numeric.ranges:
        return None
    return field.numeric


def _json_number(number: Decimal) -> int | float:
    return int(number) if number == number.to_integral_value() else float(number)


def range_dicts(numeric: NumericSpec | None) -> list[dict[str, Any]]:
    if numeric is None:
        return []
    return [
        {
            "min": _json_number(r.min),
            "max": _json_number(r.max),
            "step": _json_number(r.step) if r.step is not None else None,
        }
        for r in numeric.ranges
    ]


def _format_ranges(numeric: NumericSpec | None) -> str:
    if numeric is None or not numeric.ranges:
        return "（回應沒有範圍）"
    parts = []
    for r in numeric.ranges:
        text = f"{_json_number(r.min)}–{_json_number(r.max)}"
        if r.step is not None:
            text += f"（間隔 {_json_number(r.step)}）"
        parts.append(text)
    return "、".join(parts)


def _in_range(number: Decimal, r: NumericRange) -> bool:
    if not r.min <= number <= r.max:
        return False
    return r.step is None or (number - r.min) % r.step == 0


def _in_ranges(number: Decimal, numeric: NumericSpec) -> bool:
    # 回應沒有給範圍時無從檢查，是否套用由 echo 判斷。
    return not numeric.ranges or any(_in_range(number, r) for r in numeric.ranges)


def _same_number(a: str, b: str) -> bool:
    da, db = _decimal(a.strip()), _decimal(b.strip())
    if da is not None and db is not None:
        return da == db
    return a.strip() == b.strip()


# -- 對照表與驗證 -------------------------------------------------------------------------


def build_spec_table(base: PartNumberPage) -> SpecTable:
    """由未縮小的基礎回應建立對照表；欄位包含 `partNumberSpecList` 與 `alterationSpecList`。"""
    return SpecTable(
        {f.spec_code: f for f in (*base.specs, *base.alteration_specs)},
        frozenset(f.spec_code for f in base.alteration_specs),
    )


def split_deferred(
    table: SpecTable, base: PartNumberPage, specs: Mapping[str, str | int | float]
) -> tuple[dict[str, str | int | float], dict[str, str | int | float]]:
    """把 `specs` 分成基礎回應認得的輸入與延後的輸入。

    加工選項只在型號已確定的回應中出現，所以基礎回應沒有 `alterationSpecList` 時，找不到的
    代碼可能是加工選項：先延後，等縮小後的型號完整再依加工選項的清單檢查。
    """
    if base.alteration_specs:
        return dict(specs), {}
    known = {code: value for code, value in specs.items() if code in table.fields}
    deferred = {code: value for code, value in specs.items() if code not in table.fields}
    return known, deferred


def validate_specs(table: SpecTable, specs: Mapping[str, str | int | float]) -> dict[str, str]:
    """把 agent 給的規格轉成可送出的 `spec_code → 值代碼或數值字串`。

    離散值依序比對：任一層的值代碼；完全相同的顯示文字（子值是「父值 / 子值」）；子值自己的
    顯示文字，只在該欄唯一時才算。數值依 min／max／step 檢查。不符時 raise `SpecInputError`。
    """
    resolved: dict[str, str] = {}
    for spec_code, raw in specs.items():
        field = table.fields.get(spec_code)
        if field is None:
            raise _unknown_spec(table, spec_code)
        resolved[spec_code] = _resolve_value(field, _input_text(raw))
    return resolved


def numeric_inputs(table: SpecTable, resolved: Mapping[str, str]) -> dict[str, str]:
    """`resolved` 中以數值輸入的項目（不是離散值代碼的那些）。"""
    inputs = {}
    for spec_code, value in resolved.items():
        field = table.fields.get(spec_code)
        if field is None or numeric_of(field) is None:
            continue
        if any(v.value == value for v, _ in _walk(field.values)):
            continue
        inputs[spec_code] = value
    return inputs


def _resolve_value(field: SpecField, text: str) -> str:
    nodes = list(_walk(field.values))
    for value, _ in nodes:
        if value.value == text:
            return value.value

    numeric = numeric_of(field)
    number = _decimal(text) if numeric is not None else None
    if numeric is not None and number is not None and _in_ranges(number, numeric):
        return canonical_number(number)

    full = [(v.value, label) for v, path in nodes if (label := LABEL_SEPARATOR.join(path)) == text]
    matched = _single_match(field, text, full)
    if matched is not None:
        return matched
    own = [
        (v.value, LABEL_SEPARATOR.join(path))
        for v, path in nodes
        if len(path) > 1 and path[-1] == text
    ]
    matched = _single_match(field, text, own)
    if matched is not None:
        return matched

    if numeric is not None and (number is not None or not leaves(field)):
        raise SpecInputError(
            "out_of_range",
            f"規格 {field.spec_code}（{field.name}）的值 {text!r} 不在允許的範圍："
            f"{_format_ranges(numeric)}。",
            {
                "spec_code": field.spec_code,
                "value": text,
                "ranges": range_dicts(numeric),
            },
        )
    raise _invalid_value(field, text)


def _invalid_value(field: SpecField, text: str) -> SpecInputError:
    return SpecInputError(
        "invalid_value",
        f"規格 {field.spec_code}（{field.name}）的值 {text!r} 不是可選值。可以用 choices 中的"
        "值代碼，或完全相同的顯示文字。",
        {
            "spec_code": field.spec_code,
            "value": text,
            "choices": value_dicts(visible_leaves(field)),
        },
    )


def _single_match(field: SpecField, text: str, matches: list[tuple[str, str]]) -> str | None:
    """沒有相符回傳 None，剛好一個回傳代碼，多個（歧義）raise。"""
    if not matches:
        return None
    if len(matches) == 1:
        return matches[0][0]
    labels = [label for _, label in matches]
    if len(set(labels)) < len(labels):
        labels = [f"{label}（{code}）" for code, label in matches]
    raise SpecInputError(
        "ambiguous_value",
        f"規格 {field.spec_code}（{field.name}）的值 {text!r} 對應到多個選項，請改用其中一個"
        "完整的「父值 / 子值」或值代碼。",
        {"spec_code": field.spec_code, "value": text, "candidates": labels},
    )


def _unknown_spec(table: SpecTable, spec_code: str) -> SpecInputError:
    return _unknown_spec_in(list(table.fields.values()), spec_code)


def _unknown_spec_in(fields: Sequence[SpecField], spec_code: str) -> SpecInputError:
    if not fields:
        return SpecInputError(
            "unknown_spec",
            f"{spec_code!r} 沒有可用的規格篩選：這裡的回應沒有任何規格欄（通常是上層分類，不支援"
            "規格篩選）。請用 browse_categories 找更下層的分類，再以該分類的 category_code 搜尋。",
            {"spec_code": spec_code, "spec_codes": []},
        )
    listing = "、".join(f"{f.spec_code}（{f.name}）" for f in fields)
    return SpecInputError(
        "unknown_spec",
        f"{spec_code!r} 不是可用的規格欄代碼。可用的欄位：{listing}。",
        {"spec_code": spec_code, "spec_codes": [f.spec_code for f in fields]},
    )


def no_match_error(table: SpecTable, specs: Mapping[str, str]) -> SpecInputError:
    """各值都合法、但組合沒有任何型號。"""
    return SpecInputError(
        "no_match",
        "指定的規格組合沒有任何型號。請改選 choices 中其他的值，或拿掉其中幾項規格。",
        {
            "specs": dict(specs),
            "choices": {
                code: value_dicts(visible_leaves(field))
                for code, field in table.fields.items()
                if leaves(field)
            },
        },
    )


# -- 縮小回應的檢查 ------------------------------------------------------------------------


def find_field(page: PartNumberPage, spec_code: str) -> SpecField | None:
    for field in (*page.specs, *page.alteration_specs):
        if field.spec_code == spec_code:
            return field
    return None


def check_applied(page: PartNumberPage, inputs: Mapping[str, str]) -> None:
    """每個數值輸入都必須在縮小回應中被 echo；MISUMI 會靜默忽略越界的加工選項。"""
    for spec_code, value in inputs.items():
        field = find_field(page, spec_code)
        echoed = field.numeric.echoed_value if field and field.numeric else None
        if echoed is not None and _same_number(echoed, value):
            continue
        name = field.name if field else spec_code
        numeric = field.numeric if field else None
        raise SpecInputError(
            "not_applied",
            f"規格 {spec_code}（{name}）的值 {value} 沒有被 MISUMI 套用（被忽略）。這組輸入"
            f"下允許的範圍：{_format_ranges(numeric)}。",
            {"spec_code": spec_code, "value": value, "ranges": range_dicts(numeric)},
        )


def option_inputs(table: SpecTable, resolved: Mapping[str, str]) -> dict[str, str]:
    """`resolved` 中屬於清單型加工選項的輸入。"""
    inputs = {}
    for spec_code, value in resolved.items():
        field = table.fields.get(spec_code)
        if spec_code in table.alteration_codes and field is not None and numeric_of(field) is None:
            inputs[spec_code] = value
    return inputs


def check_options_applied(page: PartNumberPage, inputs: Mapping[str, str]) -> None:
    """清單型加工選項的值必須在回應中被選；MISUMI 對不接受的值同樣靜默忽略。

    `hiddenFlag` 的值不預先拒絕：標記隨其他輸入變動，是否被選才是 MISUMI 實際套用與否。
    """
    for spec_code, value in inputs.items():
        field = next((f for f in page.alteration_specs if f.spec_code == spec_code), None)
        node = None
        if field is not None:
            node = next((v for v, _ in _walk(field.values) if v.value == value), None)
        if node is not None and _marked(node):
            continue
        name = field.name if field else spec_code
        shown = [leaf for leaf in leaves(field) if not leaf.hidden] if field else []
        raise SpecInputError(
            "not_applied",
            f"加工選項 {spec_code}（{name}）的值 {value!r} 沒有被 MISUMI 套用（被忽略）。請從 "
            "choices 擇一，並確認其他輸入下這個選項可用。",
            {"spec_code": spec_code, "value": value, "choices": value_dicts(shown)},
        )


def is_complete(page: PartNumberPage) -> bool:
    """完整型號：`completeFlag == "1"`、恰好一筆、型號不含 `[min-max/step]` 範本字樣。"""
    return (
        page.complete
        and len(page.parts) == 1
        and _PART_TEMPLATE.search(page.parts[0].part_number) is None
    )


def needs_elimination(page: PartNumberPage) -> bool:
    """不完整、而離散欄位都已決定：缺值的依賴選項與被拒的依賴數值在單一回應中分不出來。"""
    return not page.complete and page.guide_count == page.max_guide_count


def can_eliminate(inputs: Mapping[str, str]) -> bool:
    return 0 < len(inputs) <= SPEC_ELIMINATION_MAX_INPUTS


def check_elimination(
    spec_code: str, value: str, without: PartNumberPage, others: Sequence[str]
) -> None:
    """`without` 是拿掉這個輸入、保留其他輸入的回應；用它顯示的範圍檢查這個輸入。"""
    field = find_field(without, spec_code)
    numeric = numeric_of(field)
    number = _decimal(value)
    if field is None or numeric is None or number is None:
        return
    if _in_ranges(number, numeric):
        return
    depends = "、".join(others)
    raise SpecInputError(
        "out_of_range",
        f"規格 {spec_code}（{field.name}）的值 {value} 在目前其他輸入下不被接受，允許範圍："
        f"{_format_ranges(numeric)}。這個範圍會隨其他輸入（{depends}）改變。",
        {
            "spec_code": spec_code,
            "value": value,
            "ranges": range_dicts(numeric),
            "depends_on": list(others),
        },
    )


def _range_key(field: SpecField | None) -> tuple | None:
    numeric = numeric_of(field)
    if numeric is None:
        return None
    return tuple((r.min, r.max, r.step) for r in numeric.ranges)


def dependent_specs(
    narrowed: PartNumberPage,
    eliminated: Mapping[str, PartNumberPage],
    given: Collection[str],
) -> list[dict[str, Any]]:
    """尚未給值、而範圍在縮小回應與某個逐一排除回應中不同的數值欄或加工選項。

    MISUMI 沒有標示哪些選項必填，所以這是推斷：範圍受 agent 給的輸入影響的選項，很可能是
    那個輸入要求的後續選項。
    """
    result = []
    for field in (*narrowed.specs, *narrowed.alteration_specs):
        numeric = numeric_of(field)
        if numeric is None or field.spec_code in given:
            continue
        depends_on = [
            spec_code
            for spec_code, page in eliminated.items()
            if _range_key(find_field(page, field.spec_code)) != _range_key(field)
        ]
        if depends_on:
            result.append(
                {
                    "spec_code": field.spec_code,
                    "name": field.name,
                    "ranges": range_dicts(numeric),
                    "depends_on": depends_on,
                }
            )
    return result


def unaccepted_hint(narrowed: PartNumberPage, inputs: Mapping[str, str]) -> str:
    """數值輸入多到不逐一排除時的提示：列出每個給定的數值與它在縮小回應中的範圍。"""
    lines = []
    for spec_code, value in inputs.items():
        field = find_field(narrowed, spec_code)
        name = field.name if field else spec_code
        numeric = numeric_of(field)
        lines.append(f"{name}（{spec_code}）= {value}，範圍 {_format_ranges(numeric)}")
    return (
        f"給定的數值輸入超過 {SPEC_ELIMINATION_MAX_INPUTS} 個，沒有逐一確認各值是否被接受；"
        "其中可能有依賴其他輸入而不被接受的值。目前各值與回應中的範圍：" + "；".join(lines) + "。"
    )


# -- 剩餘選擇 -------------------------------------------------------------------------------


def _numeric_entry(field: SpecField, *, optional: bool) -> dict[str, Any]:
    numeric = numeric_of(field)
    return {
        "spec_code": field.spec_code,
        "name": field.name,
        "ranges": range_dicts(numeric),
        "value": numeric.echoed_value if numeric else None,
        "optional": optional,
    }


def numeric_specs(page: PartNumberPage) -> list[dict[str, Any]]:
    """數值欄，以及數值型的加工選項（`optional: true`）。

    `numericSpec` 帶有非空範圍清單的就是數值型，即使同時有離散值。
    """
    entries = [_numeric_entry(f, optional=False) for f in page.specs if numeric_of(f)]
    entries += [_numeric_entry(f, optional=True) for f in page.alteration_specs if numeric_of(f)]
    return entries


def option_specs(page: PartNumberPage) -> list[dict[str, Any]]:
    """清單型的加工選項：有可選值，而且沒有帶範圍的 `numericSpec`。沒有這種選項時是空清單。"""
    entries = []
    for field in page.alteration_specs:
        if numeric_of(field) is not None or not field.values:
            continue
        chosen = _selected_leaves(field)
        entries.append(
            {
                "spec_code": field.spec_code,
                "name": field.name,
                "values": value_dicts(leaves(field)),
                "selected": chosen[0].value if chosen else None,
            }
        )
    return entries


def _given_leaves(field: SpecField, given_value: str) -> list[Leaf]:
    """agent 給的值在欄位中對應的可選值；不是列表中的值（例如數值）時用 echo 或給定值本身。"""
    for value, path in _walk(field.values):
        if value.value != given_value:
            continue
        if not value.children:
            return [Leaf(value.value, LABEL_SEPARATOR.join(path), value.hidden, True)]
        return [
            Leaf(v.value, LABEL_SEPARATOR.join(p), v.hidden, True)
            for v, p in _walk(value.children, path)
            if not v.children
        ]
    echoed = field.numeric.echoed_value if field.numeric else None
    shown = echoed or given_value
    return [Leaf(shown, shown, False, True)]


def summarize_choices(
    page: PartNumberPage, table: SpecTable, given: Mapping[str, str] | None = None
) -> dict[str, Any]:
    """`resolve_part_number` 回應中 selected／open／fixed／numeric／candidates 的部分。

    一個離散欄位只會出現在 `selected_specs`、`open_specs`、`fixed_specs` 其中之一：
    有值被標為 selected 的欄位只列在 selected（它自己的 hiddenFlag 不考慮自己的選擇，所以仍有
    多個可見值）；其餘依可見值數量分到 open（兩個以上）或 fixed（一個）。agent 給了代碼的欄位，
    或數值有被 echo 的欄位，也視為已選定（以型號路徑查詢時 MISUMI 不標 selectedFlag）。
    """
    given = given or {}
    selected_specs: list[dict[str, Any]] = []
    open_specs: list[dict[str, Any]] = []
    fixed_specs: list[dict[str, Any]] = []
    for field in page.specs:
        if not field.values:
            continue  # 純數值欄只列在 numeric_specs
        known = table.fields.get(field.spec_code)
        name = field.name or (known.name if known else "")
        chosen = _selected_leaves(field)
        if not chosen and field.spec_code in given:
            chosen = _given_leaves(field, given[field.spec_code])
        elif not chosen and field.numeric is not None and field.numeric.echoed_value:
            chosen = _given_leaves(field, field.numeric.echoed_value)
        if chosen:
            selected_specs.append(
                {"spec_code": field.spec_code, "name": name, "values": value_dicts(chosen)}
            )
            continue
        visible = [leaf for leaf in leaves(field) if not leaf.hidden]
        if len(visible) >= 2:
            open_specs.append(
                {
                    "spec_code": field.spec_code,
                    "name": name,
                    "unit": field.unit,
                    "values": value_dicts(visible[:SPEC_VALUE_LIMIT]),
                    "more_count": max(0, len(visible) - SPEC_VALUE_LIMIT),
                }
            )
        elif len(visible) == 1:
            fixed_specs.append(
                {"spec_code": field.spec_code, "name": name, "label": visible[0].label}
            )
    summary: dict[str, Any] = {
        "selected_specs": selected_specs,
        "open_specs": open_specs,
        "fixed_specs": fixed_specs,
        "numeric_specs": numeric_specs(page),
    }
    if page.parts and page.total_count <= CANDIDATE_LIMIT:
        # 範本列（例如 `PSFJ6-[15-900/1]`）需要先給數值才是型號，不能當 part_number 傳回。
        summary["candidates"] = [
            p.part_number for p in page.parts if _PART_TEMPLATE.search(p.part_number) is None
        ]
    return summary


# -- 系列搜尋的規格篩選（seriesSpecList）-----------------------------------------------------


def spec_filter_entries(facets: Sequence[SpecField]) -> list[dict[str, Any]]:
    """系列搜尋回應的規格 facet：每欄列出可見的值（上限與 more_count 同 open_specs）與已選的值。"""
    entries = []
    for field in facets:
        if not leaves(field):
            continue
        visible = [leaf for leaf in leaves(field) if not leaf.hidden]
        entries.append(
            {
                "spec_code": field.spec_code,
                "name": field.name,
                "values": value_dicts(visible[:SPEC_VALUE_LIMIT]),
                "more_count": max(0, len(visible) - SPEC_VALUE_LIMIT),
                "selected": [leaf.value for leaf in _selected_leaves(field)],
            }
        )
    return entries


def _marked(value: SpecValue) -> bool:
    return value.selected or any(_marked(child) for child in value.children)


def validate_filters(
    facets: Sequence[SpecField], filters: Mapping[str, Sequence[str]], *, applied: bool
) -> None:
    """篩選的欄位代碼與值必須出現在回應的 facet（MISUMI 對未知的篩選不報錯而是忽略）。

    `applied` 為真時，回應是篩選後的結果，值還必須被標為 selected（沒有被標示表示被忽略）。
    """
    by_code = {field.spec_code: field for field in facets}
    for spec_code, values in filters.items():
        field = by_code.get(spec_code)
        if field is None:
            raise _unknown_spec_in(list(facets), spec_code)
        nodes = {value.value: value for value, _ in _walk(field.values)}
        for value in values:
            node = nodes.get(value)
            if node is None or (applied and not _marked(node)):
                raise _invalid_value(field, value)
