"""Locate the Vout crossing in deterministic coarse and Monte Carlo sweeps."""

import math
import sys

WINDOW = 0.9 * 0.1  # same per-point sanity bound as run_offset_sweep.sh


def find_crossing(sweep_path, target):
    """Return (unrounded Vid, "") at the unique crossing, or (nan, reason)."""
    vid, vout = [], []
    try:
        with open(sweep_path) as f:
            for line in f:
                p = line.split()
                if len(p) < 2:
                    continue
                try:
                    vid.append(float(p[0]))
                    vout.append(float(p[1]))
                except ValueError:
                    return math.nan, "malformed_sweep_token"
    except OSError:
        return math.nan, "no_sweep_file"
    if not vid:
        return math.nan, "no_sweep_file"
    if not all(math.isfinite(x) for x in vid + vout):
        return math.nan, "nonfinite_sweep_data"
    crossings = []
    for i in range(1, len(vid)):
        a, b = vout[i - 1] - target, vout[i] - target
        if (a <= 0 < b) or (a >= 0 > b):
            frac = (target - vout[i - 1]) / (vout[i] - vout[i - 1])
            crossings.append(vid[i - 1] + frac * (vid[i] - vid[i - 1]))
    if len(crossings) != 1:
        return math.nan, f"crossings={len(crossings)}"
    if not math.isfinite(crossings[0]):
        return math.nan, "nonfinite_offset"
    return crossings[0], ""


def classify_sweep(sweep_path, target):
    """Return (status, reason, vos_text) for a Monte Carlo draw."""
    vos, reason = find_crossing(sweep_path, target)
    if reason:
        return "FAIL", reason, "nan"
    if abs(vos) >= WINDOW:
        return "FAIL", "vos_outside_window", "nan"
    return "PASS", "", f"{vos:.9g}"


if __name__ == "__main__":
    # The deterministic runner grades its fine measurement against WINDOW.
    vos, reason = find_crossing(sys.argv[1], float(sys.argv[2]))
    print(f"{vos:.9g}", reason or "ok")
