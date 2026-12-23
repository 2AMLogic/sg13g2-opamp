"""Load pinned per-point harness artifacts and two-pass output-swing evidence."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path

from common import (
    NOISE_PIN_KINDS,
    SLEW_PIN_KINDS,
    SWING_PIN_KINDS,
    SWING_TWO_PASS_KINDS,
    _referenced_snapshot_issue,
    normalized_netlist_hash,
    sha256_file,
)
from paths import mc_samples, noise_post, slew_post, swing_post, swing_two_pass


def _load_sample_population(repo: Path, key: str, ms: dict, expected: list, av0_source: dict | None, errors: list,
                            snapshot_rel: str) -> dict | None:
    """Pin-check and strictly parse each grid point's raw sample file, and join
    Av0 from the pinned deterministic record, which must have simulated the same
    circuit as this record's `netlist_snapshot`. None when anything is wrong."""
    n_err = len(errors)
    files = ms["files"]
    expected_ids = [pid for pid, _ in expected]
    for pid in sorted(set(files) - set(expected_ids)):
        errors.append(f"record {key}: samples pinned for {pid!r}, which is outside the expected grid")
    points: dict = {}
    for pid in expected_ids:
        entry = files.get(pid)
        if entry is None:
            errors.append(f"record {key}: point {pid}: no pinned sample file (every grid point needs one)")
            continue
        path = repo / entry["path"]
        if not path.is_file():
            errors.append(f"record {key}: point {pid}: missing sample file {entry['path']}")
            continue
        actual = sha256_file(path)
        if actual != entry["sha256"]:
            errors.append(
                f"record {key}: point {pid}: {entry['path']} does not match its selection pin "
                f"(pinned {entry['sha256']}, actual {actual}) -- re-select deliberately, "
                "never re-read silently"
            )
            continue
        try:
            n, ops, acs = mc_samples.read_samples(str(path))
        except (mc_samples.SampleError, OSError, UnicodeDecodeError) as exc:
            errors.append(f"record {key}: point {pid}: invalid sample population: {exc}")
            continue
        points[pid] = {"n": n, "ops": ops, "acs": acs}
    # Use the deterministic record's audited grid, including its point exclusions.
    join_key = ms["av0_join"]
    if av0_source is None:
        errors.append(f"record {key}: av0_join {join_key!r} is not a selected record")
        return None
    errors.extend(f"record {key}: Av0 join {join_key}: {why}" for why in av0_source["errors"])
    join = av0_source["source"]
    join_csv = join["csv"]
    issue = _referenced_snapshot_issue(
        repo, join, lambda: normalized_netlist_hash(repo / snapshot_rel),
        missing=lambda rel: f"record {key}: Av0 join record {join_key}: netlist snapshot {rel!r} is missing",
        mismatch=lambda rel: (
            f"record {key}: Av0 join record {join_key} simulated netlist {rel}, which is not the same "
            f"circuit as this record's {snapshot_rel} -- an Av0 from another netlist is never joined silently"
        ),
    )
    if issue:
        errors.append(issue)
    av0: dict[str, float] = {}
    for pid in expected_ids:
        if pid in av0_source["invalid"]:
            continue
        cell = av0_source["points"].get(pid, {}).get("av0_db")
        try:
            value = float(cell)
        except (TypeError, ValueError):
            value = math.nan
        if math.isfinite(value):
            av0[pid] = value
        else:
            errors.append(f"record {key}: point {pid}: no finite Av0 in the joined record {join_csv}")
    if len(errors) > n_err:
        return None
    return {
        "points": points,
        "av0": av0,
        "join_csv": join_csv,
        "acceptance": {
            "op_rail_frac": float(ms["acceptance"]["op_rail_frac"]),
            "op_mid_frac": float(ms["acceptance"]["op_mid_frac"]),
            "plateau_tol_db": float(ms["acceptance"]["plateau_tol_db"]),
        },
    }


def _check_raw_pins(key: str, noun: str, files: dict, expected_ids: list, kinds: tuple,
                    want_name, errors: list) -> None:
    """Pin-level checks shared by every raw-artifact family: no pin for a point
    outside the grid, no path pinned twice, and each filename belongs to its
    own point. `want_name(pid, kind)` is the family's filename rule."""
    for pid in sorted(set(files) - set(expected_ids)):
        errors.append(f"record {key}: raw {noun} artifacts pinned for {pid!r}, which is outside the expected grid")
    seen_paths: dict[str, str] = {}
    for pid in expected_ids:
        entry = files.get(pid)
        if entry is None:
            continue
        for kind in kinds:
            rel = entry[kind]["path"]
            owner = f"point {pid} {kind}"
            if rel in seen_paths:
                errors.append(f"record {key}: {rel} is pinned twice ({seen_paths[rel]} and {owner}); one raw artifact per point and kind")
            seen_paths[rel] = owner
            want = want_name(pid, kind)
            if Path(rel).name != want:
                errors.append(f"record {key}: point {pid}: {kind} pin names {rel}, which belongs to another point (expected file {want})")


def _read_pinned_raw(repo: Path, key: str, pid: str, noun: str, missing_phrase: str, entry,
                     kinds: tuple, errors: list) -> dict | None:
    """Read one grid point's pinned raw artifacts as UTF-8 text, refusing a
    missing file or a sha256 that does not match its selection pin. Returns
    {kind: text}, or None when the point has no pin or any artifact failed
    (problems are appended to `errors`)."""
    if entry is None:
        errors.append(f"record {key}: point {pid}: no pinned raw {noun} {missing_phrase}")
        return None
    texts = {}
    for kind in kinds:
        rel, pinned = entry[kind]["path"], entry[kind]["sha256"]
        path = repo / rel
        if not path.is_file():
            errors.append(f"record {key}: point {pid}: missing raw {noun} {kind} {rel}")
            continue
        actual = sha256_file(path)
        if actual != pinned:
            errors.append(
                f"record {key}: point {pid}: {rel} does not match its selection pin "
                f"(pinned {pinned}, actual {actual}) -- re-select deliberately, "
                "never re-read silently"
            )
            continue
        try:
            texts[kind] = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            errors.append(f"record {key}: point {pid}: cannot read {rel} ({exc})")
    return texts if len(texts) == len(kinds) else None


def _load_noise_population(repo: Path, key: str, nr: dict, expected: list, errors: list, *,
                           batch: dict | None = None) -> dict | None:
    """Pin-check and strictly parse each grid point's raw noise log and in-band
    spectrum. None when anything is wrong; problems name point and file.

    `batch` (issue #502) is the provenance of a batch-derived population
    (klt_records._load_noise_klt_provenance): the logs are then the `klt sim`
    ngspice logs (noise_post.parse_klt_log_total) and every retained log and
    spectrum must be the ones its envelope corner measured
    (noise_post.klt_disagreements), so a pair filed under the wrong corner, or
    edited after the run and re-pinned, is refused here."""
    n_err = len(errors)
    files = nr["files"]
    expected_ids = [pid for pid, _ in expected]
    _check_raw_pins(
        key, "noise", files, expected_ids, NOISE_PIN_KINDS,
        lambda pid, kind: f"{pid}.log" if kind == "log" else f"{pid}_noise.csv",
        errors)
    parse_log = noise_post.parse_klt_log_total if batch is not None else noise_post.parse_log_total
    points: dict = {}
    for pid in expected_ids:
        entry = files.get(pid)
        texts = _read_pinned_raw(
            repo, key, pid, "noise", "log/spectrum (every grid point needs both)", entry, NOISE_PIN_KINDS, errors)
        if texts is None:
            continue
        try:
            token, value = parse_log(texts["log"], entry["log"]["path"])
        except noise_post.NoiseError as exc:
            errors.append(f"record {key}: point {pid}: invalid noise log: {exc}")
            continue
        try:
            freqs, dens = noise_post.parse_spectrum(texts["spectrum"], entry["spectrum"]["path"])
        except noise_post.NoiseError as exc:
            errors.append(f"record {key}: point {pid}: invalid noise spectrum: {exc}")
            continue
        if batch is not None:
            disagreements = noise_post.klt_disagreements(token, dens, batch["corners"].get(pid))
            if disagreements:
                errors.append(
                    f"record {key}: point {pid}: the pinned log {entry['log']['path']} and spectrum "
                    f"{entry['spectrum']['path']} are not the ones {batch['label']} measured: "
                    + "; ".join(disagreements)
                )
                continue
        points[pid] = {
            "token": token, "value": value, "freqs": freqs, "dens": dens,
            "log": entry["log"]["path"], "spectrum": entry["spectrum"]["path"],
        }
    return None if len(errors) > n_err else points


def _load_slew_population(repo: Path, key: str, sr: dict, expected: list, errors: list) -> dict | None:
    """Pin-check and strictly parse each grid point's transient waveform and
    rendered netlist, and refuse a netlist that disagrees with the pinned
    measurement configuration. None when anything is wrong; problems name
    point and file."""
    n_err = len(errors)
    files = sr["files"]
    cfg = {k: float(v) for k, v in sr["config"].items()}
    expected_ids = [pid for pid, _ in expected]
    _check_raw_pins(
        key, "slew", files, expected_ids, SLEW_PIN_KINDS,
        lambda pid, kind: f"{pid}_tran.csv" if kind == "tran" else f"{pid}.spice",
        errors)
    points: dict = {}
    for pid in expected_ids:
        entry = files.get(pid)
        texts = _read_pinned_raw(
            repo, key, pid, "slew", "waveform/netlist (every grid point needs both)", entry, SLEW_PIN_KINDS, errors)
        if texts is None:
            continue
        tran_rel, net_rel = entry["tran"]["path"], entry["netlist"]["path"]
        try:
            t, v = slew_post.parse_waveform(texts["tran"], tran_rel)
        except slew_post.SlewError as exc:
            errors.append(f"record {key}: point {pid}: invalid slew waveform: {exc}")
            continue
        try:
            rc = slew_post.rendered_config(texts["netlist"], net_rel)
        except slew_post.SlewError as exc:
            errors.append(f"record {key}: point {pid}: invalid rendered netlist: {exc}")
            continue
        bad = [
            f"{name} {rc[name]:g} (netlist) != {cfg[name]:g} (pinned config)"
            for name in ("t2_ns", "t3_ns", "tstop_ns") if rc[name] != cfg[name]
        ]
        if rc["tran_stop_ns"] != cfg["tstop_ns"]:
            bad.append(f".tran stop {rc['tran_stop_ns']:g} ns != tstop_ns {cfg['tstop_ns']:g} (pinned config)")
        if abs(2.0 * rc["vcm_v"] - rc["vdd_v"]) > 1e-9:
            bad.append(f"common mode {rc['vcm_v']:g} V is not VDD/2 of {rc['vdd_v']:g} V")
        if Path(rc["wrdata"]).name != Path(tran_rel).name:
            bad.append(f"wrdata target {Path(rc['wrdata']).name} is not the pinned waveform {Path(tran_rel).name}")
        if bad:
            errors.append(f"record {key}: point {pid}: measurement configuration mismatch in {net_rel}: " + "; ".join(bad))
            continue
        points[pid] = {
            "t": t, "v": v, "vdd": rc["vdd_v"], "vcm": rc["vcm_v"],
            "w_out": cfg["win_outer_v"], "w_in": cfg["win_inner_v"],
            "t2": cfg["t2_ns"] * 1e-9, "t3": cfg["t3_ns"] * 1e-9, "tstop": cfg["tstop_ns"] * 1e-9,
            "tran": tran_rel, "netlist": net_rel,
        }
    return None if len(errors) > n_err else points


_SWING_PID_RE = re.compile(r"^(?P<corner>.+)_(?P<temp>-?\d+(?:\.\d+)?)C_(?P<vdd>\d+(?:\.\d+)?)V$")


def _swing_pass_problems(pid: str, rc: dict, vectors: tuple, pass_label: str,
                         window: tuple, csv_rel: str) -> list[str]:
    """How one pinned rendered netlist disagrees with the pinned measurement
    configuration and the point it is pinned to."""
    parts = _SWING_PID_RE.match(pid)
    bad = []
    if parts is None:
        bad.append(f"point id {pid!r} is not <corner>_<temp>C_<vdd>V")
    else:
        if rc["corner"] != parts["corner"]:
            bad.append(f"corner {rc['corner']} (netlist) != {parts['corner']} (point id)")
        if rc["temp_c"] != float(parts["temp"]):
            bad.append(f"temperature {rc['temp_c']:g} (netlist) != {parts['temp']} (point id)")
        if rc["vdd_v"] != float(parts["vdd"]):
            bad.append(f"supply {rc['vdd_v']:g} V (netlist) != {parts['vdd']} (point id)")
        if rc["mos_section"] != parts["corner"]:
            bad.append(f"cornerMOSlv.lib section {rc['mos_section']} (netlist) != {parts['corner']} (point id)")
    if rc["pass"] != pass_label:
        bad.append(f"pass label {rc['pass']!r} (netlist) != {pass_label!r} (pinned configuration)")
    if rc["vectors"] != tuple(vectors):
        bad.append(f"recorded vectors {' '.join(rc['vectors'])} (netlist) != {' '.join(vectors)} (pinned configuration)")
    names = ("start", "stop", "step")
    got = tuple(rc[name] for name in names)
    if got != window:
        bad.append(
            f"sweep window {got[0]:g}..{got[1]:g} step {got[2]:g} (netlist) != "
            f"{window[0]:g}..{window[1]:g} step {window[2]:g} (pinned configuration)")
    if Path(rc["wrdata"]).name != Path(csv_rel).name:
        bad.append(f"wrdata target {Path(rc['wrdata']).name} is not the pinned curve {Path(csv_rel).name}")
    return bad


def _load_swing_population(repo: Path, key: str, sw: dict, expected: list, errors: list) -> dict | None:
    """Pin-check and strictly parse each grid point's coarse and fine DC
    transfer curves and rendered netlists, and refuse a netlist that
    disagrees with the pinned measurement configuration, the point it is
    pinned to, or the crossing recomputed from the pinned coarse curve.
    None when anything is wrong; problems name point and file."""
    n_err = len(errors)
    files = sw["files"]
    cfg = {k: float(v) for k, v in sw["config"].items()}
    coarse_window = (cfg["coarse_start_v"], cfg["coarse_stop_v"], cfg["coarse_step_v"])
    fine_step = cfg["fine_step_v"]
    halfspan = cfg["fine_halfspan_v"]
    expected_ids = [pid for pid, _ in expected]
    _check_raw_pins(
        key, "swing", files, expected_ids, SWING_PIN_KINDS,
        lambda pid, kind: (
            f"{pid}_{'coarse' if kind.startswith('coarse') else 'fine'}{'.csv' if kind.endswith('csv') else '.spice'}"),
        errors)
    points: dict = {}
    for pid in expected_ids:
        entry = files.get(pid)
        texts = _read_pinned_raw(
            repo, key, pid, "swing", "curves/netlists (every grid point needs all four)", entry, SWING_PIN_KINDS, errors)
        if texts is None:
            continue
        pt_err = len(errors)
        cc_rel, cn_rel = entry["coarse_csv"]["path"], entry["coarse_netlist"]["path"]
        fc_rel, fn_rel = entry["fine_csv"]["path"], entry["fine_netlist"]["path"]
        try:
            cvid, (cvout,) = swing_post.parse_wrdata(texts["coarse_csv"], swing_post.COARSE_VECTORS, cc_rel)
            fvid, (fvout, fivdd) = swing_post.parse_wrdata(texts["fine_csv"], swing_post.FINE_VECTORS, fc_rel)
        except swing_post.SwingError as exc:
            errors.append(f"record {key}: point {pid}: invalid swing curve: {exc}")
            continue
        try:
            cc = swing_post.rendered_config(texts["coarse_netlist"], cn_rel)
            fc = swing_post.rendered_config(texts["fine_netlist"], fn_rel)
        except swing_post.SwingError as exc:
            errors.append(f"record {key}: point {pid}: invalid rendered netlist: {exc}")
            continue
        for rc, net_rel, vectors, label, window, csv_rel, n_samples in (
                (cc, cn_rel, swing_post.COARSE_VECTORS, "coarse", coarse_window, cc_rel, len(cvid)),
                (fc, fn_rel, swing_post.FINE_VECTORS, "fine", (fc["start"], fc["stop"], fine_step), fc_rel, len(fvid))):
            bad = _swing_pass_problems(pid, rc, vectors, label, window, csv_rel)
            want = swing_post.sweep_count(rc["start"], rc["stop"], rc["step"])
            if n_samples != want:
                bad.append(f"{label} curve has {n_samples} samples; the rendered sweep declares {want}")
            if bad:
                errors.append(f"record {key}: point {pid}: measurement configuration mismatch in {net_rel}: " + "; ".join(bad))
        if cc["vdd_v"] != fc["vdd_v"] or cc["vcm_v"] != fc["vcm_v"]:
            errors.append(
                f"record {key}: point {pid}: measurement configuration mismatch: the coarse pass "
                f"runs {cc['vdd_v']:g} V / {cc['vcm_v']:g} V but the fine pass runs "
                f"{fc['vdd_v']:g} V / {fc['vcm_v']:g} V")
        if len(errors) > pt_err:
            continue
        coarse = swing_post.coarse_measure(cvid, cvout, fc["vcm_v"])
        if coarse["n_crossings"] != 1:
            errors.append(
                f"record {key}: point {pid}: coarse curve {cc_rel} has {coarse['n_crossings']} "
                "Vout=Vcm crossings (expected exactly 1)")
            continue
        # The fine window was rendered from the coarse crossing as the runner
        # serialized it (printf %.9g); reproduce that exact hop, then require
        # the pinned netlist's window to be the pinned half-span about it.
        vos9 = float(swing_post.serialize(coarse["vos"]))
        if fc["start"] != vos9 - halfspan or fc["stop"] != vos9 + halfspan:
            errors.append(
                f"record {key}: point {pid}: measurement configuration mismatch in {fn_rel}: "
                f"fine window {fc['start']!r}..{fc['stop']!r} is not the coarse crossing "
                f"{swing_post.serialize(coarse['vos'])} +/- {halfspan:g} V (pinned configuration)")
            continue
        fine = swing_post.fine_measure(
            fvid, fvout, fivdd, fc["vdd_v"], fc["vcm_v"],
            float(swing_post.serialize(coarse["clip_high"])),
            float(swing_post.serialize(coarse["clip_low"])),
            coarse["plateau_ok"], vos9,
            float("nan"), float("nan"), float("nan"),
            cfg["criterion_frac"])
        points[pid] = {
            "coarse": coarse, "fine": fine,
            "vdd": fc["vdd_v"], "vcm": fc["vcm_v"],
            "criterion": cfg["criterion_frac"],
            "coarse_csv": cc_rel, "coarse_netlist": cn_rel,
            "fine_csv": fc_rel, "fine_netlist": fn_rel,
        }
    return None if len(errors) > n_err else points


def _load_swing_two_pass_population(repo: Path, key: str, sw: dict, expected: list, errors: list,
                                    snapshot_hash: str, simulator: str) -> dict | None:
    """Pin-check each grid point's coarse/fine pass-evidence JSON, pair them
    (same DUT, bench, simulator and PVT point; fine window = the coarse
    crossing +- half-span; both clipping plateaus; one crossing) and measure
    with the shared swing definitions (sim/output-swing/klt/two_pass.py).
    Returns the population `_check_swing_raw` consumes, or None; problems
    name point and file (issue #503)."""
    n_err = len(errors)
    files = sw["files"]
    expected_ids = [pid for pid, _ in expected]
    _check_raw_pins(
        key, "swing two-pass", files, expected_ids, SWING_TWO_PASS_KINDS,
        lambda pid, kind: f"{pid}_{kind}.json", errors)
    passes: dict = {"coarse": [], "fine": []}
    for pid in expected_ids:
        entry = files.get(pid)
        texts = _read_pinned_raw(
            repo, key, pid, "swing two-pass", "coarse/fine evidence (every grid point needs both)",
            entry, SWING_TWO_PASS_KINDS, errors)
        if texts is None:
            continue
        for kind in SWING_TWO_PASS_KINDS:
            rel = entry[kind]["path"]
            try:
                doc = json.loads(texts[kind])
            except ValueError as exc:
                errors.append(f"record {key}: point {pid}: {rel} is not valid JSON ({exc})")
                continue
            if not isinstance(doc, dict):
                errors.append(f"record {key}: point {pid}: {rel} must be a JSON object")
            elif doc.get("pid") != pid:
                errors.append(f"record {key}: point {pid}: {rel} is evidence for point {doc.get('pid')!r}")
            else:
                passes[kind].append(doc)
    if len(errors) > n_err:
        return None
    audited, problems = swing_two_pass.audit_population(expected_ids, passes["coarse"], passes["fine"])
    # Pairwise agreement alone also admits two passes from the same wrong DUT
    # or PVT. Bind the agreed identity to the selected record and grid.
    coordinates = dict(expected)
    for doc in passes["coarse"]:
        pid = doc["pid"]
        if pid not in audited:
            continue
        point = coordinates[pid]
        if (doc["process"], doc["temp_c"], doc["vdd_v"]) != (
            point["corner"], float(point["temp"]), float(point["vdd"])
        ):
            problems.append(f"point {pid}: pass PVT differs from the selected grid")
        if doc["dut_sha256"] != snapshot_hash.removeprefix("sha256:"):
            problems.append(f"point {pid}: simulated DUT differs from the selected snapshot")
        if doc["simulator"] != simulator:
            problems.append(f"point {pid}: simulator {doc['simulator']!r} differs from {simulator!r}")
    errors.extend(f"record {key}: swing two-pass evidence: {p}" for p in problems)
    if problems:
        return None
    return {
        pid: {
            "coarse": a["coarse"], "fine": a["fine"],
            "vdd": float(a["fields"]["vdd_v"]), "vcm": float(a["fields"]["vcm_v"]),
            "criterion": float(swing_post.CONFIG["criterion_frac"]),
            "coarse_csv": files[pid]["coarse"]["path"], "fine_csv": files[pid]["fine"]["path"],
            "coarse_netlist": files[pid]["coarse"]["path"], "fine_netlist": files[pid]["fine"]["path"],
        }
        for pid, a in audited.items()
    }
