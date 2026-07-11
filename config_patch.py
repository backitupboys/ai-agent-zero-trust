#!/usr/bin/env python3
"""
config_patch.py
----------------------------------------------------------------
Safely repair a specific key inside an agent's JSON config without
hand-editing a live file at 1 a.m.

Design principles (learned the hard way):
  * Never edit in place — write to a temp file, validate, atomic rename.
  * Never print the secret to stdout or logs.
  * Read the known-good value from a root-owned reference file the
    agent's own user cannot write to (zero trust for the agent).
  * Keep a timestamped forensic copy of the pre-patch state.

Sanitized reference implementation: adapt paths and key names to
your stack, and read every line before running.

Usage:
  sudo ./config_patch.py \
      --config /opt/agent/config/agent.json \
      --key-path api.credentials.api_key \
      --reference /etc/keyguard/reference.key
"""

import argparse
import json
import os
import shutil
import sys
import tempfile
from datetime import datetime

FORENSICS_DIR = "/var/log/keyguard"


def set_nested(cfg: dict, dotted_path: str, value: str) -> None:
    """Walk a dotted path like 'api.credentials.api_key' and set the leaf."""
    keys = dotted_path.split(".")
    node = cfg
    for k in keys[:-1]:
        if not isinstance(node.get(k), dict):
            node[k] = {}
        node = node[k]
    node[keys[-1]] = value


def get_nested(cfg: dict, dotted_path: str):
    node = cfg
    for k in dotted_path.split("."):
        if not isinstance(node, dict) or k not in node:
            return None
        node = node[k]
    return node


def main() -> int:
    ap = argparse.ArgumentParser(description="Atomically repair a key in a JSON config.")
    ap.add_argument("--config", required=True, help="Path to the agent's JSON config")
    ap.add_argument("--key-path", required=True, help="Dotted path to the key, e.g. api.credentials.api_key")
    ap.add_argument("--reference", required=True, help="Root-owned file containing the known-good value")
    ap.add_argument("--dry-run", action="store_true", help="Report drift but change nothing")
    args = ap.parse_args()

    # --- read known-good value (never echo it) ---
    try:
        with open(args.reference, "r", encoding="utf-8") as f:
            good_value = f.read().strip()
    except OSError as e:
        print(f"ERROR: cannot read reference file: {e}", file=sys.stderr)
        return 1
    if not good_value:
        print("ERROR: reference file is empty", file=sys.stderr)
        return 1

    # --- load current config ---
    try:
        with open(args.config, "r", encoding="utf-8") as f:
            cfg = json.load(f)
    except (OSError, json.JSONDecodeError) as e:
        print(f"ERROR: cannot parse config: {e}", file=sys.stderr)
        return 1

    current = get_nested(cfg, args.key_path)
    if current == good_value:
        print("OK: config matches reference; nothing to do.")
        return 0

    print(f"DRIFT: {args.key_path} does not match reference value.")
    if args.dry_run:
        print("Dry run — no changes made.")
        return 2

    # --- forensic snapshot of the drifted state ---
    os.makedirs(FORENSICS_DIR, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    backup = os.path.join(FORENSICS_DIR, f"{stamp}.{os.path.basename(args.config)}.bak")
    shutil.copy2(args.config, backup)
    print(f"Forensic copy saved: {backup}")

    # --- patch and write atomically ---
    set_nested(cfg, args.key_path, good_value)

    cfg_dir = os.path.dirname(os.path.abspath(args.config))
    fd, tmp_path = tempfile.mkstemp(dir=cfg_dir, prefix=".patch-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as tmp:
            json.dump(cfg, tmp, indent=2)
            tmp.write("\n")
        # preserve ownership/permissions of the original
        st = os.stat(args.config)
        os.chown(tmp_path, st.st_uid, st.st_gid)
        os.chmod(tmp_path, st.st_mode)
        os.replace(tmp_path, args.config)  # atomic on POSIX
    except OSError as e:
        os.unlink(tmp_path)
        print(f"ERROR: failed to write patched config: {e}", file=sys.stderr)
        return 1

    print(f"RESTORED: {args.key_path} in {args.config}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
