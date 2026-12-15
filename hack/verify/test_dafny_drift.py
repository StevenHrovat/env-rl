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

"""Tests of hack/verify/dafny_drift.py. Standard library only, so the Go CI
job runs it without the Python test environment:

    python3 hack/verify/test_dafny_drift.py
"""

from __future__ import annotations

import ast
import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dafny_drift

SOURCE = '''\
LIMIT = 3


def plain(x):
    """Docstring."""
    return x + LIMIT


class Driver:
    SIZE: int = 4

    @staticmethod
    def step(a):
        # a comment
        if a:
            return 1

        return 2

    async def wait(self):
        return self.SIZE
'''


GO_SOURCE = """\
package env

import "fmt"

const (
\t// attempts is the budget.
\tattempts = 11
\twindow   = 4 * time.Minute
\tlong     = "a" +
\t\t"b"
)

const single = 3

var errEnded = errors.New("env: ended // not a comment")

type output struct {
\tstdout bytes.Buffer
}

// follow reads the output.
func (p *Process) follow(ctx context.Context) error {
\t// a comment
\tfor {
\t\tif err := p.step(); err != nil { /* inline */
\t\t\treturn fmt.Errorf("%w // text", err)
\t\t}

\t}
}

func (c outputCursor) flush() error { return nil }

func addOffset(off int64, n int) int64 {
\treturn off + int64(n)
}

func generic[T any](v T) T {
\treturn v
}
"""


def go_digest(source: str, qualname: str) -> str:
    got = dafny_drift.go_fingerprint(source, qualname)
    assert got is not None, qualname
    return got


def digest(source: str, qualname: str) -> str:
    node = dafny_drift.find_symbol(ast.parse(source), qualname)
    assert node is not None, qualname
    return dafny_drift.fingerprint(source, node)


class Fingerprint(unittest.TestCase):
    def test_finds_each_kind_of_symbol(self):
        tree = ast.parse(SOURCE)
        for name in ("LIMIT", "plain", "Driver", "Driver.SIZE", "Driver.step", "Driver.wait"):
            self.assertIsNotNone(dafny_drift.find_symbol(tree, name), name)
        for name in ("missing", "Driver.missing", "plain.x", "step"):
            self.assertIsNone(dafny_drift.find_symbol(tree, name), name)

    def test_comments_docstring_and_blank_lines_keep_it(self):
        edited = (
            SOURCE.replace('"""Docstring."""', '"""Other text.\n\n    More.\n    """')
            .replace("# a comment", "# another comment")
            .replace("            return 1\n\n", "            return 1  # why\n\n\n")
            .replace("LIMIT = 3", "LIMIT = 3  # the limit")
        )
        self.assertNotEqual(edited, SOURCE)
        for name in ("LIMIT", "plain", "Driver.step", "Driver"):
            self.assertEqual(digest(edited, name), digest(SOURCE, name), name)

    def test_a_move_in_the_file_keeps_it(self):
        moved = "import os\n\n\n" + SOURCE
        self.assertEqual(digest(moved, "Driver.step"), digest(SOURCE, "Driver.step"))

    def test_code_changes_change_it(self):
        for old, new, name in (
            ("return x + LIMIT", "return x - LIMIT", "plain"),
            ("LIMIT = 3", "LIMIT = 4", "LIMIT"),
            ("SIZE: int = 4", "SIZE: int = 5", "Driver.SIZE"),
            ("@staticmethod", "@classmethod", "Driver.step"),
            ("return 2", "return 3", "Driver.step"),
            ("def plain(x):", "def plain(x, y=0):", "plain"),
        ):
            edited = SOURCE.replace(old, new)
            self.assertNotEqual(digest(edited, name), digest(SOURCE, name), new)

    def test_a_change_touches_only_its_symbol(self):
        edited = SOURCE.replace("return 2", "return 3")
        self.assertEqual(digest(edited, "plain"), digest(SOURCE, "plain"))
        self.assertEqual(digest(edited, "Driver.wait"), digest(SOURCE, "Driver.wait"))

    def test_a_hash_in_a_string_is_not_a_comment(self):
        a = 'def f():\n    return "# one"\n'
        b = 'def f():\n    return "# two"\n'
        self.assertNotEqual(digest(a, "f"), digest(b, "f"))


class GoFingerprint(unittest.TestCase):
    NAMES = (
        "attempts",
        "window",
        "long",
        "single",
        "errEnded",
        "output",
        "Process.follow",
        "outputCursor.flush",
        "addOffset",
        "generic",
    )

    def test_finds_each_kind_of_declaration(self):
        self.assertEqual(tuple(dafny_drift.go_symbols(GO_SOURCE)), self.NAMES)
        for name in ("follow", "Process.step", "missing", "fmt"):
            self.assertIsNone(dafny_drift.go_fingerprint(GO_SOURCE, name), name)

    def test_spans(self):
        lines = GO_SOURCE.splitlines()
        spans = dafny_drift.go_symbols(GO_SOURCE)
        text = {name: lines[a : b + 1] for name, (a, b) in spans.items()}
        self.assertEqual(text["attempts"], ["\tattempts = 11"])
        self.assertEqual(text["long"], ['\tlong     = "a" +', '\t\t"b"'])
        self.assertEqual(text["output"][-1], "}")
        self.assertEqual(text["Process.follow"][0][:25], "func (p *Process) follow(")
        self.assertEqual(text["Process.follow"][-1], "}")
        self.assertEqual(text["outputCursor.flush"], ["func (c outputCursor) flush() error { return nil }"])

    def test_comments_and_blank_lines_keep_it(self):
        edited = (
            GO_SOURCE.replace("// a comment", "// another comment\n\t// and a line")
            .replace("/* inline */", "/* other */")
            .replace("\t\t}\n\n\t}", "\t\t}\n\t}")
            .replace("// follow reads the output.", "// follow follows.")
            .replace("\tattempts = 11", "\tattempts = 11 // eleven")
        )
        self.assertNotEqual(edited, GO_SOURCE)
        for name in self.NAMES:
            self.assertEqual(go_digest(edited, name), go_digest(GO_SOURCE, name), name)

    def test_code_changes_change_it(self):
        for old, new, name in (
            ("attempts = 11", "attempts = 12", "attempts"),
            ('"b"', '"c"', "long"),
            ("single = 3", "single = 4", "single"),
            ("// not a comment", "// still not a comment", "errEnded"),
            ("%w // text", "%w // other", "Process.follow"),
            ("p.step()", "p.next()", "Process.follow"),
            ("return nil }", "return io.EOF }", "outputCursor.flush"),
            ("off + int64(n)", "off - int64(n)", "addOffset"),
            ("stdout bytes.Buffer", "stdout, stderr bytes.Buffer", "output"),
        ):
            edited = GO_SOURCE.replace(old, new)
            self.assertNotEqual(go_digest(edited, name), go_digest(GO_SOURCE, name), new)
            for other in self.NAMES:
                if other != name:
                    self.assertEqual(go_digest(edited, other), go_digest(GO_SOURCE, other), (new, other))


class Check(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.models = self.root / "docs" / "plans" / "telemetry" / "verify"
        self.models.mkdir(parents=True)
        (self.models / "a.dfy").write_text("module A {}\n")
        (self.models / "b.dfy").write_text("module B {}\n")
        self.code = self.root / "pkg" / "code.py"
        self.code.parent.mkdir()
        self.code.write_text(SOURCE)
        self.manifest = self.root / dafny_drift.MANIFEST
        self.write_manifest(
            {
                "Driver.step": {"models": ["a.dfy", "b.dfy"]},
                "LIMIT": {"models": ["a.dfy"]},
            }
        )
        self.assertEqual(self.run_main("--update"), (0, "Recorded 2 modelled symbols in modelled-code.json.\n", ""))

    def write_manifest(self, symbols: dict) -> None:
        self.manifest.write_text(json.dumps({"files": {"pkg/code.py": symbols}}))

    def symbols(self) -> dict:
        return json.loads(self.manifest.read_text())["files"]["pkg/code.py"]

    def run_main(self, *args: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = dafny_drift.main(["--root", str(self.root), *args])
        return rc, out.getvalue(), err.getvalue()

    def test_unchanged_code_passes(self):
        self.assertEqual(self.run_main(), (0, "Checked 2 modelled symbols in modelled-code.json.\n", ""))

    def test_changed_symbol_fails_and_names_its_models(self):
        self.code.write_text(SOURCE.replace("return 2", "return 3"))
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("pkg/code.py: Driver.step changed; modelled by a.dfy, b.dfy", err)
        self.assertNotIn("LIMIT", err)
        self.assertIn("hack/verify/dafny_drift.py --update", err)

    def test_update_records_the_change(self):
        before = self.symbols()
        self.code.write_text(SOURCE.replace("return 2", "return 3"))
        self.assertEqual(self.run_main("--update")[0], 0)
        after = self.symbols()
        self.assertNotEqual(after["Driver.step"]["sha256"], before["Driver.step"]["sha256"])
        self.assertEqual(after["LIMIT"], before["LIMIT"])
        self.assertEqual(self.run_main()[0], 0)

    def test_unchanged_code_passes_after_a_comment_edit(self):
        self.code.write_text(SOURCE.replace("# a comment", "# reworded"))
        self.assertEqual(self.run_main()[0], 0)

    def test_removed_symbol_fails_also_with_update(self):
        self.code.write_text(SOURCE.replace("def step(a):", "def step2(a):"))
        for args in ((), ("--update",)):
            rc, _, err = self.run_main(*args)
            self.assertEqual(rc, 1, args)
            self.assertIn("Driver.step not found (renamed or removed); modelled by a.dfy, b.dfy", err)

    def test_go_file(self):
        (self.root / "pkg" / "code.go").write_text(GO_SOURCE)
        manifest = json.loads(self.manifest.read_text())
        manifest["files"]["pkg/code.go"] = {
            "Process.follow": {"models": ["a.dfy"]},
            "attempts": {"models": ["b.dfy"]},
        }
        self.manifest.write_text(json.dumps(manifest))
        self.assertEqual(self.run_main()[0], 1)
        self.assertEqual(self.run_main("--update")[0], 0)
        self.assertEqual(self.run_main(), (0, "Checked 4 modelled symbols in modelled-code.json.\n", ""))
        (self.root / "pkg" / "code.go").write_text(GO_SOURCE.replace("p.step()", "p.next()"))
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("pkg/code.go: Process.follow changed; modelled by a.dfy", err)
        self.assertNotIn("attempts", err)
        (self.root / "pkg" / "code.go").write_text(GO_SOURCE.replace("follow(", "follow2("))
        self.assertIn("Process.follow not found", self.run_main()[2])

    def test_other_file_types_fail(self):
        (self.root / "pkg" / "code.rs").write_text("fn main() {}\n")
        manifest = json.loads(self.manifest.read_text())
        manifest["files"]["pkg/code.rs"] = {"main": {"models": ["a.dfy"]}}
        self.manifest.write_text(json.dumps(manifest))
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("pkg/code.rs: only .py and .go files can be listed", err)

    def test_missing_file_fails(self):
        self.code.unlink()
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("pkg/code.py: listed in modelled-code.json, does not exist", err)

    def test_entry_without_fingerprint_fails(self):
        symbols = self.symbols()
        del symbols["LIMIT"]["sha256"]
        self.write_manifest(symbols)
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("pkg/code.py: LIMIT changed", err)

    def test_unknown_or_missing_model_fails(self):
        symbols = self.symbols()
        symbols["LIMIT"]["models"] = ["gone.dfy"]
        symbols["plain"] = {"models": []}
        self.write_manifest(symbols)
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("pkg/code.py: LIMIT names gone.dfy, which does not exist", err)
        self.assertIn("pkg/code.py: plain names no model", err)

    def test_model_with_no_entry_fails(self):
        (self.models / "c.dfy").write_text("module C {}\n")
        rc, _, err = self.run_main()
        self.assertEqual(rc, 1)
        self.assertIn("c.dfy: no entry of modelled-code.json names it", err)


class Repository(unittest.TestCase):
    def test_manifest_lists_each_model_file(self):
        manifest = json.loads((dafny_drift.REPO_ROOT / dafny_drift.MANIFEST).read_text())
        named = {m for symbols in manifest["files"].values() for e in symbols.values() for m in e["models"]}
        on_disk = {p.name for p in (dafny_drift.REPO_ROOT / dafny_drift.MANIFEST).parent.glob("*.dfy")}
        self.assertEqual(named, on_disk)


if __name__ == "__main__":
    unittest.main()
