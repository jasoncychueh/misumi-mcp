"""登入相關的跨行程案例所用的子行程入口。

子行程以 fakes.processes.Child 啟動（spawn），入口都是模組層級的 async 函式；正式程式碼都在函式內匯入。
子行程的時鐘一律是系統時鐘（RealClock），所以父行程在跨行程案例中也要用系統時鐘建立元件，
否則 session 的到期時間與子行程的判斷會落在不同的時間基準上。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any


async def _token_and_user(session: Any) -> tuple[str, str]:
    """with_session 的 op：回傳這次呼叫實際使用的 token 與使用者代碼。"""
    return session.token, session.user_code


async def save_session_child(
    data_dir: Path,
    fields: dict[str, Any],
    ready: Any = None,
    go: Any = None,
) -> str:
    """在子行程中寫入一筆 session。"""
    from fakes import Built, make_token_store, seed_session, settings_for
    from fakes.processes import wait_for_event

    registry = Built()
    try:
        store = make_token_store(registry, settings_for(Path(data_dir)))
        if ready is not None:
            ready.set()
            await wait_for_event(go)
        await seed_session(store, **fields)
        return "saved"
    finally:
        await registry.close()


async def accept_terms_child(
    data_dir: Path,
    records: list[tuple[str, list[str], datetime]],
    ready: Any = None,
    go: Any = None,
) -> int:
    """在子行程中依序記錄條款同意；records 每一筆是 (使用者代碼, 條款值, 時間)。"""
    from fakes import Built, make_terms_store, settings_for
    from fakes.processes import wait_for_event
    from misumi_mcp.auth.terms import TermId

    registry = Built()
    try:
        terms = make_terms_store(registry, settings_for(Path(data_dir)))
        if ready is not None:
            ready.set()
            await wait_for_event(go)
        for user_code, term_values, at in records:
            await terms.accept(user_code, {TermId(value) for value in term_values}, at)
        return len(records)
    finally:
        await registry.close()


async def session_child(
    data_dir: Path,
    hosts: dict[str, str],
    ready: Any = None,
    go: Any = None,
) -> tuple[str, str]:
    """在子行程中以共用的資料目錄呼叫一次 with_session，回傳 (token, 使用者代碼)。"""
    from fakes import Built, make_auth_stack, settings_for
    from fakes.clock import RealClock
    from fakes.processes import wait_for_event

    registry = Built()
    try:
        settings = settings_for(Path(data_dir), host_overrides=hosts)
        stack = make_auth_stack(registry, settings, RealClock())
        if ready is not None:
            ready.set()
            await wait_for_event(go)
        return await stack.auth.with_session(_token_and_user)
    finally:
        await registry.close()
