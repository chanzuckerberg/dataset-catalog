#!/usr/bin/env python3
"""Stdlib read path for the catalog.

Fallback when catalog-client is not installed, gap-filler for API query params
the `catalog` CLI has no flag for (`--filter KEY=VALUE`), and the paced walker
behind full reports (`search --all --out`). Mirrors the `catalog` CLI's flags
and exit codes (1 error, 2 usage, 3 auth, 4 not found, 5 server); `--help`
and discover --dry-run work offline. Uses CATALOG_API_URL and CATALOG_API_TOKEN
for live reads. Output defaults to JSON.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _env import (  # noqa: E402
    TOKEN_VAR,
    URL_VAR,
    Unreachable,
    catalog_settings,
    client_version,
    env_from_url,
    fetch,
)

EXIT_ERROR, EXIT_USAGE, EXIT_AUTH, EXIT_NOT_FOUND, EXIT_SERVER = 1, 2, 3, 4, 5
TIMEOUT = 30.0
SINGLE_PAGE_MAX = 100
WALK_PAGE_MAX = 1000
RESOLVE_MAX = 100
WALK_429_RETRIES = 3
FACETS_DEFAULT = "organism,tissue,assay,disease,project,modality,sub_modality"
PLAN_FIELDS = ("project", "modality", "dataset_type")
# Search params the CLI exposes as flags, in CLI order; `--combined` and `--q` are handled apart.
FILTER_FLAGS = (
    "organism",
    "tissue",
    "assay",
    "disease",
    "sub_modality",
    "development_stage",
    "project",
    "access_scope",
    "modality",
    "file_format",
    "storage_platform",
    "dataset_type",
    "observation_unit",
    "uri_prefix",
    "collection_id",
)
SEARCH_CONTROL_PARAMS = {
    "facets",
    "fields",
    "sort",
    "cursor",
    "limit",
    "hydrate",
    "shape",
}
FILTER_KEY = re.compile(r"^[a-z_]+$")
TABLE_FIELDS = (
    "name",
    "canonical_id",
    "version",
    "project",
    "modality",
    "sub_modality",
    "organism",
    "tissue",
    "assay",
    "is_latest",
)
TABLE_PER_GROUP = 3
TABLE_MAX_ROWS = 25

sleep = time.sleep


class Fail(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


class RateLimited(Exception):
    def __init__(self, retry_after: float):
        super().__init__(f"rate limited; retry after {retry_after:.0f}s")
        self.retry_after = retry_after


# ---------------------------------------------------------------------- wire


def settings() -> tuple[str, str]:
    url, token = catalog_settings()
    if not url:
        raise Fail(
            EXIT_USAGE,
            f"{URL_VAR} is not set, so there is no catalog to query. Export {URL_VAR} "
            f"and {TOKEN_VAR} for the catalog you want (catalog-guide skill).",
        )
    if not token:
        raise Fail(
            EXIT_USAGE,
            f"{TOKEN_VAR} is not set; set it for this catalog (catalog-guide skill).",
        )
    return url, token


def encode(params: dict) -> str:
    # httpx sends bools as true/false; urlencode would send True/False.
    def wire(value):
        return str(value).lower() if isinstance(value, bool) else value

    flat = {
        k: [wire(x) for x in v] if isinstance(v, list) else wire(v)
        for k, v in params.items()
    }
    return urllib.parse.urlencode(flat, doseq=True)


def fetch_json(path: str, params: dict | None = None) -> dict:
    """One GET under /api/v1/; raises Fail for terminal errors and RateLimited on 429."""
    url, token = settings()
    target = f"{url}/api/v1/{path}"
    if params:
        target += "?" + encode(params)
    try:
        status, raw, headers = fetch(target, token, TIMEOUT)
    except Unreachable as exc:
        raise Fail(EXIT_SERVER, f"could not reach {url}: {exc}") from exc
    if status < 300:
        return json.loads(raw.decode("utf-8"))
    try:
        detail = json.loads(raw.decode("utf-8")).get("detail")
    except (ValueError, AttributeError):
        detail = raw.decode("utf-8", "replace")[:300]
    if status == 429:
        wait = (headers.get("Retry-After") or "").strip()
        raise RateLimited(float(wait) if wait.isdigit() else 1.0)
    message = f"HTTP {status} from {path}: {json.dumps(detail) if not isinstance(detail, str) else detail}"
    if status in (401, 403):
        raise Fail(EXIT_AUTH, message)
    if status == 404:
        raise Fail(EXIT_NOT_FOUND, message)
    if status >= 500:
        raise Fail(EXIT_SERVER, message)
    raise Fail(EXIT_ERROR, message)


def request(path: str, params: dict | None = None) -> dict:
    try:
        return fetch_json(path, params)
    except RateLimited as first:
        sleep(min(first.retry_after, 10))
        try:
            return fetch_json(path, params)
        except RateLimited as again:
            raise Fail(EXIT_SERVER, str(again)) from again


# ------------------------------------------------------------------- params


def filter_params(args: argparse.Namespace) -> dict:
    """The user's filter set: --q, the CLI filter flags, --combined and every --filter."""
    params: dict = {}
    if args.q:
        params["q"] = args.q
    for name in FILTER_FLAGS:
        if getattr(args, name, None) is not None:
            params[name] = getattr(args, name)
    if getattr(args, "combined", None) is not None:
        params["is_combined"] = args.combined
    for item in args.filter or []:
        key, sep, value = item.partition("=")
        if not sep or not FILTER_KEY.match(key):
            raise Fail(
                EXIT_USAGE,
                f"--filter expects KEY=VALUE with KEY matching [a-z_]+, got {item!r}",
            )
        if key in params:
            params[key] = (
                params[key] if isinstance(params[key], list) else [params[key]]
            ) + [value]
        else:
            params[key] = value
    return params


def split_list(text: str | None) -> list[str] | None:
    return [part.strip() for part in text.split(",") if part.strip()] if text else None


def search_params(args: argparse.Namespace) -> dict:
    params = filter_params(args)
    if not args.all_versions:
        params["is_latest"] = True
    return params


def build_request(args: argparse.Namespace) -> tuple[str, dict]:
    """(path, params) for search / facets / get / resolve; raises Fail(EXIT_USAGE) on bad input."""
    if args.command == "search":
        params = search_params(args)
        if args.all:
            if not args.out:
                raise Fail(
                    EXIT_USAGE, "--all needs --out PATH (one JSON result per line)"
                )
            if args.hydrate:
                raise Fail(
                    EXIT_USAGE,
                    "--all cannot --hydrate; walk the hits, then `get` what you need",
                )
            if not filter_params(args):
                raise Fail(
                    EXIT_USAGE, "refusing to walk the whole catalog; add a filter"
                )
            if not 1 <= args.page_size <= WALK_PAGE_MAX:
                raise Fail(EXIT_USAGE, f"--page-size must be 1..{WALK_PAGE_MAX}")
            params["limit"] = args.page_size
        else:
            if args.limit < 1:
                raise Fail(EXIT_USAGE, "--limit must be >= 1")
            if args.hydrate:
                args.limit = min(args.limit, SINGLE_PAGE_MAX)
                params["hydrate"] = True
            elif args.limit > SINGLE_PAGE_MAX:
                raise Fail(
                    EXIT_USAGE,
                    f"--limit above {SINGLE_PAGE_MAX} is a bulk walk: use --all --out PATH "
                    "(paced, resumable) instead",
                )
            params["limit"] = args.limit
            if args.cursor:
                params["cursor"] = args.cursor
        for name in ("facets", "fields"):
            if split_list(getattr(args, name)):
                params[name] = split_list(getattr(args, name))
        if args.output == "table":
            if args.all:
                raise Fail(EXIT_USAGE, "-o table is for one page; --all writes JSONL")
            extra = [f for f in TABLE_FIELDS if f not in params.get("fields", [])]
            params["fields"] = params.get("fields", []) + extra
        if args.sort:
            params["sort"] = args.sort
        if args.shape == "v2":
            params["shape"] = "v2"
        return "datasets/search/", params
    if args.command == "facets":
        params = search_params(args)
        params.update(limit=1, facets=split_list(args.fields) or [])
        return "datasets/search/", params
    if args.command == "get":
        params = {}
        if args.lineage:
            params["include_lineage"] = True
        if args.collections:
            params["include_collections"] = True
        if args.include_tombstoned:
            params["exclude_tombstoned"] = False
        if args.shape == "v2":
            params["shape"] = "v2"
        return f"datasets/{args.ref}", params
    if args.command == "resolve":
        if not 1 <= args.limit <= RESOLVE_MAX:
            raise Fail(EXIT_USAGE, f"--limit must be 1..{RESOLVE_MAX}")
        params = {"uri": args.uri, "scope": args.scope, "limit": args.limit}
        if args.storage_platform:
            params["storage_platform"] = args.storage_platform
        if args.only_latest:
            params["only_latest"] = True
        if args.cursor:
            params["cursor"] = args.cursor
        if split_list(args.fields):
            params["fields"] = split_list(args.fields)
        if args.shape == "v2":
            params["shape"] = "v2"
        return "datasets/resolve", params
    raise Fail(EXIT_USAGE, f"no request for {args.command}")


def dump(obj) -> None:
    print(json.dumps(obj, indent=2))


def applied(params: dict) -> dict:
    # Echoed so a reader never has to guess whether is_latest or a filter was sent.
    return {k: v for k, v in params.items() if k not in SEARCH_CONTROL_PARAMS}


def cell(value, limit: int = 3) -> str:
    if value is None or value == []:
        return "—"
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        shown = ", ".join(str(v) for v in value[:limit])
        return shown + (f" +{len(value) - limit}" if len(value) > limit else "")
    return str(value).replace("|", "/")


def shortlist(hits: list[dict], per_group: int, max_rows: int) -> tuple[list, int, int]:
    """Diverse rows: one per canonical_id+project, round-robin over (project, modality), capped."""
    seen: set[tuple] = set()
    groups: dict[tuple, list[dict]] = {}
    duplicates = 0
    for hit in hits:
        key = (hit.get("canonical_id") or hit["id"], hit.get("project"))
        if key in seen:
            duplicates += 1
            continue
        seen.add(key)
        group = (hit.get("project"), hit.get("modality"))
        groups.setdefault(group, []).append(hit)
    rows: list[dict] = []
    depth = 0
    while len(rows) < max_rows and depth < per_group:
        added = False
        for members in groups.values():
            if depth < len(members) and len(rows) < max_rows:
                rows.append(members[depth])
                added = True
        if not added:
            break
        depth += 1
    return rows, duplicates, len(hits) - duplicates - len(rows)


def render_table(page: dict, params: dict, per_group: int, max_rows: int) -> str:
    rows, duplicates, capped = shortlist(page.get("results") or [], per_group, max_rows)
    lines = [
        f"total: {page.get('total')} · returned: {len(page.get('results') or [])} · "
        f"shown: {len(rows)} · same canonical_id collapsed: {duplicates} · "
        f"over the {per_group}-per-(project, modality) cap: {capped}",
        f"query: {json.dumps(applied(params), sort_keys=True)}",
        "",
        (
            "| # | name | project | modality/sub | organism | tissue | assay "
            + "| version (latest?) | id |"
        ),
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for n, hit in enumerate(rows, 1):
        modality = cell(hit.get("modality"))
        if hit.get("sub_modality"):
            modality += "/" + cell(hit.get("sub_modality"))
        lines.append(
            f"| {n} | {cell(hit.get('name'))} | {cell(hit.get('project'))} | {modality} "
            f"| {cell(hit.get('organism'))} | {cell(hit.get('tissue'))} "
            f"| {cell(hit.get('assay'))} | {cell(hit.get('version'))} "
            f"({cell(hit.get('is_latest'))}) | `{hit['id']}` |"
        )
    return "\n".join(lines)


def display_value(value: object) -> str:
    if isinstance(value, list):
        values = list(dict.fromkeys(value))
        shown = ", ".join(display_value(v) for v in values[:2])
        return shown + (f" +{len(values) - 2}" if len(values) > 2 else "")
    if isinstance(value, bool):
        return "yes" if value else "no"
    text = " ".join(str(value).split())
    return re.sub(r"([\\|\[\]`*_<>])", r"\\\1", text)


def discovery_row(hit: dict, base_url: str, prefer: dict) -> list[str]:
    record_id = urllib.parse.quote(hit["id"], safe="")
    name = display_value(hit.get("name") or hit["id"])
    title = f"[{name}]({base_url}/search?dataset={record_id})"
    if hit.get("project"):
        title += f" · {display_value(hit['project'])}"
    if hit.get("version"):
        title += f" · v{display_value(hit['version'])}"
    if hit.get("is_latest") is False:
        title += " (older)"

    sample = [hit.get(k) for k in ("organism", "tissue", "disease")]
    data = [hit.get("assay") or hit.get("sub_modality") or hit.get("modality")]
    if hit.get("cell_count") is not None:
        count = hit["cell_count"]
        data.append(f"{count:,} {'cell' if count == 1 else 'cells'}")
    data.append(hit.get("file_format"))

    def details(parts: list) -> str:
        return " · ".join(display_value(v) for v in parts if v) or "—"

    row = [title, details(sample), details(data)]
    if prefer:
        matches = preference_matches(hit, prefer)
        row.append(
            " · ".join(
                f"combined = {display_value(prefer[k])}"
                if k == "is_combined"
                else display_value(prefer[k])
                for k in matches
            )
            or "—"
        )
    return row


def render_discovery(page: dict, query: dict, prefer: dict, max_rows: int) -> str:
    hits = page["results"]
    rows, _, _ = shortlist(hits, TABLE_PER_GROUP, max_rows)
    total = page["total"]
    summary = (
        f"**{total:,} {'match' if total == 1 else 'matches'}**"
        if total
        else "**No matches**"
    )
    if rows:
        summary += f" · {len(rows)} shown"
        if total > len(hits):
            summary += f" from the first {len(hits)}"
    summary += " · Latest versions" if query.get("is_latest") else " · All versions"
    lines = [summary]
    for label, fields in (("Search", query), ("Preferred", prefer)):
        terms = [
            f"{'keywords' if k == 'q' else k.replace('_', ' ')} = {display_value(v)}"
            for k, v in fields.items()
            if k != "is_latest"
        ]
        if terms:
            lines.append(f"**{label}**  " + " · ".join(terms))
    if not rows:
        lines.append(
            "Try a broader keyword or check the filter values in this catalog."
        )
        return "\n\n".join(lines)

    base_url, _ = settings()
    columns = ["Dataset", "Sample", "Data"]
    if prefer:
        columns.append("Preferences met")
    table = [columns, ["---"] * len(columns)]
    table.extend(discovery_row(hit, base_url, prefer) for hit in rows)
    lines.append("\n".join("| " + " | ".join(row) + " |" for row in table))
    return "\n\n".join(lines)


# ----------------------------------------------------------------- commands


def unique_keys(pairs: list[tuple[str, object]]) -> dict:
    result = {}
    for key, value in pairs:
        if key in result:
            raise Fail(EXIT_USAGE, f"duplicate query key: {key}")
        result[key] = value
    return result


def discovery_plan(raw: str) -> tuple[dict, dict]:
    try:
        plan = json.loads(raw, object_pairs_hook=unique_keys)
    except (ValueError, RecursionError) as exc:
        raise Fail(EXIT_USAGE, f"invalid query JSON: {exc}") from exc

    if not isinstance(plan, dict) or plan.keys() - {"filters", "prefer", "q"}:
        raise Fail(EXIT_USAGE, "expected an object with only filters, prefer and q")
    filters, prefer = plan.get("filters", {}), plan.get("prefer", {})
    allowed = {*FILTER_FLAGS, "cell_line", "cohort", "is_combined"}
    choices = {
        "dataset_type": ("raw", "processed", "analysis"),
        "observation_unit": ("single_cell", "single_nucleus", "pseudobulk", "bulk"),
    }
    for kind, fields in (("filters", filters), ("prefer", prefer)):
        if not isinstance(fields, dict):
            raise Fail(EXIT_USAGE, f"{kind} must be an object")
        for field, value in fields.items():
            if field not in allowed or (kind == "prefer" and field == "uri_prefix"):
                raise Fail(EXIT_USAGE, f"unsupported {kind} field: {field}")
            if field == "is_combined":
                if not isinstance(value, bool):
                    raise Fail(EXIT_USAGE, "is_combined must be a JSON boolean")
            elif not isinstance(value, str) or not value.strip():
                raise Fail(EXIT_USAGE, f"{field} must be a nonempty string")
            if field in choices and value not in choices[field]:
                raise Fail(EXIT_USAGE, f"{field} must be one of {choices[field]}")
            if field == "file_format":
                fields[field] = value.lower()

    if filters.keys() & prefer.keys():
        raise Fail(EXIT_USAGE, "a field cannot be both required and preferred")
    if "q" in plan:
        if not isinstance(plan["q"], str) or not plan["q"].strip():
            raise Fail(EXIT_USAGE, "q must be a nonempty string")
        filters["q"] = plan["q"].strip()
    if not filters:
        raise Fail(EXIT_USAGE, "discovery requires filters or q")
    return filters, prefer


def preference_matches(hit: dict, prefer: dict) -> list[str]:
    matches = []
    for field, wanted in prefer.items():
        value = hit.get(field)
        if value == wanted or (isinstance(value, list) and wanted in value):
            matches.append(field)
    return matches


def cmd_discover(args: argparse.Namespace) -> int:
    query, prefer = discovery_plan(args.query_json)
    if not args.all_versions:
        query["is_latest"] = True
    plan = {"query": query, "prefer": prefer}
    if args.dry_run:
        dump(plan)
        return 0

    fields = [*TABLE_FIELDS, *prefer]
    if args.output == "table":
        fields.extend(["disease", "cell_count", "file_format"])
    params = {
        **query,
        "sort": "relevance",
        "limit": SINGLE_PAGE_MAX,
        "fields": list(dict.fromkeys(fields)),
    }
    page = request("datasets/search/", params)
    if prefer:
        page["results"].sort(key=lambda hit: -len(preference_matches(hit, prefer)))
    if args.output == "table":
        print(render_discovery(page, query, prefer, args.max_rows))
    else:
        dump({**plan, **page})
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    path, params = build_request(args)
    if args.all:
        return walk(args, params)
    page = request(path, params)
    if args.output == "table":
        print(render_table(page, params, args.per_group, args.max_rows))
        return 0
    dump({"query": applied(params), **page})
    return 0


def walk(args: argparse.Namespace, params: dict) -> int:
    out = Path(args.out)
    cursor_file = Path(args.out + ".cursor")
    interval = float(os.environ.get("CATALOG_READ_PAGE_INTERVAL_S", "1.0"))
    cursor = None
    if args.resume:
        if not cursor_file.exists():
            raise Fail(EXIT_USAGE, f"nothing to resume: {cursor_file} not found")
        cursor = cursor_file.read_text().strip() or None
    rows = pages = retries = 0
    started = time.monotonic()
    with out.open("a" if args.resume else "w") as handle:
        while True:
            page_params = {**params, "cursor": cursor} if cursor else params
            try:
                page = fetch_json("datasets/search/", page_params)
            except RateLimited as exc:
                retries += 1
                if retries > WALK_429_RETRIES:
                    raise Fail(
                        EXIT_SERVER,
                        f"{exc} ({WALK_429_RETRIES} retries used); rerun with --resume",
                    ) from exc
                sleep(min(exc.retry_after, 30))
                continue
            for row in page["results"]:
                handle.write(json.dumps(row) + "\n")
            handle.flush()
            rows += len(page["results"])
            pages += 1
            cursor = page.get("next_cursor")
            if not cursor:
                break
            cursor_file.write_text(cursor)
            sleep(interval)
    cursor_file.unlink(missing_ok=True)
    dump(
        {
            "rows": rows,
            "pages": pages,
            "seconds": round(time.monotonic() - started, 1),
            "next_cursor": None,
            "out": str(out),
        }
    )
    return 0


def cmd_facets(args: argparse.Namespace) -> int:
    path, params = build_request(args)
    page = request(path, params)
    dump(
        {
            "query": applied(params),
            "total": page.get("total"),
            "facets": page.get("facets") or {},
        }
    )
    return 0


def cmd_simple(args: argparse.Namespace) -> int:
    path, params = build_request(args)
    dump(request(path, params))
    return 0


def allowed_values(description: str | None) -> list[str]:
    match = re.search(
        r"Allowed values:\s*(.+?)(?:\.(?:\s|$)|$)", description or "", re.S
    )
    return [v.strip() for v in match.group(1).split(",") if v.strip()] if match else []


def cli_search_flags() -> set[str] | None:
    if not shutil.which("catalog"):
        return None
    try:
        result = subprocess.run(
            ["catalog", "search", "--help"], capture_output=True, text=True, timeout=10
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return {
        flag.replace("-", "_")
        for flag in re.findall(r"--([a-z][a-z0-9-]*)", result.stdout)
    }


def spec_summary(
    doc: dict, env: str, version: str | None, cli_flags: set[str] | None
) -> dict:
    params = (
        doc.get("paths", {})
        .get("/api/v1/datasets/search/", {})
        .get("get", {})
        .get("parameters", [])
    )
    by_name = {p["name"]: p for p in params if p.get("in", "query") == "query"}
    filters = [name for name in by_name if name not in SEARCH_CONTROL_PARAMS]
    missing = None
    if cli_flags is not None:
        covered = set(cli_flags)
        covered |= {"is_latest"} if "all_versions" in cli_flags else set()
        covered |= {"is_combined"} if "combined" in cli_flags else set()
        missing = [name for name in filters if name not in covered]
    return {
        "env": env,
        "cli_version": version,
        "search_filters": filters,
        "facets": allowed_values(by_name.get("facets", {}).get("description")),
        "fields": allowed_values(by_name.get("fields", {}).get("description")),
        "cli_missing": missing,
    }


def cmd_spec(args: argparse.Namespace) -> int:
    url, _ = settings()
    env, version = env_from_url(url), client_version()
    try:
        doc = request("meta/openapi.json")
    except Fail as exc:
        if exc.code != EXIT_NOT_FOUND:
            raise
        dump(
            {
                "env": env,
                "cli_version": version,
                "cli_missing": None,
                "reason": f"no openapi at {url}/api/v1/meta/openapi.json",
            }
        )
        return 0
    dump(spec_summary(doc, env, version, cli_search_flags()))
    return 0


def plan_slices(
    total: int, buckets_by_field: dict, fixed: dict, slice_rows: int, fetch
) -> dict:
    """Partition a search of `total` rows into slices of about `slice_rows` each.

    `fetch(filters) -> (total, buckets_by_field)` is called only for buckets that
    are still too big; `buckets_by_field` is the facets payload for `fixed`.
    """
    partition: list[str] = []
    calls = 1

    def cells(total, buckets, fixed, start):
        nonlocal calls
        if total <= slice_rows:
            return [(total, fixed)]
        for index in range(start, len(PLAN_FIELDS)):
            field = PLAN_FIELDS[index]
            found = buckets.get(field) or []
            if (
                field in fixed
                or len(found) < 2
                or sum(b["count"] for b in found) != total
            ):
                continue
            if field not in partition:
                partition.append(field)
            out = []
            for bucket in found:
                sub = {**fixed, field: bucket["value"]}
                if bucket["count"] > slice_rows:
                    calls += 1
                    out += cells(*fetch(sub), sub, index + 1)
                elif bucket["count"]:
                    out.append((bucket["count"], sub))
            return out
        return [(total, fixed)]  # nothing left to split on: the cell stays whole

    bins: list[list[tuple[int, dict]]] = [
        [] for _ in range(max(1, math.ceil(total / slice_rows)))
    ]
    for rows, filters in sorted(
        cells(total, buckets_by_field, fixed, 0), key=lambda c: -c[0]
    ):
        target = min(bins, key=lambda b: sum(r for r, _ in b))
        # Open a new bin rather than overshoot slice_rows when the cell would fit alone.
        if target and sum(r for r, _ in target) + rows > slice_rows >= rows:
            target = []
            bins.append(target)
        target.append((rows, filters))
    return {
        "total": total,
        "slice_rows": slice_rows,
        "partition": partition,
        "facet_calls": calls,
        "slices": [
            {"rows": sum(r for r, _ in b), "filters": [f for _, f in b]}
            for b in bins
            if b
        ],
    }


def cmd_plan(args: argparse.Namespace) -> int:
    fixed = filter_params(args)
    latest = {} if args.all_versions else {"is_latest": True}

    def fetch(filters: dict) -> tuple[int, dict]:
        page = request(
            "datasets/search/",
            {**filters, **latest, "limit": 1, "facets": list(PLAN_FIELDS)},
        )
        return page["total"], page.get("facets") or {}

    plan = plan_slices(*fetch(fixed), fixed, args.slice_rows, fetch)
    for item in plan["slices"]:
        item["pages"] = math.ceil(item["rows"] / args.page_size)
        item["eta_seconds"] = round(item["pages"] * args.page_interval, 1)
    plan["pages_total"] = sum(s["pages"] for s in plan["slices"])
    plan["eta_seconds_total"] = round(sum(s["eta_seconds"] for s in plan["slices"]), 1)
    dump(plan)
    return 0


# ------------------------------------------------------------------- parser


def add_filter_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--q", help="free-text query over name/metadata")
    for name in FILTER_FLAGS:
        parser.add_argument("--" + name.replace("_", "-"))
    parser.add_argument(
        "--combined",
        action=argparse.BooleanOptionalAction,
        help="only combined datasets (--no-combined: only uncombined); default: both",
    )
    parser.add_argument(
        "--filter",
        action="append",
        metavar="KEY=VALUE",
        help="any search query param the API accepts (e.g. cell_line=HeLa); repeatable, "
        "unknown keys come back as the API's 422",
    )
    parser.add_argument(
        "--all-versions", action="store_true", help="include non-latest versions"
    )


def add_shape(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--shape",
        choices=["v1", "v2"],
        default="v1",
        help="v2 groups locations under instances (default: v1)",
    )


def add_output(parser: argparse.ArgumentParser, table: bool = False) -> None:
    # SUPPRESS keeps a `-o` given before the subcommand, so both orders work like the CLI.
    parser.add_argument(
        "-o",
        "--output",
        choices=["json", "table"] if table else ["json"],
        default=argparse.SUPPRESS,
        help="table: a diverse markdown shortlist with ids copied from the API"
        if table
        else "always json",
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="find_catalog.py",
        description="Read the Scientific Dataset Catalog with the stdlib only (JSON out). "
        "Same flags and exit codes as the `catalog` CLI, plus --filter for API params it lacks.",
    )
    parser.add_argument(
        "-o",
        "--output",
        choices=["json", "table"],
        default="json",
        help="json (default); search and discover also take table",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    interval_default = float(os.environ.get("CATALOG_READ_PAGE_INTERVAL_S", "1.0"))

    p = sub.add_parser("discover", help="run one structured discovery query")
    add_output(p, table=True)
    p.add_argument(
        "--query-json", required=True, help="JSON object with filters, q and prefer"
    )
    p.add_argument(
        "--dry-run", action="store_true", help="validate and print the plan offline"
    )
    p.add_argument(
        "--all-versions", action="store_true", help="include non-latest versions"
    )
    p.add_argument(
        "--max-rows",
        type=int,
        choices=range(1, TABLE_MAX_ROWS + 1),
        metavar="N",
        default=5,
        help=f"-o table: show 1 to {TABLE_MAX_ROWS} rows (default 5)",
    )
    p.set_defaults(func=cmd_discover)

    p = sub.add_parser("search", help="full-text + faceted dataset search")
    add_output(p, table=True)
    add_filter_flags(p)
    p.add_argument("--facets", help="comma-separated facet fields to count")
    p.add_argument("--fields", help="comma-separated dataset fields to add to each hit")
    p.add_argument(
        "--sort", help="e.g. relevance, last_modified (the API lists the rest)"
    )
    p.add_argument(
        "--hydrate",
        action="store_true",
        help="full records instead of hits (caps --limit at 100)",
    )
    add_shape(p)
    p.add_argument(
        "--limit",
        type=int,
        default=10,
        help=f"page size, max {SINGLE_PAGE_MAX} (default 10)",
    )
    p.add_argument("--cursor", help="next_cursor from the previous page")
    p.add_argument(
        "--per-group",
        type=int,
        default=TABLE_PER_GROUP,
        help=f"-o table: max rows per (project, modality) (default {TABLE_PER_GROUP})",
    )
    p.add_argument(
        "--max-rows",
        type=int,
        default=TABLE_MAX_ROWS,
        help=f"-o table: max rows shown (default {TABLE_MAX_ROWS})",
    )
    bulk = p.add_argument_group("bulk walk (reports)")
    bulk.add_argument(
        "--all",
        action="store_true",
        help="follow next_cursor to the end; needs --out and at least one filter",
    )
    bulk.add_argument(
        "--out", help="write one JSON result per line here; progress in PATH.cursor"
    )
    bulk.add_argument(
        "--page-size", type=int, default=500, help=f"rows per page, max {WALK_PAGE_MAX}"
    )
    bulk.add_argument(
        "--resume", action="store_true", help="continue from PATH.cursor, appending"
    )
    p.set_defaults(func=cmd_search)

    p = sub.add_parser(
        "facets",
        help="count filter values; unlike the CLI, accepts every search filter",
    )
    add_output(p)
    p.add_argument(
        "--fields", default=FACETS_DEFAULT, help="comma-separated facet fields"
    )
    add_filter_flags(p)
    p.set_defaults(func=cmd_facets)

    p = sub.add_parser(
        "get", help="one full dataset by UUID (coordinates: use the catalog CLI)"
    )
    add_output(p)
    p.add_argument("ref", help="dataset UUID")
    p.add_argument("--lineage", action="store_true", help="embed lineage edges")
    p.add_argument("--collections", action="store_true", help="embed collections")
    p.add_argument(
        "--include-tombstoned",
        action="store_true",
        help="return the record even if deleted",
    )
    add_shape(p)
    p.set_defaults(func=cmd_simple)

    p = sub.add_parser(
        "resolve", help="the dataset(s) registered at a file or directory URI"
    )
    add_output(p)
    p.add_argument("uri")
    p.add_argument(
        "--scope", choices=["exact", "ancestor", "descendant"], default="exact"
    )
    p.add_argument("--storage-platform", help="disambiguates a bare POSIX path")
    p.add_argument("--only-latest", action="store_true")
    p.add_argument("--limit", type=int, default=50, help=f"max {RESOLVE_MAX}")
    p.add_argument("--cursor")
    p.add_argument("--fields", help="comma-separated sections to return")
    add_shape(p)
    p.set_defaults(func=cmd_simple)

    p = sub.add_parser(
        "spec", help="what the live search API accepts vs what the CLI exposes"
    )
    add_output(p)
    p.set_defaults(func=cmd_spec)

    p = sub.add_parser(
        "plan", help="split a filter set into report slices of about --slice-rows each"
    )
    add_output(p)
    add_filter_flags(p)
    p.add_argument(
        "--slice-rows",
        type=int,
        default=int(os.environ.get("CATALOG_REPORT_FANOUT_ROWS", "5000")),
    )
    p.add_argument("--page-size", type=int, default=500)
    p.add_argument(
        "--page-interval",
        type=float,
        default=interval_default,
        help="seconds between pages",
    )
    p.set_defaults(func=cmd_plan)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        code = args.func(args)
    except Fail as exc:
        print(f"find_catalog: {exc}", file=sys.stderr)
        code = exc.code
    url, _ = catalog_settings()
    if url and client_version() is None:
        print(
            f"find_catalog: {env_from_url(url)} ({url}) via stdlib — install catalog-client for "
            "the full catalog CLI (registration-script skill, reference/install.md).",
            file=sys.stderr,
        )
    return code


if __name__ == "__main__":
    raise SystemExit(main())
