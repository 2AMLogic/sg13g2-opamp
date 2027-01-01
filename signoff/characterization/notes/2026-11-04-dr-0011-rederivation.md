# CMRR / gain / swing re-derivation against the market comps (issue #332)

**Superseded lumped-netlist analysis.** The swing table below rounds
endpoints outside the measured tracking windows at 1.08 V and 1.20 V.
Use the [revision 5 note](2026-11-22-dr-0011-revision-5.md) for the drawn
netlist's tracking intervals and the limits of the CMRR sizing analysis.

Offline re-derivation from committed records at base `1907585`
(`feature/issue-101`, DR-0011 revision 3). **No simulation was run and no
netlist, limit, spec row or `sim/` record changed.** Every figure below is
arithmetic on the cited record columns. Load on every row: CL = 2 pF,
unloaded (DR-1).

## 1. Comp table

Comp figures are **carried from the operator ruling / key reviews and were
not fetched in this session** (datasheet fetch was denied in the earlier
review). Every row is therefore **unverified**; no fetch date exists.

| Parameter | Part | Figure | Source (as carried) | Status |
|---|---|---|---|---|
| CMRR min | LMV321 | 50 dB | SLOS263Y | unverified (not fetched) |
| CMRR min | TLV9001 | 63 dB | SBOS833R | unverified (not fetched) |
| CMRR min | NCS2001 | 60 dB | carried from key review | unverified (fetch denied) |
| Gain | LMV321 | AVD 15 V/mV min (~83.5 dB) | SLOS263Y | unverified (not fetched) |
| Gain | TLV9001 | AOL 104 dB min | SBOS833R | unverified (not fetched) |

This design (DR-0011 rev 3 bounds): CMRR >= 26.68 dB, Av0 >= 37.8 dB.

## 2. Verdicts

| Row | This design (worst) | Best comp minimum | Gap | Verdict |
|---|---|---|---|---|
| CMRR (+3 sigma, linear) | 26.68 dB, `mos_ss_-40C_1.08V` | 50 dB (LMV321) | >= 23.3 dB | **Not defensible** against any comp |
| Open-loop gain | 38.2293 dB, `mos_fs_125C_1.08V` (bound 37.8 dB) | ~83.5 dB (LMV321) | ~45 dB | **Not defensible** against any comp |
| Swing | see section 4 | n/a (no comp figure carried) | n/a | Restated as a range |

No public part with CMRR near 27 dB was found, so the "name public parts"
route is closed. The design-change route is analysed next.

## 3. CMRR: the mismatch-limited hypothesis is refuted

From `sim/cmrr-mismatch/records/20260921-172304-65f5fb4.csv` (N=300 x 45):

- The issue's suspected cause ("Acm +3 sigma term exceeds the structural term
  at 45/45 points") does **not** hold: `3*acm_lin_sigma > 10^(sys_acm0_db/20)`
  at only **11 of 45** points.
- At the binding point `mos_ss_-40C_1.08V` (Av0 44.3232 dB): systematic Acm
  4.30 (12.66 dB), mismatch mean 4.31, sigma 1.11, so mean+3 sigma = 4.31 + 3.32.
  The **mean is structural**: the 3 sigma adder (3.3155) is 77 % of the mean
  (4.3058), i.e. the mean is 56.5 % of mean+3 sigma (7.6214).
- `acm_lin_mean / systematic` ranges 0.95 to 5.67 across the grid, so the
  structural term is not negligible anywhere.

Reduction in Acm needed to reach a 50 dB CMRR at each point's own Av0:

| If only this term were fixed | Worst-point reduction required |
|---|---|
| Whole mean+3 sigma | **14.65x (23.3 dB)** |
| Mismatch (3 sigma) alone | 6.4x |
| Structural (systematic) alone | 9.2x |

Mismatch Acm scales as `1/sqrt(W*L)` (Pelgrom), so cutting sigma 6.4x alone
needs about 41x input-pair area, and that still leaves the structural term
(9.2x too large). The structural term is set by the tail and load output
resistances, not the pair area. A resize of the pair/mirror therefore
cannot reach 50 dB; reaching it needs a topology-level change of the
common-mode path, and DR-0001 fixes the topology. Also, 41x area on the pair
moves GBW, noise, offset and Iq (the row set the issue says to re-run). This
is why no resize and no 45 x 300 grid was submitted to the batch fleet:
the records already show the result would not close the gap, and a grid that
cannot change the verdict is not a justified spend of fleet capacity.

## 4. Swing restated as an output range

Derived from the per-point absolute columns `vout_max_track_v` /
`vout_min_track_v` of `sim/output-swing/records/20260921-151759-707b34c.csv`
(45 points, tracking criterion = -6 dB incremental gain; CL = 2 pF, no
resistive load). Definition: *guaranteed output range at supply V* = from the
highest `vout_min_track_v` to the lowest `vout_max_track_v` over all
process/temperature points at that supply. The EE key owns the definition;
this is flagged for it.

| VDD | Guaranteed Vout range (over 15 process x temp points) | Span |
|---|---|---|
| 1.08 V | 0.2068 V to 0.7722 V | 0.5654 V |
| 1.20 V | 0.2150 V to 0.8894 V | 0.6744 V |
| 1.32 V | 0.2231 V to 1.0009 V | 0.7778 V |

Binding points (1.08 V): high end `mos_fs_125C_1.08V`; the 1.08 V low end
is the highest `vout_min_track_v` at that supply (0.2068 V). The per-rail headroom view is distance from the rail, so its worst case is the
**largest** value: **319.0598 mV from VDD and 223.073866 mV from VSS, both at
`mos_ss_125C_1.32V`**. The 251.491128 mV (`FS/-40C/1.08 V`) and 141.167273 mV
(`FF/-40C/1.08 V`) minima are the *best-case* headroom, not a per-rail
guarantee, and the working limits 251 / 141 mV are no longer a submitted
bound (see the DR-0011 swing row). The range above is the single figure a
buyer can read. The worst per-supply span
(0.5654 V at 1.08 V, the intersection over all corners) is *narrower* than the
ratified tracking span 0.571 V (a per-corner minimum), because the corners'
windows are shifted relative to each other. No limit changes.

## 5. Outcome

CMRR and gain cannot be defended against the comps and no resize in the fixed
topology closes the CMRR gap; both are routed to the operator (issue #332
decision block). Swing is restated. DR-0011 revision 5 records this. CMRR and
gain stay in "Rows not submitted as bounds" (withdrawn in revision 4, no bound
submitted) pending the operator ruling.
