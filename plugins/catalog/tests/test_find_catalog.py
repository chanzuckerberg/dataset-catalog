import importlib.util
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error
from contextlib import nullcontext, redirect_stderr, redirect_stdout
from email.message import Message
from pathlib import Path
from unittest import mock

from _support import SCRIPTS, clean_env

sys.path.insert(0, str(SCRIPTS))
_spec = importlib.util.spec_from_file_location(
    "find_catalog", SCRIPTS / "find_catalog.py"
)
assert _spec and _spec.loader
fc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fc)

TOKEN = "prod-token-value-123"
URL = "https://datacatalog.prod-sci-data.prod.czi.team"
ENV = clean_env(CATALOG_API_URL=URL + "/", CATALOG_API_TOKEN=TOKEN)
CLI_FACETS_DEFAULT = "organism,tissue,assay,disease,project,modality,sub_modality"

OPENAPI = {
    "paths": {
        "/api/v1/datasets/search/": {
            "get": {
                "parameters": [
                    {"name": "q", "in": "query"},
                    {"name": "organism", "in": "query"},
                    {"name": "is_latest", "in": "query"},
                    {"name": "is_combined", "in": "query"},
                    {"name": "cell_line", "in": "query"},
                    {"name": "cohort", "in": "query"},
                    {"name": "limit", "in": "query"},
                    {"name": "cursor", "in": "query"},
                    {"name": "hydrate", "in": "query"},
                    {"name": "shape", "in": "query"},
                    {"name": "sort", "in": "query"},
                    {
                        "name": "facets",
                        "in": "query",
                        "description": "Facet fields to count. Allowed values: access_scope, "
                        "assay, cell_line, organism. Repeat the parameter.",
                    },
                    {
                        "name": "fields",
                        "in": "query",
                        "description": "Extra fields. Allowed values: id, cell_line, cohort.",
                    },
                ]
            }
        }
    }
}
CLI_HELP = "usage: catalog search [--q Q] [--organism ORGANISM] [--all-versions] [--combined | --no-combined]"


def parse(*argv: str):
    return fc.build_parser().parse_args(list(argv))


def page(results, total=None, next_cursor=None, facets=None):
    return {
        "results": results,
        "total": len(results) if total is None else total,
        "next_cursor": next_cursor,
        "facets": facets,
    }


class FakeResponse:
    def __init__(self, body):
        self.status = 200
        self.headers = Message()
        self._body = json.dumps(body).encode()

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(status: int, body: object, **headers: str) -> urllib.error.HTTPError:
    msg = Message()
    for key, value in headers.items():
        msg[key.replace("_", "-")] = value
    return urllib.error.HTTPError(
        "u", status, "x", msg, io.BytesIO(json.dumps(body).encode())
    )


class Base(unittest.TestCase):
    def setUp(self):
        patches = [
            mock.patch.dict(os.environ, ENV, clear=True),
            mock.patch.object(fc, "client_version", lambda: "1.4.0"),
            mock.patch.object(fc, "sleep"),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.sleep = fc.sleep

    def run_main(self, *argv: str, fetch=None):
        out, err = io.StringIO(), io.StringIO()
        ctx = mock.patch.object(fc, "fetch_json", fetch) if fetch else nullcontext()
        with ctx, redirect_stdout(out), redirect_stderr(err):
            code = fc.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def usage_error(self, *argv: str) -> str:
        code, _, err = self.run_main(
            *argv, fetch=mock.Mock(side_effect=AssertionError("no network"))
        )
        self.assertEqual(code, 2, err)
        return err


class BuildRequestTest(Base):
    def test_search_basics(self):
        path, params = fc.build_request(
            parse(
                "search", "--q", "liver", "--facets", "organism,tissue", "--limit", "5"
            )
        )
        self.assertEqual(path, "datasets/search/")
        self.assertEqual(
            params,
            {
                "q": "liver",
                "is_latest": True,
                "facets": ["organism", "tissue"],
                "limit": 5,
            },
        )

    def test_all_versions_omits_is_latest(self):
        _, params = fc.build_request(parse("search", "--q", "x", "--all-versions"))
        self.assertNotIn("is_latest", params)

    def test_filter_passthrough_and_repeats(self):
        _, params = fc.build_request(
            parse("search", "--filter", "cell_line=HeLa", "--filter", "cohort=X")
        )
        self.assertEqual(params["cell_line"], "HeLa")
        self.assertEqual(params["cohort"], "X")
        _, params = fc.build_request(
            parse("search", "--filter", "cohort=A", "--filter", "cohort=B")
        )
        self.assertEqual(params["cohort"], ["A", "B"])
        self.assertIn("cohort=A&cohort=B", fc.encode(params))
        self.assertIn("is_latest=true", fc.encode(params))

    def test_invalid_filter_key_is_usage_error(self):
        self.assertIn(
            "--filter", self.usage_error("search", "--filter", "Cell-Line=HeLa")
        )
        self.assertIn("--filter", self.usage_error("search", "--filter", "nokey"))

    def test_limit_over_100_points_at_walk(self):
        self.assertIn(
            "--all --out", self.usage_error("search", "--q", "x", "--limit", "101")
        )

    def test_hydrate_caps_limit(self):
        _, params = fc.build_request(
            parse("search", "--q", "x", "--hydrate", "--limit", "500")
        )
        self.assertEqual(params["limit"], 100)
        self.assertTrue(params["hydrate"])

    def test_combined_and_shape(self):
        _, params = fc.build_request(
            parse("search", "--no-combined", "--shape", "v2", "--sort", "name")
        )
        self.assertIs(params["is_combined"], False)
        self.assertEqual(params["shape"], "v2")
        self.assertEqual(params["sort"], "name")

    def test_get_flags(self):
        path, params = fc.build_request(
            parse("get", "abc", "--lineage", "--collections", "--include-tombstoned")
        )
        self.assertEqual(path, "datasets/abc")
        self.assertEqual(
            params,
            {
                "include_lineage": True,
                "include_collections": True,
                "exclude_tombstoned": False,
            },
        )
        _, params = fc.build_request(parse("get", "abc"))
        self.assertEqual(params, {})

    def test_resolve_flags(self):
        path, params = fc.build_request(
            parse(
                "resolve",
                "s3://b/k",
                "--scope",
                "ancestor",
                "--only-latest",
                "--fields",
                "locations",
            )
        )
        self.assertEqual(path, "datasets/resolve")
        self.assertEqual(
            params,
            {
                "uri": "s3://b/k",
                "scope": "ancestor",
                "limit": 50,
                "only_latest": True,
                "fields": ["locations"],
            },
        )
        self.usage_error("resolve", "s3://b/k", "--limit", "101")


class FacetsTest(Base):
    def test_default_fields_match_cli(self):
        self.assertEqual(parse("facets").fields, CLI_FACETS_DEFAULT)
        _, params = fc.build_request(parse("facets"))
        self.assertEqual(params["facets"], CLI_FACETS_DEFAULT.split(","))
        self.assertEqual(params["limit"], 1)

    def test_filters_pass_through_and_output_shape(self):
        seen = {}

        def fetch(path, params):
            seen.update(params)
            return page(
                [{"id": 1}], total=7, facets={"organism": [{"value": "x", "count": 7}]}
            )

        code, out, _ = self.run_main(
            "facets",
            "--filter",
            "organism=Homo sapiens",
            "--tissue",
            "liver",
            fetch=fetch,
        )
        self.assertEqual(code, 0)
        self.assertEqual(seen["organism"], "Homo sapiens")
        self.assertEqual(seen["tissue"], "liver")
        self.assertEqual(
            json.loads(out),
            {
                "query": {
                    "organism": "Homo sapiens",
                    "tissue": "liver",
                    "is_latest": True,
                },
                "total": 7,
                "facets": {"organism": [{"value": "x", "count": 7}]},
            },
        )


def hit(n, project, modality, canonical=None, sub=None):
    return {
        "id": f"id-{n}",
        "canonical_id": canonical or f"c-{n}",
        "name": f"name {n}",
        "version": "1.0.0",
        "project": project,
        "modality": modality,
        "sub_modality": sub,
        "organism": ["Homo sapiens"],
        "tissue": ["a", "b", "c", "d", "e"],
        "assay": [],
        "is_latest": True,
    }


class DiscoveryTest(Base):
    def test_dry_run_needs_no_credentials_or_network(self):
        plan = {"filters": {"cohort": "HCA"}, "prefer": {"dataset_type": "processed"}}
        fetch = mock.Mock(side_effect=AssertionError("no network"))
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            code, out, err = self.run_main(
                "discover", "--query-json", json.dumps(plan), "--dry-run", fetch=fetch
            )
        self.assertEqual(code, 0, err)
        preview = json.loads(out)
        self.assertEqual(preview["query"], {"cohort": "HCA", "is_latest": True})
        self.assertEqual(preview["prefer"], plan["prefer"])

    def test_preferences_reorder_one_page_without_filtering_or_breaking_ties(self):
        plan = {
            "q": "aging",
            "filters": {"organism": "Homo sapiens", "is_combined": False},
            "prefer": {"file_format": "h5ad"},
        }
        hits = [
            {"id": "a", "file_format": ["csv"]},
            {"id": "b", "file_format": ["csv", "h5ad"]},
            {"id": "c"},
            {"id": "d", "file_format": ["h5ad"]},
        ]
        fetch = mock.Mock(return_value=page(hits, total=200, next_cursor="more"))
        code, out, err = self.run_main(
            "discover", "--query-json", json.dumps(plan), fetch=fetch
        )
        self.assertEqual(code, 0, err)
        fetch.assert_called_once()
        path, params = fetch.call_args.args
        self.assertEqual(path, "datasets/search/")
        self.assertIn("file_format", params["fields"])
        self.assertNotIn("file_format", params)
        self.assertIs(params["is_combined"], False)
        result = json.loads(out)
        self.assertEqual(
            result["query"], {"q": "aging", **plan["filters"], "is_latest": True}
        )
        self.assertEqual(result["prefer"], plan["prefer"])
        self.assertEqual([r["id"] for r in result["results"]], ["b", "d", "a", "c"])

    def test_table_uses_preference_before_collapsing_versions(self):
        hits = [hit(1, "P", "imaging"), hit(2, "P", "imaging", canonical="c-1")]
        hits[1]["dataset_type"] = "processed"
        fetch = mock.Mock(return_value=page(hits))
        code, out, err = self.run_main(
            "discover",
            "--query-json",
            '{"q":"liver","prefer":{"dataset_type":"processed"}}',
            "--all-versions",
            "-o",
            "table",
            fetch=fetch,
        )
        self.assertEqual(code, 0, err)
        self.assertNotIn("is_latest", fetch.call_args.args[1])
        self.assertIn("Preferences met", out)
        row = next(line for line in out.splitlines() if "dataset=id-2" in line)
        self.assertIn(f"[name 2]({URL}/search?dataset=id-2)", row)
        self.assertIn("processed", row.lower())
        self.assertNotIn("id-1", out)

    def test_discovery_table_limits_links_and_separates_total_from_shown(self):
        hits = [hit(i, f"P{i}", "imaging") for i in range(7)]
        for args, shown in [((), 5), (("--max-rows", "6"), 6)]:
            with self.subTest(args=args):
                code, out, err = self.run_main(
                    "discover",
                    "--query-json",
                    '{"q":"liver"}',
                    "-o",
                    "table",
                    *args,
                    fetch=mock.Mock(return_value=page(hits, total=1234)),
                )
                self.assertEqual(code, 0, err)
                self.assertIn("1,234 matches", out)
                self.assertIn(f"{shown} shown", out)
                self.assertEqual(out.count(f"]({URL}/search?dataset="), shown)
                self.assertNotIn("Preferences met", out)
                self.assertNotIn("{", out)

    def test_discovery_table_keeps_untrusted_metadata_in_one_cell(self):
        record = hit(1, "P", "sequencing")
        record.update(id="a&x=1", name="A|B\n[C]", cell_count=12345)
        fetch = mock.Mock(return_value=page([record]))
        code, out, err = self.run_main(
            "discover", "--query-json", '{"q":"atlas"}', "-o", "table", fetch=fetch
        )
        self.assertEqual(code, 0, err)
        self.assertIn("cell_count", fetch.call_args.args[1]["fields"])
        self.assertIn(r"[A\|B \[C\]]" + f"({URL}/search?dataset=a%26x%3D1)", out)
        self.assertIn("12,345 cells", out)

    def test_empty_discovery_table(self):
        code, out, err = self.run_main(
            "discover",
            "--query-json",
            '{"q":"absent"}',
            "-o",
            "table",
            fetch=mock.Mock(return_value=page([])),
        )
        self.assertEqual(code, 0, err)
        self.assertIn("No matches", out)
        self.assertNotIn("|", out)

    def test_invalid_plans_never_reach_the_api(self):
        for raw in (
            "{",
            "[]",
            "{}",
            '{"q":"   "}',
            '{"q":"a","q":"b"}',
            '{"q":"a","limit":100}',
            '{"prefer":{"file_format":"csv"}}',
            '{"filters":{"tissue":"lung","tissue":"brain"}}',
            '{"filters":{"unknown":"x"}}',
            '{"filters":{"cursor":"x"}}',
            '{"filters":{"is_latest":false}}',
            '{"filters":{"is_combined":"false"}}',
            '{"filters":{"tissue":["lung"]}}',
            '{"filters":{"tissue":" "}}',
            '{"filters":{"dataset_type":"invalid"}}',
            '{"filters":{"observation_unit":"invalid"}}',
            '{"filters":{"tissue":"lung"},"prefer":{"tissue":"brain"}}',
            '{"q":"lung","prefer":{"uri_prefix":"s3://bucket"}}',
        ):
            with self.subTest(raw=raw):
                self.usage_error("discover", "--query-json", raw)


class OutputAndTableTest(Base):
    def test_output_flag_before_or_after_subcommand(self):
        fetch = mock.Mock(return_value={"id": "u"})
        for argv in (("-o", "json", "get", "u"), ("get", "u", "-o", "json")):
            code, out, _ = self.run_main(*argv, fetch=fetch)
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), {"id": "u"})

    def test_table_only_on_search(self):
        with redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            fc.main(["get", "u", "-o", "table"])
        self.assertEqual(raised.exception.code, 2)

    def test_search_json_echoes_applied_filters(self):
        fetch = mock.Mock(return_value=page([], total=0))
        _, out, _ = self.run_main("search", "--filter", "cell_line=HeLa", fetch=fetch)
        self.assertEqual(
            json.loads(out)["query"], {"cell_line": "HeLa", "is_latest": True}
        )

    def test_table_requests_its_fields_and_refuses_walk(self):
        args = parse("search", "--q", "x", "-o", "table", "--fields", "doi")
        _, params = fc.build_request(args)
        self.assertEqual(params["fields"][0], "doi")
        self.assertTrue(set(fc.TABLE_FIELDS) <= set(params["fields"]))
        self.usage_error(
            "search", "--q", "x", "--all", "--out", "/tmp/x.jsonl", "-o", "table"
        )

    def test_shortlist_round_robins_caps_and_collapses(self):
        hits = [hit(i, "BIG", "imaging") for i in range(10)]
        hits += [hit(20, "SMALL", "sequencing"), hit(21, "SMALL", "sequencing")]
        hits += [hit(30, "SMALL", "sequencing", canonical="c-20")]
        rows, duplicates, capped = fc.shortlist(hits, per_group=3, max_rows=25)
        self.assertEqual(
            [r["id"] for r in rows], ["id-0", "id-20", "id-1", "id-21", "id-2"]
        )
        self.assertEqual(duplicates, 1)
        self.assertEqual(capped, 7)
        rows, _, _ = fc.shortlist(hits, per_group=3, max_rows=2)
        self.assertEqual(len(rows), 2)

    def test_sub_modalities_share_their_project_modality_cap(self):
        hits = [hit(i, "BIG", "imaging", sub=f"sub-{i}") for i in range(6)]
        hits.append(hit(9, "SMALL", "mass spec"))
        rows, _, capped = fc.shortlist(hits, per_group=3, max_rows=25)
        self.assertEqual(sum(r["project"] == "BIG" for r in rows), 3)
        self.assertIn("id-9", [r["id"] for r in rows])
        self.assertEqual(capped, 3)

    def test_table_ids_come_from_the_response(self):
        hits = [hit(1, "P", "imaging"), hit(2, "Q", "sequencing", sub="RNA-Seq")]
        fetch = mock.Mock(return_value=page(hits, total=2))
        code, out, _ = self.run_main("search", "--q", "x", "-o", "table", fetch=fetch)
        self.assertEqual(code, 0)
        self.assertIn("`id-1`", out)
        self.assertIn("| sequencing/RNA-Seq |", out)
        self.assertIn("a, b, c +2", out)
        self.assertIn('query: {"is_latest": true, "q": "x"}', out)


class WireTest(Base):
    def test_request_sends_header_and_encodes_lists(self):
        captured = {}

        def urlopen(req, timeout):
            captured["url"] = req.full_url
            captured["token"] = req.get_header("X-catalog-api-token")
            return FakeResponse(page([]))

        with mock.patch.object(fc.urllib.request, "urlopen", urlopen):
            fc.request(
                "datasets/search/",
                {"facets": ["a", "b"], "is_latest": True, "limit": 1},
            )
        self.assertEqual(captured["token"], TOKEN)
        self.assertEqual(
            captured["url"],
            f"{URL}/api/v1/datasets/search/?facets=a&facets=b&is_latest=true&limit=1",
        )

    def test_status_to_exit_code(self):
        for status, code in [(401, 3), (403, 3), (404, 4), (500, 5), (422, 1)]:
            with mock.patch.object(
                fc.urllib.request,
                "urlopen",
                side_effect=http_error(status, {"detail": "d"}),
            ):
                code_out, _, err = self.run_main("get", "abc")
            self.assertEqual(code_out, code, status)
            self.assertIn("d", err)
            self.assertNotIn(TOKEN, err)

    def test_errors_never_echo_the_query_string_or_token(self):
        argv = ("search", "--filter", "cell_line=HIDDEN-LINE", "--q", "private words")
        failures = [
            http_error(422, {"detail": "bad"}),
            urllib.error.URLError("Name or service not known"),
        ]
        for failure in failures:
            with mock.patch.object(fc.urllib.request, "urlopen", side_effect=failure):
                code, _, err = self.run_main(*argv)
            self.assertIn(code, (1, 5))
            for leaked in ("HIDDEN-LINE", "private", "cell_line=", "?", TOKEN):
                self.assertNotIn(leaked, err.split("\n")[0], failure)

    def test_429_outside_walk_waits_once_then_exits_5(self):
        def urlopen(req, timeout):
            raise http_error(429, {"detail": "slow"}, Retry_After="40")

        with mock.patch.object(fc.urllib.request, "urlopen", urlopen):
            code, _, _ = self.run_main("get", "abc")
        self.assertEqual(code, 5)
        fc.sleep.assert_called_once_with(10)

    def test_missing_url_is_usage_error_naming_the_variable(self):
        with mock.patch.dict(os.environ, clean_env(), clear=True):
            code, _, err = self.run_main("get", "abc")
        self.assertEqual(code, 2)
        self.assertIn("CATALOG_API_URL is not set", err)

    def test_trailer_only_without_client(self):
        fetch = lambda path, params: {"id": "abc"}  # noqa: E731
        _, _, err = self.run_main("get", "abc", fetch=fetch)
        self.assertNotIn("via stdlib", err)
        with mock.patch.object(fc, "client_version", lambda: None):
            _, _, err = self.run_main("get", "abc", fetch=fetch)
        self.assertIn(f"find_catalog: prod ({URL}) via stdlib", err)
        self.assertNotIn(TOKEN, err)


class SpecTest(Base):
    def test_summary_and_cli_missing(self):
        with (
            mock.patch.object(fc.shutil, "which", lambda name: "/usr/bin/catalog"),
            mock.patch.object(
                fc.subprocess, "run", lambda *a, **k: mock.Mock(stdout=CLI_HELP)
            ),
        ):
            code, out, _ = self.run_main(
                "spec", fetch=lambda path, params=None: OPENAPI
            )
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertEqual(doc["env"], "prod")
        self.assertEqual(doc["cli_version"], "1.4.0")
        self.assertEqual(
            doc["search_filters"],
            ["q", "organism", "is_latest", "is_combined", "cell_line", "cohort"],
        )
        self.assertEqual(
            doc["facets"], ["access_scope", "assay", "cell_line", "organism"]
        )
        self.assertEqual(doc["fields"], ["id", "cell_line", "cohort"])
        self.assertEqual(doc["cli_missing"], ["cell_line", "cohort"])

    def test_no_cli_gives_null(self):
        with mock.patch.object(fc.shutil, "which", lambda name: None):
            _, out, _ = self.run_main("spec", fetch=lambda path, params=None: OPENAPI)
        self.assertIsNone(json.loads(out)["cli_missing"])

    def test_missing_openapi_is_reason_not_error(self):
        def fetch(path, params=None):
            raise fc.Fail(fc.EXIT_NOT_FOUND, "HTTP 404")

        code, out, _ = self.run_main("spec", fetch=fetch)
        self.assertEqual(code, 0)
        doc = json.loads(out)
        self.assertIsNone(doc["cli_missing"])
        self.assertEqual(doc["reason"], f"no openapi at {URL}/api/v1/meta/openapi.json")


class WalkerTest(Base):
    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp()
        self.out = str(Path(self.dir) / "rows.jsonl")

    def pages(self, n=3, per=4):
        def fetch(path, params):
            self.calls.append(dict(params))
            index = int(params.get("cursor", "c0")[1:])
            rows = [{"id": f"{index}-{i}"} for i in range(per)]
            return page(rows, next_cursor=None if index == n - 1 else f"c{index + 1}")

        self.calls = []
        return fetch

    def test_walk_writes_lines_and_cleans_cursor(self):
        with mock.patch.dict(os.environ, {"CATALOG_READ_PAGE_INTERVAL_S": "0.25"}):
            code, out, _ = self.run_main(
                "search",
                "--q",
                "x",
                "--all",
                "--out",
                self.out,
                "--page-size",
                "4",
                fetch=self.pages(),
            )
        self.assertEqual(code, 0)
        lines = Path(self.out).read_text().splitlines()
        self.assertEqual(len(lines), 12)
        self.assertEqual(json.loads(lines[-1]), {"id": "2-3"})
        self.assertFalse(Path(self.out + ".cursor").exists())
        summary = json.loads(out)
        self.assertEqual(
            (summary["rows"], summary["pages"], summary["next_cursor"], summary["out"]),
            (12, 3, None, self.out),
        )
        self.assertEqual(fc.sleep.call_args_list, [mock.call(0.25), mock.call(0.25)])
        self.assertEqual(self.calls[0]["limit"], 4)
        self.assertNotIn("cursor", self.calls[0])
        self.assertEqual(self.calls[2]["cursor"], "c2")

    def test_429_honours_retry_after_then_succeeds(self):
        inner = self.pages(n=1)
        state = {"hit": False}

        def fetch(path, params):
            if not state["hit"]:
                state["hit"] = True
                raise fc.RateLimited(7)
            return inner(path, params)

        code, out, _ = self.run_main(
            "search", "--q", "x", "--all", "--out", self.out, fetch=fetch
        )
        self.assertEqual(code, 0)
        fc.sleep.assert_called_once_with(7)
        self.assertEqual(json.loads(out)["rows"], 4)

    def test_429_four_times_exits_5(self):
        def fetch(path, params):
            raise fc.RateLimited(99)

        code, _, err = self.run_main(
            "search", "--q", "x", "--all", "--out", self.out, fetch=fetch
        )
        self.assertEqual(code, 5)
        self.assertEqual(fc.sleep.call_count, 3)
        fc.sleep.assert_called_with(30)
        self.assertIn("--resume", err)

    def test_refusals(self):
        self.assertIn("--out", self.usage_error("search", "--q", "x", "--all"))
        self.assertIn(
            "hydrate",
            self.usage_error(
                "search", "--q", "x", "--all", "--out", self.out, "--hydrate"
            ),
        )
        self.assertIn(
            "refusing to walk the whole catalog",
            self.usage_error("search", "--all", "--out", self.out),
        )
        self.assertIn(
            "--page-size",
            self.usage_error(
                "search", "--q", "x", "--all", "--out", self.out, "--page-size", "1001"
            ),
        )

    def test_resume_starts_from_cursor_file(self):
        Path(self.out).write_text('{"id": "old"}\n')
        Path(self.out + ".cursor").write_text("c2")
        code, out, _ = self.run_main(
            "search",
            "--q",
            "x",
            "--all",
            "--out",
            self.out,
            "--resume",
            fetch=self.pages(),
        )
        self.assertEqual(code, 0)
        self.assertEqual(self.calls[0]["cursor"], "c2")
        lines = Path(self.out).read_text().splitlines()
        self.assertEqual(len(lines), 5)
        self.assertEqual(json.loads(out)["pages"], 1)
        self.assertIn(
            "nothing to resume",
            self.usage_error(
                "search", "--q", "x", "--all", "--out", self.out, "--resume"
            ),
        )


def buckets(**fields):
    return {
        name: [{"value": v, "count": c} for v, c in pairs]
        for name, pairs in fields.items()
    }


class PlanTest(unittest.TestCase):
    def no_fetch(self, filters):
        raise AssertionError(f"unexpected fetch {filters}")

    def test_small_total_is_one_slice(self):
        plan = fc.plan_slices(
            120,
            buckets(project=[("a", 100), ("b", 20)]),
            {"q": "x"},
            5000,
            self.no_fetch,
        )
        self.assertEqual(plan["slices"], [{"rows": 120, "filters": [{"q": "x"}]}])
        self.assertEqual((plan["partition"], plan["facet_calls"]), ([], 1))

    def test_project_partition_bins(self):
        plan = fc.plan_slices(
            9000,
            buckets(project=[("a", 4000), ("b", 3000), ("c", 2000)]),
            {},
            5000,
            self.no_fetch,
        )
        self.assertEqual(plan["partition"], ["project"])
        rows = sorted(s["rows"] for s in plan["slices"])
        self.assertEqual(rows, [4000, 5000])
        self.assertEqual(sum(len(s["filters"]) for s in plan["slices"]), 3)

    def test_project_sum_mismatch_falls_through_to_modality(self):
        found = buckets(
            project=[("a", 4000), ("b", 1000)],
            modality=[("imaging", 5000), ("sequencing", 4000)],
        )
        plan = fc.plan_slices(9000, found, {}, 5000, self.no_fetch)
        self.assertEqual(plan["partition"], ["modality"])
        self.assertEqual(
            {f["modality"] for s in plan["slices"] for f in s["filters"]},
            {"imaging", "sequencing"},
        )

    def test_oversize_bucket_recurses_with_fetch(self):
        seen = []

        def fetch(filters):
            seen.append(filters)
            return 8000, buckets(modality=[("imaging", 4000), ("sequencing", 4000)])

        found = buckets(project=[("big", 8000), ("small", 1000)])
        plan = fc.plan_slices(9000, found, {"organism": "mouse"}, 5000, fetch)
        self.assertEqual(seen, [{"organism": "mouse", "project": "big"}])
        self.assertEqual(plan["partition"], ["project", "modality"])
        self.assertEqual(plan["facet_calls"], 2)
        cells = [f for s in plan["slices"] for f in s["filters"]]
        self.assertIn(
            {"organism": "mouse", "project": "big", "modality": "imaging"}, cells
        )
        self.assertIn({"organism": "mouse", "project": "small"}, cells)
        self.assertEqual(sorted(s["rows"] for s in plan["slices"]), [4000, 5000])

    def test_no_field_left_keeps_cell_whole(self):
        fixed = {"project": "p", "modality": "m", "dataset_type": "raw"}
        plan = fc.plan_slices(20000, {}, fixed, 5000, self.no_fetch)
        self.assertEqual(plan["slices"], [{"rows": 20000, "filters": [fixed]}])

    def test_eta_arithmetic(self):
        out = io.StringIO()
        with (
            mock.patch.dict(os.environ, ENV, clear=True),
            mock.patch.object(fc, "client_version", lambda: "1.4.0"),
            mock.patch.object(fc, "request", lambda path, params: page([], total=1200)),
            redirect_stdout(out),
        ):
            code = fc.main(
                ["plan", "--q", "x", "--page-size", "500", "--page-interval", "2"]
            )
        self.assertEqual(code, 0)
        plan = json.loads(out.getvalue())
        self.assertEqual(plan["slices"][0]["pages"], 3)
        self.assertEqual(plan["slices"][0]["eta_seconds"], 6.0)
        self.assertEqual((plan["pages_total"], plan["eta_seconds_total"]), (3, 6.0))


if __name__ == "__main__":
    unittest.main()
