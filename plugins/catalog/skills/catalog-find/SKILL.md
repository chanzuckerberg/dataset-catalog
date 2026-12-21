---
name: catalog-find
description: Finding and understanding data in the Scientific Dataset Catalog — what datasets exist for a topic, organism, tissue, assay, disease, cell line, project or modality; looking up one record by UUID, canonical_id, name or an S3/GCS/HPC path; explaining a record's metadata, assets, instances, lineage and collections; full reports over a slice of the catalog. Use when someone asks "is there data on…", "what datasets exist for…", "find / search / browse / show me the catalog", "what is registered at <path>", "tell me about dataset <uuid>", asks for a report of everything in a project, or runs /catalog:find. Not for writing registration scripts or the duplicate check before registering (registration-script).
---

# Finding data

The catalog is a search index over datasets; this skill turns a question into the right queries, and
the answer into something a scientist can act on. All reads; nothing here writes. The rules in
`catalog-guide` apply (environment from `CATALOG_API_URL`, tokens never seen).

## 1. Delegate the queries

Hand every find question to the `dataset-explorer` agent with: the question verbatim, its class
(§2), the area of interest (§2), constraints already stated, and `mode: explore` or `mode: report`
(§9). The main thread never runs the query loop; it renders the agent's result with the templates in
§7–§8. The first line of every answer names the environment (`prod — <url>`); a dev or staging
catalog holds little, so "not found" there is not "not registered".

## 2. Classify the question

| Class | Looks like | Path |
|---|---|---|
| Direct reference | a UUID; `canonical_id` + version + project; `s3://`, `gs://`, `/hpc/…`; a quoted dataset name | §6 |
| Landscape | a topic, organism, modality, "what do we have for…", "is there any…" | §3–§5 |
| Drill-down | about a record already shown ("what derived from it", "where are the files") | §7 |

Infer the **area of interest** from the wording: *biology* (organism, tissue, assay, disease),
*data/access* (paths, formats, sizes, platforms), *provenance* ("derived from", "versions of"),
*project/governance* (owner, license, who registered). It decides what the record view leads with.

## 3. Map the question to fields

Each term in the question gets a candidate filter field; nothing is filtered yet. Run
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/find_catalog.py" spec` once per session: it lists the
filterable fields the API accepts today and which of them the installed `catalog` CLI lacks.

| Words like | Field |
|---|---|
| a species, common or Latin ("human", "mouse", "zebrafish") | `organism` |
| an organ, region or cell type ("liver", "cortex", "PBMC") | `tissue` |
| a protocol, platform or kit ("10x", "scRNA-seq", "MERFISH", "Visium") | `assay` |
| imaging / sequencing / mass spec; single-cell, spatial | `modality` / `sub_modality` |
| a condition ("glioblastoma", "healthy") | `disease` |
| a named cell line ("HeLa", "K562") | `cell_line` |
| a life stage or age ("adult", "E14.5") | `development_stage` |
| a consortium, study or project name | `project`, `cohort` |
| an extension or format ("h5ad", "zarr", "OME-TIFF") | `file_format` |
| "on S3", "the HPC copy", a bucket name | `storage_platform`, `uri_prefix` |
| raw / processed / analysis | `dataset_type` |
| cell / nucleus / pseudobulk / bulk | `observation_unit` |
| anything else (a gene, "atlas", "benchmark") | stays in `--q` only |

## 4. Facets turn terms into stored values

One facets pass scoped by the question's words:
`catalog facets --q "<all terms>" --fields <candidate fields>,project,modality -o json`
(when a filter is already fixed, or a candidate field is one the CLI lacks:
`find_catalog.py facets --q … --fields … --filter organism="Homo sapiens"`).

Because `--q` restricts the buckets to records mentioning the terms, each bucket list says "which
stored values of this field co-occur with what the user said". A term is **confirmed** when a bucket
matches it case-insensitively or through an obvious synonym you supply (human → `Homo sapiens`,
mouse → `Mus musculus`). No matching bucket → the term stays in `--q` and the footer says so. Several
plausible buckets (`liver`, `liver lobule`, `hepatocyte`) → try at most two as separate passes; more
than that → ask the user one question instead of spending passes.

## 5. Exact filters, then the landscape

- Query with the confirmed `field=value` pairs; unconfirmed terms stay in `--q`. At most five
  search passes, changing one dimension per pass (narrow when > 25 hits, broaden when 0). Always
  `-o json --limit 25 --fields project,modality,sub_modality,organism,tissue,assay,is_latest` so the
  hits carry what the shortlist needs. Stop as soon as ≤ 25 hits cover the landscape.
- Then facet the dimensions the user did **not** fix (fixed organism + tissue → `assay, modality,
  project, disease, file_format`). That table is the "what exists" view and opens the answer.
- **The OR trap.** `--q` is OR-tokenized: `red blood cell` matches red OR blood OR cell, so a `--q`
  count is never "datasets about X". §4 is the structural fix — words become filters. Report both the
  `--q` and the exact-filter counts. Keyword fields (`project`, `license`, `doi`) inside `q` match the
  whole value, case-sensitively; use the filter instead.
- **Shortlist (5–25 rows, chosen for diversity, not score):** build it with
  `find_catalog.py search <filters> --limit 100 -o table`. The script collapses repeats of a
  `canonical_id` + `project`, round-robins across (project, modality/sub_modality) with at most three
  rows each, copies every id from the API response and prints the applied query (including
  `is_latest`). Paste its rows as-is; **never retype an id, name or count** — a retyped UUID is a
  fabricated one. Rows from several passes are combined by pasting their table rows, not rewriting them.
- **Too few groups → broaden, don't stop.** When the table shows fewer than five rows or one
  project/modality holds them all, spend remaining passes on what the facets showed but the filter
  excluded: the second confirmed value, a related value seen in the `--q`-scoped facets (for
  example erythroid cell lines next to `tissue=erythrocyte`), or the other projects in the landscape
  (`--project <next>`). Say in the caveats what each extra pass was for.

## 6. Direct references

- UUID → `catalog get <uuid> -o json`; on exit 4 and a user sure of the id, retry `--include-tombstoned`.
- Path → `catalog resolve <uri> -o json`; on zero hits retry `--scope ancestor` (a dataset
  registered on a parent folder), then `--scope descendant`; a bare POSIX path needs `--storage-platform`.
- Name → `catalog search --q "<name>" --sort relevance --limit 10 -o json`, then confirm with `get`.
- Coordinates → `catalog get <canonical_id> --version V --project P` (CLI only).

## 7. Record view

Lead with the area of interest, show only sections the API returned, and never fetch what was not
asked: `incoming_lineage`, `outgoing_lineage` and `collections` are `null` unless requested, so write
"not requested" for them, and "none" only when they were requested and came back empty. Any list
(tissues, cell types, donors, stages, files) shows at most five entries plus "+N more"; leave out
sections that are all null. End with two or three offered next commands, not their output.

```
**<name>** — `<canonical_id>` v<version> · project <project> · <modality>/<sub_modality> · latest: yes · id `<uuid>`
<description, two sentences at most>
Biology: organism … · tissue … · assay … · disease … · development stage …
Data: <dataset_type> · <cell_count|read_count> <observation_unit> · <dimensions/channels for imaging>
Where: <N assets, total size> on <storage_platform> under <root_uri> · formats … · access <access_scope>
Governance: license … · steward … · owner … · PII/PHI … · embargo …
Provenance: lineage not requested · collections not requested
Record: created … · modified … · status <record_status>
Next: `catalog lineage <uuid> --direction both` · `catalog instances <uuid>` · `catalog get <uuid> --collections`
```

## 8. Footer, every answer

```
---
env: prod — https://<host> (CATALOG_API_URL)
queries:
  1. catalog facets --q "liver single cell" --fields tissue,organism,project,modality      → 412 matched
  2. catalog search --q "liver single cell" --limit 25                                      → 412 hits (OR-tokenized)
  3. catalog search --organism "Homo sapiens" --tissue liver --limit 25                     → 37 hits
  4. python3 "$CLAUDE_PLUGIN_ROOT/scripts/find_catalog.py" search --tissue liver --filter cohort=HCA --limit 25 → 9 hits
caveats: latest versions only (add --all-versions) · --q over-matches · cohort has no CLI flag, sent over HTTP
```

Each row is the exact command that ran, so the user can rerun it. **Not found:** the footer already
shows what was tried; add that zero hits is not absence (OR tokenization, controlled vocabulary,
`is_latest`, the environment), offer one or two broader queries (drop a filter, `--all-versions`,
the parent path with `--scope ancestor`), and mention `/catalog:register` if the data is theirs.
When the `catalog` CLI is not installed, the last line is:
`Install catalog-client for lineage, instances, history and faster search: registration-script skill, reference/install.md.`

## 9. Explore or report

**Explore** is the default and is bounded: one facets pass, at most five search passes, at most
three record fetches, run one at a time, never walking `next_cursor`. A hook denies reads beyond
20 per minute; on a deny or an HTTP 429, stop and say "catalog read budget reached" in the caveats.

**Report** is an unbounded walk of a *filtered* slice, only on an explicit ask ("full report",
"all datasets in project X", "everything we have for mouse brain") or `/catalog:find --report`:

1. Confirm values as in §3–§4, then `find_catalog.py plan <filters>`: it facets the slice, splits
   it by `project` → `modality` → `dataset_type` (scalar fields whose bucket counts are verified to
   sum to the total, so slices are disjoint and complete), and prints rows, pages and ETA per slice.
2. Ask one question quoting total rows, slices, pages at 500 rows each, and minutes at the paced
   rate. No confirmation → no walk. A report over the whole catalog is refused; ask for a filter.
3. One `dataset-explorer` per slice (`mode: report`, its filters, its output path
   `catalog-report/<slug>/<slice>.jsonl`), at most four running at once, the rest queued. The
   explorer runs the script's walker (`search … --all --out …`), which paces itself at one page
   per second and writes a cursor file so a killed walk resumes with `--resume`.
4. Merge the explorers' aggregates, de-duplicating by `id` (the slices are disjoint, so a duplicate
   or a count that differs from the plan's total means the index moved — say so). Write
   `catalog-report/<slug>/REPORT.md` (aggregates, per-slice tables, the plan, the footer, the file
   list) and answer with the headline numbers and the path. Rows stay in files, never in chat.

## 10. Transport

Use the `catalog` CLI when `catalog --version` succeeds. Route through
`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/find_catalog.py"` when: the CLI is missing (it covers
`search`, `facets`, `get` — including `--lineage` and `--collections` — and `resolve`; only the
`lineage`, `instances`, `history` and `collections` *subcommands*, `--hydrate` and coordinate
lookups are CLI-only — say so), the query needs a filter in `spec`'s `cli_missing` (as of
2026-12-16: `cell_line`, `cohort`; with no CLI installed `cli_missing` is null and every filter
goes through the script anyway), facets must be filtered by anything other than `--q`, a shortlist
table is wanted (`-o table`), or a report walk is needed. The script takes the CLI's flag names
plus `--filter key=value` for anything else, accepts `-o` before or after the subcommand, echoes
the applied query (`"query": {…}`, including `is_latest`) in its output, and only ever sends GETs. Plugin hooks auto-approve both forms; never pipe them
(`| jq`) — a pipe defers to a permission prompt. Read JSON output directly.

## Rules

- Read-only. Never print, echo or request a token value.
- Report only ids, names, paths, counts and values the API returned in this session.
- One environment per answer, named first.
- Stay inside the explore budget without being asked; a report is never started without the
  confirmation in §9.
- Field meanings and allowed values are the catalog docs' and the client's models' (see
  `catalog-guide`); do not invent a controlled value — confirm it in the facets.
