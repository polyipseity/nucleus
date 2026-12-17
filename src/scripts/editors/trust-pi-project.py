#!/usr/bin/env python
"""Trust directories in pi coding agent's project trust database (trust.json).

Reads the shared trust path list from trust-paths.json and inserts trust
entries for each canonicalized path into ~/.pi/agent/trust.json.
Non-fatal on IO errors.
"""

import json
import os
import sys

"""Public API of this module."""
__all__ = ()

"""User home directory from the environment, if set."""
HOME = os.environ.get("HOME", "")
if not HOME:
    print("pi-trust: warning: HOME not set", file=sys.stderr)
    sys.exit(0)

# Locate trust-paths.json relative to this script.
"""Directory containing this script."""
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
"""Shared trust path list beside this script."""
TRUST_PATHS_FILE = os.path.join(SCRIPT_DIR, "trust-paths.json")

if not os.path.isfile(TRUST_PATHS_FILE):
    print("pi-trust: warning:", TRUST_PATHS_FILE, "not found", file=sys.stderr)
    sys.exit(0)

with open(TRUST_PATHS_FILE, encoding="utf-8") as f:
    """Parsed trust path configuration."""
    config = json.load(f)

"""Canonical directories to add to the pi trust database."""
paths_to_trust = []
for raw in config.get("paths", []):
    """Trust path with the home shorthand expanded."""
    expanded = os.path.expanduser(raw)
    # Canonicalize via realpath to match pi's canonicalizePath (realpathSync).
    try:
        """Canonical path resolved through symlinks."""
        canonical = os.path.realpath(expanded)
    except OSError:
        """Fallback path when realpath fails."""
        canonical = expanded
    if os.path.isdir(canonical):
        paths_to_trust.append(canonical)
    else:
        print("pi-trust: skipping", canonical, "(not a directory)", file=sys.stderr)

if not paths_to_trust:
    sys.exit(0)

# Trust file location.
"""Directory holding the pi trust database."""
trust_dir = os.path.join(HOME, ".pi", "agent")
"""Path to the pi trust database file."""
trust_path = os.path.join(trust_dir, "trust.json")

# Read existing trust data (create if absent).
"""Existing trust entries loaded from disk."""
trust_data = {}
if os.path.isfile(trust_path):
    try:
        with open(trust_path, encoding="utf-8") as f:
            """Trust entries read from the database."""
            trust_data = json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        print("pi-trust: warning: could not read", trust_path, "-", e, file=sys.stderr)
        """Empty trust data when reading fails."""
        trust_data = {}

# Add entries.
"""Whether any trust entry was added."""
added = False
for path in paths_to_trust:
    if trust_data.get(path) is not True:
        trust_data[path] = True
        """Mark that at least one entry was added."""
        added = True

if not added:
    sys.exit(0)

# Write back sorted JSON with 2-space indent and trailing newline.
try:
    os.makedirs(trust_dir, exist_ok=True)
    """Trust data sorted by path for deterministic output."""
    sorted_data = {
        k: v for k, v in sorted(trust_data.items()) if v is True or v is False
    }
    with open(trust_path, "w", encoding="utf-8") as f:
        json.dump(sorted_data, f, indent=2)
        f.write("\n")
    print(
        "pi-trust: trusted",
        len(paths_to_trust),
        "path(s) in",
        trust_path,
        file=sys.stderr,
    )
except OSError as e:
    print("pi-trust: warning:", trust_path, "-", e, file=sys.stderr)
