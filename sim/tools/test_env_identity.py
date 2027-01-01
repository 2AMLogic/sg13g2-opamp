#!/usr/bin/env python3
"""Tests for env_identity.py (stdlib unittest; no PDK, simulator or network).

  python3 -m unittest discover -s sim/tools -p 'test_env_identity.py' -v
"""

from __future__ import annotations

import copy
import json
import re
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import env_identity as ei  # noqa: E402

PIN = json.loads((HERE.parent / "pdk.json").read_text(encoding="utf-8"))
RID = "20260101-000000-abcdef0"


def committed_sidecar_paths() -> list[Path]:
    return sorted(HERE.parent.glob("*/klt/records/*.env.json"))


def osdi_binary(model: str) -> bytes:
    return f"fake osdi binary for {model}\n".encode()


def osdi_manifest(extra: str = "", models=ei.REQUIRED_OSDI_MODELS) -> str:
    """A build-osdi.sh-shaped manifest whose output hashes match `osdi_binary`."""
    lines = ["schema=1", "openvaf_tag=fixture"]
    lines += [f"output.{m}.osdi={ei.sha256_bytes(osdi_binary(m))}" for m in models]
    return "\n".join(lines) + "\n" + extra


def make_install(root: Path, marker: str = "0.3.0", mos_body: str = "* mos tt\n", manifest: str | None = None) -> Path:
    inst = root / "ihp-sg13g2"
    models = inst / ei.MODELS_SUBDIR
    models.mkdir(parents=True)
    (models / "cornerMOSlv.lib").write_text('.lib mos_tt\n.include "sub/mos.inc"\n.endl\n', encoding="utf-8")
    (models / "cornerCAP.lib").write_text("* cap\n", encoding="utf-8")
    (models / "cornerRES.lib").write_text(
        '.lib res_typ\n.include "resistors_mod.lib"\n.endl res_typ\n', encoding="utf-8")
    (models / "resistors_mod.lib").write_text("* resistor subcircuits\n", encoding="utf-8")
    (models / "sub").mkdir()
    (models / "sub" / "mos.inc").write_text(mos_body, encoding="utf-8")
    (inst / ".fetched-version").write_text(marker + "\n", encoding="utf-8")
    osdi = inst / "libs.tech/ngspice/osdi"
    osdi.mkdir(parents=True)
    for m in ei.REQUIRED_OSDI_MODELS:
        (osdi / f"{m}.osdi").write_bytes(osdi_binary(m))
    (osdi / ".build-manifest").write_text(osdi_manifest() if manifest is None else manifest, encoding="utf-8")
    return inst


def capture(root: Path, **kw) -> dict:
    make_install(root, **kw)
    return ei.capture(root, "ihp-sg13g2", PIN, RID, "ngspice-46")


class EnvIdentity(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def sidecar(self, **kw) -> dict:
        return capture(self.tmp / "a", **kw)

    def test_valid_sidecar_verifies_and_closure_follows_includes(self):
        s = self.sidecar()
        self.assertEqual(ei.verify(s, PIN, RID), [])
        paths = {f["path"] for f in s["models"]["files"]}
        for name in ("sub/mos.inc", "cornerRES.lib", "resistors_mod.lib"):
            self.assertIn(f"{ei.MODELS_SUBDIR}/{name}", paths)
        self.assertEqual(s["models"]["unresolved"], [])

    def test_same_release_marker_different_model_bytes_differ(self):
        a = capture(self.tmp / "a")
        b = capture(self.tmp / "b", mos_body="* mos tt, locally modified\n")
        self.assertEqual(a["observed"]["release_marker"], b["observed"]["release_marker"])
        self.assertNotEqual(a["identity_sha256"], b["identity_sha256"])

    def test_identity_ignores_host_path(self):
        a = capture(self.tmp / "one")
        b = capture(self.tmp / "deep" / "two")
        self.assertEqual(a["identity_sha256"], b["identity_sha256"])

    def test_osdi_manifest_change_changes_identity(self):
        a = capture(self.tmp / "a")
        b = capture(self.tmp / "b", manifest=osdi_manifest("openvaf_tag=other\n"))
        self.assertNotEqual(a["identity_sha256"], b["identity_sha256"])

    def test_tampered_model_hash_is_error(self):
        s = self.sidecar()
        s["models"]["files"][0]["sha256"] = "0" * 64
        self.assertTrue(any("tampered" in e for e in ei.verify(s, PIN, RID)))

    def test_tampered_identity_is_error(self):
        s = self.sidecar()
        s["identity_sha256"] = "f" * 64
        self.assertTrue(any("tampered" in e for e in ei.verify(s, PIN, RID)))

    def test_malformed_sidecars_are_errors(self):
        self.assertTrue(ei.verify([], PIN, RID))
        self.assertTrue(ei.verify({"schema": "x"}, PIN, RID))
        s = self.sidecar()
        for mutate in (
            lambda d: d.pop("models"),
            lambda d: d["models"].update(files=[]),
            lambda d: d["models"]["files"][0].update(sha256="nothex"),
            lambda d: d.update(osdi="no"),
        ):
            bad = copy.deepcopy(s)
            mutate(bad)
            self.assertTrue(ei.verify(bad, PIN, RID))

    def test_missing_osdi_manifest_is_error(self):
        s = self.sidecar()
        s["osdi"]["manifest_sha256"] = None
        self.assertTrue(any("OSDI" in e for e in ei.verify(s, PIN, RID)))
        make_install(self.tmp / "n")
        (self.tmp / "n/ihp-sg13g2" / ei.OSDI_MANIFEST_REL).unlink()
        self.assertTrue(any("OSDI" in e for e in ei.verify(ei.capture(self.tmp / "n", "ihp-sg13g2", PIN, RID, "ngspice-46"), PIN, RID)))

    def test_manifest_sidecar_refuses_a_runner_identity_beside_its_own(self):
        """Issue #720: the mirror of schema 2's rule. A schema-1 sidecar
        carrying the runner form of `osdi` is refused naming the field, and
        reported whatever shape the digest map has -- never raised on."""
        needle = "runner OSDI identity beside the build-manifest identity"
        digests = {name: "0" * 64 for name in ei.REQUIRED_OSDI_FILES}
        good = self.sidecar()
        self.assertEqual(ei.verify(good, PIN, RID), [])
        for label, mutate in (
            ("the runner source", lambda o: o.update(source="runner")),
            ("a digest map", lambda o: o.update(digests=digests)),
            ("a digest map that is not a map", lambda o: o.update(digests="not a map")),
            ("a digest list", lambda o: o.update(digests=["a"])),
            ("the runner source and a malformed digest map", lambda o: o.update(source="runner", digests="not a map")),
            ("the whole runner block", lambda o: o.update(source="runner", digests=digests, jobs=[], backend={})),
        ):
            with self.subTest(defect=label):
                bad = copy.deepcopy(good)
                mutate(bad["osdi"])
                self.assertTrue(any(needle in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["osdi"].update(source="runner", digests="not a map")
        bad["identity_sha256"] = ei.identity_of(bad["models"]["files"], bad["osdi"])
        self.assertTrue(any(needle in e for e in ei.verify(bad, PIN, RID)))

    def test_identity_of_never_raises_on_a_malformed_osdi_block(self):
        """Issue #720: the identity digest folds a malformed digest map onto
        the manifest payload instead of raising; `verify` reports the block."""
        files = self.sidecar()["models"]["files"]
        manifest = {"manifest_sha256": "0" * 64, "manifest_schema": "1"}
        for osdi in ({"source": "runner"}, {"source": "runner", "digests": "not a map"}, {"source": "runner", "digests": ["a"]}, {}):
            with self.subTest(osdi=osdi):
                self.assertEqual(ei.identity_of(files, osdi), ei.identity_of(files, {"manifest_sha256": osdi.get("manifest_sha256")}))
        self.assertEqual(ei.identity_of(files, dict(manifest, source="runner", digests="not a map")),
                         ei.identity_of(files, manifest))

    def test_unresolved_include_is_error(self):
        make_install(self.tmp / "u")
        inst = self.tmp / "u/ihp-sg13g2"
        (inst / ei.MODELS_SUBDIR / "sub/mos.inc").unlink()
        s = ei.capture(self.tmp / "u", "ihp-sg13g2", PIN, RID, "ngspice-46")
        self.assertTrue(any("unresolved" in e for e in ei.verify(s, PIN, RID)))

    def test_incompatible_release_marker_or_config_is_error(self):
        s = capture(self.tmp / "m", marker="0.2.9")
        self.assertTrue(any("observed install release" in e for e in ei.verify(s, PIN, RID)))
        s = self.sidecar()
        newer = dict(PIN, release_tag="v0.4.0")
        self.assertTrue(any("incompatible" in e for e in ei.verify(s, newer, RID)))

    def test_wrong_record_or_simulator_is_error(self):
        s = self.sidecar()
        self.assertTrue(any("bound to record" in e for e in ei.verify(s, PIN, "20260202-000000-0000abc")))

    def with_ngspice(self, version, pin=PIN):
        if not hasattr(self, "_base"):
            self._base = self.sidecar()
        s = copy.deepcopy(self._base)
        s["observed"]["ngspice"] = version
        return ei.verify(s, pin, RID)

    def test_ngspice_floor_accepts_46_47_and_multidigit_rejects_below_or_garbage(self):
        for ok in ("ngspice-46", "ngspice-47", "ngspice-100"):
            self.assertEqual(self.with_ngspice(ok), [], ok)
        for bad in ("ngspice-45", "garbage", "", None):
            self.assertTrue(any("floor" in e for e in self.with_ngspice(bad)), bad)

    def test_ngspice_exact_fallback_when_floor_absent(self):
        pin = copy.deepcopy(PIN)
        del pin["osdi_toolchain"]["ngspice_min_major"]
        self.assertEqual(self.with_ngspice("ngspice-46", pin), [])
        self.assertTrue(any("expected" in e for e in self.with_ngspice("ngspice-47", pin)))

    def test_check_ngspice_version_helper_enforces_floor_and_exact_fallback(self):
        for ok in ("ngspice-46", "ngspice-47", "ngspice-100"):
            self.assertIsNone(ei.check_ngspice_version(ok, PIN, "ngspice-46"), ok)
        for bad in ("ngspice-45", "ngspice-4", "garbage", "", None):
            err = ei.check_ngspice_version(bad, PIN, "ngspice-46")
            self.assertIsNotNone(err, bad)
            self.assertIn("floor ngspice-46", err)

        no_floor = copy.deepcopy(PIN)
        del no_floor["osdi_toolchain"]["ngspice_min_major"]
        self.assertIsNone(ei.check_ngspice_version("ngspice-46", no_floor))
        err = ei.check_ngspice_version("ngspice-47", no_floor)
        self.assertIsNotNone(err)
        self.assertIn("expected 'ngspice-46'", err)
        self.assertIsNone(ei.check_ngspice_version("ngspice-47", no_floor, "ngspice-47"))
        self.assertIsNone(ei.check_ngspice_version("ngspice-46", None, "ngspice-46"))
        self.assertIsNotNone(ei.check_ngspice_version("ngspice-47", None, "ngspice-46"))

    def test_cli_capture_refuses_overwrite_and_verify_roundtrips(self):
        make_install(self.tmp / "c")
        out = self.tmp / "side.env.json"
        argv = ["capture", "--pdk-root", str(self.tmp / "c"), "--pdk", "ihp-sg13g2", "--pin", str(HERE.parent / "pdk.json"),
                "--record-id", RID, "--ngspice", "ngspice-46", "--out", str(out)]
        self.assertEqual(ei.main(argv), 0)
        self.assertEqual(ei.main(["verify", "--sidecar", str(out), "--pin", str(HERE.parent / "pdk.json"), "--record-id", RID]), 0)
        self.assertEqual(ei.main(argv), 1)


class Compare(unittest.TestCase):
    """compare(): begin vs finalize capture of one run (#209)."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        make_install(self.tmp / "a")
        self.inst = self.tmp / "a" / "ihp-sg13g2"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cap(self, root=None, pin=PIN, rid=RID, ngspice="ngspice-46") -> dict:
        return ei.capture(root or self.tmp / "a", "ihp-sg13g2", pin, rid, ngspice)

    def test_unchanged_install_has_no_drift(self):
        self.assertEqual(ei.compare(self.cap(), self.cap()), [])

    def test_changed_used_include_byte_names_the_file(self):
        before = self.cap()
        (self.inst / ei.MODELS_SUBDIR / "sub/mos.inc").write_text("* mos tt, edited mid-run\n", encoding="utf-8")
        errs = ei.compare(before, self.cap())
        self.assertTrue(any("libs.tech/ngspice/models/sub/mos.inc" in e and "changed" in e for e in errs), errs)
        self.assertTrue(any("identity_sha256" in e for e in errs), errs)

    def test_closure_growth_and_shrink_are_drift(self):
        before = self.cap()
        (self.inst / ei.MODELS_SUBDIR / "cornerCAP.lib").write_text('.include "extra.inc"\n', encoding="utf-8")
        (self.inst / ei.MODELS_SUBDIR / "extra.inc").write_text("* extra\n", encoding="utf-8")
        after = self.cap()
        self.assertTrue(any("added to the closure" in e and "extra.inc" in e for e in ei.compare(before, after)))
        self.assertTrue(any("removed from the closure" in e and "extra.inc" in e for e in ei.compare(after, before)))

    def test_unresolved_include_change_is_drift(self):
        before = self.cap()
        (self.inst / ei.MODELS_SUBDIR / "sub/mos.inc").unlink()
        errs = ei.compare(before, self.cap())
        self.assertTrue(any("unresolved" in e for e in errs), errs)

    def test_osdi_manifest_change_is_drift(self):
        before = self.cap()
        (self.inst / ei.OSDI_MANIFEST_REL).write_text(osdi_manifest("openvaf_tag=other\n"), encoding="utf-8")
        errs = ei.compare(before, self.cap())
        self.assertTrue(any("OSDI build-manifest" in e for e in errs), errs)

    def test_release_marker_change_is_drift(self):
        before = self.cap()
        (self.inst / ".fetched-version").write_text("0.3.1\n", encoding="utf-8")
        errs = ei.compare(before, self.cap())
        self.assertTrue(any("release marker" in e for e in errs), errs)

    def test_configured_pin_change_is_drift(self):
        before = self.cap()
        for key, value in (("release_tag", "v9.9.9"), ("source", "elsewhere"), ("variant", "other")):
            errs = ei.compare(before, self.cap(pin=dict(PIN, **{key: value})))
            self.assertTrue(any(f"configured {key}" in e for e in errs), (key, errs))

    def test_ngspice_change_is_drift(self):
        errs = ei.compare(self.cap(), self.cap(ngspice="ngspice-47"))
        self.assertTrue(any("ngspice" in e for e in errs), errs)

    def test_host_path_only_change_is_not_drift(self):
        make_install(self.tmp / "elsewhere" / "deeper")
        self.assertEqual(ei.compare(self.cap(), self.cap(root=self.tmp / "elsewhere" / "deeper")), [])

    def test_record_id_alone_is_not_drift(self):
        self.assertEqual(ei.compare(self.cap(), self.cap(rid="20260202-000000-0000abc")), [])

    def test_non_object_is_error(self):
        self.assertTrue(ei.compare([], self.cap()))

    def cli(self, before: Path, root: Path | None = None) -> int:
        return ei.main(["compare", "--before", str(before), "--pdk-root", str(root or self.tmp / "a"),
                        "--pdk", "ihp-sg13g2", "--pin", str(HERE.parent / "pdk.json"), "--ngspice", "ngspice-46"])

    def test_cli_compare_passes_unchanged_and_fails_on_drift(self):
        before = self.tmp / "begin.env.json"
        before.write_text(ei.canonical_json(self.cap()), encoding="utf-8")
        self.assertEqual(self.cli(before), 0)
        make_install(self.tmp / "moved")
        self.assertEqual(self.cli(before, self.tmp / "moved"), 0)
        (self.inst / ei.MODELS_SUBDIR / "sub/mos.inc").write_text("* drifted\n", encoding="utf-8")
        self.assertEqual(self.cli(before), 1)

    def test_cli_compare_uses_begin_model_roots(self):
        side = ei.capture(self.tmp / "a", "ihp-sg13g2", PIN, RID, "ngspice-46", models=("cornerCAP.lib",))
        before = self.tmp / "begin.env.json"
        before.write_text(ei.canonical_json(side), encoding="utf-8")
        self.assertEqual(self.cli(before), 0)  # would differ under DEFAULT_MODELS

    def test_cli_compare_unreadable_before_is_error(self):
        self.assertEqual(self.cli(self.tmp / "missing.env.json"), 1)
        bad = self.tmp / "bad.env.json"
        bad.write_text("[]", encoding="utf-8")
        self.assertEqual(self.cli(bad), 1)


class OsdiOutputValidation(unittest.TestCase):
    """#218: the manifest is accepted as identity only if the live binaries satisfy it."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.inst = make_install(self.tmp)
        self.osdi = self.inst / ei.OSDI_DIR_REL

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def cap(self) -> dict:
        return ei.capture(self.tmp, "ihp-sg13g2", PIN, RID, "ngspice-46")

    def refuses(self, model: str, *needles: str) -> None:
        with self.assertRaises(ei.IdentityError) as cm:
            self.cap()
        msg = str(cm.exception)
        self.assertIn(f"{model}:", msg)
        for n in needles:
            self.assertIn(n, msg)

    def test_unchanged_install_captures_and_verifies(self):
        self.assertEqual(ei.verify(self.cap(), PIN, RID), [])

    def test_each_replaced_binary_refuses_naming_the_model(self):
        for m in ei.REQUIRED_OSDI_MODELS:
            with self.subTest(m):
                (self.osdi / f"{m}.osdi").write_bytes(b"replaced\n")
                self.refuses(m, "does not match")
                (self.osdi / f"{m}.osdi").write_bytes(osdi_binary(m))
                self.cap()

    def test_each_deleted_binary_refuses(self):
        for m in ei.REQUIRED_OSDI_MODELS:
            with self.subTest(m):
                (self.osdi / f"{m}.osdi").unlink()
                self.refuses(m, "missing")
                (self.osdi / f"{m}.osdi").write_bytes(osdi_binary(m))

    def test_unreadable_binary_refuses(self):
        (self.osdi / "r3_cmc.osdi").unlink()
        (self.osdi / "r3_cmc.osdi").mkdir()  # a directory is not a binary
        self.refuses("r3_cmc", "missing")

    def test_each_removed_entry_refuses(self):
        for m in ei.REQUIRED_OSDI_MODELS:
            with self.subTest(m):
                (self.osdi / ".build-manifest").write_text(osdi_manifest(models=[x for x in ei.REQUIRED_OSDI_MODELS if x != m]), encoding="utf-8")
                self.refuses(m, "no output")

    def test_corrupt_or_duplicate_entry_refuses(self):
        good = osdi_manifest()
        for bad in (good.replace(ei.sha256_bytes(osdi_binary("mosvar")), "MISSING"),
                    good.replace(ei.sha256_bytes(osdi_binary("mosvar")), "abc"),
                    good + f"output.mosvar.osdi={ei.sha256_bytes(osdi_binary('mosvar'))}\n"):
            with self.subTest(bad[-40:]):
                (self.osdi / ".build-manifest").write_text(bad, encoding="utf-8")
                self.refuses("mosvar", "malformed")

    def test_wrong_hash_refuses(self):
        good = osdi_manifest()
        (self.osdi / ".build-manifest").write_text(
            good.replace(ei.sha256_bytes(osdi_binary("psp103_nqs")), "0" * 64), encoding="utf-8")
        self.refuses("psp103_nqs", "does not match")

    def test_unsupported_or_missing_schema_refuses(self):
        for text in (osdi_manifest().replace("schema=1", "schema=2"), "\n".join(osdi_manifest().splitlines()[1:]) + "\n"):
            with self.subTest(text[:12]):
                (self.osdi / ".build-manifest").write_text(text, encoding="utf-8")
                with self.assertRaises(ei.IdentityError) as cm:
                    self.cap()
                self.assertIn("unsupported schema", str(cm.exception))

    def test_binary_resolving_outside_osdi_dir_refuses(self):
        outside = self.tmp / "elsewhere.osdi"
        outside.write_bytes(osdi_binary("mosvar"))
        (self.osdi / "mosvar.osdi").unlink()
        (self.osdi / "mosvar.osdi").symlink_to(outside)
        self.refuses("mosvar", "outside")

    def test_required_models_agree_with_build_script(self):
        text = (HERE / "build-osdi.sh").read_text(encoding="utf-8")
        entries = re.search(r"^MODELS=\((.*)\)\s*$", text, re.MULTILINE).group(1)
        names = [e.strip('"').split(":")[0] for e in entries.split()]
        self.assertEqual(sorted(names), sorted(ei.REQUIRED_OSDI_MODELS))
        schema = re.search(r"^MANIFEST_SCHEMA=(\S+)$", text, re.MULTILINE).group(1)
        self.assertEqual(schema, ei.OSDI_MANIFEST_SCHEMA)
        # the script renders exactly the entry shape the validator parses
        self.assertIn('echo "output.${model}.osdi=', text)


class BatchIdentity(unittest.TestCase):
    """Issue #428: a batch run's sidecar takes its OSDI identity from the
    fleet runner's report in the envelope, not from this host's build
    manifest. The fake install has NO `.build-manifest` (and no simulator is
    consulted) throughout; the envelopes are built by batch_fixtures.py."""

    PDK = "ihp-sg13g2"
    DECK = "sim/bench/klt/tb.body.spice"
    VARIANTS = {  # defect -> needles the refusal must name
        "digest_null": ("psp103.osdi", "lacks a valid sha256"),
        "digest_malformed": ("psp103.osdi", "lacks a valid sha256"),
        "digest_field_missing": ("no runner_osdi_preload",),
        "digest_block_null": ("runner_osdi_preload is null",),
        "digest_block_empty": ("runner_osdi_preload is empty",),
        "digest_short": ("lacks mosvar.osdi",),
        "digest_duplicate": ("duplicate file psp103.osdi",),
        "join_disagrees": ("disagrees with the executing jobs",),
        "join_null": ("psp103.osdi", "lacks a valid sha256"),
        "job_without_id": ("without a job_id",),
        "backend_local": ("not a resolved batch run",),
        "backend_unresolved": ("not a resolved batch run",),
        "engine_unknown": ("identified ngspice engine",),
        "engine_banner_disagrees": ("banner reports", "expected ngspice-46"),
        "staged_source_drift": ("staged from different bytes",),
        "staged_unattested": ("worker models",),
        "runner_models_differ": ("runner_model_inputs",),
        "attach_mismatch": ("netlist_closure " + DECK, "this checkout's file hashes"),
        "dut_mismatch": ("netlist_closure design/netlist/opamp_core.spice",),
        "input_hash_mismatch": ("provenance.input.content_hash",),
        "closure_not_repo": ("unsupported scope 'external'",),
        "closure_escape": ("unusable path",),
        "pdk_provenance_other": ("fetched:0.2.9",),
        "no_netlist_closure": ("records neither a netlist nor a netlist closure",),
    }
    FLEET_VARIANTS = {
        "member_digest_differs": ("differs from job",),
        "member_field_missing": ("no runner_osdi_preload",),
        "member_null": ("runner_osdi_preload is null",),
        "fleet_empty": ("no executing batch job",),
        "fleet_parent_only": ("without a job_id",),
    }

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.root = self.tmp / "a"
        self.inst = make_install(self.root)
        (self.inst / ei.OSDI_MANIFEST_REL).unlink()  # a provisioned worker has none
        self.repo = self.tmp / "repo"
        (self.repo / "sim/bench/klt").mkdir(parents=True)
        (self.repo / "design/netlist").mkdir(parents=True)
        (self.repo / self.DECK).write_text("* body deck\n.include design/netlist/opamp_core.spice\n", encoding="utf-8")
        (self.repo / "design/netlist/opamp_core.spice").write_text("* DUT\n", encoding="utf-8")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def begin(self) -> dict:
        return ei.capture_staged(self.root, self.PDK, PIN, RID)

    def envelope(self, jobs=1, variant="") -> dict:
        import batch_fixtures as F
        env = F.build_envelope(self.root, self.repo, self.DECK, jobs=jobs)
        F.mutate(env, variant)
        return env

    def finalize(self, env, before=None, record_id=RID, retained=None):
        return ei.finalize_batch(self.begin() if before is None else before, env, self.root, self.PDK, PIN, self.repo,
                                 record_id, retained)

    def refuses(self, env, *needles, before=None, retained=None):
        with self.assertRaises(ei.IdentityError) as cm:
            self.finalize(env, before=before, retained=retained)
        msg = str(cm.exception)
        for n in needles:
            self.assertIn(n, msg)
        return msg

    def test_begin_capture_needs_no_manifest_and_no_simulator(self):
        side = self.begin()
        self.assertEqual(side["schema"], ei.SCHEMA_RUNNER)
        self.assertEqual(side["stage"], "begin")
        self.assertEqual(side["record_id"], RID)
        self.assertEqual(side["observed"], {"release_marker": "0.3.0"})
        self.assertEqual(side["models"]["roots"], sorted(ei.DEFAULT_MODELS))
        self.assertEqual({f["path"].rsplit("/", 1)[-1] for f in side["models"]["files"]},
                         {"cornerMOSlv.lib", "mos.inc", "cornerCAP.lib", "cornerRES.lib", "resistors_mod.lib"})
        self.assertEqual(side["models"]["unresolved"], [])
        for absent in ("osdi", "identity_sha256"):
            self.assertNotIn(absent, side)

    def test_begin_capture_refuses_an_unresolved_include_and_a_foreign_marker(self):
        (self.inst / ei.MODELS_SUBDIR / "sub/mos.inc").unlink()
        with self.assertRaises(ei.IdentityError) as cm:
            self.begin()
        self.assertIn("unresolved", str(cm.exception))
        (self.inst / ei.MODELS_SUBDIR / "sub/mos.inc").write_text("* mos tt\n", encoding="utf-8")
        (self.inst / ".fetched-version").write_text("0.2.9\n", encoding="utf-8")
        with self.assertRaises(ei.IdentityError) as cm:
            self.begin()
        self.assertIn("observed install release '0.2.9'", str(cm.exception))

    def test_single_job_finalizes_to_a_schema_2_sidecar_that_verifies(self):
        import batch_fixtures as F
        side = self.finalize(self.envelope())
        self.assertEqual(side["schema"], ei.SCHEMA_RUNNER)
        self.assertEqual(side["observed"], {"release_marker": "0.3.0", "ngspice": "ngspice-47"})
        self.assertEqual(side["osdi"]["source"], "runner")
        self.assertEqual(side["osdi"]["digests"], F.OSDI)
        self.assertEqual([j["job_id"] for j in side["osdi"]["jobs"]], ["klt-sim-000000000000"])
        self.assertEqual(side["osdi"]["jobs"][0]["runner_klt_version"], F.RUNNER_KLT)
        self.assertEqual(side["osdi"]["backend"], {"resolved": "batch", "source": "request", "requested": "batch"})
        self.assertNotIn("manifest_sha256", side["osdi"])
        self.assertEqual(side["models"], self.begin()["models"])  # the submitting host's closure, as captured
        self.assertEqual(ei.verify(side, PIN, RID), [])
        self.assertEqual(side["identity_sha256"], ei.identity_of(side["models"]["files"], side["osdi"]))

    def test_fleet_finalizes_with_every_member_bound(self):
        side = self.finalize(self.envelope(jobs=5))
        self.assertEqual([j["job_id"] for j in side["osdi"]["jobs"]], [f"klt-sim-{i:012d}" for i in range(5)])
        self.assertEqual(ei.verify(side, PIN, RID), [])
        # the same closure and the same runner bytes: one identity, however the job was sharded
        self.assertEqual(side["identity_sha256"], self.finalize(self.envelope())["identity_sha256"])

    def test_identity_binds_the_digest_map_not_just_the_closure(self):
        import batch_fixtures as F
        other = self.envelope()
        for job in F._members(other):  # another runner image: same models, other psp103 bytes
            job["runner_osdi_preload"][0]["sha256"] = "a" * 64
        other["environment"]["osdi_preload_runner_resolved"][0]["sha256"] = "a" * 64
        a, b = self.finalize(self.envelope()), self.finalize(other)
        self.assertEqual(a["models"], b["models"])
        self.assertNotEqual(a["identity_sha256"], b["identity_sha256"])

    def test_runner_ngspice_comes_from_the_envelope_and_is_judged_by_the_pin(self):
        import batch_fixtures as F
        env = self.envelope()
        banner45 = F.BANNER.replace("ngspice-" + F.NGSPICE, "ngspice-45")
        env["environment"]["engine_version"] = "45"
        env["environment"]["engine_build"]["version_banner"] = banner45
        env["environment"]["remote"]["worker_environment"]["simulator"]["version_banner"] = banner45
        # the runner's ngspice is judged by the same sim/pdk.json floor as a local record's
        self.refuses(env, "observed simulator 'ngspice-45'", "floor ngspice-46")

    def test_committed_old_runner_envelope_is_refused_before_any_install_is_read(self):
        # the November 1 output-swing record: runner klt 0.8.0, no digest block. No
        # PDK is consulted -- the refusal is the envelope's alone.
        import os
        path = HERE.parent / "output-swing/klt/records/20261101-010941-b7a1a86.sim.json"
        self.assertTrue(os.path.exists(path))
        env = json.loads(path.read_text(encoding="utf-8"))
        with self.assertRaises(ei.IdentityError) as cm:
            ei.finalize_batch({"schema": ei.SCHEMA_RUNNER, "stage": "begin", "record_id": RID},
                              env, self.tmp / "no-such-install", self.PDK, PIN, self.repo, RID)
        self.assertIn("no runner_osdi_preload", str(cm.exception))

    def test_each_envelope_defect_refuses_naming_it(self):
        for variant, needles in self.VARIANTS.items():
            with self.subTest(variant=variant):
                self.refuses(self.envelope(variant=variant), *needles)
        for variant, needles in self.FLEET_VARIANTS.items():
            with self.subTest(variant=variant):
                self.refuses(self.envelope(jobs=3, variant=variant), *needles)

    def test_digest_only_closure_binds_to_the_retained_files_and_refuses_without(self):
        # klt 0.10 names a netlist staged from a gitignored path by digest alone
        # (scope external, no path, klayout-tools#9460): the live swing grid.
        import batch_fixtures as F
        env = self.envelope(variant="closure_digest_only")
        closure = env["environment"]["netlist_closure"]
        self.assertTrue(all(entry["path"] is None and entry["scope"] == "external" for entry in closure))
        kept = self.tmp / "kept"

        def keep(rel: str) -> Path:
            (kept / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.repo / rel, kept / rel)
            return kept / rel
        bound = {entry["sha256"]: keep(rel) for entry, rel in zip(closure, (self.DECK, F.DUT))}
        side = self.finalize(env, retained=bound)
        self.assertEqual(ei.verify(side, PIN, RID), [])
        # the same bytes whether klt named them or only hashed them
        self.assertEqual(side["identity_sha256"], self.finalize(self.envelope())["identity_sha256"])
        self.refuses(env, "names no path and no retained file carries it")
        (kept / F.DUT).write_text("* other DUT\n", encoding="utf-8")
        self.refuses(env, "retained netlist_closure", "retained file hashes", retained=bound)
        deck = closure[0]["sha256"]
        self.refuses(env, "retained netlist_closure", "not readable", retained=bound | {deck: kept / "gone.spice"})
        F.mutate(env, "input_hash_mismatch")
        self.refuses(env, "provenance.input.content_hash", retained=bound)

    def test_retained_dut_must_match_each_workers_include(self):
        import batch_fixtures as F
        env = self.envelope(jobs=2, variant="closure_digest_only")
        bound = {entry["sha256"]: self.repo / rel
                 for entry, rel in zip(env["environment"]["netlist_closure"], (self.DECK, F.DUT))}
        self.assertEqual(ei.verify(self.finalize(env, retained=bound), PIN, RID), [])
        worker = env["environment"]["remote"]["fleet"][-1]
        worker["runner_netlist_closure"][1]["sha256"] = "0" * 64
        self.refuses(env, worker["job_id"], "runner_netlist_closure", retained=bound)
        del worker["runner_netlist_closure"]
        self.refuses(env, worker["job_id"], "runner_netlist_closure", retained=bound)

    def test_cli_retained_binds_digest_only_entries_and_rejects_malformed_ones(self):
        import batch_fixtures as F
        env = self.envelope(variant="closure_digest_only")
        env_path, begin_path, out_path = self.tmp / "e.json", self.tmp / "b.json", self.tmp / "s.json"
        env_path.write_text(json.dumps(env), encoding="utf-8")
        common = ["--pdk-root", str(self.root), "--pdk", self.PDK, "--pin", str(HERE.parent / "pdk.json"), "--record-id", RID]
        self.assertEqual(ei.main(["capture-staged", *common, "--out", str(begin_path)]), 0)
        def finalize_argv(out, *retained):
            return ["finalize-batch", "--before", str(begin_path), "--envelope", str(env_path), *common,
                    "--repo-root", str(self.repo), *retained, "--out", str(out)]
        self.assertEqual(ei.main(finalize_argv(out_path)), 1)  # unbound: nothing to bind the digests to
        self.assertFalse(out_path.exists())
        never = self.tmp / "never.json"
        self.assertEqual(ei.main(finalize_argv(never, "--retained", "not-a-sha=" + str(self.repo / self.DECK))), 1)
        self.assertFalse(never.exists())
        retained = [item for entry, rel in zip(env["environment"]["netlist_closure"], (self.DECK, F.DUT))
                    for item in ("--retained", f"{entry['sha256']}={self.repo / rel}")]
        self.assertEqual(ei.main(finalize_argv(out_path, *retained)), 0)
        self.assertEqual(ei.verify(json.loads(out_path.read_text(encoding="utf-8")), PIN, RID), [])

    def test_model_drift_since_the_begin_capture_refuses(self):
        before = self.begin()
        (self.inst / ei.MODELS_SUBDIR / "sub/mos.inc").write_text("* edited after submit\n", encoding="utf-8")
        self.refuses(self.envelope(), "sub/mos.inc", "changed during the run", before=before)

    def test_closure_growth_and_a_reverted_marker_are_drift(self):
        before = self.begin()
        (self.inst / ei.MODELS_SUBDIR / "cornerCAP.lib").write_text('.include "extra.inc"\n', encoding="utf-8")
        (self.inst / ei.MODELS_SUBDIR / "extra.inc").write_text("* extra\n", encoding="utf-8")
        self.refuses(self.envelope(), "added to the closure", "extra.inc", before=before)

    def test_begin_capture_must_be_this_records_schema_2_begin(self):
        env = self.envelope()
        cases = (
            ({"schema": ei.SCHEMA, "record_id": RID}, "schema-2 begin capture"),  # a local begin capture
            ({"schema": ei.SCHEMA_RUNNER, "record_id": RID}, "schema-2 begin capture"),  # not a begin capture
            ({"schema": ei.SCHEMA_RUNNER, "stage": "begin", "record_id": "20260202-000000-0000abc"}, "bound to record"),
            ([], "schema-2 begin capture"),
        )
        for bad, needle in cases:
            with self.subTest(bad=bad):
                with self.assertRaises(ei.IdentityError) as cm:
                    ei.finalize_batch(bad, env, self.root, self.PDK, PIN, self.repo, RID)
                self.assertIn(needle, str(cm.exception))
        with self.assertRaises(ei.IdentityError):
            self.finalize([])

    def test_sidecar_verification_refuses_tampering(self):
        good = self.finalize(self.envelope())
        import copy
        bad = copy.deepcopy(good)
        bad["osdi"]["digests"]["psp103.osdi"] = "0" * 64
        self.assertTrue(any("tampered" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        del bad["osdi"]["digests"]["mosvar.osdi"]
        self.assertTrue(any("lacks mosvar.osdi" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["osdi"]["manifest_sha256"] = "f" * 64
        self.assertTrue(any("build-manifest identity beside" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["osdi"]["jobs"] = []
        self.assertTrue(any("osdi.jobs" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["osdi"]["source"] = "manifest"
        self.assertTrue(any("no runner OSDI identity" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["osdi"]["digests"]["psp103.osdi"] = None
        self.assertTrue(any("is not a {name, sha256} pair" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["observed"]["ngspice"] = "ngspice-45"
        self.assertTrue(any("floor ngspice-46" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["schema"] = "sg13g2-opamp/env-identity/3"
        self.assertTrue(any("sidecar schema is" in e for e in ei.verify(bad, PIN, RID)))
        bad = copy.deepcopy(good)
        bad["identity_sha256"] = "0" * 64
        self.assertTrue(any("tampered" in e for e in ei.verify(bad, PIN, RID)))

    def test_every_committed_sidecar_still_verifies_under_its_own_schema(self):
        # The records committed before #428 retain their build-manifest identity.
        historical = {
            HERE.parent / "cmrr-psrr/klt/records/20261015-103521-0f41068.env.json",
            HERE.parent / "input-noise/klt/records/20261015-061719-80878d7.env.json",
            HERE.parent / "output-swing/klt/records/20261101-010941-b7a1a86.env.json",
            HERE.parent / "slew-rate/klt/records/20261015-063443-80878d7.env.json",
        }
        found = committed_sidecar_paths()
        self.assertEqual(historical.difference(found), set(), "missing historical sidecars")
        for path in found:
            with self.subTest(path=path):
                side = json.loads(path.read_text(encoding="utf-8"))
                if path in historical:
                    self.assertEqual(side["schema"], ei.SCHEMA)
                self.assertEqual(ei.verify(side, PIN, path.name.removesuffix(".env.json")), [])

    def test_both_schemas_report_the_shared_checks_identically_and_in_order(self):
        """#640: one code path for the checks every sidecar is held to. The same
        defects are applied to every committed sidecar and to fresh local,
        single-job and fleet sidecars. Each must report the same defects in the
        same order, except for the schema-specific OSDI rule and identity digest."""
        sidecars = [
            capture(self.tmp / "local"),
            self.finalize(self.envelope()),
            self.finalize(self.envelope(jobs=5)),
        ]
        sidecars.extend(json.loads(path.read_text(encoding="utf-8")) for path in committed_sidecar_paths())
        other = "20260202-000000-0000abc"
        schema_owns = {
            ei.SCHEMA: ["sidecar carries no OSDI build-manifest identity (osdi.manifest_sha256)",
                        "identity_sha256 does not match the recorded model closure and OSDI manifest (tampered or corrupt)"],
            ei.SCHEMA_RUNNER: ["sidecar carries no runner OSDI identity (osdi.source 'runner' with a non-empty osdi.digests map)",
                               "identity_sha256 does not match the recorded model closure and runner OSDI digests (tampered or corrupt)"],
        }
        malformed = "sidecar is malformed: models.files must be a non-empty list of {path, sha256}"
        relative = "sidecar model paths must be relative to the PDK install root (host paths cannot define identity)"
        unresolved = "model closure has unresolved includes: ['missing.lib']"
        source = f"incompatible: record was run against configured source 'elsewhere', sim/pdk.json now says {PIN['source']!r}"
        release = f"incompatible: observed install release '0.2.9' is not the configured release {PIN['release_tag']!r}"
        simulator = f"incompatible: observed simulator 'ngspice-45', floor ngspice-{PIN['osdi_toolchain']['ngspice_min_major']}"
        bound, own_rules, digest, own_record = object(), object(), object(), object()

        def escape(side):
            side["models"]["files"][0]["path"] = "../" + side["models"]["files"][0]["path"]

        def lose_includes(side):
            side["models"]["unresolved"] = ["missing.lib"]

        def dead_osdi(side):
            if side["schema"] == ei.SCHEMA_RUNNER:
                side["osdi"]["source"] = "manifest"
            else:
                side["osdi"]["manifest_sha256"] = None

        def tamper(side):
            side["identity_sha256"] = "0" * 64

        def other_pin(side):
            side["configured"]["source"] = "elsewhere"
            side["observed"].update(release_marker="0.2.9", ngspice="ngspice-45")

        cases = [
            ("none", [], own_record, []),
            ("a malformed file list, beside every other defect",
             [escape, lose_includes, dead_osdi, tamper, other_pin, lambda d: d["models"].update(files=[])], other, [malformed]),
            ("a file hash that is not a sha256", [lambda d: d["models"]["files"][0].update(sha256="nothex")], other, [malformed]),
            ("a host path in the closure", [escape], own_record, [relative, digest]),
            ("an unresolved include", [lose_includes], own_record, [unresolved]),
            ("a sidecar bound to another record", [], other, [bound]),
            ("an incompatible simulator", [lambda d: d["observed"].update(ngspice="ngspice-45")], own_record, [simulator]),
            ("another source and release", [other_pin], own_record, [source, release, simulator]),
            ("a dead OSDI identity", [dead_osdi], own_record, [own_rules]),
            ("a tampered identity digest", [tamper], own_record, [digest]),
            ("every shared defect at once", [lose_includes, other_pin], other, [unresolved, bound, source, release, simulator]),
            ("every defect at once", [escape, lose_includes, dead_osdi, tamper, other_pin], other,
             [relative, unresolved, own_rules, bound, source, release, simulator]),
        ]
        for side in sidecars:
            for name, defects, asked, expected in cases:
                with self.subTest(schema=side["schema"], record=side["record_id"], defect=name):
                    bad = copy.deepcopy(side)
                    for defect in defects:
                        defect(bad)
                    asked = side["record_id"] if asked is own_record else asked
                    want = []
                    for item in expected:
                        if item is bound:
                            item = f"sidecar is bound to record {side['record_id']!r}, not {asked!r}"
                        elif item is own_rules:
                            want += schema_owns[side["schema"]]
                            continue
                        elif item is digest:
                            item = schema_owns[side["schema"]][1]
                        want.append(item)
                    self.assertEqual(ei.verify(bad, PIN, asked), want)

    def test_cli_capture_staged_finalize_batch_and_verify_roundtrip(self):
        import batch_fixtures as F
        env_path, begin_path, out_path = self.tmp / "e.json", self.tmp / "b.json", self.tmp / "s.json"
        env_path.write_text(json.dumps(F.build_envelope(self.root, self.repo, self.DECK)), encoding="utf-8")
        common = ["--pdk-root", str(self.root), "--pdk", self.PDK, "--pin", str(HERE.parent / "pdk.json"), "--record-id", RID]
        self.assertEqual(ei.main(["capture-staged", *common, "--out", str(begin_path)]), 0)
        self.assertEqual(ei.main(["capture-staged", *common, "--out", str(begin_path)]), 1)  # never overwrites
        def finalize_argv(out):
            return ["finalize-batch", "--before", str(begin_path), "--envelope", str(env_path), *common,
                    "--repo-root", str(self.repo), "--out", str(out)]
        self.assertEqual(ei.main(finalize_argv(out_path)), 0)
        self.assertEqual(ei.main(finalize_argv(out_path)), 1)  # append-only
        self.assertEqual(ei.main(["verify", "--sidecar", str(out_path), "--pin", str(HERE.parent / "pdk.json"),
                                  "--record-id", RID]), 0)
        # a refused envelope writes nothing, even to a fresh path
        bad = self.envelope(variant="digest_block_null")
        env_path.write_text(json.dumps(bad), encoding="utf-8")
        never = self.tmp / "never.json"
        self.assertEqual(ei.main(finalize_argv(never)), 1)
        self.assertFalse(never.exists())


if __name__ == "__main__":
    unittest.main()
