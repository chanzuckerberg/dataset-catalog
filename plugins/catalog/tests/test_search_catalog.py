import importlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

from _support import SCRIPTS, clean_env, run_script

sys.path.insert(0, str(SCRIPTS))
search_catalog = importlib.import_module("search_catalog")

SCRIPT = SCRIPTS / "search_catalog.py"


def _query_param(name, schema, description="", required=False):
    return {
        "name": name,
        "in": "query",
        "required": required,
        "schema": schema,
        "description": description,
    }


def _nullable(type_):
    return {"anyOf": [{"type": type_}, {"type": "null"}]}


# A deliberately small spec with a filter (`cell_type`) the SDK does not know, enumerations in
# prose (facets, sort) and as a $ref enum (scope), to prove nothing is hard-coded.
SPEC = {
    "paths": {
        "/api/v1/datasets/search/": {
            "get": {
                "parameters": [
                    _query_param(
                        "facets",
                        {
                            "anyOf": [
                                {"type": "array", "items": {"type": "string"}},
                                {"type": "null"},
                            ]
                        },
                        "Fields to facet on. Allowed values: project, tissue, cell_type.",
                    ),
                    _query_param(
                        "sort",
                        {"type": "string", "default": "relevance"},
                        "Sort order. Allowed values: relevance, newest.",
                    ),
                    _query_param("cursor", _nullable("string"), "Opaque cursor."),
                    _query_param(
                        "limit",
                        {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 1000,
                            "default": 10,
                        },
                        "Maximum number of records per page.",
                    ),
                    _query_param("hydrate", {"type": "boolean", "default": False}),
                    _query_param("q", _nullable("string"), "Full-text search."),
                    _query_param(
                        "is_latest",
                        _nullable("boolean"),
                        "Filter to latest version only.",
                    ),
                    _query_param(
                        "cell_type",
                        _nullable("string"),
                        "Filter by cell type (exact match).",
                    ),
                    {"name": "X-Trace", "in": "header", "schema": {"type": "string"}},
                ]
            }
        },
        "/api/v1/datasets/resolve": {
            "get": {
                "parameters": [
                    _query_param(
                        "uri",
                        {"type": "string"},
                        "A file or directory URI.",
                        required=True,
                    ),
                    _query_param(
                        "scope",
                        {
                            "$ref": "#/components/schemas/LocationScope",
                            "default": "exact",
                        },
                        "How a registered location counts as a match.",
                    ),
                    _query_param(
                        "limit",
                        {
                            "type": "integer",
                            "minimum": 1,
                            "maximum": 100,
                            "default": 50,
                        },
                    ),
                    _query_param("cursor", _nullable("string")),
                ]
            }
        },
    },
    "components": {
        "schemas": {
            "LocationScope": {
                "type": "string",
                "enum": ["exact", "ancestor", "descendant"],
            }
        }
    },
}


class RouteParamsTest(unittest.TestCase):
    def test_reads_every_query_param_with_its_shape(self):
        params = {
            p.name: p
            for p in search_catalog.route_params(SPEC, "/api/v1/datasets/search/")
        }
        self.assertNotIn("X-Trace", params)
        self.assertEqual(params["cell_type"].kind, "string")
        self.assertEqual(params["is_latest"].kind, "boolean")
        self.assertEqual(params["facets"].kind, "array")
        self.assertEqual(params["facets"].choices, ["project", "tissue", "cell_type"])
        self.assertEqual(params["sort"].choices, ["relevance", "newest"])
        self.assertEqual(params["limit"].maximum, 1000)
        self.assertEqual(params["limit"].default, 10)

    def test_resolves_ref_enums_and_required_flags(self):
        params = {
            p.name: p
            for p in search_catalog.route_params(SPEC, "/api/v1/datasets/resolve")
        }
        self.assertTrue(params["uri"].required)
        self.assertEqual(params["scope"].choices, ["exact", "ancestor", "descendant"])
        self.assertEqual(params["scope"].default, "exact")

    def test_missing_route_is_reported(self):
        with self.assertRaises(search_catalog.CatalogRequestError):
            search_catalog.route_params({"paths": {}}, "/api/v1/datasets/search/")


class ParserTest(unittest.TestCase):
    def setUp(self):
        self.parser = search_catalog.build_parser(SPEC)
        self.search_params = search_catalog.route_params(
            SPEC, "/api/v1/datasets/search/"
        )

    def test_new_filter_becomes_an_option_without_code_changes(self):
        args = self.parser.parse_args(
            [
                "search",
                "--cell-type",
                "hepatocyte",
                "--is-latest",
                "true",
                "--facets",
                "tissue",
                "--facets",
                "cell_type",
            ]
        )
        query = search_catalog.query_from_args(args, self.search_params)
        self.assertEqual(
            query,
            {
                "cell_type": "hepatocyte",
                "is_latest": "true",
                "facets": ["tissue", "cell_type"],
            },
        )

    def test_rejects_unknown_filters_and_bad_choices(self):
        for argv in (
            ["search", "--colour", "red"],
            ["search", "--sort", "sideways"],
            ["search", "--facets", "colour"],
            ["search", "--is-latest", "maybe"],
            ["facets", "colour"],
            ["resolve", "s3://b/p/", "--scope", "upwards"],
            ["resolve"],
        ):
            with self.assertRaises(SystemExit, msg=argv):
                with open("/dev/null", "w") as sink:
                    stderr, sys.stderr = sys.stderr, sink
                    try:
                        self.parser.parse_args(argv)
                    finally:
                        sys.stderr = stderr

    def test_cursor_is_managed_by_the_script_not_the_user(self):
        with self.assertRaises(SystemExit):
            with open("/dev/null", "w") as sink:
                stderr, sys.stderr = sys.stderr, sink
                try:
                    self.parser.parse_args(["search", "--cursor", "abc"])
                finally:
                    sys.stderr = stderr

    def test_resolve_uri_is_positional(self):
        args = self.parser.parse_args(["resolve", "s3://b/p/", "--scope", "ancestor"])
        params = search_catalog.route_params(SPEC, "/api/v1/datasets/resolve")
        self.assertEqual(
            search_catalog.query_from_args(args, params),
            {"uri": "s3://b/p/", "scope": "ancestor"},
        )


class WalkTest(unittest.TestCase):
    def pages(self):
        return {
            None: {
                "total": 5,
                "next_cursor": "c1",
                "results": [1, 2],
                "facets": {"tissue": []},
            },
            "c1": {"total": 5, "next_cursor": "c2", "results": [3, 4]},
            "c2": {"total": 5, "next_cursor": None, "results": [5]},
        }

    def fetch(self, calls):
        pages = self.pages()

        def _fetch(path, query):
            calls.append(dict(query))
            return pages[query.get("cursor")]

        return _fetch

    def test_single_page_by_default(self):
        calls = []
        out = search_catalog.walk(
            self.fetch(calls), "/s", {"q": "x"}, follow=False, max_results=1000
        )
        self.assertEqual(len(calls), 1)
        self.assertEqual(out["results"], [1, 2])
        self.assertEqual(out["next_cursor"], "c1")
        self.assertEqual(out["facets"], {"tissue": []})

    def test_all_follows_cursors_with_identical_filters(self):
        calls = []
        out = search_catalog.walk(
            self.fetch(calls), "/s", {"q": "x"}, follow=True, max_results=1000
        )
        self.assertEqual([c.get("cursor") for c in calls], [None, "c1", "c2"])
        self.assertTrue(all(c["q"] == "x" for c in calls))
        self.assertEqual(out["results"], [1, 2, 3, 4, 5])
        self.assertIsNone(out["next_cursor"])
        self.assertEqual(out["returned"], 5)

    def test_max_caps_the_walk(self):
        calls = []
        out = search_catalog.walk(
            self.fetch(calls), "/s", {}, follow=True, max_results=3
        )
        self.assertEqual(len(calls), 2)
        self.assertEqual(out["results"], [1, 2, 3])
        self.assertEqual(out["next_cursor"], "c2")


class CompactTest(unittest.TestCase):
    def test_collects_location_uris_from_v1_and_v2_shapes(self):
        v1 = {
            "id": "a",
            "name": "n",
            "governance": {},
            "locations": [{"location_uri": "s3://b/1"}],
        }
        v2 = {
            "id": "a",
            "instances": [
                {
                    "locations": [
                        {"location_uri": "s3://b/2"},
                        {"location_uri": "s3://c/2"},
                    ]
                }
            ],
        }
        self.assertEqual(
            search_catalog.compact(v1),
            {"id": "a", "name": "n", "location_uris": ["s3://b/1"]},
        )
        self.assertEqual(
            search_catalog.compact(v2)["location_uris"], ["s3://b/2", "s3://c/2"]
        )

    def test_keeps_explicitly_requested_fields(self):
        hit = {"id": "a", "data_owner": "o", "description": "long"}
        self.assertEqual(
            search_catalog.compact(hit, ("data_owner",)), {"id": "a", "data_owner": "o"}
        )


class ScriptTest(unittest.TestCase):
    def test_unset_credentials_exit_2_without_network(self):
        result = run_script(SCRIPT, args=["params"])
        self.assertEqual(result.returncode, 2)
        self.assertIn("CATALOG_API_URL and CATALOG_API_TOKEN not set", result.stderr)

    def test_params_reads_the_cached_spec_and_names_the_environment(self):
        url = "https://datacatalog.staging-sci-data.staging.czi.team"
        with tempfile.TemporaryDirectory() as data_dir:
            (
                Path(data_dir)
                / "openapi-datacatalog.staging-sci-data.staging.czi.team.json"
            ).write_text(json.dumps(SPEC))
            result = run_script(
                SCRIPT,
                args=["params", "search"],
                env=clean_env(
                    CATALOG_API_URL=url,
                    CATALOG_API_TOKEN="not-a-real-token",
                    CLAUDE_PLUGIN_DATA=data_dir,
                ),
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"env=staging url={url}", result.stderr)
        self.assertIn("--cell-type", result.stdout)
        self.assertIn("one of: project, tissue, cell_type", result.stdout)
        self.assertNotIn("not-a-real-token", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
