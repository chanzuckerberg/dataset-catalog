# Scientific Dataset Catalog

Managing scientific datasets, their relationships, and metadata across research workflows can be complex and error-prone. The Scientific Dataset Catalog provides a centralized system for tracking datasets, their lineage, collections, and rich metadata throughout the research lifecycle.

This system helps you organize datasets into collections, track how datasets relate to each other (lineage relationships), store rich metadata, and provides a Python client for programmatic access to all these capabilities.

## Getting Started

### 🐍 **Using the Python Client**
Want to integrate dataset catalog functionality into your Python workflows?
→ **[Quick Start](dataset-catalog-client/README.md#quick-start)** | **[Full Documentation](dataset-catalog-client/USAGE.md)**

### 📋 **Understanding the Data Schema**
Want to understand dataset metadata structure and relationships?
→ **[Schema Documentation](schema/README.md)**

### 🤖 **Claude Code Plugin**
Looking for data, new to the catalog, or registering data from a pipeline? Install the `catalog` plugin for catalog search, guided onboarding and registration scripts.
→ **[Installation](#claude-code-plugin)**

### 🔧 **Contributing**
Want to contribute to the codebase?
→ **[Development Guide](dataset-catalog-client/README.md#installation)**

## Claude Code Plugin

This repo ships a Claude Code plugin, `catalog`, distributed through the `dataset-catalog` marketplace defined in [`.claude-plugin/marketplace.json`](.claude-plugin/marketplace.json). It helps a scientist find what data exists and understand a record, and helps someone with no catalog experience understand the catalog, map their data onto it, write correct metadata, and register data from code that runs in their own pipeline. Claude writes the registration script; you own it and run it. Nothing in the plugin registers data on its own.

### What it does

| Component | Type | What it's for |
| --- | --- | --- |
| `catalog-docs` | MCP server | The [catalog docs](https://docs.biohub.ai) (Mintlify), installed with the plugin: concepts, field meanings, troubleshooting, auth how-to. Claude looks facts up here. |
| `catalog-guide` | skill | First-run guide (asks what you want to do, checks your setup, explains the catalog in your terms, gets you to one success in a dev or staging catalog; offered automatically on your first session), the rules that apply to every catalog task, and how to use the docs. |
| `catalog-find` | skill | Finding and understanding data: maps a question onto the catalog's filter fields, confirms values with a facets pass, shows a linked shortlist or a focused record view, and retains queries and hit counts for replay on request. Uses the `catalog` CLI; reads the live API spec so filters the CLI lacks still work over HTTP. `--report` walks a whole filtered slice into files. |
| `registration-script` | skill | How to produce correct records from code: order of operations, search patterns for duplicates and lineage parents, checksums, governance decisions, the pipeline-safety rules, the script template, and how to read field types and allowed values from the installed client's models. |
| `dataset-explorer` | agent | Read-only; runs the bounded query loop (or one paced report walk) for `catalog-find` and returns a structured result. |
| `script-writer` | agent | Writes or changes a registration script from the template and dry-runs it against a dev or staging catalog. |
| `metadata-reviewer` | agent | Read-only review of a draft record; returns blocking issues and warnings. |
| `registration-debugger` | agent | Diagnoses a failed registration and proposes a fix. |
| hooks | hooks | Session start: onboarding offer and a readiness check that names the catalog environment and flags problems. Before tool use: blocks a registration run against a production (or unrecognized) URL without a passing dry run against that URL, blocks writing a literal API token into a file, auto-approves read-only catalog commands (the `catalog` CLI's read subcommands and the plugin's own bundled read scripts, only when that is the program being run — a command that merely mentions one still asks), and rate-limits those reads (20 per minute by default) so a loop cannot flood the catalog. After writes: lints generated scripts against the pipeline-safety rules. |

### Commands

| Command | Does |
| --- | --- |
| `/catalog:find [--report] [question \| uuid \| path]` | Finds data: a landscape of what exists plus a shortlist, or one record. `--report` walks a filtered slice into `catalog-report/<slug>/` after confirming size and time with you. |
| `/catalog:onboard` | Starts the onboarding steps in `catalog-guide`. |
| `/catalog:register [path]` | Asks about your data one question at a time, then has `script-writer` produce a script and dry-run it against a dev or staging catalog. |
| `/catalog:debug [error]` | Hands a failure to `registration-debugger`. |
| `/catalog:whoami` | Checks `CATALOG_API_URL`/`CATALOG_API_TOKEN` are set, creates `./.venv` with uv if there is no Python environment, then shows environment (from `CATALOG_API_URL`), identity, read/write permission, and token expiry. Never prints the token. |

### Prerequisites

- Python 3.11+ (`python3` on your `PATH`; the plugin's own scripts need nothing else).
- Access to the catalog docs MCP (`https://docs.biohub.ai/authed/mcp`); it requires login, so authenticate it from `/mcp` on first use. Without it (for example on an HPC node with no internet) the plugin still works and points you to the docs URL.
- For registration scripts and the `catalog` CLI: `catalog-client` 1.3.0 or newer, installed from a release tag (the `registration-script` skill has the steps). Without it, `/catalog:find` still works through a bundled stdlib script (search, facets, get, resolve) and tells you how to install the CLI for lineage, instances and history.
- `CATALOG_API_URL` and `CATALOG_API_TOKEN` exported from your shell init file (never typed into chat, never in Claude Code `settings.json`); see the [catalog docs](https://docs.biohub.ai) auth pages for how to store the token. It is the same pair the `catalog` CLI and SDK read, and whatever catalog it names is the one used: there is no default. The environment (`dev`, `staging`, or `prod`) is read from the URL's host; a host naming none is treated as production. Start with a dev or staging URL. Variable names are in [`.env.example`](.env.example).

Issue tokens at `<catalog URL>/tokens` in a logged-in browser.

### Structured discovery

Try `/catalog:find Find processed human datasets about aging, preferably H5AD`. The existing
Sonnet explorer checks catalog vocabulary with facets and translates the question into
required metadata (`filters`), keywords (`q`) and optional metadata (`prefer`). The v2 index
requires all query terms. Optional metadata stays out of the search filters and keywords.

Preview the same plan offline from the repository root with Python 3.11 or newer.

```bash
python3 plugins/catalog/scripts/find_catalog.py discover --dry-run --query-json '{"filters":{"organism":"Homo sapiens","dataset_type":"processed"},"q":"aging","prefer":{"file_format":"h5ad"}}'
```

Remove `--dry-run` to make one authenticated GET to the existing dataset search endpoint.
Supply a filter or keyword. Searches default to latest versions. Add `--all-versions` to include
older versions. JSON output includes the applied query, preferences and search page. Within
the first 100 hits, more preference matches rank first and ties retain API order. The total
counts all matches to the required query.

Add `-o table` for the same shortlist used by `/catalog:find`. Five rows are shown by default.
Use `--max-rows 10` for a longer shortlist (up to 25 with at most three per project and
modality pair). Click a dataset name to open the record in the current catalog. Each row
compares sample metadata, assay, cell count and file formats when available. The optional
**Preferences met** column shows matching values. A dash means the returned metadata did
not establish a match. Ask “Which queries did you run?” for the exact commands and counts.

See the [discovery rules](plugins/catalog/skills/catalog-find/SKILL.md#5-structured-discovery)
for the accepted plan and limits. Run the offline suite with
`python3 -m unittest discover -s plugins/catalog/tests`.

### Reports and read limits

`/catalog:find --report …` walks every record of a filtered slice into `catalog-report/<slug>/<slice>.jsonl` (gitignored) and writes `REPORT.md` beside them. Large slices are split by project, modality or dataset type and walked by up to four agents at once (a fixed limit), each paced at one 500-row page per second. These limits are environment variables, all optional (see [`.env.example`](.env.example)):

| Variable | Default | Governs |
| --- | --- | --- |
| `CATALOG_READ_BURST` / `CATALOG_READ_WINDOW_S` | `20` / `60` | Reads the hook allows per window before it denies with "retry in Ns". |
| `CATALOG_READ_MIN_INTERVAL_S` | `1.0` | Minimum spacing between two allowed reads. |
| `CATALOG_READ_PAGE_INTERVAL_S` | `1.0` | Pause between pages inside a report walk. |
| `CATALOG_REPORT_FANOUT_ROWS` | `5000` | Slice size above which a report is split across agents. |

### Install

From inside a Claude Code session:

```
/plugin marketplace add chanzuckerberg/dataset-catalog
/plugin install catalog@dataset-catalog
```

Or from your terminal (outside a session):

```bash
claude plugin marketplace add chanzuckerberg/dataset-catalog
claude plugin install catalog@dataset-catalog
```

**Installed mid-session?** Run `/reload-plugins` to load the skills, commands, agents, and hooks now. The onboarding offer comes from a session-start hook, so it appears at the start of your **next** session (or run `/catalog:onboard` right away). Confirm with `claude plugin list`. Organisation-managed settings can disable plugin hooks; the skills and commands still work without them.

### Update

From inside a Claude Code session:

```
/plugin marketplace update dataset-catalog
/plugin        # opens the plugin menu — pick "Update" for catalog@dataset-catalog
```

Or from your terminal:

```bash
claude plugin marketplace update dataset-catalog
claude plugin update catalog@dataset-catalog
```

`marketplace update` pulls the latest marketplace definition; `plugin update` (or the `/plugin` menu) upgrades `catalog@dataset-catalog` to the newest published version. Run `/reload-plugins` inside a session to apply it (a new session picks it up automatically). Your onboarding status survives updates; uninstalling the plugin removes it. Plugin versions are managed by release-please — see the plugin [CHANGELOG](plugins/catalog/CHANGELOG.md).

### Keep production credentials out of Claude Code

A plugin cannot ship permission rules, so add deny rules to your project's `.claude/settings.json` (or your user settings) to keep Claude from reading credential files or dumping the environment. Adjust paths to where you keep secrets, and check the result with `/permissions`:

```json
{
  "permissions": {
    "deny": [
      "Read(./.env)",
      "Read(./.env.*)",
      "Bash(printenv *)",
      "Bash(env)"
    ]
  }
}
```

A deny rule cannot tell a production URL from a staging one, so production protection comes from two things: the plugin's guard hook (a real run against a prod or unrecognized URL needs a passing dry run against that URL first) and keeping production tokens out of the shell Claude Code runs in. Point your own `CATALOG_API_URL` at dev or staging; production runs happen in your pipeline with a production credential from its secrets store.

### Developing the plugin

```bash
cd plugins/catalog
python3 -m unittest discover -s tests -t tests      # stdlib only; CI runs the same
```

## Quick Start

Ready to start using the Python client? The fastest way to get up and running:

→ **[Installation & Quick Start Guide](dataset-catalog-client/README.md#quick-start)**

This will walk you through installation, getting an API token, and your first few API calls.

## Documentation & Resources

### 📚 **Complete Documentation**
- **[Python Client Usage Guide](dataset-catalog-client/USAGE.md)** - Comprehensive guide covering datasets, collections, lineage, async usage, and error handling
- **[Interactive Examples](dataset-catalog-client/examples/)** - Jupyter notebooks with step-by-step walkthroughs
- **[API Token Setup](dataset-catalog-client/README.md#getting-an-api-token)** - How to generate and use API tokens

### 🔗 **Related Projects**
- **Dataset Catalog API** - The backend service this client connects to
- **[Schema Documentation](schema/README.md)** - Detailed data models and relationships

### 🤝 **Contributing**
- **[Development Setup](dataset-catalog-client/README.md)** - Local development and testing
- **[Issues & Feedback](https://github.com/chanzuckerberg/dataset-catalog/issues)** - Report bugs or request features

## Code of Conduct

This project adheres to the Contributor Covenant [code of conduct](https://github.com/chanzuckerberg/.github/blob/master/CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code. Please report unacceptable behavior to [opensource@chanzuckerberg.com](mailto:opensource@chanzuckerberg.com).
