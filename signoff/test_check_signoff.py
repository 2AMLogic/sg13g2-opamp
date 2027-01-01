#!/usr/bin/env python3
"""Negative controls for check_signoff.py and sync_integrator.py (stdlib, offline).

  python3 -m unittest discover -s signoff -p 'test_check_signoff.py' -v

A small fixture tree (manifest, pinned inputs, evidence artifacts, a report
and an integrator view) is built in a temp dir and passes with zero failures.
Each control then applies exactly one mutation and asserts a specific
diagnostic substring. The checkers' path globals are patched to the fixture;
the real checkout is never modified. No klt, no ngspice, no network, and the
`generate.py --check` subprocess is never run (no fixture cites item 8).
"""

from __future__ import annotations

import contextlib
import copy
import io
import json
import shlex
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import check_signoff as ck  # noqa: E402
import sync_integrator as si  # noqa: E402

REPORT_NAME = "20260101-000000-abcdef1.signoff.json"
N_ITEMS = ck.MAX_ITEM_ID
ITEM_11_PARTS = ("art/erc.txt", "art/lvs.txt")


def _dump(path: Path, doc) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")


class FixtureCase(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()

        for name, text in (("a", "alpha"), ("erc", "e"), ("lvs", "l")):
            (self.root / "art").mkdir(exist_ok=True)
            (self.root / "art" / f"{name}.txt").write_text(text)
        for name in ("e1", "e11b"):
            _dump(self.root / "signoff" / "evidence" / f"{name}.json", {"n": name})
        # The ERC envelope names its supply spec and records that spec's hash.
        self.spec_path = self.root / "art" / "supply_spec.json"
        _dump(self.spec_path, {"supplies": ["vdd", "vss"]})
        self.erc_env = self.root / "signoff" / "evidence" / "e11a.json"
        self.write_erc_envelope()

        def entry(env: str, artifact: str) -> dict:
            return {
                "file": f"signoff/evidence/{env}.json",
                "kind": "erc" if env == "e11a" else "sim",
                "content_hash": ck.sha256_file(self.root / artifact),
            }

        # LVS reference fixture: request + reference + an envelope recording
        # the reference hash, cited as the LVS part of item 11 (and item 4 in
        # the dedicated controls).
        (self.root / "lay").mkdir(exist_ok=True)
        (self.root / "lay" / "ref.spice").write_text("* ref\n")
        _dump(self.root / "lay" / "lvs_request.json",
              {"reference": {"netlist": "ref.spice"}})
        self.lvs_env = {
            "reference": "ref.spice",
            "environment": {"reference_sha256": ck.sha256_file(
                self.root / "lay" / "ref.spice").removeprefix("sha256:")},
        }
        _dump(self.root / "signoff" / "evidence" / "e11b.json", self.lvs_env)

        self.manifest = {
            "block": "fixture",
            "kind": "analog",
            "evidence": {
                "1": entry("e1", "art/a.txt"),
                "11": [entry("e11a", ITEM_11_PARTS[0]),
                       {**entry("e11b", ITEM_11_PARTS[1]), "kind": "lvs"}],
            },
        }
        self.pins = {"inputs": {"1": "art/a.txt", "11": list(ITEM_11_PARTS)}}
        ev = self.manifest["evidence"]
        items = []
        for i in range(1, N_ITEMS + 1):
            row = {"tier": "T1", "id": i, "status": "no_evidence"}
            if i == 1:
                row.update(status="met", citation=dict(ev["1"]))
            if i == 11:
                parts = [dict(p) for p in reversed(ev["11"])]  # order is klt's
                row.update(status="met", citation={**parts[0], "parts": parts})
            items.append(row)
        self.report = {
            "block": "fixture",
            "kind": "analog",
            "tier": None,
            "t1_item_count": N_ITEMS,
            "t1_met_count": 2,
            "items": items,
        }
        self.reports_dir = self.root / "signoff" / "reports"

        # Integrator view, derived from the fixture report so it starts fresh.
        for rel_path in ("schematic.sch", "symbol.sym", "sizing.md", "net.spice",
                         si.GDS_PATH):
            p = self.root / rel_path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text("x")
        self.integrator_doc = None  # built lazily after report is written

        patches = [
            mock.patch.object(ck, "REPO_ROOT", self.root),
            mock.patch.object(ck, "MANIFEST", self.root / "signoff" / "block-manifest.json"),
            mock.patch.object(ck, "PINNED_INPUTS", self.root / "signoff" / "pinned-inputs.json"),
            mock.patch.object(ck, "REPORTS_DIR", self.reports_dir),
            mock.patch.object(ck, "LVS_REQUEST", self.root / "lay" / "lvs_request.json"),
            mock.patch.object(si, "REPO_ROOT", self.root),
            mock.patch.object(si, "INTEGRATOR", self.root / "spec" / "integrator.json"),
            # si reads the reports dir through check_signoff.REPORTS_DIR (the
            # shared selector), so the ck patch above covers both modules.
            # Guard: no test may spawn generate.py or klt.
            mock.patch.object(ck.subprocess, "run", side_effect=AssertionError("subprocess")),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

    # -- helpers ---------------------------------------------------------
    def write_erc_envelope(self, **overrides) -> None:
        doc = {
            "spec": "art/supply_spec.json",
            "provenance": {"spec": {"content_hash": ck.sha256_file(self.spec_path)}},
        }
        doc.update(overrides)
        _dump(self.erc_env, doc)

    def write(self) -> None:
        _dump(self.root / "signoff" / "block-manifest.json", self.manifest)
        _dump(self.root / "signoff" / "pinned-inputs.json", self.pins)
        _dump(self.reports_dir / REPORT_NAME, self.report)

    def run_checks(self) -> list[str]:
        """Run the offline chain exactly as check_signoff.main does."""
        self.write()
        failures = ck.Failures()
        with contextlib.redirect_stdout(io.StringIO()):
            manifest = ck.load_json(ck.MANIFEST, failures, "manifest")
            evidence = ck.check_manifest(manifest, failures)
            ck.check_pins(evidence, failures)
            ck.check_erc_spec_binding(evidence, failures)
            ck.check_lvs_reference(evidence, failures)
            ck.check_characterization(evidence, failures)
            path = ck.latest_report(failures)
            if path is not None:
                doc = ck.load_json(path, failures, "report")
                ck.check_report(doc, manifest, evidence, failures)
        return failures.messages

    def assertFails(self, needle: str) -> None:
        messages = self.run_checks()
        self.assertTrue(
            any(needle in m for m in messages),
            f"no message containing {needle!r}; got {messages!r}",
        )

    def latest(self) -> list[str]:
        failures = ck.Failures()
        with contextlib.redirect_stdout(io.StringIO()):
            ck.latest_report(failures)
        return failures.messages

    def row(self, item_id: int) -> dict:
        return next(r for r in self.report["items"] if r["id"] == item_id)


class BaselineTest(FixtureCase):
    def test_baseline_has_zero_failures(self):
        self.assertEqual(self.run_checks(), [])


class LvsReferenceTest(FixtureCase):
    def edit_env(self, mutate) -> None:
        mutate(self.lvs_env)
        _dump(self.root / "signoff" / "evidence" / "e11b.json", self.lvs_env)

    def cite_item_4(self) -> None:
        self.manifest["evidence"]["4"] = {
            **self.manifest["evidence"]["11"][1], "file": "signoff/evidence/e4.json"}
        _dump(self.root / "signoff" / "evidence" / "e4.json", self.lvs_env)
        self.pins["inputs"]["4"] = ITEM_11_PARTS[1]

    def test_item_4_baseline(self):
        self.cite_item_4()
        self.assertEqual(self.run_checks(), [])

    def test_reference_bytes_changed_compound(self):
        (self.root / "lay" / "ref.spice").write_text("* edited\n")
        self.assertFails("ref.spice has changed since the LVS match")

    def test_reference_bytes_changed_item_4(self):
        self.cite_item_4()
        (self.root / "lay" / "ref.spice").write_text("* edited\n")
        self.assertFails("evidence['4'] was recorded")

    def test_missing_hash_compound(self):
        self.edit_env(lambda e: e["environment"].pop("reference_sha256"))
        self.assertFails("missing or malformed environment.reference_sha256")

    def test_malformed_hash_item_4(self):
        self.cite_item_4()
        self.edit_env(lambda e: e["environment"].update(reference_sha256="sha256:abc"))
        self.assertFails("missing or malformed environment.reference_sha256")

    def test_missing_reference_file(self):
        (self.root / "lay" / "ref.spice").unlink()
        self.assertFails("does not exist")

    def test_report_names_other_reference(self):
        self.edit_env(lambda e: e.update(reference="other.spice"))
        self.assertFails("records reference 'other.spice'")

    def test_lvs_part_first_in_list(self):
        self.manifest["evidence"]["11"].reverse()
        self.pins["inputs"]["11"].reverse()
        (self.root / "lay" / "ref.spice").write_text("* edited\n")
        self.assertFails("evidence['11[0]'] was recorded")


class ManifestTest(FixtureCase):
    def test_empty_block(self):
        self.manifest["block"] = "  "
        self.assertFails("`block` must be a non-empty string")

    def test_missing_block(self):
        del self.manifest["block"]
        self.assertFails("`block` must be a non-empty string")

    def test_invalid_block_kind(self):
        self.manifest["kind"] = "quantum"
        self.assertFails("`kind` must be one of")

    def test_unknown_evidence_key(self):
        self.manifest["evidence"]["12"] = copy.deepcopy(self.manifest["evidence"]["1"])
        self.assertFails("names no T1 item")

    def test_partition_key_on_non_mixed_signal_block(self):
        self.manifest["evidence"]["1.analog"] = copy.deepcopy(self.manifest["evidence"]["1"])
        self.assertFails("per-partition")

    def test_entry_without_content_hash(self):
        del self.manifest["evidence"]["1"]["content_hash"]
        self.assertFails("pins no `content_hash`")

    def test_cited_file_missing(self):
        (self.root / "signoff" / "evidence" / "e1.json").unlink()
        self.write()  # keep the unlink effective: write() does not recreate it
        self.assertFails("cites missing file signoff/evidence/e1.json")

    def test_list_on_non_compound_item(self):
        ev = self.manifest["evidence"]
        ev["1"] = [ev["1"]]
        self.assertFails("accept the compound")

    def test_item_5_accepts_a_list_of_sim_citations(self):
        # klayout-tools#2959: item 5 cites several `klt sim` envelopes. The
        # list needs no `erc` part (that binding is item 11's alone) and its
        # pins are re-hashed one per part like any compound citation.
        cite = {**self.manifest["evidence"]["1"], "kind": "sim", "rows": ["r"]}
        self.manifest["evidence"]["5"] = [cite]
        self.pins["inputs"]["5"] = ["art/a.txt"]
        self.assertEqual(self.run_checks(), [])

    def test_item_5_list_pin_changed(self):
        cite = {**self.manifest["evidence"]["1"], "kind": "sim", "rows": ["r"]}
        self.manifest["evidence"]["5"] = [cite]
        self.pins["inputs"]["5"] = ["art/a.txt"]
        (self.root / "art" / "a.txt").write_text("changed")
        self.assertFails("has changed since evidence['5[0]']")

    def test_empty_compound_list(self):
        self.manifest["evidence"]["11"] = []
        self.assertFails("is an empty list")

    def test_entry_neither_file_nor_command(self):
        del self.manifest["evidence"]["1"]["file"]
        self.assertFails("has neither a `file` nor a `command`")

    def test_entry_not_an_object(self):
        self.manifest["evidence"]["1"] = "signoff/evidence/e1.json"
        self.assertFails("must be an object pinning")


class PinsTest(FixtureCase):
    def test_artifact_bytes_changed(self):
        (self.root / "art" / "a.txt").write_text("changed")
        self.assertFails("has changed since evidence['1'] was pinned")

    def test_compound_part_artifact_changed(self):
        (self.root / "art" / "lvs.txt").write_text("changed")
        self.assertFails("has changed since evidence['11[1]'] was pinned")

    def test_inputs_entry_for_uncited_item(self):
        self.pins["inputs"]["5"] = "art/a.txt"
        self.assertFails("pins an artifact for an item the manifest does not cite")

    def test_cited_item_without_pinned_artifact(self):
        del self.pins["inputs"]["1"]
        self.assertFails("no artifact recorded for evidence['1']")

    def test_compound_pin_list_wrong_length(self):
        self.pins["inputs"]["11"] = [ITEM_11_PARTS[0]]
        self.assertFails("must be a list of 2 artifact path(s)")


class ErcSpecBindingTest(FixtureCase):
    def test_unchanged_spec_passes(self):
        self.assertEqual(self.run_checks(), [])

    def test_changed_supply_declaration(self):
        _dump(self.spec_path, {"supplies": ["vdd", "vss", "vdd2"]})
        self.assertFails("supply spec art/supply_spec.json has changed")
        self.assertFails("re-run the ERC check")

    def test_missing_spec_file(self):
        self.spec_path.unlink()
        self.assertFails("which is missing or unreadable")

    def test_missing_spec_field(self):
        self.write_erc_envelope(spec=None)
        self.assertFails("names no supply `spec` path")

    def test_missing_hash(self):
        self.write_erc_envelope(provenance={})
        self.assertFails("records no `provenance.spec.content_hash`")

    def test_malformed_hash(self):
        self.write_erc_envelope(provenance={"spec": {"content_hash": "sha256:xyz"}})
        self.assertFails("malformed `provenance.spec.content_hash`")

    def test_non_string_hash(self):
        self.write_erc_envelope(provenance={"spec": {"content_hash": 7}})
        self.assertFails("malformed `provenance.spec.content_hash`")

    def test_escaping_relative_path(self):
        outside = self.root.parent / "outside_spec.json"
        outside.write_text("{}")
        self.addCleanup(outside.unlink)
        self.write_erc_envelope(
            spec="../outside_spec.json",
            provenance={"spec": {"content_hash": ck.sha256_file(outside)}},
        )
        self.assertFails("outside the repository")

    def test_escaping_absolute_path(self):
        self.write_erc_envelope(spec=str(self.spec_path.parent.parent.parent / "x"))
        self.assertFails("outside the repository")

    def test_no_erc_part_in_compound_item(self):
        self.manifest["evidence"]["11"][0]["kind"] = "sim"
        self.assertFails("has no part of kind `erc`")


class ReportTest(FixtureCase):
    def test_item_count_wrong(self):
        self.report["t1_item_count"] = N_ITEMS + 1
        self.assertFails(f"t1_item_count {N_ITEMS + 1} != the {N_ITEMS} T1 rows rendered")

    def test_item_count_below_expected(self):
        self.report["items"] = [r for r in self.report["items"] if r["id"] != 7]
        self.report["t1_item_count"] = N_ITEMS - 1
        self.assertFails(f"only {N_ITEMS - 1} T1 items graded")

    def test_met_count_wrong_after_status_flip(self):
        self.row(1)["status"] = "unmet"
        self.assertFails("t1_met_count 2 != the 1 T1 rows actually rendered `met`")

    def test_met_row_citation_file_differs(self):
        self.row(1)["citation"]["file"] = "signoff/evidence/other.json"
        self.assertFails("item 1 cites 'signoff/evidence/other.json'")

    def test_met_row_citation_hash_differs(self):
        self.row(1)["citation"]["content_hash"] = "sha256:" + "0" * 64
        self.assertFails("item 1 citation hash")

    def test_met_row_without_manifest_citation(self):
        self.row(2)["status"] = "met"
        self.report["t1_met_count"] = 3
        self.assertFails("item 2 is `met` but the manifest cites nothing for it")

    def test_compound_cited_set_differs(self):
        self.row(11)["citation"]["parts"][0]["content_hash"] = "sha256:" + "1" * 64
        self.assertFails("item 11 is `met` on the cited set")

    def test_report_block_mismatch(self):
        self.report["block"] = "other"
        self.assertFails("report: block 'other' != manifest block 'fixture'")

    def test_report_kind_mismatch(self):
        self.report["kind"] = "digital"
        self.assertFails("report: kind 'digital' != manifest kind 'analog'")

    def test_empty_items(self):
        self.report["items"] = []
        self.assertFails("`items` is missing or empty")

    def test_manifest_cites_item_report_does_not_render(self):
        self.report["items"] = [r for r in self.report["items"] if r["id"] != 1]
        self.assertFails("manifest cites item 1, which the report does not render")


class LatestReportTest(FixtureCase):
    def test_no_report_directory(self):
        self.assertTrue(any("no report directory" in m for m in self.latest()))

    def test_no_reports(self):
        self.reports_dir.mkdir(parents=True)
        self.assertTrue(any("holds no *.signoff.json record" in m for m in self.latest()))

    def test_bad_record_id_name(self):
        self.reports_dir.mkdir(parents=True)
        (self.reports_dir / "notarecord.signoff.json").write_text("{}")
        self.assertTrue(
            any("notarecord.signoff.json does not use the" in m for m in self.latest())
        )

    def test_stray_record_refused_by_both_entry_points(self):
        # A non-conforming name that sorts after the real record id is exactly
        # the stray a selector without the record-id screen would publish as
        # the verdict of record. Both entry points must refuse it.
        self.write()
        (self.reports_dir / "zz-draft.signoff.json").write_text("{}")
        self.assertTrue(
            any("zz-draft.signoff.json does not use the" in m for m in self.latest())
        )
        with self.assertRaises(SystemExit) as cm:
            si.derive()
        self.assertIn("zz-draft.signoff.json", str(cm.exception))


class CharacterizationTest(FixtureCase):
    def test_other_item_cites_characterization_envelope(self):
        self.manifest["evidence"]["1"]["file"] = ck.CHARACTERIZATION_ENVELOPE
        self.assertFails("it is item 8 evidence only")


class IntegratorTest(FixtureCase):
    def build_integrator(self) -> dict:
        self.write()
        derived = si.derive()
        doc = {
            "artifacts": {
                "schematic": "schematic.sch",
                "symbol": "symbol.sym",
                "sizing_derivation": "sizing.md",
                "netlist": "net.spice",
                "gds": derived["gds"],
                "gds_note": derived["gds_note"],
            },
            "maturity": {
                k: derived[k]
                for k in ("tier", "t1_items_total", "t1_items_met", "statement",
                          "source_record")
            },
            "provenance": {"signoff_record": derived["signoff_record"]},
        }
        self.integrator_doc = doc
        return doc

    def check(self, doc: dict) -> list[str]:
        _dump(si.INTEGRATOR, doc)
        return si.check()

    def test_baseline_clean(self):
        self.assertEqual(self.check(self.build_integrator()), [])

    def test_stale_met_count(self):
        doc = self.build_integrator()
        doc["maturity"]["t1_items_met"] += 1
        problems = self.check(doc)
        self.assertTrue(any(p.startswith("stale t1_items_met:") for p in problems), problems)

    def test_stale_source_record(self):
        doc = self.build_integrator()
        doc["maturity"]["source_record"] = "signoff/reports/19990101-000000-0000000.signoff.json"
        problems = self.check(doc)
        self.assertTrue(any(p.startswith("stale source_record:") for p in problems), problems)

    def test_missing_artifact_path(self):
        doc = self.build_integrator()
        (self.root / "net.spice").unlink()
        problems = self.check(doc)
        self.assertTrue(
            any("artifacts.netlist 'net.spice' does not resolve" in p for p in problems),
            problems,
        )


class KltCommandTest(unittest.TestCase):
    """Command selection for the local re-grade; offline, nothing is executed."""

    PIN = "a" * 40

    def select(self, *, binaries=(), override=None, pin=PIN):
        env = {} if override is None else {"KLT_SIGNOFF_CMD": override}
        with (
            mock.patch.dict(ck.os.environ, env, clear=False),
            mock.patch.object(ck, "klt_pin", return_value=pin),
            mock.patch.object(
                ck, "_which", side_effect=lambda b: f"/bin/{b}" if b in binaries else None
            ),
        ):
            if override is None:
                ck.os.environ.pop("KLT_SIGNOFF_CMD", None)
            return ck.klt_command()

    def pinned(self):
        return [
            "uvx",
            "--from",
            f"git+https://github.com/2AMLogic/klayout-tools@{self.PIN}",
            "klt",
        ]

    def test_both_present_uses_pin(self):
        self.assertEqual(self.select(binaries=("uvx", "klt")), self.pinned())

    def test_uvx_only_uses_pin(self):
        self.assertEqual(self.select(binaries=("uvx",)), self.pinned())

    def test_only_global_klt_refuses(self):
        with self.assertRaises(ck.KltSetupError) as cm:
            self.select(binaries=("klt",))
        self.assertIn("uvx not found", str(cm.exception))
        self.assertIn("KLT_SIGNOFF_CMD", str(cm.exception))

    def test_nothing_present_refuses(self):
        with self.assertRaises(ck.KltSetupError):
            self.select()

    def test_missing_pin_refuses(self):
        with self.assertRaises(ck.KltSetupError):
            self.select(binaries=("uvx",), pin=None)

    def test_override_wins_without_any_binary(self):
        self.assertEqual(self.select(override="my klt --x"), ["my", "klt", "--x"])

    def test_override_wins_over_both_present(self):
        self.assertEqual(self.select(binaries=("uvx", "klt"), override="klt"), ["klt"])

    def test_run_klt_reports_setup_failure(self):
        failures = ck.Failures()
        with mock.patch.object(ck, "klt_command", side_effect=ck.KltSetupError("no uvx")):
            ck.run_klt({}, failures)
        self.assertTrue(any("klt re-grade: no uvx" in f for f in failures.messages), failures.messages)

    def test_print_klt_command_prints_shlex_joined_launcher_only(self):
        command = ["uvx", "--from", "git+x@r?v", "klt"]
        out = io.StringIO()
        with (
            mock.patch.object(ck, "klt_command", return_value=command),
            contextlib.redirect_stdout(out),
        ):
            self.assertEqual(ck.main(["--print-klt-command"]), 0)
        self.assertEqual(out.getvalue(), shlex.join(command) + "\n")

    def test_print_klt_command_setup_error_exits_1(self):
        err = io.StringIO()
        with (
            mock.patch.object(ck, "klt_command", side_effect=ck.KltSetupError("no uvx")),
            contextlib.redirect_stderr(err),
        ):
            self.assertEqual(ck.main(["--print-klt-command"]), 1)
        self.assertEqual(err.getvalue(), "no uvx\n")


if __name__ == "__main__":
    unittest.main()
