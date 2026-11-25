#!/usr/bin/env python3
"""Search the catalog, list facet values, or resolve a URI, with the filters the live API offers.

    search_catalog.py params [search|resolve]
    search_catalog.py search [--q TEXT] [--<filter> VALUE ...] [--facets FIELD ...] [--sort ORDER]
                             [--limit N] [--all] [--compact]
    search_catalog.py facets FIELD [FIELD ...] [--<filter> VALUE ...]
    search_catalog.py resolve URI [--scope exact|ancestor|descendant] [--storage-platform P]
                                  [--all] [--compact]

Every option this script does not own (--all, --max, --compact, --refresh-spec) is read from
GET /api/v1/meta/openapi.json of the catalog CATALOG_API_URL names, so a filter, facet or sort
order the API adds is usable here the day it ships; `params` prints the current set. The spec is
cached for an hour per catalog host. Pages are walked by cursor; `--all` follows `next_cursor`
until the result set or `--max` is exhausted.

Read-only: GET requests only, with the token sent as the X-catalog-api-token header and never
printed. JSON on stdout; `env=<env> url=<url>` on stderr first.

Exit codes: 0 ok; 1 catalog unreachable or HTTP error; 2 URL or token unset, or bad usage;
3 token rejected.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _env import TOKEN_VAR, URL_VAR, catalog_settings, env_from_url  # noqa: E402

TIMEOUT = 30.0
SPEC_PATH = "/api/v1/meta/openapi.json"
SPEC_TTL_SECONDS = 3600
ROUTES = {"search": "/api/v1/datasets/search/", "resolve": "/api/v1/datasets/resolve"}
DEFAULT_MAX_RESULTS = 1000
# The API lists enumerations for facets/fields/sort in prose, not as a JSON-schema enum.
ALLOWED_VALUES_RE = re.compile(r"Allowed values:\s*([^.]+)")
COMPACT_KEYS = (
    "id",
    "canonical_id",
    "version",
    "project",
    "name",
    "modality",
    "dataset_type",
    "is_latest",
    "score",
)
EXIT_ERROR = 1
EXIT_USAGE = 2
EXIT_AUTH = 3


class CatalogRequestError(Exception):
    def __init__(self, message: str, code: int = EXIT_ERROR):
        super().__init__(message)
        self.code = code


@dataclass
class Param:
    name: str
    kind: str  # string | integer | boolean | array
    choices: list[str] | None
    description: str
    default: object
    required: bool
    maximum: int | None = None


def get(url: str, token: str) -> tuple[int, object]:
    request = urllib.request.Request(
        url, headers={"X-catalog-api-token": token, "Accept": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT) as response:
            status, body = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, body = exc.code, exc.read()
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise CatalogRequestError(
            f"could not reach {url}: {getattr(exc, 'reason', exc)}. Check network/VPN."
        ) from exc
    try:
        return status, json.loads(body.decode("utf-8"))
    except ValueError:
        return status, None


def _detail(body: object) -> str:
    if isinstance(body, dict) and "detail" in body:
        detail = body["detail"]
        if isinstance(detail, list):
            return "; ".join(
                f"{'.'.join(str(p) for p in d.get('loc', [])[1:])}: {d.get('msg')}"
                if isinstance(d, dict)
                else str(d)
                for d in detail
            )
        return str(detail)
    return "" if body is None else json.dumps(body)[:300]


def fetch_json(url: str, token: str) -> object:
    status, body = get(url, token)
    if status == 200:
        return body
    if status == 401:
        raise CatalogRequestError(
            f"token rejected (HTTP 401: {_detail(body) or 'unauthorized'}); check {TOKEN_VAR}.",
            EXIT_AUTH,
        )
    raise CatalogRequestError(
        f"HTTP {status} from {url.split('?')[0]}: {_detail(body)}"
    )


def spec_cache_path(url: str) -> Path:
    base = os.environ.get("CLAUDE_PLUGIN_DATA") or os.path.join(
        tempfile.gettempdir(), "catalog-plugin"
    )
    host = urllib.parse.urlsplit(url).hostname or "catalog"
    return Path(base) / f"openapi-{host}.json"


def load_spec(url: str, token: str, refresh: bool = False) -> dict:
    cache = spec_cache_path(url)
    if (
        not refresh
        and cache.is_file()
        and time.time() - cache.stat().st_mtime < SPEC_TTL_SECONDS
    ):
        try:
            return json.loads(cache.read_text(encoding="utf-8"))
        except ValueError:
            pass
    spec = fetch_json(url + SPEC_PATH, token)
    if not isinstance(spec, dict) or "paths" not in spec:
        raise CatalogRequestError(f"{SPEC_PATH} did not return an OpenAPI document.")
    try:
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps(spec), encoding="utf-8")
    except OSError:
        pass  # a cache miss next run is the only consequence
    return spec


def resolve_schema(schema: dict, components: dict) -> dict:
    if "$ref" in schema:
        return resolve_schema(components[schema["$ref"].rsplit("/", 1)[1]], components)
    if "anyOf" in schema:
        inner = [s for s in schema["anyOf"] if s.get("type") != "null"]
        if len(inner) == 1:
            return resolve_schema(inner[0], components)
    return schema


def route_params(spec: dict, path: str) -> list[Param]:
    try:
        operation = spec["paths"][path]["get"]
    except KeyError:
        raise CatalogRequestError(
            f"this catalog's API has no GET {path}; it predates this script."
        ) from None
    components = spec.get("components", {}).get("schemas", {})
    params = []
    for raw in operation.get("parameters", []):
        if raw.get("in") != "query":
            continue
        raw_schema = raw.get("schema", {})
        schema = resolve_schema(raw_schema, components)
        kind = schema.get("type", "string")
        if kind == "array":
            choices = resolve_schema(schema.get("items", {}), components).get("enum")
        else:
            choices = schema.get("enum")
        description = raw.get("description") or raw_schema.get("description") or ""
        if not choices:
            match = ALLOWED_VALUES_RE.search(description)
            if match:
                choices = [v.strip(" `") for v in match.group(1).split(",")]
        params.append(
            Param(
                name=raw["name"],
                kind=kind,
                choices=list(choices) if choices else None,
                description=description,
                default=raw_schema.get("default", schema.get("default")),
                required=bool(raw.get("required")),
                maximum=schema.get("maximum"),
            )
        )
    return params


def parse_bool(text: str) -> bool:
    lowered = text.strip().lower()
    if lowered in {"true", "1", "yes"}:
        return True
    if lowered in {"false", "0", "no"}:
        return False
    raise argparse.ArgumentTypeError(f"expected true or false, got {text!r}")


def add_param_options(
    parser: argparse.ArgumentParser, params: list[Param], skip: set[str]
) -> None:
    for param in params:
        if param.name in skip:
            continue
        kwargs: dict = {"help": param.description.split("\n")[0][:200] or None}
        if param.kind == "boolean":
            kwargs.update(type=parse_bool, metavar="true|false")
        elif param.kind == "integer":
            kwargs.update(type=int, metavar="N")
        elif param.kind == "array":
            kwargs.update(action="append", metavar="VALUE")
        if param.choices:
            kwargs["choices"] = param.choices
            kwargs.pop("metavar", None)
        if param.required:
            parser.add_argument(param.name, **kwargs)
        else:
            parser.add_argument(
                "--" + param.name.replace("_", "-"), dest=param.name, **kwargs
            )


def query_from_args(args: argparse.Namespace, params: list[Param]) -> dict:
    query: dict = {}
    for param in params:
        value = getattr(args, param.name, None)
        if value is None:
            continue
        query[param.name] = str(value).lower() if isinstance(value, bool) else value
    return query


def walk(fetch, path: str, query: dict, follow: bool, max_results: int) -> dict:
    results: list = []
    total = None
    facets = None
    cursor = None
    while True:
        page_query = dict(query)
        if cursor:
            page_query["cursor"] = cursor
        page = fetch(path, page_query)
        if not isinstance(page, dict):
            raise CatalogRequestError(f"unexpected response from {path}.")
        if total is None:
            total = page.get("total")
            facets = page.get("facets")
        results.extend(page.get("results") or [])
        cursor = page.get("next_cursor")
        if not follow or not cursor or len(results) >= max_results:
            break
    out = {
        "total": total,
        "returned": min(len(results), max_results),
        "next_cursor": cursor,
        "results": results[:max_results],
    }
    if facets is not None:
        out["facets"] = facets
    return out


def location_uris(record: dict) -> list[str]:
    uris = [loc.get("location_uri") for loc in record.get("locations") or []]
    for instance in record.get("instances") or []:
        uris.extend(loc.get("location_uri") for loc in instance.get("locations") or [])
    return [u for u in uris if u]


def compact(record: dict, extra_keys: tuple[str, ...] = ()) -> dict:
    out = {key: record[key] for key in COMPACT_KEYS + extra_keys if key in record}
    uris = location_uris(record)
    if uris:
        out["location_uris"] = uris
    return out


def format_params(route: str, params: list[Param]) -> str:
    lines = [f"GET {ROUTES[route]} query parameters:"]
    for param in params:
        bits = [param.kind]
        if param.required:
            bits.append("required")
        if param.default not in (None, False):
            bits.append(f"default {param.default}")
        if param.choices:
            bits.append("one of: " + ", ".join(param.choices))
        first_sentence = (
            re.split(r"\.\s+(?=[A-Z])", param.description, maxsplit=1)[0]
            .strip()
            .rstrip(".")
        )
        lines.append(f"  --{param.name.replace('_', '-')}  ({'; '.join(bits)})")
        if first_sentence:
            lines.append(f"      {first_sentence}")
    return "\n".join(lines)


def build_parser(spec: dict | None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Read-only catalog search driven by the live API spec."
    )
    parser.add_argument(
        "--refresh-spec", action="store_true", help="re-fetch the OpenAPI spec now"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    params_cmd = sub.add_parser("params", help="list the filters the API offers")
    params_cmd.add_argument(
        "route", nargs="?", choices=sorted(ROUTES), default="search"
    )

    search_params = route_params(spec, ROUTES["search"]) if spec else []
    resolve_params = route_params(spec, ROUTES["resolve"]) if spec else []

    for name, params in (("search", search_params), ("resolve", resolve_params)):
        cmd = sub.add_parser(name, help=f"GET {ROUTES[name]}")
        add_param_options(cmd, params, skip={"cursor"})
        cmd.add_argument(
            "--all", action="store_true", help="follow next_cursor until done or --max"
        )
        cmd.add_argument(
            "--max",
            type=int,
            default=DEFAULT_MAX_RESULTS,
            help=f"cap on results returned with --all (default {DEFAULT_MAX_RESULTS})",
        )
        cmd.add_argument(
            "--compact",
            action="store_true",
            help="print only identity fields and location URIs per result",
        )

    facets_cmd = sub.add_parser(
        "facets", help="bucket counts for one or more facet fields"
    )
    facet_param = next((p for p in search_params if p.name == "facets"), None)
    facets_cmd.add_argument(
        "field",
        nargs="+",
        choices=facet_param.choices if facet_param and facet_param.choices else None,
        help="facet field(s) to count",
    )
    add_param_options(
        facets_cmd,
        search_params,
        skip={"cursor", "facets", "fields", "limit", "hydrate", "sort", "shape"},
    )
    return parser


def run(argv: list[str]) -> int:
    url, token = catalog_settings()
    if not url or not token:
        missing = " and ".join(
            v for v, s in ((URL_VAR, url), (TOKEN_VAR, token)) if not s
        )
        print(
            f"search_catalog: {missing} not set. Export {URL_VAR} and {TOKEN_VAR} for the catalog "
            "you want (catalog-guide skill).",
            file=sys.stderr,
        )
        return EXIT_USAGE
    print(f"env={env_from_url(url)} url={url}", file=sys.stderr)

    refresh = "--refresh-spec" in argv
    spec = load_spec(url, token, refresh=refresh)
    parser = build_parser(spec)
    args = parser.parse_args(argv)

    def fetch(path: str, query: dict) -> object:
        return fetch_json(
            url + path + "?" + urllib.parse.urlencode(query, doseq=True), token
        )

    if args.command == "params":
        print(format_params(args.route, route_params(spec, ROUTES[args.route])))
        return 0

    if args.command == "facets":
        params = route_params(spec, ROUTES["search"])
        query = query_from_args(args, params)
        query.update(facets=args.field, limit=1)
        page = walk(fetch, ROUTES["search"], query, follow=False, max_results=1)
        print(
            json.dumps(
                {"total": page["total"], "facets": page.get("facets") or {}}, indent=1
            )
        )
        return 0

    params = route_params(spec, ROUTES[args.command])
    query = query_from_args(args, params)
    limit = next((p for p in params if p.name == "limit"), None)
    if args.all and "limit" not in query and limit and limit.maximum:
        # Biggest page the route allows; hydrated search pages are capped lower by the API.
        query["limit"] = (
            min(limit.maximum, 100) if query.get("hydrate") == "true" else limit.maximum
        )
    page = walk(
        fetch, ROUTES[args.command], query, follow=args.all, max_results=args.max
    )
    if args.compact:
        requested = tuple(getattr(args, "fields", None) or ())
        page["results"] = [compact(r, requested) for r in page["results"]]
    print(json.dumps(page, indent=1))
    return 0


def main(argv: list[str] | None = None) -> int:
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except CatalogRequestError as exc:
        print(f"search_catalog: {exc}", file=sys.stderr)
        return exc.code


if __name__ == "__main__":
    raise SystemExit(main())
