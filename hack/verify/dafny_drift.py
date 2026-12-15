#!/usr/bin/env python3
# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""Fail when code that a Dafny model describes changes without a new look at the model.

The models in docs/plans/telemetry/verify/ are written by hand from the code.
Dafny cannot see the code, so a change there can make a model stale while
`dafny verify` still passes. modelled-code.json in that directory lists the
code each model describes: per source file, the functions, methods and
constants, the models that describe each one, and a fingerprint of its source.
This script fails when:

  1. a listed symbol has a fingerprint other than the recorded one;
  2. a listed file or symbol no longer exists;
  3. an entry names a model that does not exist, or names none;
  4. a .dfy file in the directory is named by no entry.

On 1, read the named models against the new code and change a model when the
behavior it describes changed. Then run this script with --update and commit
the manifest with the code change. The diff of the manifest shows a reviewer
that modelled code changed.

The fingerprint is the SHA-256 of the symbol's source lines with comments,
the docstring, blank lines and trailing whitespace removed. A change of only
those keeps it. A change of layout (a wrapped line) does not.

Standard library only, and no Dafny: the Go CI job runs it
(`make verify-dafny-drift`).

Usage: hack/verify/dafny_drift.py [--update] [--root DIR] [--manifest FILE]
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import io
import json
import sys
import tokenize
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
MANIFEST = Path("docs/plans/telemetry/verify/modelled-code.json")

_DEFS = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)


def _assigned_names(node: ast.stmt) -> list[str]:
    if isinstance(node, ast.Assign):
        return [t.id for t in node.targets if isinstance(t, ast.Name)]
    if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
        return [node.target.id]
    return []


def find_symbol(tree: ast.Module, qualname: str) -> ast.stmt | None:
    """The definition `qualname` names: `f`, `CONST`, `Class.method` or `Class.CONST`."""
    body: list[ast.stmt] = tree.body
    found: ast.stmt | None = None
    for part in qualname.split("."):
        found = None
        for node in body:
            if (isinstance(node, _DEFS) and node.name == part) or part in _assigned_names(node):
                found = node  # the last definition wins, as at run time
        if found is None:
            return None
        body = found.body if isinstance(found, ast.ClassDef) else []
    return found


def fingerprint(source: str, node: ast.stmt) -> str:
    """SHA-256 of the node's lines without comments, docstring and blank lines."""
    first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])])
    last = node.end_lineno or node.lineno
    skip: set[int] = set()
    if isinstance(node, _DEFS) and ast.get_docstring(node, clean=False) is not None:
        doc = node.body[0]
        skip.update(range(doc.lineno, (doc.end_lineno or doc.lineno) + 1))
    comments: dict[int, int] = {}
    for tok in tokenize.generate_tokens(io.StringIO(source).readline):
        if tok.type == tokenize.COMMENT:
            comments[tok.start[0]] = tok.start[1]
    kept: list[str] = []
    lines = source.splitlines()
    for no in range(first, last + 1):
        if no in skip:
            continue
        line = lines[no - 1]
        if no in comments:
            line = line[: comments[no]]
        line = line.rstrip()
        if line:
            kept.append(line)
    return hashlib.sha256("\n".join(kept).encode()).hexdigest()


def check(root: Path, manifest_path: Path, update: bool) -> list[str]:
    """Problems found. With `update`, write the current fingerprints first."""
    manifest = json.loads(manifest_path.read_text())
    model_dir = manifest_path.parent
    problems: list[str] = []
    changed: list[str] = []
    used_models: set[str] = set()

    for rel, symbols in manifest["files"].items():
        path = root / rel
        if not path.is_file():
            problems.append(f"{rel}: listed in {manifest_path.name}, does not exist")
            continue
        source = path.read_text()
        tree = ast.parse(source, filename=rel)
        for qualname, entry in symbols.items():
            models = entry.get("models") or []
            if not models:
                problems.append(f"{rel}: {qualname} names no model")
            for model in models:
                used_models.add(model)
                if not (model_dir / model).is_file():
                    problems.append(f"{rel}: {qualname} names {model}, which does not exist")
            node = find_symbol(tree, qualname)
            if node is None:
                problems.append(
                    f"{rel}: {qualname} not found (renamed or removed); modelled by {', '.join(models)}"
                )
                continue
            digest = fingerprint(source, node)
            if update:
                entry["sha256"] = digest
            elif entry.get("sha256") != digest:
                changed.append(f"{rel}: {qualname} changed; modelled by {', '.join(models)}")

    for model in sorted(p.name for p in model_dir.glob("*.dfy")):
        if model not in used_models:
            problems.append(f"{model}: no entry of {manifest_path.name} names it")

    if update:
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return changed + problems


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--update", action="store_true", help="record the current fingerprints")
    parser.add_argument("--root", type=Path, default=REPO_ROOT, help="repository root")
    parser.add_argument("--manifest", type=Path, help=f"manifest (default: <root>/{MANIFEST})")
    args = parser.parse_args(argv)

    manifest_path = args.manifest or args.root / MANIFEST
    problems = check(args.root, manifest_path, args.update)
    if problems:
        print(f"Modelled code does not match {manifest_path.name}:", file=sys.stderr)
        for p in problems:
            print(f"  - {p}", file=sys.stderr)
        print(
            "\nRead each named Dafny model against the new code. Change the model when the\n"
            "behavior it describes changed (docs/plans/telemetry/verify/README.md). Then run\n"
            "  hack/verify/dafny_drift.py --update\n"
            "and commit the manifest with the code change.",
            file=sys.stderr,
        )
        return 1
    count = sum(len(s) for s in json.loads(manifest_path.read_text())["files"].values())
    verb = "Recorded" if args.update else "Checked"
    print(f"{verb} {count} modelled symbols in {manifest_path.name}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
