#!/usr/bin/env python3
"""Build and read the `klt sim` requests behind measure_openloop_ac.sh.

  klt_measure.py build   <dut-netlist> <artifacts-dir>
  klt_measure.py convert <ac-request.json> <op-request.json>
                         <ac-envelope.json> <op-envelope.json>   -> stdout

`build` writes, into <artifacts-dir>, a circuit body (the committed open-loop
AC bench, sim/open-loop-ac/klt/tb_openloop_ac.body.spice, with its DUT include
re-pointed at <dut-netlist>) and the AC and OP `klt sim` requests next to it.
A flat DUT is included as-is; a `.SUBCKT` DUT (the netlist `klt pex` extracts)
is included and instantiated as `Xdut` with pins matched BY NAME to the bench
nodes (vdd vss inn inp out ibias). Internal-node measurements (d1/d2/tail) are
dropped from the OP request so BOTH legs run the identical bench. Returns a
summary: `netlist_sha256` is the deck digest klt records as
`provenance.input.content_hash` (the deck embeds the DUT's absolute path, so
it reproduces only from the checkout that built it), `deck_content_sha256` is
the path-independent digest of the same deck (issue #460).

`convert` joins the two envelopes on (process, vdd, vinp, temperature) and prints the
measurement document `klt pex --measure-command` expects. Each envelope is
checked against the request `build` generated for its leg: the same corners,
and every requested measurement on every graded corner. The run verdict must
be `pass`, `pass_partial`, `fail`, or `inconclusive`. Invalid corner statuses,
missing or non-finite graded values, duplicates, grid mismatches, and
non-regulating DC points on graded corners exit 1 with no document. The run
verdict must be `inconclusive` exactly when it includes an inconclusive corner
(issue #768). A corner `klt sim` graded `inconclusive` (its `options.fail_on_diagnostic` fired,
e.g. a DC point recovered by source stepping after gmin stepping failed) gives
no number even when the envelope holds a finite one -- every row taken from
that leg is `value: null` with a `message` naming the leg and the diagnostic,
which `klt pex` grades `error`, never a pass. An inconclusive OP corner also
withholds the AC rows: the DC regulation check cannot vouch for it.

  klt_measure.py accept  <ac|op> <request.json> <envelope.json>

`accept` checks a leg after `klt sim` exits 4. It uses the same envelope
validation as `convert`, requires an `inconclusive` run verdict, and names the
carried corners on stderr.

Environment (optional): SG13G2_PEX_POINTS="mos_tt:27:1.20" restricts the grid to
those points (debug probe). KLT_PEX_SIM_BACKEND overrides the requests' own
`"backend": "batch"` (the shared-host rule is that grids go to the batch fleet).
"""
import hashlib
import json
import math
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
TOOLS = os.path.normpath(os.path.join(HERE, "..", "tools"))
if TOOLS not in sys.path:
    sys.path.insert(0, TOOLS)
from klt_envelope import finite  # noqa: E402

# The one bench definition, shared with the pre-layout leg (sim/open-loop-ac).
KLT_DIR = os.path.join(HERE, "..", "open-loop-ac", "klt")
PINS = ("vdd", "vss", "inn", "inp", "out", "ibias")
DROP_NODES = re.compile(r"\bv\((d1|d2|tail)\)")
AC_ROWS = ("av0_db", "gbw_hz", "pm_deg")
ROWS = AC_ROWS + ("iq_a",)


def fmt_vdd(v):
    return f"{float(v):.2f}"


def parse_points(spec):
    pts = set()
    for tok in spec.split():
        c, t, v = tok.split(":")
        pts.add((c, float(t), round(float(v), 4)))
    return pts


def sha256_file(path):
    with open(path, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def restrict_corners(req, spec, caller="klt_measure"):
    """Keep only the grid axes SG13G2_PEX_POINTS names, in place; return the
    corner count. Loud: a spec that matches no axis of the grid exits."""
    pts = parse_points(spec)
    cs = req["corners"]
    vdds, vinps = cs["supply_v"]["vdd"], cs["supply_v"]["vinp"]
    keep_v = [i for i, v in enumerate(vdds) if any(round(v, 4) == p[2] for p in pts)]
    keep_t = [t for t in cs["temperature_c"] if any(float(t) == p[1] for p in pts)]
    keep_p = [p for p in cs["process"] if any(p["name"] == q[0] for q in pts)]
    if not (keep_v and keep_t and keep_p):
        sys.exit(f"{caller}: SG13G2_PEX_POINTS={spec!r} matches no grid axis")
    cs["supply_v"] = {"vdd": [vdds[i] for i in keep_v], "vinp": [vinps[i] for i in keep_v]}
    cs["temperature_c"], cs["process"] = keep_t, keep_p
    return len(keep_p) * len(keep_t) * len(keep_v)


def dut_include(dut):
    return f'.include "{dut}"'


def dut_lines(dut):
    """Return (include+instance lines, pin list or None)."""
    text = open(dut).read()
    m = re.search(r"^\s*\.subckt\s+(\S+)\s+(.*)$", text, re.I | re.M)
    inc = dut_include(dut)
    if not m:
        return [inc]
    name, pins = m.group(1), m.group(2).split()
    low = [p.lower() for p in pins]
    missing = [p for p in PINS if p not in low]
    if missing:
        sys.exit(f"klt_measure: .SUBCKT {name} has no pin(s) {missing} (pins: {pins})")
    return [inc, "Xdut " + " ".join(low) + " " + name]


def deck_content_sha256(body_text, dut):
    """Return the sha256 of a built deck with its DUT include path replaced by
    `<DUT:sha256(dut)>`.

    klt records the sha256 of the deck as written (`provenance.input.
    content_hash`), and that deck carries the DUT's absolute path, so the
    digest reproduces only from the checkout that built the deck. With the
    path replaced by a digest of the DUT's bytes this is a function of the
    bench and the DUT content alone. `dut` is the path exactly as the deck's
    include line carries it (the generators write it absolute). Loud: the
    deck must carry exactly the one include line `dut_lines` wrote for `dut`.
    """
    lines = body_text.split("\n")
    hits = [i for i, line in enumerate(lines) if line == dut_include(dut)]
    if len(hits) != 1:
        sys.exit(f"klt_measure: deck has {len(hits)} DUT .include lines for {dut}, expected 1")
    lines[hits[0]] = f'.include "<DUT:{sha256_file(dut)}>"'
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def build(dut, art):
    dut = os.path.abspath(dut)
    if not os.path.isfile(dut) or os.path.getsize(dut) == 0:
        sys.exit(f"klt_measure: DUT netlist not found/empty: {dut}")
    os.makedirs(art, exist_ok=True)
    body = open(os.path.join(KLT_DIR, "tb_openloop_ac.body.spice")).read()
    new, n = re.subn(r"^\.include\s+\S*opamp_core\.spice\s*$",
                     "\n".join(dut_lines(dut)), body, flags=re.M)
    if n != 1:
        sys.exit("klt_measure: bench body has no single DUT .include line")
    body_path = os.path.join(art, "tb_openloop_ac.body.spice")
    open(body_path, "w").write(new)

    pts_spec = os.environ.get("SG13G2_PEX_POINTS")
    for fname in ("openloop_ac.request.json", "openloop_op.request.json"):
        req = json.load(open(os.path.join(KLT_DIR, fname)))
        req.pop("_comment", None)
        req["netlist"] = "tb_openloop_ac.body.spice"
        if "KLT_PEX_SIM_BACKEND" in os.environ:
            req["backend"] = os.environ["KLT_PEX_SIM_BACKEND"]
        if fname.startswith("openloop_op"):
            req["measurements"] = [
                m for m in req["measurements"]
                if not DROP_NODES.search(m["expr"])
                and m["name"] not in ("vd1_dc_v", "vd2_dc_v", "vtail_dc_v", "vibias_dc_v")]
            # Iq is graded by check_bounds.py against the ratified bound, not here.
            for m in req["measurements"]:
                if m["name"] == "ivdd_total_a":
                    m.pop("limits", None)
        if pts_spec:
            restrict_corners(req, pts_spec)
        json.dump(req, open(os.path.join(art, fname), "w"), indent=1)
    reqs = ("openloop_ac.request.json", "openloop_op.request.json")
    return {"netlist": body_path, "netlist_sha256": sha256_file(body_path),
            "deck_content_sha256": deck_content_sha256(new, dut), "dut": dut,
            "dut_sha256": sha256_file(dut), "requests": [os.path.join(art, f) for f in reqs]}


def diagnostics_text(c):
    """A corner's diagnostics as `code: message; ...` -- the text a carried
    row's `message` names the diagnostic by."""
    return "; ".join(f"{d.get('code', '')}: {d.get('message', '')}".strip()
                     for d in c.get("diagnostics", []))


def request_spec(path):
    """-> ({(process, vdd, vinp, temp)}, {measurement name}): the corners and
    measurements a generated `klt sim` request asks for."""
    with open(path) as f:
        req = json.load(f)
    cs = req["corners"]
    supply = cs["supply_v"]
    # klt sweeps the two supplies together by index.
    biases = list(zip(supply["vdd"], supply["vinp"], strict=True))
    keys = {(p["name"], vdd, vinp, t) for p in cs["process"]
            for vdd, vinp in biases for t in cs["temperature_c"]}
    return keys, {m["name"] for m in req["measurements"]}


def _corners(path, what, spec):
    """-> (envelope, {(process, vdd, vinp, temp): (values, why)}). `values` is the
    corner's finite graded measurements, or None for an `inconclusive` corner,
    whose `why` is its diagnostics text. `spec` is the leg's `request_spec`.
    Everything else exits."""
    grid, requested = spec
    try:
        with open(path) as f:
            env = json.load(f)
    except (OSError, ValueError) as e:
        sys.exit(f"klt_measure: {what} envelope unreadable: {path} ({e})")
    if "error" in env:
        sys.exit(f"klt_measure: {what} klt sim error: {env['error'].get('message')}")
    out = {}
    for c in env.get("corners", []):
        supply = c["supply_v"]
        key = (c["process"], supply.get("vdd"), supply.get("vinp"), c["temperature_c"])
        if set(supply) != {"vdd", "vinp"} or key not in grid:
            sys.exit(f"klt_measure: {what} corner {c.get('corner_id')} with supplies {supply} "
                     "is outside the requested grid")
        if key in out:
            sys.exit(f"klt_measure: {what} corner {c.get('corner_id')} reported twice")
        names = [m["name"] for m in c["measurements"]]
        if len(set(names)) != len(names):
            dup = next(n for n in names if names.count(n) > 1)
            sys.exit(f"klt_measure: {what} corner {c['corner_id']}: {dup} reported twice")
        status = c.get("status")
        if status == "inconclusive":
            # Carried, not graded: whatever numbers the envelope holds are not
            # cited, so they are not even read (issue #768).
            out[key] = (None, diagnostics_text(c) or "no diagnostic recorded")
            continue
        if status not in ("pass", "fail"):
            sys.exit(f"klt_measure: {what} corner {c.get('corner_id')} status={status}: "
                     f"{diagnostics_text(c)[:300]}")
        vals = {}
        for m in c["measurements"]:
            v = m.get("value")
            if not finite(v):
                sys.exit(f"klt_measure: {what} corner {c['corner_id']}: {m['name']} has no finite value ({m.get('status')})")
            vals[m["name"]] = v
        missing = requested - vals.keys()
        if missing:
            sys.exit(f"klt_measure: {what} corner {c['corner_id']}: missing {', '.join(sorted(missing))}")
        out[key] = (vals, "")
    if len(out) != len(grid):
        sys.exit(f"klt_measure: {what} corners differ from the request: measured {len(out)}, "
                 f"requested {len(grid)}")
    run_status = env.get("status")
    if run_status not in ("pass", "pass_partial", "fail", "inconclusive"):
        sys.exit(f"klt_measure: {what} unsupported run status {run_status!r}")
    has_inconclusive = any(vals is None for vals, _ in out.values())
    if run_status == "inconclusive" and not has_inconclusive:
        sys.exit(f"klt_measure: {what} run status 'inconclusive' with no inconclusive corner")
    if has_inconclusive and run_status != "inconclusive":
        sys.exit(f"klt_measure: {what} run status {run_status!r} with inconclusive corners")
    return env, out


def null_rows(names, why):
    """Rows for measurements this corner cannot cite: `klt pex` grades a
    value-less row `error` (never a pass) and surfaces `message` in delta[].error."""
    return [{"name": n, "value": None, "message": why} for n in names]


def accept(what, path, spec):
    """After exit 4, require a valid envelope whose own verdict is `inconclusive`,
    with at least one inconclusive corner. Exit 4 also covers a run graded
    `error` or `not_checked`, which the corner statuses alone need not show."""
    what = what.upper()
    env, corners = _corners(path, what, spec)
    if env["status"] != "inconclusive":
        sys.exit(f"klt_measure: {what} exited 4 with no inconclusive corner (run status {env['status']!r})")
    for (proc, vdd, _vinp, temp), (vals, why) in sorted(corners.items()):
        if vals is None:
            sys.stderr.write(f"klt_measure: {what} corner {proc}/{fmt_vdd(vdd)}V/{int(temp)}C "
                             f"graded inconclusive, carried as null rows: {why}\n")


def convert(ac_path, op_path, specs, out=sys.stdout):
    ac_env, ac = _corners(ac_path, "AC", specs[0])
    op_env, op = _corners(op_path, "OP", specs[1])
    if set(ac) != set(op) or not ac:
        sys.exit(f"klt_measure: AC and OP envelopes cover different corners ({len(ac)} vs {len(op)})")
    corners = []
    for key in sorted(ac):
        proc, vdd, vinp, temp = key
        a, a_why = ac[key]
        o, o_why = op[key]
        corner_id = f"{proc}/{fmt_vdd(vdd)}V/{int(temp)}C"
        ac_carry = f"AC leg graded inconclusive: {a_why}" if a is None else ""
        if o is None:
            # An inconclusive OP corner: the DC regulation check cannot vouch
            # for it, so no number is emitted for any of its four rows.
            op_carry = f"OP leg graded inconclusive: {o_why}"
            why = "; ".join(w for w in (ac_carry, op_carry) if w)
            rows = null_rows(ROWS, f"{why}; the DC regulation check cannot vouch for this corner")
            corners.append({"corner_id": corner_id, "measurements": rows})
            continue
        vout = o["vout_dc_v"]
        # vout-only DC sanity, deliberately NOT the shared op_pass predicate
        # (sim/tools/op_sanity.py, issue #380): this check sys.exit()s the
        # whole conversion on a non-regulating point ("loud, never partial")
        # rather than recording a 0/1, and the OP request drops d1/d2/tail
        # (DROP_NODES) so BOTH legs run the identical bench -- a .SUBCKT DUT
        # from klt pex hides internal nodes, so the rail window cannot span
        # them here.
        if abs(vout - vinp) > 0.15 * vdd or not (0.02 * vdd <= vout <= 0.98 * vdd):
            sys.exit(f"klt_measure: {proc}/{vdd}V/{temp}C: non-regulating DC point (vout={vout:.4g} V, vcm={vinp:.4g} V)")
        iq = {"name": "iq_a", "value": o["ivdd_total_a"]}
        if a is None:
            # Only AC is inconclusive: its three rows carry no value; the
            # graded OP value is kept.
            rows = null_rows(AC_ROWS, ac_carry) + [iq]
        else:
            pm = 180.0 + math.degrees(a["phase_at_ugf_rad"])
            rows = [{"name": "av0_db", "value": a["av0_db"]},
                    {"name": "gbw_hz", "value": a["gbw_hz"]},
                    {"name": "pm_deg", "value": pm}, iq]
        corners.append({"corner_id": corner_id, "measurements": rows})
    json.dump({"corners": corners}, out, indent=1, allow_nan=False)
    out.write("\n")
    remote = [e.get("environment", {}).get("remote") for e in (ac_env, op_env)]
    for r in remote:
        if r:
            sys.stderr.write(f"klt_measure: batch job {r.get('job_id')} ({r.get('state')})\n")


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "build":
        build(sys.argv[2], sys.argv[3])
    elif len(sys.argv) == 5 and sys.argv[1] == "accept":
        accept(sys.argv[2], sys.argv[4], request_spec(sys.argv[3]))
    elif len(sys.argv) == 6 and sys.argv[1] == "convert":
        convert(sys.argv[4], sys.argv[5], [request_spec(p) for p in sys.argv[2:4]])
    else:
        sys.exit(__doc__)
