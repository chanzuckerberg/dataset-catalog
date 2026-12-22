#!/usr/bin/env python3
"""PreToolUse hook: auto-approve read-only Scientific Dataset Catalog commands.

Enabled with the `catalog` plugin. Emits an "allow" decision only for a single
command whose program is a catalog read: `catalog <read subcommand>` (including
`catalog checksum`), `python3 <this plugin>/scripts/{check_auth,check_env,
validate_record,find_catalog}.py`, or `python3 -c` stdlib `urllib` GETs that
send the token as the `X-catalog-api-token` header to a catalog host. The
program is the first word of the command; nothing may precede it. For
everything else — including registration scripts, any HTTP mutation, any
request to a non-catalog host, and any command that only mentions a read — it
stays silent and defers to Claude's normal permission flow. A hook "allow"
never overrides a user's explicit deny/ask rule.

Reads that hit the network are also metered through a soft budget kept in
${CLAUDE_PLUGIN_DATA}/read_budget.json (CATALOG_READ_BURST reads per
CATALOG_READ_WINDOW_S seconds, at least CATALOG_READ_MIN_INTERVAL_S apart) so a
runaway loop cannot hammer the catalog; over budget the hook denies with a
retry-in hint. No data dir, or any bookkeeping failure, means no budget.
"""

import json
import math
import os
import re
import shlex
import sys
import tempfile
import time
from pathlib import Path

try:
    data = json.load(sys.stdin)
except (json.JSONDecodeError, ValueError):
    sys.exit(0)  # malformed input: defer, never crash the tool call

tool_input = data.get("tool_input") if isinstance(data, dict) else None
cmd = tool_input.get("command") if isinstance(tool_input, dict) else None
if not isinstance(cmd, str):
    sys.exit(0)

# Defer anything with shell chaining, piping, redirection, a newline, or command
# substitution: a substring match on the first command can't vouch for a second
# one smuggled in after `;`, `&&`, `|`, `>`, or `$(...)`.
if re.search(r"[;&|<>`\n]|\$\(", cmd):
    sys.exit(0)

# Never auto-approve a write: a registration script, or an inline HTTP call that
# carries a body / non-GET method. A body is bytes, so `urlopen(url, b"…")` /
# `Request(url, data)` positional bodies show up as a bytes literal or an
# `.encode(` — reads never build one, so treat any of these as a mutation.
# (A body assembled across statements would need `;`, already deferred above.)
mutates = (
    re.search(r"\bregister\w*\.py\b", cmd)
    or re.search(r'method\s*=\s*["\'](POST|PUT|PATCH|DELETE)', cmd)
    or re.search(r"\bdata\s*=", cmd)
    or re.search(r"\bb['\"]", cmd)
    or ".encode(" in cmd
)

# Hosts the catalog reads target: <name>.<env>-sci-data.<env>.czi.team, where
# <env> is dev, staging, or prod (dev deployments get per-preview names, so the
# first label is not fixed). A URL literal to any OTHER host is a
# red flag — a token can only be exfiltrated by shipping it elsewhere, and this
# substring hook can't vouch for that. The legit stdlib read builds its URL from
# CATALOG_API_URL / a catalog host, so it carries no foreign literal.
CATALOG_HOST_RE = re.compile(
    r"[a-z0-9-]+\.(dev|staging|prod)-sci-data\.(dev|staging|prod)\.czi\.team(:\d+)?",
    re.IGNORECASE,
)
# Every `http(s)://` scheme literal must be immediately followed by a catalog
# host. An empty capture (`http://` split from its host by concatenation, e.g.
# `'http://'+h`) fails the match too, so a dynamically assembled foreign URL is
# refused rather than waved through.
foreign_url = any(
    not CATALOG_HOST_RE.fullmatch(host)
    for host in re.findall(r"https?://([^\s'\"/]*)", cmd)
)

# Decide on what is executed, never on a substring: `rm -rf x scripts/check_auth.py`
# or `curl … # catalog search` must not ride on a read pattern. A command that
# does not split cleanly, or puts anything (a VAR=value prefix, `env`, a wrapper)
# before the program, defers.
try:
    argv = shlex.split(cmd)
except ValueError:
    sys.exit(0)

PLUGIN_SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"
BUNDLED_READS = {
    "check_auth.py",
    "check_env.py",
    "validate_record.py",
    "find_catalog.py",
}
CLI_READS = {
    "search",
    "get",
    "list",
    "facets",
    "lineage",
    "resolve",
    "history",
    "instances",
}
COLLECTION_READS = {"list", "get", "entries", "parents"}
PYTHON = re.compile(r"(?:(?:.*/)?\.venv/bin/)?python3?(?:\.\d+)?")


def is_catalog(program: str) -> bool:
    return re.fullmatch(r"(?:(?:.*/)?\.venv/bin/)?catalog", program) is not None


def bundled_script(arg: str) -> str | None:
    """The script's name when `arg` is this plugin's own scripts/<read script>.py."""
    for root_var in ("${CLAUDE_PLUGIN_ROOT}", "$CLAUDE_PLUGIN_ROOT"):
        if arg.startswith(root_var + "/"):
            arg = str(PLUGIN_SCRIPTS.parent) + arg[len(root_var) :]
    if "$" in arg or not arg.startswith("/"):
        return None
    path = Path(os.path.normpath(arg))
    if path.parent == PLUGIN_SCRIPTS and path.name in BUNDLED_READS:
        return path.name
    return None


program, args = (argv[0], argv[1:]) if argv else ("", [])
script = bundled_script(args[0]) if PYTHON.fullmatch(program) and args else None
cli_read = (
    is_catalog(program)
    and bool(args)
    and (
        args[0] in CLI_READS
        # collections is a resource with mutating subcommands; allow only its reads.
        or (args[0] == "collections" and len(args) > 1 and args[1] in COLLECTION_READS)
    )
)
# stdlib REST GET against the catalog. Require the sanctioned read signature:
# the token sent as the X-catalog-api-token *header* (exfiltration puts it in the
# URL instead), no mutation, and no URL literal to a non-catalog host.
inline_read = (
    PYTHON.fullmatch(program) is not None
    and len(args) == 2
    and args[0] == "-c"
    and "urlopen" in args[1]
    and "X-catalog-api-token" in args[1]
    and not foreign_url
)

# Network reads, metered by the budget below. `catalog checksum` / `--version`,
# `find_catalog.py --help`, and the other bundled scripts are local or one-off.
network_reads = (
    cli_read
    or inline_read
    or (script == "find_catalog.py" and not {"-h", "--help"} & set(args))
)
reads = (
    network_reads
    or (is_catalog(program) and args[:1] in (["checksum"], ["--version"]))
    or script is not None
)


def over_budget() -> str | None:
    """Record this read in the sliding window; a deny reason when the window is full."""
    data_dir = os.environ.get("CLAUDE_PLUGIN_DATA")
    if not data_dir:
        return None
    burst = int(os.environ.get("CATALOG_READ_BURST") or 20)
    window = float(os.environ.get("CATALOG_READ_WINDOW_S") or 60)
    min_interval = float(os.environ.get("CATALOG_READ_MIN_INTERVAL_S") or 1.0)
    store = os.path.join(data_dir, "read_budget.json")
    try:
        with open(store) as handle:
            stamps = json.load(handle)
        stamps = [float(t) for t in stamps] if isinstance(stamps, list) else []
    except (OSError, ValueError, TypeError):
        stamps = []
    now = time.time()
    if stamps and now - max(stamps) < min_interval:
        time.sleep(min(min_interval - (now - max(stamps)), min_interval))
        now = time.time()
    stamps = sorted(t for t in stamps if now - t < window)
    if len(stamps) >= burst:
        retry = math.ceil(stamps[0] + window - now)
        return (
            f"catalog read budget: {burst} reads/{window:g}s reached, retry in {retry}s"
        )
    stamps.append(now)
    os.makedirs(data_dir, exist_ok=True)
    # Concurrent hooks (parallel subagents) each rewrite the file; a lost update
    # only loosens a soft limit, but a torn file would not parse.
    fd, tmp = tempfile.mkstemp(dir=data_dir, prefix=".read_budget-")
    with os.fdopen(fd, "w") as handle:
        json.dump(stamps, handle)
    os.replace(tmp, store)
    return None


if reads and not mutates and network_reads:
    try:
        reason = over_budget()
    except Exception:
        reason = None  # bookkeeping must never block a legitimate read
    if reason:
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "deny",
                        "permissionDecisionReason": reason,
                    }
                }
            )
        )
        sys.exit(0)

if reads and not mutates:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "allow",
                    "permissionDecisionReason": "catalog read-only command auto-approved by catalog plugin",
                }
            }
        )
    )

sys.exit(0)  # silence = defer to Claude's normal permission flow
