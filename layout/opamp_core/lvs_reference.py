#!/usr/bin/env python3
"""Emit the plain-element LVS reference netlist ``klt lvs`` compares against.

``design/netlist/opamp_core.spice`` is a *simulation-form* netlist: ten
instances (``XM1``..``XM7``, ``XMbias``, ``XCc``, ``XRz``). Since DR 0008 (issue
#237) each MOS card is written as the layout draws it -- the matched pairs
as ``w=<unit> ng=1 m=2``, the two wide devices as ``w=<total> ng=<fingers>
m=1`` -- where it used to carry nine lumped ``ng=1 m=1`` devices. What the
schematic still does not name are the structures the layout adds around
those cards: ``layout/opamp_core/
generate.py`` draws each matched pair as a ``B A A B`` interdigitated array
of the pair's unit devices plus two dummy columns, and each wide device
as a folded multi-finger MOS -- so extraction sees **33** devices (the dummy
columns are dropped, see below) where the schematic names **10**. ``klt lvs`` offers exactly one built-in for that gap,
``options.combine_devices``, and on this block it does not work: KLayout's
own ``Netlist.combine_devices()`` trips an internal-consistency error on the
arrays' partial-match groups (matched-vs-dummy sharing three of four
terminals), measured and reported as klayout-tools issue #1185 -- the same
finding this repo's #57 recorded as its measured baseline, finding 3.

The route this script takes is the one klt itself established for folded
devices: its ``reference.form: "subckt-call"`` converter expands a
``nf>1`` MOS call into ``nf`` parallel unit-width plain-element ``M`` cards
(``netlist_normalize._expand_mos_fingers``, klayout-tools #1487 -- one card
per drawn finger, ``W = w_total / nf``, is "the same per-finger width a real
drawn multi-finger layout extracts as", that module's own words). This
script applies the identical expansion to **every** card, reading ``w``,
``ng`` and ``m`` off the netlist card itself (``m * ng`` fingers of width
``w / ng``), plus the Miller cap; the arrays' dummy columns are not listed
(see below). :func:`generate.verify_against_netlist` runs first and holds
every card's ``w``/``ng``/``m`` to the layout's own tables
(:data:`generate.drawn_form`), so the reference can never describe an
array topology the layout does not draw, and a card that is not the drawn
unit is refused rather than expanded.

The Miller capacitor gets a real ``C`` value, not the ``0`` placeholder the
subckt-call converter emits (klayout-tools #1907 -- that form excludes the
placeholder from the compare on both sides, so capacitance is paired on
topology alone; #57's finding 1). The value is the PDK's own ``cmim`` model
applied to the schematic's own plate geometry -- ``C = A*CJ + P*CJSW`` with
``CJ = 1.5e-15`` F/um^2 (``cornerCAP.lib``'s typical-corner ``cap_carea``)
and ``CJSW = 4.0e-17`` F/um (``cmim_core``'s ``CJSW = 40E-18``), both
transcribed in the curated sg13g2 deck's ``cap_cmim`` device entry -- the
same coefficients, and the same ``A``/``P``, the layout side extracts, so
agreement here is the model agreeing with itself on both sides of the same
geometry, not a number copied from the layout's report.

The nulling resistor gets the same treatment: ``R`` is the deck's ``rppd``
model applied to the schematic's own geometry -- the sheet term ``260 *
L / (W + 0.006)`` plus the end term ``70 / W`` -- and ``A``/``P`` are the
drawn body's area and perimeter, which klt compares alongside ``R``.

Card shapes mirror klt's own converter byte-for-byte (``M<n> d g s b nfet
L=..U W=..U`` / ``C<n> a b <farads> cap_cmim A=..P P=..U``, values rounded
to 6 decimals, no trailing zeros, ``U``/``P`` unit suffixes) -- see
``netlist_normalize._format_um``/``._format_um2``.

Usage (from the repo root)::

    python3 layout/opamp_core/lvs_reference.py                   # regenerate
    python3 layout/opamp_core/lvs_reference.py --check           # diff only
    python3 layout/opamp_core/lvs_reference.py --negative-control

Output is byte-for-byte deterministic (plain text, no timestamps), so
``--check`` fails only when the netlist cards, the arrays or the cap model
coefficients actually changed.
"""

from __future__ import annotations

import argparse
import filecmp
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
LAYOUT_DIR = HERE.parent
REPO_ROOT = LAYOUT_DIR.parent
sys.path.insert(0, str(LAYOUT_DIR))
sys.path.insert(0, str(HERE))

import devices  # noqa: E402
from generate import (  # noqa: E402
    CAP_L_UM,
    CAP_W_UM,
    CAP_BOTTOM_NET,
    CAP_TOP_NET,
    FOLDED,
    PAIRS,
    unit_geometry,
    RZ_BODY_NET,
    RZ_CC_NET,
    RZ_D2_NET,
    RZ_L_UM,
    RZ_W_UM,
    verify_against_netlist,
)

REFERENCE_PATH = HERE / "opamp_core.lvs_reference.spice"
REQUEST_PATH = HERE / "lvs_request.json"

#: PDK ``cmim`` model coefficients, transcribed from the curated sg13g2
#: deck's ``cap_cmim`` ``CapacitorDevice`` (``klayout_tools.decks.sg13g2``),
#: which itself transcribes them from the PDK's own model libraries -- see
#: the module docstring for the file-by-file provenance. These are *model*
#: constants, not measurements of this block.
CAP_AREA_F_UM2 = 1.5e-15  # CJ = cap_carea (cornerCAP.lib, typical corner)
CAP_PERIM_F_UM = 4.0e-17  # CJSW = 40E-18 (cmim_core)

#: PDK ``rppd`` resistor coefficients, transcribed the same way from the
#: curated sg13g2 deck's ``rppd`` ``ResistorDevice`` (IHP-Open-PDK
#: ``libs.tech/klayout/tech/lvs/rule_decks/res_extraction.lvs``):
#: ``rsh_rppd`` at the typical resistor corner (``res_typ``), the width
#: the sheet term is evaluated at (``W + width_offset``), and the
#: width-normalised end/contact term. klt (>= 0.9.0) reports the extracted
#: resistor's ``R`` with all three composed (``extract.py``
#: ``_corrected_resistor_r_ohm``) and compares ``A``/``P`` beside it, so the
#: reference card composes them in the same order.
RPPD_SHEET_OHM_SQ = 260.0
RPPD_WIDTH_OFFSET_UM = 0.006
RPPD_END_TERM_OHM_UM = 70.0

# The dummy columns ``generate.generate_devices`` draws (``dummy=1``: one at
# each end of every matched row, strapped to the body rail by
# :func:`generate.route_pair`) are deliberately NOT emitted as reference
# cards. They sit under the deck's ``dummy`` marker layer, and klt (>= 0.9.0)
# drops devices under that marker by contract -- they are matching geometry,
# not circuit (klayout-tools ``docs/cli/extract.md``, "Dummy devices: the
# ``dummy`` marker layer"; the extract reports ``dummy_devices_dropped``).
# They stay drawn and DRC-checked; only the LVS device compare skips them.

_MOS_CLASS = {"sg13_lv_nmos": "nfet", "sg13_lv_pmos": "pfet"}


def _fmt(value_um: float) -> str:
    """Microns -> klt's own card format: 6 decimals, no trailing zeros, ``U``.

    Mirrors ``netlist_normalize._format_um`` (via ``pdk_models``) exactly,
    so a future side-by-side of this file's cards against a real
    ``subckt-call`` conversion cannot differ on formatting.
    """
    text = f"{value_um:.6f}".rstrip("0").rstrip(".")
    return (text or "0") + "U"


def _fmt_um2(value_um2: float) -> str:
    """Square microns -> the same, with the ``P`` (1e-12 == um^2) suffix.

    Mirrors ``netlist_normalize._format_um2``: a value already in um^2 needs
    no numeric conversion, only the pico suffix.
    """
    text = f"{value_um2:.6f}".rstrip("0").rstrip(".")
    return (text or "0") + "P"


def _inst_base(inst: str) -> str:
    """``XM5`` -> ``M5``: drop the subckt-call ``X``, keep the M letter."""
    rest = inst[1:]
    return rest if rest[:1].upper() == "M" else "M" + rest


def _fingers(inst: str, l_um: float) -> tuple[str, int]:
    """One netlist MOS card as the plain-element fingers it expands to:
    (``L=..U W=..U`` of one finger, how many parallel finger cards).

    Read off the card itself: ``m * ng`` fingers, each of width ``w / ng``.
    For a pair card (``w=<unit> ng=1 m=2``) that is its two parallel units;
    for a folded card (``w=<total> ng=<fingers> m=1``) its fingers.
    :func:`verify_against_netlist` has already held both to what the layout
    draws (:func:`generate.drawn_form`).
    """
    w, ng, m = unit_geometry(inst)
    return f"L={_fmt(l_um)} W={_fmt(w / ng)}", m * ng


def build_reference() -> str:
    """The plain-element reference, as text. Raises if tables drift."""
    drift = verify_against_netlist()
    if drift:
        raise SystemExit(
            "the layout device tables disagree with "
            "design/netlist/opamp_core.spice:\n  " + "\n  ".join(drift)
        )

    lines = [
        "* Auto-generated by layout/opamp_core/lvs_reference.py -- DO NOT EDIT.",
        "* Source of device sizes/nets: design/netlist/opamp_core.spice (via",
        "* generate.PAIRS/generate.FOLDED, cross-checked at generation time).",
        "* Source of the expansion (33 drawn units vs 10 schematic instances):",
        "* generate.py's interdigitated matched arrays (unit columns; the dummy",
        "* columns are dropped by klt's dummy-marker contract, not listed here)",
        "* and folded multi-finger devices -- see lvs_reference.py's docstring",
        "* for why options.combine_devices cannot close that gap here.",
        "* Card shapes mirror klt's subckt-call converter (netlist_normalize).",
    ]
    for pair in PAIRS:
        cls = _MOS_CLASS[pair.flavour]
        for inst, drain, gate in (
            (pair.inst_a, pair.drain_a, pair.gate_a),
            (pair.inst_b, pair.drain_b, pair.gate_b),
        ):
            geometry, units = _fingers(inst, pair.l_um)
            for unit in range(units):
                lines.append(
                    f"{_inst_base(inst)}_u{unit} {drain} {gate} "
                    f"{pair.source_net} {pair.body_net} {cls} {geometry}"
                )
    for dev in FOLDED:
        cls = _MOS_CLASS[dev.flavour]
        geometry, fingers = _fingers(dev.inst, dev.l_um)
        for finger in range(fingers):
            lines.append(
                f"{_inst_base(dev.inst)}_f{finger} {dev.drain_net} "
                f"{dev.gate_net} {dev.source_net} {dev.body_net} {cls} {geometry}"
            )
    area = CAP_W_UM * CAP_L_UM
    perimeter = 2.0 * (CAP_W_UM + CAP_L_UM)
    cap_c = area * CAP_AREA_F_UM2 + perimeter * CAP_PERIM_F_UM
    lines.append(
        f"Cc {CAP_BOTTOM_NET} {CAP_TOP_NET} {cap_c:.5e} "
        f"cap_cmim A={_fmt_um2(area)} P={_fmt(perimeter)}"
    )
    rz_ohm = (
        RPPD_SHEET_OHM_SQ * RZ_L_UM / (RZ_W_UM + RPPD_WIDTH_OFFSET_UM)
        + RPPD_END_TERM_OHM_UM / RZ_W_UM
    )
    rz_area = RZ_L_UM * RZ_W_UM
    rz_perimeter = 2.0 * (RZ_L_UM + RZ_W_UM)
    lines.append(
        f"Rz {RZ_D2_NET} {RZ_CC_NET} {RZ_BODY_NET} {rz_ohm:.4f} "
        f"rppd L={_fmt(RZ_L_UM)} W={_fmt(RZ_W_UM)} "
        f"A={_fmt_um2(rz_area)} P={_fmt(rz_perimeter)}"
    )
    lines.append(".end")
    return "\n".join(lines) + "\n"


def negative_control(klt: str = "klt") -> int:
    """Prove the committed compare can *fail*, writing nothing to the repo.

    Perturbs one net in a scratch copy of this reference (the tail pair's
    shared source: ``vss`` -> ``vdd`` on XM5's units only), re-runs
    ``klt lvs`` against it in a temp dir, and asserts the verdict flips to
    ``mismatch`` naming real unmatched devices. An LVS whose reference
    cannot fail proves nothing -- the same discipline ``generate.py
    --negative-control`` applies to the connectivity self-check.
    """
    broken = build_reference().replace(
        f"{_inst_base(PAIRS[0].inst_a)}_u0 {PAIRS[0].drain_a} "
        f"{PAIRS[0].gate_a} {PAIRS[0].source_net} {PAIRS[0].body_net}",
        f"{_inst_base(PAIRS[0].inst_a)}_u0 {PAIRS[0].drain_a} "
        f"{PAIRS[0].gate_a} {'vdd'} {PAIRS[0].body_net}",
        1,
    )
    with tempfile.TemporaryDirectory(prefix="sg13g2-opamp-lvs-negctl-") as tmp:
        request = json.loads(REQUEST_PATH.read_text(encoding="utf-8"))
        # The committed request's paths are relative to the request file's
        # own directory, so the scratch copy needs the committed GDS beside
        # it -- the compare must run against the real layout, with only the
        # reference perturbed.
        shutil.copy2(
            HERE / request["layout"]["file"], Path(tmp) / request["layout"]["file"]
        )
        ref = Path(tmp) / "broken_reference.spice"
        ref.write_text(broken, encoding="utf-8")
        request["reference"]["netlist"] = ref.name
        req = Path(tmp) / "request.json"
        req.write_text(json.dumps(request, indent=2) + "\n", encoding="utf-8")
        proc = subprocess.run(
            [devices.require_klt(klt), "lvs", str(req), "--format", "json"],
            capture_output=True,
            text=True,
            cwd=tmp,
            check=False,
        )
        try:
            report = json.loads(proc.stdout)
        except json.JSONDecodeError:
            print(
                f"FAIL: klt lvs produced no JSON envelope (exit {proc.returncode}):"
                f"\n{proc.stdout[:500]}\n{proc.stderr[:500]}",
                file=sys.stderr,
            )
            return 1
        status = report.get("status")
        unmatched = sum(
            1
            for entry in report.get("mismatches", [])
            if entry.get("category") == "device.unmatched"
        )
        print(
            f"negative control: perturbed reference -> status={status} "
            f"mismatch_count={report.get('mismatch_count')} "
            f"device.unmatched entries={unmatched}"
        )
        if status != "mismatch":
            print(
                "FAIL: the committed LVS compare passed a deliberately broken "
                "reference, so a passing verdict from it means nothing",
                file=sys.stderr,
            )
            return 1
        print("OK: the committed LVS compare detects a perturbed reference net")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument(
        "--check",
        action="store_true",
        help="regenerate to a temp file and diff against the committed "
        "reference instead of overwriting it (exit 1 on drift)",
    )
    ap.add_argument(
        "--negative-control",
        action="store_true",
        help="prove the LVS compare detects a deliberately perturbed "
        "reference net (writes nothing to the repo)",
    )
    ap.add_argument("--klt", default="klt", help="klt executable (default: klt)")
    args = ap.parse_args(argv)

    if args.negative_control:
        return negative_control(args.klt)

    text = build_reference()
    if args.check:
        with tempfile.TemporaryDirectory(prefix="sg13g2-opamp-lvsref-") as tmp:
            out = Path(tmp) / REFERENCE_PATH.name
            out.write_text(text, encoding="utf-8")
            if not filecmp.cmp(out, REFERENCE_PATH, shallow=False):
                print(
                    f"FAIL: regenerated reference differs from committed "
                    f"{REFERENCE_PATH.relative_to(REPO_ROOT)}",
                    file=sys.stderr,
                )
                return 1
        print("OK: regenerated reference matches the committed one")
        return 0

    REFERENCE_PATH.write_text(text, encoding="utf-8")
    n_devices = sum(
        line.startswith("M") or line.startswith(("Cc ", "Rz "))
        for line in text.splitlines()
    )
    print(f"wrote {REFERENCE_PATH.relative_to(REPO_ROOT)} ({n_devices} device cards)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
