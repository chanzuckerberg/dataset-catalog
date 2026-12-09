---
name: catalog-search
description: Finding datasets in the Scientific Dataset Catalog with free text, exact filters and facet counts, and resolving a path or URI to the dataset registered at, above or below it. Reads the filter and facet list from the live API spec, so it works for facets the API added after this plugin shipped. Use when someone asks what is in the catalog, whether a path or bucket is already registered, which values a field takes (which tissues, organisms, projects, file formats exist), wants datasets matching organism/tissue/assay/project/etc., needs a lineage parent's id or a duplicate check, or when the `catalog` CLI lacks a filter the API has.
---

# Searching the catalog

One stdlib script, `"${CLAUDE_PLUGIN_ROOT}/scripts/search_catalog.py"`, does every read here.
It needs only `python3` plus `CATALOG_API_URL` and `CATALOG_API_TOKEN` (`catalog-guide`, rules); the
`catalog` CLI is not required. Every call is a `GET`; the plugin hook auto-approves it.

The filters, facets, sort orders and extra fields are **not fixed in this skill or the script**:
they are read from the catalog's own `GET /api/v1/meta/openapi.json` (cached an hour per host).
Never answer "you can't filter on that" from memory; run `params` and look.

## Order of operations

1. **State the environment.** The script prints `env=<env> url=<url>` on stderr first. Say which
   catalog the answer comes from; dev and staging hold test records, prod holds the real ones.
2. **Discover the filters** once per session, or when an option is rejected:
   `search_catalog.py params` (search) or `params resolve`. The output names each option, its type,
   its allowed values where the API enumerates them, and defaults. Add `--refresh-spec` if the API
   was just deployed.
3. **Confirm a value before filtering on it.** Filters are exact and case-sensitive. Run
   `facets <field>` (optionally with other filters) and pick a value that came back; never guess a
   controlled value or its spelling.
4. **Query**, then **report only what came back**: ids, names, owners, locations and counts from
   this session's output, nothing recalled from an earlier one.

## Recipes

| Question | Command |
|---|---|
| What can I filter or facet on here? | `search_catalog.py params` |
| Which tissues / organisms / projects exist (with counts)? | `search_catalog.py facets tissue organism project` |
| Values of a facet within a slice | `search_catalog.py facets file_format --project "Billion Cell Project"` |
| Free text plus exact filters | `search_catalog.py search --q liver --organism "Homo sapiens" --is-latest true --compact` |
| Facet counts alongside hits | `search_catalog.py search --q liver --facets project --facets assay --limit 5` |
| Extra columns on lightweight hits | `search_catalog.py search --project X --fields location_uri --fields data_owner --compact` |
| Full records instead of hits | `search_catalog.py search --project X --hydrate true --limit 20` |
| Everything matching (walk all pages) | `search_catalog.py search --project X --all --max 5000 --compact` |
| Is this exact path registered? | `search_catalog.py resolve s3://bucket/project/raw/run-01/` |
| I have a deep file; which dataset holds it? | `search_catalog.py resolve s3://bucket/project/raw/run-01/a.fastq.gz --scope ancestor` |
| What is registered under this prefix? | `search_catalog.py resolve s3://bucket/project/ --scope descendant --all --compact` |
| An HPC path (mounted on several clusters) | `search_catalog.py resolve /hpc/projects/x/run-01 --storage-platform sf_hpc` |

Option names are the API's parameter names with `_` as `-` (`--is-latest`, `--uri-prefix`).
Repeatable array options (`--facets`, `--fields`) are passed once per value. Booleans take
`true`/`false`.

## Reading results

- `total` is the count for the whole query; `returned` is how many results are in this output;
  `next_cursor` non-null means more pages exist (`--all` follows them, capped by `--max`,
  default 1000). `--all` asks for the route's largest page unless you pass `--limit`; with
  `--hydrate true` pass `--limit 100`, the API's ceiling for hydrated pages. Zero hits on a
  free-text phrase does not prove absence: try an exact filter.
- `--q` is OR-tokenized: `red blood cell` matches `red` or `blood` or `cell`, ranked by closeness.
  Use it to find candidates, then narrow with exact filters.
- Search returns **hits** (id, canonical_id, version, name, modality, dataset_type, project,
  is_latest, access_scope, score) plus any `--fields`; resolve and `--hydrate true` return full
  records. `--compact` trims either to identity fields plus `location_uris` (and requested fields).
- Several records sharing a `canonical_id` are versions of one dataset; `is_latest` marks the
  current one. Use the `id` (UUID) for `GET datasets/{id}`, lineage and collections, not the
  `canonical_id`.
- Facet counts are computed within the current filters, so `facets tissue --project X` describes
  project X only. Facet values are the stored strings, including placeholders such as `UNKNOWN`.
- Resolve matches whole path segments, case-sensitively; a trailing slash is ignored; `s3://` or
  `/` alone is rejected (HTTP 422). `ancestor` lists the closest location first; `descendant`
  results come back in `id` order. A POSIX path without `--storage-platform` resolves across every
  cluster that mounts it.
- `incoming_lineage`, `outgoing_lineage` and `collections` are not in search or resolve output;
  never conclude "no lineage" from them (`registration-script`, search patterns, for those reads).

## Failures

- Exit 2 with `not set`: `CATALOG_API_URL`/`CATALOG_API_TOKEN` missing (`catalog-guide`).
  Exit 2 with `unrecognized arguments` or `invalid choice`: that filter or value is not in this
  catalog's spec; show the user `params` output.
- Exit 3: token rejected; run `/catalog:whoami`.
- Exit 1 `HTTP 422 …`: the API's own validation message (for example a `limit` over the ceiling, or
  a cursor reused after changing filters); fix the query and rerun without `--all`'s cursor state.
- Exit 1 `could not reach`: network or VPN; the docs MCP is likely unreachable too.

## Hand-offs

- To show the user what you found in the catalog UI: `<CATALOG_API_URL>/search?project=<project>&sort=last_modified`
  (the link the registration template prints; needs SSO login).
- Duplicate checks, lineage-parent confirmation, list-by-signature, lineage and collection reads:
  `registration-script`, search patterns.
