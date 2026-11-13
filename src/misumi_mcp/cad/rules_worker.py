"""規則 JS 沙盒的子行程：在隔離的 JS 引擎中計算 CADENAS 規則。

由 `cad.rules.RuleEvaluator` 以 `python -I -m misumi_mcp.cad.rules_worker` 啟動。stdin／stdout
是一行一個 JSON 的協定；所有錯誤都轉成協定訊息，不印出 traceback（可能含規則值）。JS 引擎沒有
註冊任何 Python 函式，所以規則程式碼碰不到檔案、網路或行程；規則檔的內容都由父行程傳入。
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import sys
from typing import Any, BinaryIO

# 規則程式碼預期的全域：`window` 是全域物件自己，其他只是讓 find_type_service.js 載入得了的空殼。
_PRELUDE = """
var window = this;
var location = {search: ''};
var console = {
  log: function () {}, info: function () {}, warn: function () {},
  error: function () {}, debug: function () {}
};
var $_POST = '';
"""

_JQUERY_BANNER = "/*! jQuery v"
_JQUERY_END = "/****"
# 網站在檔案結尾以這個區塊自動啟動 `onPN()`；整個區塊移除（只有裡面一個 `onPN();` 呼叫）。
_ONPN_GUARD = re.compile(
    r"if\s*\(\s*window\.HOSTNAME\s*!==?\s*undefined\s*\)\s*\{\s*onPN\s*\(\s*\)\s*;?\s*\}\Z"
)

_FIND_TYPE = """
(function (pn) {
  var found = findType(pn);
  if (found === undefined || found === null || found === false || found === '') return null;
  return String(found);
})(%s)
"""

_LOOKUP = """
(function (type) {
  if (typeof LOOKUP !== 'object' || LOOKUP === null) return JSON.stringify({k: 'bad'});
  if (!Object.prototype.hasOwnProperty.call(LOOKUP, type)) return JSON.stringify({k: 'none'});
  var entry = LOOKUP[type];
  if (!Array.isArray(entry) || entry.length < 2 ||
      typeof entry[0] !== 'string' || typeof entry[1] !== 'string') {
    return JSON.stringify({k: 'bad'});
  }
  return JSON.stringify({k: 'ok', v: [entry[0], entry[1]]});
})(%s)
"""

_RUN_RULE = """
(function (pn, type, prj) {
  m.run(pn, type);
  var built = m.build(prj);
  if (typeof built !== 'object' || built === null ||
      typeof built.vars !== 'object' || built.vars === null || Array.isArray(built.vars)) {
    return JSON.stringify({k: 'bad'});
  }
  var vars = [];
  for (var key in built.vars) {
    if (Object.prototype.hasOwnProperty.call(built.vars, key)) {
      vars.push([key, String(built.vars[key])]);
    }
  }
  return JSON.stringify({k: 'ok', vars: vars});
})(%s, %s, %s)
"""


class _FormatChanged(Exception):
    def __init__(self, marker: str):
        super().__init__(marker)
        self.marker = marker


class _BadRequest(Exception):
    pass


class _Worker:
    def __init__(self, ctx: Any, eval_timeout: float, memory_limit_bytes: int):
        self._ctx = ctx
        self._timeout = eval_timeout
        self._memory = memory_limit_bytes
        self._service_loaded = False

    def run(self, source: str) -> Any:
        return self._ctx.eval(source, timeout_sec=self._timeout, max_memory=self._memory)

    def handle(self, request: dict[str, Any]) -> Any:
        op = request.get("op")
        if op == "load_service":
            return self._load_service(_text(request, "source"))
        if op == "find_type":
            return self._find_type(_text(request, "part_number"))
        if op == "lookup":
            return self._lookup(_text(request, "source"), _text(request, "type"))
        if op == "run_rule":
            return self._run_rule(
                _text(request, "source"),
                _text(request, "part_number"),
                _text(request, "type"),
                _text(request, "prj"),
            )
        raise _BadRequest

    def _load_service(self, source: str) -> None:
        start = source.find(_JQUERY_BANNER)
        end = source.find(_JQUERY_END, start + len(_JQUERY_BANNER)) if start >= 0 else -1
        if start < 0 or end < 0:
            raise _FormatChanged("jquery_banner")
        stripped = (source[:start] + source[end:]).rstrip()
        guard = _ONPN_GUARD.search(stripped)
        if guard is None:
            raise _FormatChanged("onpn_autostart")
        self.run(stripped[: guard.start()])
        self._service_loaded = True

    def _find_type(self, part_number: str) -> str | None:
        if not self._service_loaded:
            raise _BadRequest
        result = self.run(_FIND_TYPE % json.dumps(part_number))
        return result if isinstance(result, str) else None

    def _lookup(self, source: str, type_: str) -> list[str] | None:
        self.run(source)
        outcome = json.loads(self.run(_LOOKUP % json.dumps(type_)))
        if outcome["k"] == "none":
            return None
        if outcome["k"] != "ok":
            raise _FormatChanged("lookup")
        return outcome["v"]

    def _run_rule(self, source: str, part_number: str, type_: str, prj: str) -> dict[str, str]:
        if not self._service_loaded:
            raise _BadRequest
        self.run(source)
        outcome = json.loads(
            self.run(_RUN_RULE % (json.dumps(part_number), json.dumps(type_), json.dumps(prj)))
        )
        if outcome["k"] != "ok":
            raise _FormatChanged("build_result")
        return {key: value for key, value in outcome["vars"]}


def _text(request: dict[str, Any], field: str) -> str:
    value = request.get(field)
    if not isinstance(value, str):
        raise _BadRequest
    return value


def _error_kind(exc: Exception) -> str:
    """引擎的例外依類別名稱分類；回應不帶例外的訊息原文。"""
    name = type(exc).__name__
    if name == "JSTimeoutException":
        return "timeout"
    if name == "JSOOMException":
        return "out_of_memory"
    return "js_error"


def _respond(out: BinaryIO, message: dict[str, Any]) -> None:
    out.write(json.dumps(message).encode("utf-8") + b"\n")
    out.flush()


def _answer(worker: _Worker, line: bytes) -> dict[str, Any]:
    try:
        request = json.loads(line)
    except ValueError:
        return {"id": None, "ok": False, "error": "bad_request"}
    if not isinstance(request, dict):
        return {"id": None, "ok": False, "error": "bad_request"}
    request_id = request.get("id")
    try:
        return {"id": request_id, "ok": True, "result": worker.handle(request)}
    except _BadRequest:
        return {"id": request_id, "ok": False, "error": "bad_request"}
    except _FormatChanged as exc:
        return {"id": request_id, "ok": False, "error": "format_changed", "marker": exc.marker}
    except Exception as exc:
        return {"id": request_id, "ok": False, "error": _error_kind(exc)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rules_worker")
    parser.add_argument("--engine", required=True)
    parser.add_argument("--memory-limit-mb", type=int, required=True)
    parser.add_argument("--eval-timeout", type=float, required=True)
    args = parser.parse_args(argv)

    # 協定用原本的 stdout；之後任何寫到 sys.stdout 的內容改去 stderr，不會污染協定。
    out = sys.stdout.buffer
    sys.stdout = sys.stderr
    stdin = sys.stdin.buffer

    ctx = None
    try:
        engine = importlib.import_module(args.engine)
        ctx = engine.MiniRacer()
        ctx.eval("1+1")
        worker = _Worker(ctx, args.eval_timeout, args.memory_limit_mb * 1024 * 1024)
        worker.run(_PRELUDE)
    except Exception:
        _respond(out, {"ready": False, "error": "engine_unavailable"})
        _close(ctx)
        return 0

    try:
        _respond(out, {"ready": True})
        for line in stdin:
            _respond(out, _answer(worker, line))
    finally:
        # 多個大型 context 留給直譯器關機時回收，會讓 mini-racer 0.14.1 的行程卡住不結束。
        _close(ctx)
    return 0


def _close(ctx: Any) -> None:
    if ctx is None:
        return
    try:
        ctx.close()
    except Exception:
        pass


if __name__ == "__main__":
    raise SystemExit(main())
