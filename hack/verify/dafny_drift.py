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

A Python symbol is `f`, `CONST`, `Class.method` or `Class.CONST`. A Go symbol
is a top-level `f`, `Type.method` (the receiver's type without `*`), or a
constant, variable or type, alone or in a `const (`, `var (` or `type (`
group. Go files are read as gofmt leaves them: a top-level declaration starts
in column 0 and its closing brace or parenthesis is alone in column 0.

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
import re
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


def _digest(lines: list[str]) -> str:
    kept = [line.rstrip() for line in lines]
    return hashlib.sha256("\n".join(line for line in kept if line).encode()).hexdigest()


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
        kept.append(line)
    return _digest(kept)


_GO_FUNC = re.compile(r"^func (?:\((?:\w+ )?\*?(\w+)(?:\[[^\]]*\])?\) )?(\w+)")
_GO_DECL = re.compile(r"^(?:const|var|type) (\w+)")
_GO_GROUP = re.compile(r"^(?:const|var|type) \($")
_GO_MEMBER = re.compile(r"^\t(\w+)")


def go_symbols(source: str) -> dict[str, tuple[int, int]]:
    """The 0-based first and last line of each top-level Go declaration."""
    lines = source.splitlines()
    found: dict[str, tuple[int, int]] = {}

    def block_end(i: int) -> int:
        # A declaration that opens a block on its first line ends at the
        # closer that gofmt puts alone in column 0.
        line = lines[i].rstrip()
        if not line.endswith(("{", "(")):
            return i
        closer = "}" if line.endswith("{") else ")"
        j = i + 1
        while j < len(lines) and not lines[j].startswith(closer):
            j += 1
        return min(j, len(lines) - 1)

    i = 0
    while i < len(lines):
        line = lines[i]
        if m := _GO_FUNC.match(line):
            end = block_end(i)
            found[f"{m.group(1)}.{m.group(2)}" if m.group(1) else m.group(2)] = (i, end)
            i = end + 1
        elif _GO_GROUP.match(line):
            end = block_end(i)
            j = i + 1
            while j < end:
                m = _GO_MEMBER.match(lines[j])
                k = j + 1
                if m:
                    # A member runs to the next line at one tab that starts a
                    # name, a comment or nothing.
                    while k < end and (lines[k].startswith("\t\t") or lines[k][:2] in ("\t}", "\t)")):
                        k += 1
                    found[m.group(1)] = (j, k - 1)
                j = k
            i = end + 1
        elif m := _GO_DECL.match(line):
            end = block_end(i)
            found[m.group(1)] = (i, end)
            i = end + 1
        else:
            i += 1
    return found


def _strip_go_comments(text: str) -> str:
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        c = text[i]
        if c in "\"'`":
            j = i + 1
            while j < n and text[j] != c:
                j += 2 if text[j] == "\\" and c != "`" else 1
            out.append(text[i : j + 1])
            i = j + 1
        elif text.startswith("//", i):
            while i < n and text[i] != "\n":
                i += 1
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end < 0 else end + 2
        else:
            out.append(c)
            i += 1
    return "".join(out)


def go_fingerprint(source: str, qualname: str) -> str | None:
    """SHA-256 of a Go declaration's lines without comments and blank lines."""
    span = go_symbols(source).get(qualname)
    if span is None:
        return None
    text = "\n".join(source.splitlines()[span[0] : span[1] + 1])
    return _digest(_strip_go_comments(text).splitlines())


def symbol_fingerprint(rel: str, source: str, qualname: str) -> str | None:
    """The fingerprint of `qualname` in the file `rel`, None when it is not there."""
    if rel.endswith(".go"):
        return go_fingerprint(source, qualname)
    node = find_symbol(ast.parse(source, filename=rel), qualname)
    return None if node is None else fingerprint(source, node)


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
        if path.suffix not in (".py", ".go"):
            problems.append(f"{rel}: only .py and .go files can be listed")
            continue
        source = path.read_text()
        for qualname, entry in symbols.items():
            models = entry.get("models") or []
            if not models:
                problems.append(f"{rel}: {qualname} names no model")
            for model in models:
                used_models.add(model)
                if not (model_dir / model).is_file():
                    problems.append(f"{rel}: {qualname} names {model}, which does not exist")
            digest = symbol_fingerprint(rel, source, qualname)
            if digest is None:
                problems.append(
                    f"{rel}: {qualname} not found (renamed or removed); modelled by {', '.join(models)}"
                )
                continue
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
