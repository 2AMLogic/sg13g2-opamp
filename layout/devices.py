"""Device primitives for this block's four device flavours, as ``klt gen`` wrappers.

``design/netlist/opamp_core.spice`` instantiates exactly four device
flavours -- ``sg13_lv_nmos``, ``sg13_lv_pmos``, ``cap_cmim`` and ``rppd`` --
and this module is the one place that turns each into drawn geometry. It
does so by invoking ``klt gen`` rather than drawing the devices by hand:

* ``sg13_lv_nmos`` / ``sg13_lv_pmos`` -> ``klt gen mos_array`` with
  ``flavor="nfet"`` / ``"pfet"``;
* ``cap_cmim`` -> ``klt gen cap_array``;
* ``rppd`` -> ``klt gen res_array`` with ``flavor="rppd"``.

**Why generators and not hand-drawn primitives.** Verified on this host
against ``klt 0.6.0+g9c11986ad447`` on 2026-09-28: all three of those
generator invocations resolve the ``ihp-sg13g2`` family and draw this PDK's
own layer numbers -- ``mos_array`` draws ``Activ`` (1/0), ``GatPoly`` (5/0),
``Cont`` (6/0), ``Metal1`` (8/0) and, for ``flavor="pfet"``, ``NWell``
(31/0); ``cap_array`` draws ``MIM`` (36/0) over ``Metal5`` (67/0) with a
``Vmim`` (129/0) via up to ``TopMetal1`` (126/0), exactly the four layers the
curated deck's ``cap_cmim`` device class names. Each of the three streams is
independently ``klt drc --deck sg13g2`` clean. Device geometry is therefore
the part of this scaffold that does **not** need to be derived by hand, so it
isn't.

**What that claim is worth, and what it is not.** "Clean" above means clean
under **klayout-tools' own curated ``sg13g2`` starter deck** -- 62 rules at
deck content hash ``sha256:1c95db40...`` -- not under IHP's signoff deck,
which emits 111 distinct rule ids (plus its templated ``M2..M5``/``V2..V4``
families) from ``libs.tech/klayout/tech/drc/rule_decks/``. The curated deck
through klt 0.6.0 (43 rules) carried **no MIM rules at all**, so it could not
see that ``cap_array``'s sg13g2 output draws ``Metal5`` enclosing ``MIM`` by
0.50 um while IHP's own ``MIM.c`` requires 0.60 um
(``rule_decks/beol/6_11_mim.drc``, ``Mim_c = 0.6`` in
``rule_decks/sg13g2_tech_default.json``). Since deck hash ``1c95db40...`` it
checks that rule as ``metal5.enclosing.mim.1``, so ``klt drc --deck sg13g2``
now fails an unpatched ``cap_array``;
:data:`MIM_METAL5_ENCLOSURE_UM` records it so the caller can patch the bottom
plate, and ``layout/README.md`` states the caveat in full. Nothing here is a
signoff claim.

``klt`` is invoked as a subprocess, not imported: this repo pins a *deck*
revision, not a Python API, and the CLI's JSON report is the documented,
schema-versioned contract (``schema_version``, ``provenance``).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

#: PDK variant every generator call resolves. Matches ``sim/env.sh``'s own
#: ``PDK="${PDK:-ihp-sg13g2}"`` and ``sim/pdk.json``'s ``variant``.
PDK_VARIANT = "ihp-sg13g2"

#: Where to look for the PDK install when ``$PDK_ROOT`` is unset -- the same
#: candidate list, in the same order, that ``sim/env.sh`` searches, so a
#: layout regen and a testbench run cannot silently disagree about which
#: install is in use. ``klt pdk find`` also searches ``~/share/pdk`` on its
#: own, so an empty result here is not fatal.
PDK_ROOT_CANDIDATES = (
    "/usr/share/pdk",
    "/usr/local/share/pdk",
    "~/share/pdk",
    "~/.ciel",
    "~/.volare",
)

#: IHP's ``MIM.c``: minimum ``Metal5`` enclosure of ``MIM``, in microns.
#: Transcribed from the PDK's own signoff deck --
#: ``libs.tech/klayout/tech/drc/rule_decks/beol/6_11_mim.drc`` ("Rule MIM.c:
#: Min. Metal5 enclosure of MIM is 0.60 um"), value
#: ``drc_rules/Mim_c = 0.6`` in that deck's
#: ``rule_decks/sg13g2_tech_default.json``. klayout-tools' curated
#: ``sg13g2`` deck checks it as ``metal5.enclosing.mim.1`` since deck content
#: hash ``sha256:1c95db40...`` (klt 0.8.0 on); through 0.6.0 it transcribed
#: no MIM rule. It is transcribed here too because ``klt gen cap_array``
#: draws only 0.50 um and a caller that wants to clear IHP's rule has to
#: widen the bottom plate itself.
MIM_METAL5_ENCLOSURE_UM = 0.60

#: What ``klt gen cap_array`` actually draws for that enclosure, in microns
#: (measured from its own stream, klt 0.6.0+g9c11986ad447). Kept next to the
#: rule so the shortfall is arithmetic in the source, not prose in a README.
CAP_ARRAY_METAL5_ENCLOSURE_UM = 0.50


@dataclass(frozen=True)
class GeneratedDevice:
    """One ``klt gen`` invocation's result: the stream plus its report."""

    kind: str
    """Netlist device flavour drawn: ``sg13_lv_nmos``, ``sg13_lv_pmos``,
    ``cap_cmim`` or ``rppd``."""

    generator: str
    """``klt gen`` generator name (``mos_array`` / ``cap_array``)."""

    params: dict[str, object]
    """Params object passed to ``--params``, verbatim."""

    gds_path: Path
    """Stream ``klt gen`` wrote."""

    cell_name: str
    """Top cell inside that stream."""

    report: dict
    """Parsed ``--format json`` report (``schema_version``, ``bbox_um``,
    ``ports``, ``drc_hints``, ``provenance``, ...)."""

    @property
    def bbox_um(self) -> tuple[float, float, float, float]:
        b = self.report["bbox_um"]
        return (b["x0"], b["y0"], b["x1"], b["y1"])


def resolve_pdk_root() -> str | None:
    """``$PDK_ROOT`` if set, else the first candidate holding this variant."""
    env = os.environ.get("PDK_ROOT")
    if env:
        return env
    for candidate in PDK_ROOT_CANDIDATES:
        root = Path(candidate).expanduser()
        if (root / PDK_VARIANT / "libs.tech" / "klayout").is_dir():
            return str(root)
    return None


def require_klt(klt: str = "klt") -> str:
    """Absolute path to the ``klt`` executable, or a clear failure."""
    found = shutil.which(klt)
    if found is None:
        raise RuntimeError(
            f"{klt!r} is not on PATH. This scaffold drives device geometry "
            "through `klt gen`; install klayout-tools (see layout/README.md's "
            "'Regenerating' section) rather than hand-drawing the devices."
        )
    return found


def run_gen(
    generator: str,
    params: dict[str, object],
    out_gds: Path,
    cell_name: str,
    klt: str = "klt",
) -> dict:
    """Run one ``klt gen`` generator against the ``ihp-sg13g2`` PDK.

    Returns the parsed JSON report. Raises on a non-zero exit, on a report
    that is not JSON, and on any generator ``warnings`` -- a warning from a
    device generator is a statement that the drawn geometry is not what the
    params asked for, which must never pass silently into a committed GDS.
    """
    out_gds.parent.mkdir(parents=True, exist_ok=True)
    argv = [
        require_klt(klt),
        "gen",
        generator,
        "--pdk",
        PDK_VARIANT,
        "--params",
        json.dumps(params, sort_keys=True),
        "--cell-name",
        cell_name,
        "-o",
        str(out_gds),
        "--format",
        "json",
    ]
    pdk_root = resolve_pdk_root()
    if pdk_root is not None:
        argv += ["--pdk-root", pdk_root]

    proc = subprocess.run(argv, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise RuntimeError(
            f"`klt gen {generator}` failed (exit {proc.returncode}):\n"
            f"{proc.stderr.strip() or proc.stdout.strip()}"
        )
    try:
        report = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"`klt gen {generator}` did not emit JSON: {exc}\n{proc.stdout[:2000]}"
        ) from exc
    if report.get("warnings"):
        raise RuntimeError(
            f"`klt gen {generator}` warned, so the drawn geometry is not what "
            f"the params asked for: {report['warnings']}"
        )
    resolved = report.get("pdk", {}).get("variant")
    if resolved != PDK_VARIANT:
        raise RuntimeError(
            f"`klt gen {generator}` resolved PDK variant {resolved!r}, not "
            f"{PDK_VARIANT!r}; a sibling PDK's layer numbers would be drawn. "
            "Set $PDK_ROOT to an install containing ihp-sg13g2."
        )
    return report


# --------------------------------------------------------------------------- #
# The three device shapes
# --------------------------------------------------------------------------- #
def _mos(
    kind: str,
    flavor: str,
    w_um: float,
    l_um: float,
    cell_name: str,
    out_dir: Path,
    klt: str = "klt",
    *,
    rows: int = 1,
    cols: int = 1,
    dummy: int = 0,
    fingers: int = 1,
    topology: str = "common_centroid",
    guard_ring: bool = False,
) -> GeneratedDevice:
    # The keyword-only defaults (rows=cols=1, dummy=0, fingers=1, no guard
    # ring) are the plain single-device case. `layout/opamp_core` is the only
    # caller and passes every one of them explicitly: it draws each matched
    # pair as a one-row interdigitated array with dummy columns and the wide
    # devices as folded multi-finger ones. Keeping the parameters here rather
    # than in that generator means the call goes through the shared `run_gen`
    # validation (resolved-variant assert, warnings-are-fatal).
    params: dict[str, object] = {
        "w_um": w_um,
        "l_um": l_um,
        "rows": rows,
        "cols": cols,
        "dummy": dummy,
        "flavor": flavor,
        "gate_contact": True,
    }
    if fingers != 1:
        params["fingers"] = fingers
        # 'parallel' is the generator's own default, but state it: 'series'
        # would chain the fingers source-to-drain on uncontactable gates,
        # which is a different device entirely from a folded wide MOS.
        params["finger_topology"] = "parallel"
    if rows * cols > 1:
        params["topology"] = topology
    if guard_ring:
        params["add_guard_ring"] = True
    gds = out_dir / f"{cell_name}.gds"
    report = run_gen("mos_array", params, gds, cell_name, klt=klt)
    return GeneratedDevice(
        kind=kind,
        generator="mos_array",
        params=params,
        gds_path=gds,
        cell_name=cell_name,
        report=report,
    )


def lv_nmos(
    w_um: float, l_um: float, cell_name: str, out_dir: Path, klt: str = "klt", **kwargs
) -> GeneratedDevice:
    """``sg13_lv_nmos``: ``Activ`` + ``GatPoly`` with no ``NWell``.

    That absence *is* the device recognition: the curated deck's ``nfet``
    class requires ``Activ`` (1/0) and ``GatPoly`` (5/0) and **excludes**
    ``NWell`` (31/0) on both terminals (``klt deck devices --deck sg13g2``),
    mirroring IHP's own ``mos_extraction.lvs`` derivation of
    ``sg13_lv_nmos``.

    ``**kwargs`` are :func:`_mos`'s keyword-only array parameters (``rows``,
    ``cols``, ``dummy``, ``fingers``, ``topology``, ``guard_ring``); the
    defaults draw one bare unit device.
    """
    return _mos(
        "sg13_lv_nmos", "nfet", w_um, l_um, cell_name, out_dir, klt=klt, **kwargs
    )


def lv_pmos(
    w_um: float, l_um: float, cell_name: str, out_dir: Path, klt: str = "klt", **kwargs
) -> GeneratedDevice:
    """``sg13_lv_pmos``: the same stack, enclosed in an ``NWell`` (31/0).

    The well is drawn by the generator (``flavor="pfet"``), and it is the only
    thing distinguishing this from :func:`lv_nmos` in the curated deck's
    ``pfet`` class -- which *requires* ``NWell`` on both terminals. Note the
    curated deck transcribes **no** ``NWell`` rule of any kind, so a
    ``klt drc --deck sg13g2`` pass says nothing about the well; IHP's own deck
    emits four (``NW.b``, ``NW.b1``, ``NW.f1``, ``NW.f1.digibnd``). See
    ``layout/README.md``'s coverage disclosure.

    ``**kwargs`` are :func:`_mos`'s keyword-only array parameters.
    """
    return _mos(
        "sg13_lv_pmos", "pfet", w_um, l_um, cell_name, out_dir, klt=klt, **kwargs
    )


def cmim_cap(
    w_um: float, l_um: float, cell_name: str, out_dir: Path, klt: str = "klt"
) -> GeneratedDevice:
    """``cap_cmim``: one ``MIM`` (36/0) plate over ``Metal5`` (67/0).

    The netlist gives ``XCc`` as ``w=24.3u l=24.3u``; ``cap_array``'s params
    call the same two dimensions ``plate_w_um``/``plate_h_um``, and ``num=1``
    because ``XCc`` is a single unit cap, not a matched bank.
    """
    params: dict[str, object] = {
        "plate_w_um": w_um,
        "plate_h_um": l_um,
        "num": 1,
    }
    gds = out_dir / f"{cell_name}.gds"
    report = run_gen("cap_array", params, gds, cell_name, klt=klt)
    return GeneratedDevice(
        kind="cap_cmim",
        generator="cap_array",
        params=params,
        gds_path=gds,
        cell_name=cell_name,
        report=report,
    )


def rppd_res(
    w_um: float, l_um: float, cell_name: str, out_dir: Path, klt: str = "klt"
) -> GeneratedDevice:
    """``rppd``: one straight poly resistor body with contacted end pads.

    ``XRz`` is a single unit resistor, so ``num=1`` and no dummy elements.
    ``flavor="rppd"`` selects the 260 ohm/sq poly flavour (klayout-tools
    issues #463/#1451/#1550): the body draws ``GatPoly`` under ``pSD`` with
    the deck's resistor-identification markers, and ends in ``Metal1`` pads
    reported as ``R0_A``/``R0_B``. Its nominal resistance is the PDK
    symbol's own expression at ``res_typ``:
    ``70e-6 / w + 260 * l / (w + 6e-9)`` ohm.
    """
    params: dict[str, object] = {
        "width_um": w_um,
        "length_um": l_um,
        "num": 1,
        "dummy": 0,
        "flavor": "rppd",
    }
    gds = out_dir / f"{cell_name}.gds"
    report = run_gen("res_array", params, gds, cell_name, klt=klt)
    return GeneratedDevice(
        kind="rppd",
        generator="res_array",
        params=params,
        gds_path=gds,
        cell_name=cell_name,
        report=report,
    )


def patch_mim_bottom_plate(builder, placed) -> dict | None:
    """Widen a placed MIM cap's ``Metal5`` bottom plate to clear IHP's MIM.c.

    ``klt gen cap_array`` draws ``Metal5`` enclosing ``MIM`` by
    :data:`CAP_ARRAY_METAL5_ENCLOSURE_UM`; IHP's own ``MIM.c`` requires
    :data:`MIM_METAL5_ENCLOSURE_UM`. Through klt 0.6.0 the curated
    ``sg13g2`` deck carried no MIM rule and ``klt drc --deck sg13g2``
    reported the shortfall as clean; since deck content hash
    ``sha256:1c95db40...`` the same run fails it. Either way, rather than
    commit geometry known to violate the foundry rule, callers draw the
    extra 0.10 um themselves through this helper.

    ``builder`` is a :class:`builder.Builder` and ``placed`` the
    :class:`builder.Placed` it returned for the cap (duck-typed here so this
    module stays free of a ``klayout.db`` import).

    Returns the patch actually applied, or ``None`` if the generator's own
    enclosure already cleared the rule -- i.e. a future ``klt`` fixed it and
    this patch became a no-op rather than silently double-drawing.
    """
    mim = placed.layer_bbox.get(_L_MIM)
    m5 = placed.layer_bbox.get(_L_METAL5)
    if mim is None or m5 is None:
        raise RuntimeError(
            f"{placed.name}: expected both MIM (36/0) and Metal5 (67/0) in the "
            f"cap_array stream, got layers {sorted(placed.layer_bbox)}"
        )
    need = MIM_METAL5_ENCLOSURE_UM
    have = min(
        mim[0] - m5[0],
        mim[1] - m5[1],
        m5[2] - mim[2],
        m5[3] - mim[3],
    )
    if have >= need:
        return None
    want = (mim[0] - need, mim[1] - need, mim[2] + need, mim[3] + need)
    patched = (
        min(m5[0], want[0]),
        min(m5[1], want[1]),
        max(m5[2], want[2]),
        max(m5[3], want[3]),
    )
    builder.box(_L_METAL5, *patched)
    return {
        "rule": "MIM.c (metal5.enclosing.mim.1 in the curated deck since 1c95db40)",
        "required_enclosure_um": need,
        "generator_enclosure_um": round(have, 6),
        "patched_metal5_bbox_um": [round(v, 6) for v in patched],
    }


#: Layer pairs :func:`patch_mim_bottom_plate` needs, spelled locally so this
#: module does not import :mod:`sg13g2_layers` (which it otherwise has no use
#: for). Both are cited there: ``sg13g2.lyp`` 'MIM.drawing' / 'Metal5.drawing',
#: cross-checked against the curated deck's ``cap_cmim`` device class.
_L_MIM = (36, 0)
_L_METAL5 = (67, 0)


def patch_tm1_strap_reach(builder, placed, reach_top_um) -> dict | None:
    """Extend a placed MIM cap's ``TopMetal1`` strap up to ``reach_top_um``.

    ``klt gen cap_array`` ends its ``TopMetal1`` strap a fixed overshoot above
    its own cell, so the strap top tracks the plate size: at 25.3 um it
    reached y = 30.44 in ``opamp_core`` and met the ``cc_c4`` via landing pad
    (29.78..31.42), while at 24.3 um it stops at 29.44 -- 0.34 um short, an
    open on ``cc_rz``. Rather than move the ``cc_c4`` track (wedged at
    ``d2_c4`` + 1.0 um) or the nulling resistor, the caller draws the missing
    strap column itself: the strap's own x span and width, from its own top
    edge to ``reach_top_um``. The extension crosses no other conductor on
    ``TopMetal1`` -- the strap is the only TopMetal1 geometry in the block.

    ``builder`` is a :class:`builder.Builder` and ``placed`` the
    :class:`builder.Placed` it returned for the cap (duck-typed here so this
    module stays free of a ``klayout.db`` import, like its sibling above).

    Returns the patch applied, or ``None`` when the strap already reaches
    ``reach_top_um`` -- a future ``klt`` that lengthens the strap makes this
    a no-op rather than double-drawing.
    """
    tm1 = placed.layer_bbox.get(_L_TOPMETAL1)
    if tm1 is None:
        raise RuntimeError(
            f"{placed.name}: expected TopMetal1 (126/0) in the cap_array "
            f"stream, got layers {sorted(placed.layer_bbox)}"
        )
    if tm1[3] >= reach_top_um:
        return None
    builder.box(_L_TOPMETAL1, tm1[0], tm1[3], tm1[2], reach_top_um)
    return {
        "rule": "cc_rz connectivity (issue #430: strap short of cc_c4 landing)",
        "generator_strap_top_um": round(tm1[3], 6),
        "reach_top_um": round(reach_top_um, 6),
        "patched_strap_bbox_um": [
            round(v, 6) for v in (tm1[0], tm1[3], tm1[2], reach_top_um)
        ],
    }


#: :func:`patch_tm1_strap_reach`'s layer, spelled locally for the same reason
#: as the pair above: ``sg13g2.lyp`` 'TopMetal1.drawing', cross-checked
#: against the curated deck's MIM top-routing class.
_L_TOPMETAL1 = (126, 0)


# --------------------------------------------------------------------------- #
# Signoff DRC over a committed stream
# --------------------------------------------------------------------------- #
def klt_drc_json(gds: Path, klt: str = "klt") -> dict:
    """Spawn ``klt drc --deck sg13g2 --format json`` and return the parsed report.

    The one implementation of the spawn-and-parse step shared by
    :func:`run_drc` and the scratch paths in ``layout/opamp_core``. Raises
    ``RuntimeError`` (carrying stderr) instead of a bare ``JSONDecodeError``
    when ``klt``'s stdout is not JSON, so a crashed ``klt`` says what went
    wrong rather than silently discarding its error output.
    """
    argv = [
        require_klt(klt),
        "drc",
        str(gds),
        "--deck",
        "sg13g2",
        "--format",
        "json",
    ]
    proc = subprocess.run(argv, capture_output=True, text=True, check=False)
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"`klt drc` did not emit JSON (exit {proc.returncode}): {exc}\n"
            f"{proc.stderr.strip()}\n{proc.stdout[:2000]}"
        ) from exc


def run_drc(
    gds: Path,
    report: Path,
    committed_gds: Path,
    repo_root: Path,
    klt: str = "klt",
) -> dict:
    """``klt drc --deck sg13g2 --format json`` over ``gds``, written to ``report``.

    The one implementation of the report shaping used by ``layout/opamp_core``
    (an earlier second generator carried a line-for-line copy until issue #52
    moved it here). Same argument as
    :func:`patch_mim_bottom_plate`: the report shaping below (the ``file``
    rewrite in particular) is what makes the byte-for-byte regeneration
    criterion hold, so it must have exactly one implementation or the two
    copies drift and only one of the two committed reports stays reproducible.
    The spawn-and-parse step itself lives in :func:`klt_drc_json`, shared
    with the scratch paths.

    The report's ``file`` field is rewritten to ``committed_gds``'s path
    relative to ``repo_root`` -- ``klt`` records the path it was handed, and
    embedding either this host's absolute paths or (under ``--check``) a temp
    directory would make byte-for-byte regeneration unachievable. That is why
    ``committed_gds`` is a separate parameter from ``gds`` rather than derived
    from it: under ``--check`` the caller hands ``gds`` a scratch copy in a
    temp dir and still wants the committed stream's repo-relative path
    recorded. Every other field, including ``provenance.input.content_hash``
    (the stream's own sha256), is left exactly as ``klt`` emitted it.
    """
    data = klt_drc_json(gds, klt)
    data["file"] = str(committed_gds.relative_to(repo_root))
    report.parent.mkdir(parents=True, exist_ok=True)
    report.write_text(json.dumps(data, indent=2, sort_keys=False) + "\n")
    return data
