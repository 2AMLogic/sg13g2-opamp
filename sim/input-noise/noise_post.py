#!/usr/bin/env python3
"""Pure, stdlib-only noise post-processing shared by run_noise_sweep.sh and the
offline raw-evidence audit in signoff/characterization/generate.py (issue #213).

One definition of every derived number, so the bench and the audit cannot
diverge. Nothing here touches ngspice, the PDK or the network.

Inputs per PVT point:
  * the in-band spectrum written by the testbench's `wrdata` (4 columns:
    freq, inoise_spectrum [V/sqrt(Hz)], freq (dup), onoise_spectrum), 81 points
    at `dec 20` from exactly 100 Hz to 1 MHz;
  * the ngspice log's `NOISE_INOISE_TOTAL <vrms>` line (ngspice's own
    integrated input noise).

Serialization the producer applies (run_noise_sweep.sh, and the batch
runner sim/input-noise/klt/run.sh from the artifacts a `klt sim` run brings
home, issue #502):
  * vni_int_vrms           -- the log token, copied VERBATIM (no reformatting);
  * everything else here   -- `f"{x:.6g}"` (printf %.6g), "nan" for NaN.

The two log shapes carry the same integrated figure:
  * the harness deck echoes `NOISE_INOISE_TOTAL <vrms>` (parse_log_total);
  * `klt sim` prints the request's `inoise_int_vrms` `expr` measurement as
    `inoise_int_vrms = <vrms>` inside a `klt_expr_begin` / `klt_expr_end`
    block (parse_klt_log_total).
"""
import math
import re
import sys

BAND_LO_HZ = 100.0
BAND_HI_HZ = 1e6
POINTS_PER_DECADE = 20
N_POINTS = 81
SPOT_INDEX = ((0, 1e2), (20, 1e3), (40, 1e4), (60, 1e5), (80, 1e6))
GRID_REL_TOL = 1e-6  # spot/grid assertion tolerance of the original runner

# Order of the derived fields, as the runner writes them to the CSV.
SPECTRUM_FIELDS = (
    "vni_int_crosscheck_ratio",
    "vni_100hz_v_rthz", "vni_1khz_v_rthz", "vni_10khz_v_rthz",
    "vni_100khz_v_rthz", "vni_1mhz_v_rthz",
    "flicker_coeff_v2", "thermal_floor_v_rthz",
    "flicker_corner_hz", "flicker_frac_of_msq",
)
LOG_KEY = "NOISE_INOISE_TOTAL"
# The `klt sim` request's measurements that a retained log and spectrum are
# bound to (sim/input-noise/klt/noise.request.json): the integrated figure
# (`noise2.inoise_total`, printed in the log as `<name> = <value>` between the
# klt_expr_begin / klt_expr_end markers) and the five spot densities, each
# named by the spectrum index it samples.
KLT_INTEGRATED = "inoise_int_vrms"
KLT_EXPR_BEGIN = "klt_expr_begin"
KLT_EXPR_END = "klt_expr_end"
KLT_SPOTS = {f"inoise_{name}_v_rthz": idx for (idx, _), name in zip(
    SPOT_INDEX, ("100hz", "1khz", "10khz", "100khz", "1mhz"))}
# The envelope reports a spot density as the log prints it (the request's
# numdgt digits), the spectrum at the rawfile's 16 significant digits, so a
# genuine pair agrees to within this relative bound; an edit that moves any
# 6-digit cell is orders of magnitude larger.
KLT_SPOT_REL = 1e-12

_NUM = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?\Z")


class NoiseError(Exception):
    """Malformed raw noise evidence (message names file/line/field)."""


def _number(tok, where):
    if tok.lstrip("+-").lower() in ("nan", "inf", "infinity"):
        raise NoiseError(f"{where}: non-finite value {tok!r}")
    if not _NUM.match(tok):
        raise NoiseError(f"{where}: malformed numeric token {tok!r}")
    v = float(tok)
    if not math.isfinite(v):
        raise NoiseError(f"{where}: non-finite value {tok!r}")
    return v


def parse_log_total(text, name="log"):
    """(token, value) of the single NOISE_INOISE_TOTAL line of an ngspice log.

    The token is returned verbatim because the runner serializes it verbatim.
    Exactly one such line must exist and its value must be finite and > 0.
    """
    hits = []
    for lineno, line in enumerate(text.splitlines(), 1):
        if line.startswith(LOG_KEY + " "):
            hits.append((lineno, line.split()))
    return _logged_total(hits, name, f"{LOG_KEY} line", LOG_KEY)


def parse_klt_log_total(text, name="log"):
    """(token, value) of the integrated figure in a `klt sim` ngspice log.

    `klt sim` prints each `expr` measurement as `<name> = <value>` on the
    line after `klt_expr_begin <name>`, closing it with `klt_expr_end`; the
    integrated figure is the request's `inoise_int_vrms` (noise2.inoise_total
    at the request's numdgt digits). The token is returned verbatim because
    the batch record serializes it verbatim. Exactly one such value must
    exist and it must be finite and > 0.
    """
    lines = text.splitlines()
    hits = []
    for index, line in enumerate(lines):
        if line.split()[:2] != [KLT_EXPR_BEGIN, KLT_INTEGRATED]:
            continue
        fields = lines[index + 1].split() if index + 1 < len(lines) else []
        if fields[:2] != [KLT_INTEGRATED, "="] or len(fields) != 3:
            raise NoiseError(
                f"{name}:{index + 2}: {KLT_INTEGRATED} block has no "
                f"`{KLT_INTEGRATED} = <value>` line"
            )
        hits.append((index + 2, fields[1:]))
    return _logged_total(hits, name, f"{KLT_INTEGRATED} value", KLT_INTEGRATED)


def klt_disagreements(token, dens, got):
    """Why a retained `klt sim` log/spectrum pair is not the envelope corner
    it was taken from, [] when it is.

    `got` is the envelope corner's own {measurement name: value}. The log's
    integrated token is the number the envelope parsed, so equality with
    `inoise_int_vrms` is exact; each spot density is compared to the spectrum
    at its index within KLT_SPOT_REL. A log or spectrum edited after the run,
    or filed under the wrong corner, is refused here.
    """
    problems = []
    total = got.get(KLT_INTEGRATED)
    if not isinstance(total, (int, float)) or isinstance(total, bool) or float(token) != total:
        problems.append(f"{KLT_INTEGRATED}: the log token {token} is not the envelope's {total!r}")
    for name, idx in KLT_SPOTS.items():
        value = got.get(name)
        if (
            not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value)
            or not abs(dens[idx] - value) <= KLT_SPOT_REL * abs(value)
        ):
            problems.append(f"{name}: the spectrum's point {idx} is {dens[idx]!r}, not the envelope's {value!r}")
    return problems


def _logged_total(hits, name, what, key):
    """The one (token, value) a log's integrated figure must reduce to."""
    if not hits:
        raise NoiseError(f"{name}: no {what}")
    if len(hits) > 1:
        raise NoiseError(
            f"{name}: {len(hits)} {what}s (lines "
            f"{', '.join(str(n) for n, _ in hits)}); exactly one is required"
        )
    lineno, parts = hits[0]
    if len(parts) < 2:
        raise NoiseError(f"{name}:{lineno}: {what} has no value")
    value = _number(parts[1], f"{name}:{lineno}: {key}")
    if not value > 0:
        raise NoiseError(f"{name}:{lineno}: {key} {parts[1]!r} is not positive")
    return parts[1], value


def parse_spectrum(text, name="spectrum"):
    """(freqs, dens) from a wrdata in-band spectrum, strictly validated:
    4 finite columns per row, positive densities, the duplicated frequency
    column equal to the first, and the documented 81-point `dec 20` grid from
    100 Hz to 1 MHz (strictly increasing)."""
    freqs, dens = [], []
    for lineno, line in enumerate(text.splitlines(), 1):
        parts = line.split()
        if not parts:
            continue
        if len(parts) != 4:
            raise NoiseError(f"{name}:{lineno}: row has {len(parts)} columns, expected 4")
        f = _number(parts[0], f"{name}:{lineno}: frequency")
        d = _number(parts[1], f"{name}:{lineno}: inoise_spectrum")
        f2 = _number(parts[2], f"{name}:{lineno}: duplicated frequency")
        _number(parts[3], f"{name}:{lineno}: onoise_spectrum")
        if f2 != f:
            raise NoiseError(f"{name}:{lineno}: duplicated frequency column {f2!r} != {f!r}")
        if not d > 0:
            raise NoiseError(f"{name}:{lineno}: inoise_spectrum {parts[1]!r} is not positive")
        freqs.append(f)
        dens.append(d)
    if len(freqs) != N_POINTS:
        raise NoiseError(f"{name}: expected {N_POINTS} swept points, got {len(freqs)}")
    for i in range(1, len(freqs)):
        if not freqs[i] > freqs[i - 1]:
            raise NoiseError(
                f"{name}: frequency grid is not strictly increasing at point {i} "
                f"({freqs[i - 1]!r} then {freqs[i]!r})"
            )
    for i, f in enumerate(freqs):
        want = BAND_LO_HZ * 10.0 ** (i / POINTS_PER_DECADE)
        if abs(f - want) / want > GRID_REL_TOL:
            raise NoiseError(
                f"{name}: grid point {i} is {f!r} Hz, expected {want:.6g} Hz "
                f"(dec {POINTS_PER_DECADE} from {BAND_LO_HZ:g} Hz to {BAND_HI_HZ:g} Hz)"
            )
    for idx, want in SPOT_INDEX:
        if abs(freqs[idx] - want) / want > GRID_REL_TOL:
            raise NoiseError(f"{name}: spot index {idx} is {freqs[idx]!r} Hz, expected {want:g} Hz")
    return freqs, dens


def derive(freqs, dens, vni_int):
    """Spectrum-derived quantities, in SPECTRUM_FIELDS order (floats).

    Spot densities at the five stated frequencies; a weighted least-squares
    split of S(f)=dens^2 into A/f + B with relative (1/S^2) weighting; the
    flicker corner A/B; the flicker fraction of the mean square; and the
    trapezoidal cross-check sqrt(integral S df)/vni_int of ngspice's own
    integrated figure (the one quantity that also uses the logged total).
    """
    spots = [dens[idx] for idx, _ in SPOT_INDEX]
    S = [d * d for d in dens]
    sa = sb = sab = ra = rb = 0.0
    for fq, s in zip(freqs, S):
        x1, x2, w = 1.0 / fq, 1.0, 1.0 / (s * s)
        sa += w * x1 * x1
        sab += w * x1 * x2
        sb += w * x2 * x2
        ra += w * x1 * s
        rb += w * x2 * s
    det = sa * sb - sab * sab
    A = (ra * sb - rb * sab) / det
    B = (rb * sa - ra * sab) / det

    flo, fhi = freqs[0], freqs[-1]
    msq_flicker = A * math.log(fhi / flo) if A > 0 else 0.0
    msq_thermal = B * (fhi - flo) if B > 0 else 0.0
    tot = msq_flicker + msq_thermal
    ffrac = msq_flicker / tot if tot > 0 else float("nan")
    fcorner = A / B if (A > 0 and B > 0) else float("nan")
    thermal_floor = math.sqrt(B) if B > 0 else float("nan")

    msq = 0.0
    for i in range(1, len(freqs)):
        msq += 0.5 * (S[i - 1] + S[i]) * (freqs[i] - freqs[i - 1])
    cross_ratio = math.sqrt(msq) / vni_int if vni_int > 0 else float("nan")
    return [cross_ratio, *spots, A, thermal_floor, fcorner, ffrac]


def serialize(x):
    """The runner's cell format: printf %.6g, 'nan' for NaN."""
    return "nan" if x != x else f"{x:.6g}"


def main(argv):
    """CLI the runner calls: `noise_post.py <spectrum.csv> <vni_int>`.

    Prints the SPECTRUM_FIELDS group as one space-delimited line and exits 0;
    on any rejection it prints nothing on stdout and exits non-zero. The
    runner appends the line to its CSV row as a group, so the value count is
    checked against SPECTRUM_FIELDS here, where the order is defined.
    """
    path, vni_int = argv[1], float(argv[2])
    try:
        with open(path) as f:
            freqs, dens = parse_spectrum(f.read(), path)
        cells = [serialize(v) for v in derive(freqs, dens, vni_int)]
    except (NoiseError, OSError) as exc:
        raise SystemExit(f"noise_post.py: {exc}")
    if len(cells) != len(SPECTRUM_FIELDS):
        raise SystemExit(
            f"noise_post.py: derived {len(cells)} values for {len(SPECTRUM_FIELDS)} SPECTRUM_FIELDS"
        )
    print(" ".join(cells))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
