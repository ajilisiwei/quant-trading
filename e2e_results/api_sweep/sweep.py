#!/usr/bin/env python3
"""API smoke-test sweep.

Reads the OpenAPI spec, enumerates every (method, path) endpoint, and probes
each with a sensible default request. Saves the response body, status, and
latency under ``e2e_results/api_sweep/<tag>/`` and writes a markdown summary.

Defaults for path params:
- ``stock_code`` -> ``600519``
- ``code``       -> ``600519``
- ``record_id``  -> ``1``
- ``task_id``    -> ``1``
- ``session_id`` -> ``1``
- ``account_id`` -> ``1``
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests

ROOT = Path("/Users/daiweiwei/workbench/ai/quant-trading")
SWEEP_DIR = ROOT / "e2e_results" / "api_sweep"
TOKEN_FILE = ROOT / "data" / ".api_token"
BASE_URL = "http://localhost:8000"

PATH_DEFAULTS = {
    "stock_code": "600519",
    # Use a code that has backtest data; falls back to 600519 only if user
    # provides one. ``002342`` is present in backtest results in fixtures.
    "code": "002342",
    # Real record id from seeded history.
    "record_id": "188",
    # Real session id from seeded analysis tasks (uuid).
    "task_id": "a31fc3eacafa4215b6d97bee2e320cdf",
    "session_id": "1",
    "account_id": "1",
}

# Bodies that are explicitly safe (no destructive side effects, or read-only
# in their default form).
SAFE_POST_BODIES: dict[str, dict[str, Any]] = {
    # Auth
    "POST /api/v1/auth/logout": {},
    # Backtest - read-only run with safe defaults
    "POST /api/v1/backtest/run": {
        "codes": ["600519"],
        "start_date": "2024-01-01",
        "end_date": "2024-03-01",
        "initial_capital": 100000,
    },
    # System config - validate-only, does not persist
    "POST /api/v1/system/config/validate": {
        "items": [{"key": "system.timezone", "value": "Asia/Shanghai"}]
    },
    # Portfolio FX refresh - safe to call (network cache)
    "POST /api/v1/portfolio/fx/refresh": {},
}

# Endpoints we explicitly skip (mutating, expensive, or stateful).
SKIP_ENDPOINTS = {
    # Auth - would change credentials/state
    "POST /api/v1/auth/settings": "mutates auth config",
    "POST /api/v1/auth/login": "would change session state / requires creds",
    "POST /api/v1/auth/change-password": "would mutate credentials",
    # Agent - costly LLM calls, streaming
    "POST /api/v1/agent/chat": "triggers LLM call (cost/time)",
    "POST /api/v1/agent/chat/send": "triggers LLM + notification side effects",
    "POST /api/v1/agent/chat/stream": "SSE streaming, costly LLM call",
    "DELETE /api/v1/agent/chat/sessions/{session_id}": "destructive: deletes session",
    # Analysis - triggers expensive AI pipeline
    "POST /api/v1/analysis/analyze": "triggers AI analysis pipeline (cost/time)",
    "GET /api/v1/analysis/tasks/stream": "SSE stream, would block",
    # History - destructive
    "DELETE /api/v1/history": "destructive: deletes history",
    # Stocks - require uploaded files
    "POST /api/v1/stocks/extract-from-image": "requires multipart image upload",
    "POST /api/v1/stocks/parse-import": "requires multipart file upload",
    # System config mutations
    "PUT /api/v1/system/config": "mutates system config",
    "POST /api/v1/system/config/llm/test-channel": "calls external LLM provider",
    # Portfolio mutations
    "POST /api/v1/portfolio/accounts": "creates account (mutating)",
    "PUT /api/v1/portfolio/accounts/{account_id}": "mutates account",
    "DELETE /api/v1/portfolio/accounts/{account_id}": "destructive: deactivates account",
    "POST /api/v1/portfolio/trades": "mutates: records trade event",
    "POST /api/v1/portfolio/cash-ledger": "mutates: records cash event",
    "POST /api/v1/portfolio/corporate-actions": "mutates: records corp action",
    "POST /api/v1/portfolio/imports/csv/commit": "mutates: commits trades to DB",
}


def slugify(path: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", path).strip("_") or "root"


def resolve_path(path: str) -> str:
    out = path
    for key, val in PATH_DEFAULTS.items():
        out = out.replace("{" + key + "}", quote(val, safe=""))
    return out


def has_unresolved_params(path: str) -> bool:
    return "{" in path and "}" in path


def load_token() -> str:
    return TOKEN_FILE.read_text().strip()


def normalise_tag(raw_tags: list[str] | None) -> str:
    if not raw_tags:
        return "misc"
    return slugify(raw_tags[0]).lower()


def body_for_get_with_query(path: str, op: dict[str, Any]) -> dict[str, str]:
    """Synthesize default query params for GET endpoints when present."""
    params = op.get("parameters", []) or []
    qp: dict[str, str] = {}
    for p in params:
        if p.get("in") != "query":
            continue
        if p.get("required"):
            name = p["name"]
            schema = p.get("schema", {}) or {}
            t = schema.get("type", "string")
            if t in ("integer", "number"):
                qp[name] = "1"
            elif t == "boolean":
                qp[name] = "false"
            elif name in ("date", "target_date", "start_date", "end_date"):
                qp[name] = "2024-03-01"
            elif name in ("code", "stock_code", "symbol"):
                qp[name] = "600519"
            else:
                qp[name] = "test"
    return qp


def main() -> None:
    SWEEP_DIR.mkdir(parents=True, exist_ok=True)
    spec = json.loads((SWEEP_DIR / "openapi.json").read_text())
    token = load_token()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    results: list[dict[str, Any]] = []
    paths = spec.get("paths", {})

    for path, ops in paths.items():
        for method, op in ops.items():
            if method.lower() not in {"get", "post", "put", "delete", "patch"}:
                continue
            method_u = method.upper()
            key = f"{method_u} {path}"
            tag = normalise_tag(op.get("tags"))
            tag_dir = SWEEP_DIR / tag
            tag_dir.mkdir(parents=True, exist_ok=True)
            slug = f"{method_u}_{slugify(path)}.json"
            target_path = tag_dir / slug
            status_path = tag_dir / "_status.txt"

            entry: dict[str, Any] = {
                "method": method_u,
                "path": path,
                "tag": tag,
                "status": None,
                "latency_ms": None,
                "size_bytes": 0,
                "error": None,
                "skipped_reason": None,
                "file": str(target_path.relative_to(SWEEP_DIR)),
            }

            # Skip rules
            if key in SKIP_ENDPOINTS:
                entry["skipped_reason"] = SKIP_ENDPOINTS[key]
                results.append(entry)
                continue

            url_path = resolve_path(path)
            if has_unresolved_params(url_path):
                entry["skipped_reason"] = f"unresolved path params: {path}"
                results.append(entry)
                continue

            url = BASE_URL + url_path

            # Build request kwargs
            req_kwargs: dict[str, Any] = {"headers": headers, "timeout": 30}

            if method_u == "GET":
                qp = body_for_get_with_query(path, op)
                if qp:
                    req_kwargs["params"] = qp
            elif method_u in ("POST", "PUT", "PATCH"):
                # Special-case: multipart form upload
                if key == "POST /api/v1/portfolio/imports/csv/parse":
                    csv_body = (
                        "broker,date,code,side,qty,price\n"
                        "huatai,2024-01-01,600519,buy,100,1700.00\n"
                    )
                    # Drop JSON content-type for multipart; let requests set it.
                    multipart_headers = {k: v for k, v in headers.items() if k != "Content-Type"}
                    req_kwargs["headers"] = multipart_headers
                    req_kwargs["data"] = {"broker": "huatai"}
                    req_kwargs["files"] = {"file": ("sample.csv", csv_body, "text/csv")}
                else:
                    body = SAFE_POST_BODIES.get(key)
                    if body is None:
                        entry["skipped_reason"] = "no safe default body defined"
                        results.append(entry)
                        continue
                    req_kwargs["json"] = body
            elif method_u == "DELETE":
                # Already filtered by SKIP_ENDPOINTS for known destructive ones.
                entry["skipped_reason"] = "DELETE not auto-tested"
                results.append(entry)
                continue

            t0 = time.perf_counter()
            try:
                resp = requests.request(method_u, url, **req_kwargs)
                latency_ms = (time.perf_counter() - t0) * 1000
                entry["status"] = resp.status_code
                entry["latency_ms"] = round(latency_ms, 1)
                ct = resp.headers.get("content-type", "")
                body_bytes = resp.content
                entry["size_bytes"] = len(body_bytes)
                # Try to format as JSON if possible
                if "application/json" in ct:
                    try:
                        target_path.write_text(
                            json.dumps(resp.json(), ensure_ascii=False, indent=2)
                        )
                    except Exception:
                        target_path.write_bytes(body_bytes)
                else:
                    target_path.write_bytes(body_bytes)
            except requests.RequestException as e:
                entry["status"] = -1
                entry["error"] = str(e)
                target_path.write_text(json.dumps({"error": str(e)}, indent=2))
            except Exception as e:  # noqa: BLE001
                entry["status"] = -1
                entry["error"] = f"unexpected: {e}"
                target_path.write_text(json.dumps({"error": str(e)}, indent=2))

            # Append a status line
            with status_path.open("a") as fh:
                fh.write(
                    f"{method_u} {path} -> {entry['status']} ({entry['latency_ms']} ms, {entry['size_bytes']} bytes)\n"
                )

            results.append(entry)

    # Write JSON results
    (SWEEP_DIR / "results.json").write_text(json.dumps(results, indent=2, ensure_ascii=False))

    # Build summary.md
    write_summary(results)


def write_summary(results: list[dict[str, Any]]) -> None:
    by_tag: dict[str, list[dict[str, Any]]] = {}
    for r in results:
        by_tag.setdefault(r["tag"], []).append(r)

    total = len(results)
    passed = sum(1 for r in results if isinstance(r["status"], int) and 200 <= r["status"] < 300)
    failed = [r for r in results if isinstance(r["status"], int) and r["status"] >= 400]
    network_err = [r for r in results if r["status"] == -1]
    skipped = [r for r in results if r["skipped_reason"]]

    lines: list[str] = []
    lines.append("# API Sweep Summary\n")
    lines.append(f"- Total endpoints: **{total}**")
    lines.append(f"- Passed (2xx): **{passed}**")
    lines.append(f"- Failed (>=400): **{len(failed)}**")
    lines.append(f"- Network errors: **{len(network_err)}**")
    lines.append(f"- Skipped: **{len(skipped)}**")
    lines.append("")

    for tag in sorted(by_tag):
        lines.append(f"## tag: `{tag}`\n")
        lines.append("| method | path | status | latency_ms | size | note |")
        lines.append("|---|---|---|---|---|---|")
        for r in sorted(by_tag[tag], key=lambda x: (x["method"], x["path"])):
            note = ""
            if r["skipped_reason"]:
                note = f"SKIPPED: {r['skipped_reason']}"
            elif r["error"]:
                note = f"ERROR: {r['error']}"
            status_disp = r["status"] if r["status"] is not None else "-"
            lat = r["latency_ms"] if r["latency_ms"] is not None else "-"
            size = r["size_bytes"] or "-"
            lines.append(
                f"| {r['method']} | `{r['path']}` | {status_disp} | {lat} | {size} | {note} |"
            )
        lines.append("")

    if failed or network_err:
        lines.append("## Failures (full body)\n")
        for r in failed + network_err:
            lines.append(f"### {r['method']} `{r['path']}` -> {r['status']}")
            body_path = SWEEP_DIR / r["file"]
            body_text = ""
            if body_path.exists():
                try:
                    body_text = body_path.read_text()
                except Exception as e:
                    body_text = f"(could not read: {e})"
            if len(body_text) > 4000:
                body_text = body_text[:4000] + "\n... (truncated)"
            lines.append("```")
            lines.append(body_text)
            lines.append("```")
            lines.append("")

    lines.append("## Final Counts\n")
    lines.append(f"- Total: {total}")
    lines.append(f"- Passed: {passed}")
    lines.append(f"- Failed: {len(failed)}")
    lines.append(f"- Network errors: {len(network_err)}")
    lines.append(f"- Skipped: {len(skipped)}")

    (SWEEP_DIR / "summary.md").write_text("\n".join(lines))


if __name__ == "__main__":
    main()
