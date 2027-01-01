# Characterization report — T1 item 8

One aggregated artifact summarizing **every claimed spec row** of
[`spec/target-spec.md`](../../spec/target-spec.md) section 2 across the PVT
grid, with the evidence record each verdict rests on. It is generated, not
hand-written, from committed evidence only:

| File | What it is |
|---|---|
| [`selection.json`](selection.json) | The **explicit record selection**: every record the report reads, by path and pinned by sha256, and every claimed row (column, extremum, unit, load, ratified bound copied verbatim from the spec, decision record). Nothing is discovered by glob or file mtime. |
| [`generate.py`](generate.py) and its sibling modules | The CLI audits the selected records, aggregates the results, and renders the report. See the [module map](#module-map). |
| [`test_generate.py`](test_generate.py) | Negative controls (removed corner, injected failing point, failed simulation point, duplicate point, non-finite value, missing record, unpinned change, mixed ngspice, different netlist, dB-domain CMRR, fabricated MC statistic, broken draws population, spec/inventory drift, append-only minting, historical-evidence declaration) plus reproduction tests. |
| [`reports/`](reports/) | Minted records, **append-only**: `<UTC yyyymmdd-HHMMSS>-<short sha of HEAD>.json` (machine-readable) and its `.md` rendering. |
| [`notes/`](notes/) | Handwritten analyses derived from cited records, including the [DR-0011 revision 5 note](notes/2026-11-22-dr-0011-revision-5.md). |

## Regenerate from a cold checkout (no ngspice, no PDK, no network)

```bash
python3 signoff/characterization/generate.py           # print the report; writes nothing
python3 signoff/characterization/generate.py --format json
python3 signoff/characterization/generate.py --check   # newest minted record reproduces
python3 -m unittest discover -s signoff/characterization   # negative controls
```

Python 3.9+ standard library only. This **re-reads committed records**; it
does not re-run a single simulation. Re-running the simulations behind the
records is a different, far more expensive operation (an SG13G2 PDK install,
ngspice, and long PVT / Monte Carlo grids) — see each bench README's
"Cold-start invocation" and
[`../evidence/testbenches.txt`](../evidence/testbenches.txt). A re-simulation
mints new `sim/*/records/`; this report only changes when `selection.json` is
deliberately edited to select them.

## Module map

The generator uses ten stdlib-only modules. `generate.py` is the CLI
entrypoint.

| Module | What it holds | Imports |
|---|---|---|
| [`common.py`](common.py) | Shared constants and helpers for hashing, numeric parsing, CSV rows, and verification of referenced records and netlist snapshots. | — (leaf) |
| [`paths.py`](paths.py) | The seven `sys.path` hops onto the shared bench modules (`env_identity`, `draws_contract`, `mc_samples`, `noise_post`, `slew_post`, `swing_post`, `offset_post`) and their imports, in one place. | — (leaf) |
| [`defchecks.py`](defchecks.py) | The definition checks — per-point identities a record's derived column must obey — and the `DEFINITION_CHECKS` table `load_record` dispatches on. | `common`, `paths` |
| [`rows.py`](rows.py) | Spec-clause bound parsing, CL/load validation and `evaluate_row`. | `common` |
| [`raw_records.py`](raw_records.py) | Five population loaders for per-point samples, noise, slew, swing, and two-pass swing evidence. | `common`, `paths` |
| [`klt_records.py`](klt_records.py) | Batch `klt sim` loaders for open-loop AC, slew, CMRR/PSRR, input offset, input common-mode range and the batch-noise provenance, plus the operating-point source a batch noise record joins. They verify pinned envelopes, requests, and bench bodies. | `common`, `paths`, `rows` |
| [`records.py`](records.py) | `load_record` dispatches to the population loaders, checks PDK and simulator provenance, the historical-record declaration and the cross-record join rule, and determines grid coverage and per-point validity. | `common`, `paths`, `defchecks`, `rows`, `raw_records`, `klt_records` |
| [`selection.py`](selection.py) | `load_selection`, the `_validate_*_selection` family that holds every raw-artifact pin to its bench's measurement configuration, and the shape of the `historical` declarations. | `common`, `paths`, `defchecks` |
| [`render.py`](render.py) | `render_markdown` and its cell helpers. `check()` re-renders a committed record and compares it to its `.md` twin, so this output is part of the reproduction contract. | — (leaf) |
| [`generate.py`](generate.py) | CLI, report construction and minting, the item 8 envelope and `--check`. | `common`, `paths`, `defchecks`, `rows`, `records`, `selection`, `render` |

A valid import order places every dependency before its callers. The two
population-loader modules can load in either order.

```
common -> paths -> defchecks -> rows -> (raw_records, klt_records) -> records -> selection -> render -> generate
```

`record_metadata.generator_sha256` hashes the **module set** (the sorted
`generator_modules` list, each path with its own sha256), not one file, so the
provenance stamp still covers all the generator's code. It is excluded from
reproduction — `--check` compares `content` and `content_sha256` only — so
records minted before the split keep reproducing unchanged.

## What every row carries

Units; load and operating conditions; the ratified bound and the decision
record that binds it; the measured worst case and its **binding point**, plus
the best case; the source record path, column and sha256; expected versus
observed versus valid grid coverage (with missing and failed points named);
and a verdict:

| Verdict | Meaning |
|---|---|
| `PASS` | every expected point present and valid, and every point's raw value meets the ratified bound as written |
| `FAIL` | at least one valid point violates the bound (reported even if the grid is also incomplete) |
| `INCOMPLETE` | no violation seen, but expected points are missing or failed their bench's own validity flags — a failed point is never an extremum and can never turn into a pass |
| `ERROR` | the evidence cannot be trusted as selected: missing record, hash differs from its pin, duplicate `point_id`, non-finite or non-numeric value, point outside the grid or mislabelled, mixed ngspice version, a different simulated netlist, a broken definition (e.g. CMRR not in the linear domain), or a bound that no longer matches the spec text / a record the item 9 inventory does not cite |
| `MEASURED` | an unratified quantity (`[P]` or "Measured (not yet ratified)"): reported with its evidence, never given pass/fail |
| `UNVERIFIED` | the row's only selected evidence is a record declared `historical`: it simulated a superseded netlist (DR-0015). The row's class and bound are unchanged and its figures are shown as labelled context for that netlist, but nothing is compared with the bound on behalf of the committed design — it ranks with `INCOMPLETE` and is released only by new evidence on the committed design (see [Historical (superseded) evidence](#historical-superseded-evidence-across-a-netlist-change-issue-628)) |
| `PENDING` | no evidence by construction (Area, `[TBD-12]`) |

The report's overall verdict is `ERROR` > `FAIL` (ratified rows only) >
`INCOMPLETE` > `PASS`; an `UNVERIFIED` row ranks with `INCOMPLETE`, so a
binding row can never pass on historical evidence. The superseded systematic
CMRR floor is shown as context and never fails the report. Separately, the
generator refuses a selection that leaves any spec section 2 row or any item 9
inventory row uncovered.

**Comparison is literal.** Every valid grid point's raw value, scaled to the
bound's unit, must satisfy the ratified bound exactly as written. `>= 37.8`
means 37.7999 fails, and `>= 60` means 59.9 fails. No rounding, tolerance or
precision convention is applied, because no ratification record defines one
and choosing one is a spec decision, not this report's. Each row shows its raw
margin, and also its worst value rounded to the bound's written decimals. The
rounded value is **informational only and never gates a verdict**.

With the committed evidence that makes the report **FAIL**. Three rows
(integrated noise <= 108.9 µVrms, systematic offset <= 21.9 mV, swing span
>= 0.571 V) miss the literal bound by 0.049 µVrms, 0.027 mV and 0.042 mV.
Their raw worst cases (108.949 µVrms, 21.927 mV, 0.570958 V) come from the very
records DR-0002 cites, and they only round onto the bounds DR-0002 wrote.
(DC gain was a fourth, at 37.7812 dB, until the selection moved to the
corrected inn-AC-grounded open-loop record, issue #241, whose worst case is
38.2293 dB. The earlier reports that graded the superseded record are kept
unedited; see "Corrected open-loop record" below.) The report lists them under
`overall.fail_only_beyond_written_decimals`. Restating those bounds, or
ratifying a comparison convention, is for the keys in a decision record:
[#101](https://github.com/2AMLogic/sg13g2-opamp/issues/101). Until then, FAIL
is the honest verdict, and the item 8 envelope carries `status: fail`.

The first minted record, `reports/20261009-005750-622fb9c` (schema
`characterization-report/1`), compared values after rounding them to the
bound's decimals, and graded PASS. That rule has been withdrawn. The record is
kept unedited as append-only history, but it is superseded and no longer
cited. `--check` verifies only the newest record.

**Offset is two pieces of evidence, kept apart.** The ratified bound is the
systematic (nominal-device) half; the mismatch-driven 3σ half is measured
`[P]` and not yet ratified, and its Monte Carlo campaign ran at a **fixed
1.20 V supply** — the report carries that limit with the numbers.

## Offset Monte Carlo statistics audit (issue #199)

An MC record may pin the raw per-draw population behind its summary
(`draws_csv` + `draws_csv_sha256`, always together). Naming draws opts the
record into the **statistics audit** (definition check
`offset_mc_statistics`): every published per-point statistic — mean, sample
σ (N−1), 3σ, min/max over the passing draws, and
`vos_total_wc_det_plus_3sigma_v = |vos_systematic_det_v| + 3σ` — is
recomputed from those draws exactly as
[`sim/input-offset/run_offset_mc.sh`](../../sim/input-offset/run_offset_mc.sh)
computes it (accumulation in draw order), and each summary cell must be that
recomputed value **as the bench serializes it** (`printf %.9g`, nine
significant digits). The tolerance is the serialization itself: a cell that
is not the nine-digit rendering of the recomputed value — e.g. a fabricated
σ, mean, extremum or total — is an `ERROR` naming the point and the offending
field, never a published MEASURED row. The population itself must be complete
and singular (missing, duplicated, seed/metadata-conflicting or non-finite
PASS draws fail, via the [`../yield-inputs/`](../yield-inputs/) converter
contract); the `negctrl` draws are audited on their own and never pooled into
the mismatch statistics. Repinning a drifted draws file is a deliberate
selection edit, exactly like repinning a summary.

## CMRR mismatch statistics audit (issue #208)

The `cmrr-mismatch` record's `cmrr_linear_3sigma` check only proves that its
own summary is self-consistent (a coherently edited mean, sigma and CMRR would
satisfy it). The record therefore also pins its raw population under
`mc_samples` in [`selection.json`](selection.json): one sha256-pinned
`<point>_mc_samples.txt` per grid point (a pinned *list* of files, not the
offset draws CSV contract), the bench acceptance thresholds, and the
`av0_join` record Av0 comes from. Definition check `cmrr_mc_statistics`
re-derives every summary cell offline (stdlib only) with
`sim/cmrr-mismatch/mc_samples.py` `point_stats` — the same function
`run_cmrr_mismatch_mc.sh` uses — and holds each to the bench's `printf %.6g`.
The DR-0004 linear-domain definition is unchanged. Wrong counts, missing or
duplicated OP/AC pairs, non-finite tokens, stale pins and a wrong Av0 join are
point-specific errors. Historical sim records are untouched; only a new
report is minted.

## Historical (superseded) evidence across a netlist change (issue #628)

Every selected record's `netlist_snapshot` must hash (comments and blank lines
dropped) to the committed design netlist. A mismatch means "this record
characterizes a different circuit" and is an error on every row that reads
the record. When the design netlist changes, the records simulated on the old
netlist cannot follow it. DR-0015
(`spec/decision-records/0015-mc-rows-superseded-evidence-across-netlist-change.md`,
the operator ruling on #326) keeps the two Monte Carlo records
(`input-offset-mc`, `cmrr-mismatch`) selected, pinned and byte-identical as
**superseded** evidence until #105 produces drawn-netlist `klt yield`
evidence. The generator expresses that with two declarations. Since #237 the
committed selection names four historical records (the three below and the
CMRR/PSRR harness control), and report `20261224-230059-47ee3d2` carries them;
through `c09e5104` it named none.

**Record declaration**, on a `records` entry:

```json
"historical": {
  "netlist_normalized_sha256": "sha256:<the netlist the evidence simulated>",
  "superseded_by": "spec/decision-records/0015-mc-rows-superseded-evidence-across-netlist-change.md"
}
```

The reader checks that the record's `netlist_snapshot` hashes to the declared
value and that this value **differs** from the committed design netlist
(`environment.design_netlist_normalized_sha256` in the report). A declared
hash that is not the snapshot's is an error, and so is a declaration on a
record whose snapshot *is* the committed design netlist (drop it). The
declaration exempts the record from the same-netlist comparison **and from
nothing else**: sha256 pins, simulator policy, PDK provenance, grid identity,
validity flags and every definition check (`offset_mc_statistics`,
`cmrr_linear_3sigma`, `cmrr_mc_statistics`, ...) still audit it exactly as
they audit any other record.

**Row declaration**, on each `rows[]` entry that reads a historical record:

```json
"historical": {
  "netlist_normalized_sha256": "sha256:<the record's hash>",
  "superseded_by": "spec/decision-records/0015-mc-rows-superseded-evidence-across-netlist-change.md",
  "release_condition": "re-graded only from drawn-netlist klt yield evidence (#105), through a deliberate selection edit"
}
```

`netlist_normalized_sha256` and `superseded_by` must be the record's own. A
row that reads a historical record without this declaration is an **error**
(the behavior before this change), and a declared row whose record is not
declared is refused the same way. The row's `class` and `bound` do not change
(`cmrr_mismatch` stays `ratified`, binding, with `≥ 26.68 dB` copied from the
spec and still `spec_check`ed); its verdict becomes `UNVERIFIED`.

**Joins.** A historical record joins only historical records carrying the same
declaration, in either direction. The rule covers every field through which
one record reads another (`mc_samples.av0_join`, `offset_klt_raw.av0_join`,
`klt_raw.dc_continuity`, `cmrr_psrr_klt.control`, `noise_raw.batch.op_join`): the joined record carries
the same `historical` declaration, or neither record carries one. Comparing
snapshots alone is not enough: two matching snapshots cannot establish that
both records were selected as evidence of the same superseded circuit, so a
join between records whose declarations differ has to be refused at the join.
Independently, the `mc_samples` Av0 join now also requires the joined record's
snapshot to be the same circuit as the joining record's, the rule
`offset_klt_raw` already applied; `noise_raw.batch.op_join` applies it too
(an operating point from another circuit is never joined silently). The one
exception is `cmrr_psrr_klt.control` when the control is **another circuit**
(issue #497): a harness control of another netlist contributes no Acm0 and no
evidence crosses the join, so there the physical check replaces the declaration
rule and the report states the lost coverage
([CMRR and PSRR from batch evidence](#cmrr-and-psrr-from-batch-evidence-issue-514));
a same-circuit control is held to the declaration rule like every other join.

**What `UNVERIFIED` means.** The row's figures are those of the superseded
netlist, shown as labelled context: the row carries them under a `historical`
block naming the netlist hash, the superseding decision record and the
release condition, and no value is compared with the bound on behalf of the
committed design (`meets_bound` and `violating_points` are absent).
`UNVERIFIED` ranks with `INCOMPLETE` in the overall verdict, so a binding row
whose only evidence is historical can never let the report PASS; the item 8
envelope stays `fail`, and `--mint` no longer refuses. The report renders such
rows in its own "Historical evidence" section and emits one caveat per
declared record plus a `historical_rule`. All of that exists only when a
historical record is selected, which is why the committed reports keep
reproducing byte-for-byte.

**The selection edit #237 made, in one change with the netlist.** It declared
`input-offset-mc`, `cmrr-mismatch` and `open-loop-ac-floating-inn` historical
(all three snapshots hash to
`sha256:c71347288feb7061b593eadf24a45c9c6dcc855c2b377c89e1e70da884029bd3`, the
lumped netlist), gave the rows `cmrr_mismatch`, `offset_mc_3sigma` and
`offset_mc_total` the matching declaration, re-selected the seven deterministic
records from batch evidence of the drawn netlist (DR-0008: the netlist cannot
move ahead of the re-runs) and minted `20261224-230059-47ee3d2`. Two things
belonged to the same edit:

- `open-loop-ac`'s `klt_raw.dc_continuity` names `open-loop-ac-floating-inn`.
  Once that record is historical and the open-loop record is on the drawn
  netlist, the join crosses netlists and is an error: #497's re-selection of
  the open-loop record has to drop or re-point it before the netlist moves.
- Nothing releases an `UNVERIFIED` row except new evidence simulated on the
  committed netlist and selected deliberately. The lumped draws and samples
  cannot release a drawn-netlist row (#105).

A fourth record is declared the same way: `cmrr-psrr-harness`, the CMRR/PSRR
control, which simulated the lumped netlist and is admitted as a control of
another circuit (issue #497). The selection as committed through `c09e5104` is
archived, unminted, as [`selections/lumped-harness/selection.json`](selections/lumped-harness/selection.json)
with the inventory of the same commit beside it: it is the regression fixture of
the reader in `test_generate.py` (`Fixture`), since it is the one selection that
still pins the harness raw populations, the legacy noise logs and the
`dc_continuity` join. Its whole-file sha256 is part of every minted report
(`content.selection.sha256`).

## Input-noise raw-evidence audit (issue #213)

The `input-noise` record pins, per PVT point, its raw ngspice log and in-band
spectrum under `noise_raw` in [`selection.json`](selection.json) (sha256 for
each file, plus the documented 100 Hz - 1 MHz / 81-point / `dec 20` band).
Definition check `noise_raw_audit` re-derives the summary offline (stdlib only)
with [`sim/input-noise/noise_post.py`](../../sim/input-noise/noise_post.py),
the module `run_noise_sweep.sh` itself runs, so bench and audit share one
definition. Two checks run independently and both report: **integrated-log**
(`vni_int_vrms` must be the single `NOISE_INOISE_TOTAL` token of the pinned log,
which the bench copies verbatim) and **spectrum-derived** (five spot densities,
flicker/thermal split, flicker corner and fraction, and the trapezoidal
cross-check ratio, each at the bench's `printf %.6g`; `nan` where undefined).
The trapezoidal integral stays a cross-check of the logged figure, never a
substitute for it. Missing, duplicated or foreign-point associations, changed
pins, non-finite samples and malformed frequency grids are point-specific
errors; the report's sources table shows the audit status and the pin-set hash.
Historical sim records are untouched; only a new report is minted.

### Input-noise from batch evidence (issue #502)

`noise_raw` may name where its files came from: `batch` = `{files: {envelope,
request, bench_body}}`, each with its sha256 -- the `klt sim` run whose
per-corner ngspice logs and 81-point spectra `sim/input-noise/klt/run.sh`
retains under `sim/input-noise/klt/records/<id>/`. The per-point shape, the
band and definition check `noise_raw_audit` are unchanged: the same
`noise_post.py` re-derives the same cells (token-exact `vni_int_vrms`, which
for a `klt sim` log is its `inoise_int_vrms = <value>` line, and `%.6g`
derived cells), so no audit tolerance moves. What the batch provenance adds
(`NOISE_KLT_AUDIT_RULE` in the generated report, emitted only when a record
names `noise_raw.batch`, so a selection without it reproduces its report
byte for byte):

- each retained log and spectrum must be the ones its envelope corner
  measured: the log's integrated token is the number the envelope reports
  (exact) and each spot density is the envelope's within 1e-12 relative
  (`noise_post.klt_disagreements`), so a pair filed under another point, or
  edited after the run and re-pinned, is an error naming the point and both
  files;
- the envelope must be a complete batch run over the 45 points that simulated
  the selected DUT snapshot and the pinned bench body, with the simulator
  identified in its environment block (admitted by the `sim/pdk.json` floor
  policy and carried into the record's `ngspice`, so a versionless summary
  is allowed) and every band integrity measurement passing at its expected
  value;
- the request must still be `noise v(out) Vinp dec 20 100 1meg` with the
  documented measurement expressions and limits (`common.NOISE_KLT_EXPR`,
  `common.NOISE_KLT_LIMITS`): the ratified 108.9 µVrms bound and the band are
  never relaxed, and the bench body's `Cload` must be a CL the record states.

klt 0.10 appends `info`-severity records to a corner (`dc_homotopy_recovery`:
a DC operating point was reached through a completed stepping method, the path
the harness logs show as well). **Policy for every batch population (issue
#709), stated once here:** an `info` record is narration. klt emits it after
grading and it never changes a corner's status, so no audit refuses a corner
for carrying one -- not `noise_raw.batch` here, not the open-loop AC/OP
(`klt_raw`), slew (`slew_klt`), input-offset (`offset_klt_raw`) or CMRR/PSRR
(`cmrr_psrr_klt`) envelopes, and not the bench summarizers that mint those
records (`sim/open-loop-ac/summarize_klt.py`,
`sim/cmrr-psrr/klt/summarize_batch.py`). One rule decides it everywhere,
`klt_envelope.blocking_diagnostics`: an `error` or `warning` record, and any
record that does not declare `severity: info`, still makes the corner
undecided and refuses the envelope. The aggregate
`diagnostic_counts.corners_with_diagnostics` counts `info` records too, so it
is not held to zero; each corner's own records are read instead. No
population is kept strict. Nothing else moves: no band, grid, bound or audit
tolerance, and the committed envelopes of the other four populations carry no
diagnostic at all. `test_generate.py` holds the control per population and
the two summarizers' tests hold the same one: an `info` record is admitted, a
`warning`, an `error` and a severity-less record are refused.

The harness evidence stays selected. The committed batch record
`sim/input-noise/records/20261223-213419-134b173c.{csv,md}` (fleet ngspice-47)
reproduces the harness record's `vni_int_vrms` at six significant digits at
all 45 points and 443 of its 450 derived cells; the other 7 differ in the
sixth digit only, within the CSV's printing resolution. The batch record
declares no `valid_when` (it has no `op_pass`: `klt sim` runs one analysis per
corner), so it is selected only together with an operating-point source
(next section). Its selection entry is `sim/input-noise/klt/records/<id>.record.json`;
`test_generate.py`'s `NoiseBatchAudit` selects it in a fixture copy.

### Input-noise operating-point source (issue #497)

A batch-derived `noise_raw` names its operating-point source beside its
artifacts: `noise_raw.batch.op_join` = the key of another selected record of
the **same DUT** whose CSV carries `vout_dc_v`, `vd1_dc_v`, `vd2_dc_v` and
`vtail_dc_v` per grid point (`common.NOISE_OP_CELLS`) -- the slew-rate record
is the natural one, its closed-loop follower being the noise bench's own DC
circuit. The selection refuses a batch noise record without it: a batch noise
record is never graded without an operating-point gate. `noise_raw_audit`
gains a third, independent per-point check:

- the source's `netlist_snapshot` must hash-match the noise record's: an
  operating point from another circuit is never joined silently (and the
  historical-declaration rule of the next section applies to the join as to
  every other);
- a source row missing for a grid point, or a missing / non-finite node
  voltage in it, is an error naming the point and the column;
- the harness's operating-point gate is **re-derived, never read from the
  source's own `op_pass` flag**: `sim/tools/op_sanity.py` (`|Vout - VDD/2| <=
  0.15 VDD`; `Vout`, `Vd1`, `Vd2`, `Vtail` each within `[0.02, 0.98] VDD`), the
  rule `run_noise_sweep.sh` applies. A failure is an error naming the point.

Of the harness's two per-point guards this reproduces the operating-point one
(`op_pass`); the closed-loop-gain guard (0.9 to 1.1 at 100 Hz and 1 MHz) has no
batch measurement and is **not** reproduced -- the report says exactly that
beside the join (`sources.<record>.noise_raw.batch.op_join.guards`, rendered
under the noise rule), so the lost coverage is stated, never implied away.
The committed `.record.json` predates the join; a selection edit adds
`op_join` to its `batch` block.

## Output-swing raw-evidence audit (issue #230)

The `output-swing` record pins, per PVT point, its raw DC evidence under
`swing_raw` in [`selection.json`](selection.json): one sha256-pinned coarse
and one fine transfer-curve `wrdata` file, one sha256-pinned rendered bench
netlist per pass, and the measurement configuration (coarse window, fine
half-span and step, the 0.5 x peak criterion — which must be exactly
[`sim/output-swing/swing_post.py`](../../sim/output-swing/swing_post.py)
`CONFIG`). Definition check `swing_raw_audit` re-derives the summary offline
(stdlib only) with that module — the same code `run_swing_sweep.sh` runs, so
bench and audit share one definition of the sampled estimator. The pinned
netlists must agree with the configuration and the point they are pinned to
(supply, `Vcm = VDD/2`, corner section, temperature, sweep window, recorded
vectors, wrdata target, pass label), the fine window must be centred on the
coarse crossing recomputed from the pinned coarse curve, and each curve must
carry exactly as many samples as its netlist's sweep declares. Per point the
audit recomputes the unique-crossing and plateau checks, the tracking bounds
at the sampled 0.5-times-peak region, both headrooms, the span, the fine
interpolated crossing, the peak incremental gain and the mid-swing supply
current, and holds each committed cell to the bench's `printf %.9g`
serialization of that value. Curves are strictly parsed (finite samples,
increasing scales, agreeing duplicate scale columns, exact column count);
missing, truncated, malformed or non-finite evidence, multiple or missing
coarse crossings and a fine window that truncates the accepted region are
errors naming the point and file. A summary edited coherently — bounds,
headrooms and span together, hash refreshed — still fails while the pinned
curves disagree. The record's cross-bench diagnostic columns
(`vos_offset_record_v`, `vos_delta_v`, `av0_ac_record_db`, `av0_ratio`,
`ivdd_ac_record_a`, `ivdd_ratio`) are logged, not gated, and stay outside
the audit. Historical sim records are untouched; only a new report is minted.

### Output swing from batch two-pass evidence (issue #503)

The `output-swing` record may pin the batch two-pass evidence instead:
`swing_two_pass` = `{files: {<point>: {coarse, fine}}}`, one sha256-pinned
pass-evidence JSON per pass per PVT point (`sim/output-swing/klt/grid.py`
writes them from the collected Spot jobs: the simulated DUT and bench hashes,
the worker ngspice banner and binary digest, the runner klt version, the
runner's OSDI and model digests, the PVT key, the Vid sweep actually run and
the sampled curves), beside the audited `csv` it reproduces. The same
`swing_raw_audit` definition check re-derives every cell from those curves
(`SWING_AUDIT_RULE` in the generated report) and reports
`sources.output-swing.swing_two_pass = {status: verified, points, pins_sha256}`.

Run `20261215-040930-d9aead65` (coarse job `klt-sim-bb8a2b915898`, fine job
`klt-sim-28c97912fbc4`, runner klt 0.10.0, ngspice-47) is selected by the
alternate selection
[`selections/swing-two-pass/selection.json`](selections/swing-two-pass/selection.json):
`selection.json` with `records.output-swing` replaced by that run's record and
the `inventory` pointing at the `testbenches.txt` copy beside it, whose
Output swing row cites the run's `summary.csv` (item 8 and item 9 must name
the same record). Every other record is the archived selection's. Its report
is retained in that directory's own `reports/` store; the item 8 store under
`reports/`, `../evidence/characterization.json` and the archived control
`20261127-060706-47d6403` are untouched — the coordinated refresh that moves
the default selection to this evidence is #497 / #312, not this one.

```bash
# restore the bundle first (sim/output-swing/README.md, "Two-pass batch swing audit"), then:
D=signoff/characterization/selections/swing-two-pass
python3 signoff/characterization/generate.py --selection $D/selection.json --reports-dir $D/reports --check
python3 signoff/characterization/generate.py --check            # the archived control still reproduces
```

At the pinned evidence the three swing rows carry the archived verdicts at the
same binding corners: headroom from VDD PASS, 251.488 mV at `mos_fs` / -40 C /
1.08 V; headroom from VSS PASS, 141.179 mV at `mos_ff` / -40 C / 1.08 V;
tracking span **FAIL**, 0.570960396 V at `mos_ss` / 125 C / 1.08 V (harness
0.570957773 V) — the same recorded spec miss, graded literally, never rounded
or waived. Every non-swing row is byte-identical to the archived report.

## Input-offset batch record (issue #504)

The `input-offset` record can be selected either as the local-harness CSV
(the committed selection today: `sim/input-offset/records/20260918-203858-90844d2.csv`,
`op_pass`/`xcheck_pass` written by `run_offset_sweep.sh`) or as the batch
record minted by `sim/input-offset/klt/run.sh`
(`records/<id>.csv` derived from two `klt sim` envelopes -- the open-loop
null sweep and the closed-loop cross-check -- joined per corner with the
selected open-loop record's Av0). A batch selection names
`offset_klt_raw` (six sha256-pinned files: both envelopes, both requests,
both circuit bodies) plus `av0_join` (the selected same-DUT open-loop
record the closed-loop referral reads Av0 from), and runs definition check
`offset_klt_audit` (`OFFSET_KLT_AUDIT_RULE` in the generated report, emitted
only when a record selects the family so the committed reports reproduce
byte-for-byte). Column mapping:

| CSV column | recomputed from |
|---|---|
| `vos_null_v` | null envelope `vos_null_v` (verbatim; the ratified +/- 21.9 mV [DR-2] bound lives in the pinned request's limits) |
| `vos_abs_v` | `abs(vos_null_v)` (also the `offset_magnitude` check) |
| `gain_local_db` | `20*log10(gain_local_vv)` |
| `vout_null_dc_v`, `vd1_dc_v`, `vd2_dc_v`, `vtail_dc_v`, `vibias_dc_v` | null envelope node voltages at the null |
| `vcm_v` | `vdd/2` |
| `av0_db_av_record` | the `av0_join` record's own `av0_db` cell (the summary may not carry its own Av0) |
| `vout_cl_v` | closed-loop envelope `v(out)` |
| `vout_cl_err_v`, `vos_closed_loop_v`, `vos_method_delta_v` | the referral `-(vout_cl - Vcm)*(1 + Av0)/Av0` |
| `op_pass` | re-derived: `sim/tools/op_sanity.py` rail window over Vd1/Vd2/Vtail/Vout-at-the-null, gain >= 10 V/V, exactly one crossing |
| `xcheck_pass` | re-derived: two-method agreement within `max(200 uV, 5% |Vos|)` |

The pinned null request's analysis is held to one of two windows, each with its
own literal crossing-count and local-gain expressions: `dc Vid -0.034 0.034 4u`
(the symmetric window of the drawn netlist, issue #237) and `dc Vid 0.004 0.034 4u`
(the window written for the lumped circuit, which batch record
`20261124-235819-4314768` ran). Anything else is refused.

Every cell is compared at the bench writer's printf %.9g serialization by the
SAME module the bench mints the record with
(`sim/input-offset/klt/offset_post.py`). Unlike the open-loop family, a
corner whose LIMIT check failed is admissible evidence (a ratified-bound miss
is a result the row grades); only errored or inconclusive corners, or ones
carrying a blocking diagnostic, are refused (`info` records are narration:
the [batch diagnostic policy](#input-noise-from-batch-evidence-issue-502)).
The simulator version is the
envelopes' own engine identity held to `sim/pdk.json`'s toolchain floor
(`ngspice_min_major`, the fleet policy of `sim/tools/env_identity.py`), not
the legacy exact-string pin -- the batch fleet runs newer ngspice than the
harness host did. The Av0 join refuses a row whose own columns do not spell
its point_id, a point with no finite Av0, and a join record whose netlist
snapshot does not hash-match this record's (an Av0 from another DUT or
corner is never joined silently). Selecting the batch record is a two-file
edit: the `input-offset` entry in `selection.json` (same key, so no row
moves; the harness CSV's `valid_when` flags carry over unchanged) and the
`Input offset (systematic)` line in `signoff/evidence/testbenches.txt`.

## Re-minting the deterministic rows across a netlist change (issue #497)

Every deterministic row can now be re-minted from batch `klt sim` evidence on a
changed DUT, with no local harness grid:

| Record | Batch-form evidence | Selection edit |
|---|---|---|
| `open-loop-ac` | `klt_raw` (AC + OP envelopes) | drop `klt_raw.dc_continuity`, which joins the floating-inn record that becomes historical |
| `slew-rate` | the summary record `slew_post.py write-record` mints | the writer's `klt/records/<id>.record.json` entry |
| `input-noise` | `noise_raw` + `batch` | the run's `.record.json` entry plus `batch.op_join` |
| `output-swing` | `swing_two_pass` | the two-pass run's record (issue #503) |
| `input-offset` | `offset_klt_raw` | the batch record with `av0_join` (issue #504) |
| `cmrr-psrr` | `cmrr_psrr_klt` | the batch record; the control may stay on the superseded netlist, declared historical |

`test_generate.py`'s `ChangedDutBatchSelection` is the acceptance fixture: the
design netlist gains an element, the six records above are selected from
batch-form evidence whose snapshots and recorded DUT hashes follow it (the
measurements stay; the two-pass swing evidence is synthetic), the statistical
rows take the declared historical path (DR-0015), and the CMRR/PSRR control
stays on the superseded netlist. The audit passes with no errors, the genuine
literal bound misses stay visible as `FAIL`, and the committed selection still
reproduces its report byte for byte. Negative controls on the same fixture
cover a stale DUT hash in each moved envelope, a tampered summary cell, a
missing corner, a record left on the old netlist, and a different-DUT
operating-point source or swing pass.

Out of scope here and unchanged: adopting a candidate netlist, editing the
default `selection.json`, new live evidence for a new DUT, and the statistical
rows' own re-runs (#105).

## Minting a new record, and the item 8 citation

```bash
python3 signoff/characterization/generate.py --mint
```

writes `reports/<record-id>.json` + `.md` (refusing to overwrite, and refusing
to mint at all when the inputs are in `ERROR`) and re-wraps
[`../evidence/characterization.json`](../evidence/characterization.json): a
`generic` envelope, `t1_item: 8`, whose `provenance.input` binds the new JSON
record by repo path and sha256 and whose `status` is `pass` only when the
report's overall verdict is `PASS`. Publication is serialized: a mint takes an
exclusive lock (`.mint.lock` in `reports/`, held for the life of the process),
publishes both records through no-clobber links so an existing destination is
refused byte-for-byte intact, rolls back a part-way failure, and swaps the
evidence envelope in atomically — a reader never sees a truncated envelope,
and a concurrent mint with the same record id refuses instead of overwriting.
A lock left behind by a killed mint is removed by hand before re-running.
`--reports-dir DIR` mints into (and `--check`s) another report store; only the
item 8 store under `reports/` re-wraps the evidence envelope, so an alternate
selection can retain its report without touching the item 8 citation (the
`selections/` example above).
Then refresh the two pins it prints —
`signoff/block-manifest.json` `evidence["8"].content_hash` and
`signoff/pinned-inputs.json` `inputs["8"]` — re-grade with
`bash signoff/regenerate.sh`, and run `python3 signoff/check_signoff.py`
(which also runs `generate.py --check`).

This report is cited for **item 8 only**. It is a generic aggregation of
harness-native records, not a `klt sim` or `klt yield` envelope, and must not
be cited as item 5 or item 6 evidence; `check_signoff.py` fails if the
manifest cites it anywhere else.

## PDK provenance (issue #191)

The report's `pdk_pin` is the *configured* release in `sim/pdk.json`; it is not
evidence of what a run loaded. Each selected record may additionally pin a
run-time **environment sidecar** (`sim/<bench>/records/<record-id>.env.json`,
contract and verifier in `sim/tools/env_identity.py`, captured before the
run's first solver and published only if it still matches when the harness
finalizes the record -- see `sim/README.md` "Run-time PDK/model identity",
issue #209, for that guarantee and its before/after limitation):

- `configured` (what `sim/pdk.json` asserted) is kept apart from `observed`
  (install `.fetched-version`, ngspice);
- `models` hashes the resolved `.lib`/`.include` closure of the SPICE model
  files the run loads, by path relative to the PDK install root, so absolute
  host paths never define identity and two installs with the same release marker
  but different model bytes have different `identity_sha256`;
- `osdi` is the run's OSDI identity, in one of two forms, one per sidecar
  schema (issue #428):
  - `sg13g2-opamp/env-identity/1`, a run simulated on the submitting host:
    `{manifest_sha256, manifest_schema}`, the `sim/tools/build-osdi.sh` build
    manifest (Verilog-A inputs and compiled outputs);
  - `sg13g2-opamp/env-identity/2`, a `klt sim` batch run:
    `{source: "runner", digests: {<model>.osdi: sha256}, jobs, backend}`, the
    fleet runner's own report of the models it loaded. `jobs` and `backend`
    are provenance and are not hashed.

A sidecar carries exactly one of the two OSDI identities: the verifier refuses
a build-manifest digest beside the runner identity and, since issue #720, a
runner block beside the build-manifest identity.

Selection: add `env_sidecar` and `env_sidecar_sha256` (both, or neither) to a
`records` entry. Per-record status in the report:

| status | meaning |
|---|---|
| `verified` | sidecar pinned, bound to this record, identity recomputes, compatible with the current `sim/pdk.json` release/simulator |
| `legacy-unverified` | no sidecar selected (every record committed before #191); numbers and electrical verdicts are unchanged, PDK provenance is *not claimed* and is never invented retroactively -- it needs a new run and a new record |
| `error` | sidecar missing, hash-pin mismatch, malformed, tampered, for another record, incompatible (e.g. `release_tag` changed after the run), or simulator disagreement, where the sidecar observed a different ngspice than the record's evidence ran on -- the version the summary `.md` names (`check_pdk_provenance`) or the version a pinned `klt sim` envelope ran on (`_carry_ngspice_version`), both in `records.py`: the record's rows grade ERROR, so a configuration change cannot relabel old records as verified |

A `verified` record's block (`sources.<record>.pdk_provenance`) states which
OSDI identity it carries (issue #720): `osdi_manifest_sha256` for schema 1;
`osdi_source: "runner"` and `osdi_runner_sha256`, the runner's digest map in
place of the build-manifest digest, for schema 2. The Sources table marks a
runner identity beside the record's identity digest. Whatever is wrong with a
sidecar is graded, never a traceback: a malformed or wrong-schema one -- a
runner block beside the manifest identity, the manifest form under the
schema-2 label, an unknown schema -- is an `error` naming the record, the
sidecar and the offending field, and a sidecar the verifier itself cannot check
is that one record's error rather than a report that fails to generate.

This is reported separately from the electrical PASS/FAIL. The report states PDK
reproducibility as claimed only when every selected record is `verified`.
Validation is offline: no PDK, simulator or network (`python3 -m unittest
discover -s signoff/characterization`, `-s sim/tools -p test_env_identity.py`).
Only the `open-loop-ac` harness and the shared klt wrapper
(`sim/tools/klt_run_common.sh`) write sidecars so far; other bespoke
`run_*.sh` harnesses are legacy until they call the helper.

**Does a record writer pin the sidecar it publishes?** (decided on issue #720:
not in the bench writers). The batch runners publish a schema-2 sidecar beside
each record, but the selection entries they stage (`klt/records/<id>.record.json`)
do not pin it, so an entry pasted as written leaves its record
`legacy-unverified`. The pin is left to the selector because:

- the entry is staged *before* `klt_write_envelope` finalizes the sidecar (a
  run that cannot be minted into a record publishes nothing), so the writer
  cannot know the sidecar's digest; a pin would be a separate step after
  finalization;
- every klt runner publishes its sidecar through the same wrapper and neither
  record writer (`sim/slew-rate/slew_post.py`, `sim/input-noise/klt/evidence.py`)
  pins it, so the consistent place for that step is the shared wrapper, not one
  bench;
- a committed entry is append-only evidence: the record already committed stays
  as written either way, and selecting its sidecar is a selection edit that
  re-mints this report.

Until such a step exists, selecting a batch record for `verified` provenance
means adding `env_sidecar` + `env_sidecar_sha256` to its entry by hand, as
`sim/input-noise/README.md` describes. No selection pins a sidecar today.

## Load (CL) validation

A row's displayed load is **derived**, not copied. Each non-pending row in
`selection.json` carries `load_condition: {cl, applicability, note}`; free-text
`load` is rejected. The generator parses `cl` (so `2 pF`, `2e-12 F` and
`2000 fF` are the same load) and checks it against

1. the ratified `Load capacitance, CL` row of `spec/target-spec.md` section 1, and
2. every `CL = <value> <unit>` the sha256-pinned source record's `.md` states.

Any disagreement is an `ERROR` naming the contradiction, regardless of whether
the row passes or fails electrically. `applicability` is `applies` (AC, slew,
noise, swing, ... rows) or `dc_ignored` (DC analyses, where attached
capacitance does not affect the result; the report makes no load claim there).
A legacy `applies` record that states no CL is disclosed as `UNVERIFIED`
(matches the spec only) rather than given invented provenance; records are not
rewritten, and future finalized records should state `CL = <value> <unit>`.
Other condition prose (`conditions`) is labelled descriptive and unverified.

## Corrected open-loop record (issue #101)

`open-loop-ac` selects `sim/open-loop-ac/records/20261015-103057-895d555`
(`inn` AC-grounded, issue #241), which supersedes the floating-`inn` record
`20260910-221601-22feaba`. The old record stays selected, hash-pinned, as
`open-loop-ac-floating-inn`: it is the Av0 join the CMRR mismatch summary was
measured against, so the CMRR result keeps its real provenance and is **not**
presented as recomputed against the corrected Av0 (the same dependency holds
for any other result that joined the old Av0; new numbers need separately
authorized new evidence). Once #497 has re-selected the open-loop record and
the design netlist has moved, this record is declared `historical` and its
only consumer is the CMRR Av0 join (see
[Historical (superseded) evidence](#historical-superseded-evidence-across-a-netlist-change-issue-628)).

### CMRR and PSRR from batch evidence (issue #514)

`cmrr-psrr` selects `sim/cmrr-psrr/records/20261125-103814-7fb5ff0.{csv,md}`,
produced by `sim/cmrr-psrr/klt/summarize_batch.py` from the CMRR and PSRR direct
decks' `klt sim` envelopes. `cmrr_psrr_klt` = `{control, files}` pins, each with
its sha256, the envelope, request and bench body of both decks, plus definition
check `cmrr_psrr_klt_audit` (`CMRR_PSRR_KLT_AUDIT_RULE` in the generated
report): every cell is re-derived from the envelopes (`cmrr_db` = `Av0 - Acm0`,
`psrr_db` = `Av0 - Avs0`, dB), the two decks must share DUT, model deck and
simulator version and agree on Av0, and both plateau guards must hold. `control`
names the superseded harness record, kept selected as `cmrr-psrr-harness`: only
its Acm0 is compared. The record carries no `op_pass` and no 1 kHz columns, so
the PSRR row has no 1 kHz context figure (reasons: `sim/cmrr-psrr/README.md`).

**A control of another circuit (issue #497).** The Acm0 comparison is a
same-DUT regression check: it asks whether the batch deck reproduces the
harness's own Acm0 on the *same* circuit, which is what "wrong common-mode
stimulus?" means. A dispatch worker cannot run a new harness control after a
netlist change, so the audit now establishes the control's standing from
evidence, not from its key: the control's `netlist_snapshot` is hashed against
the record's. **Same circuit** -- the comparison applies exactly as before
(`CMRR_PSRR_CONTROL_DB`, 0.001 dB, unchanged) and the report is unchanged.
**Another circuit** -- nothing is compared (a control of another netlist has no
Acm0 of this DUT), the declaration rule of the historical section does not
apply to that join (no evidence crosses it), and the report states the lost
coverage: `sources.<record>.cmrr_psrr_klt.control_same_dut = false` with a
`control_note`, rendered beside the CMRR/PSRR rule. Both fields are emitted
only in that case, so a same-DUT selection reproduces its report byte for
byte. What still guards a wrong stimulus without the control: the pinned bench
bodies' stimulus (`check_stimulus`: unit AC magnitude on `Vinp`/`Vsrip`), the
two decks' shared Av0 and both plateau guards -- all on the pinned artifacts,
independent of any harness record. No spec bound moves. A control whose
snapshot is missing, or whose CSV no longer matches its pin, is still an error.

### Input common-mode range from batch evidence (issue #237)

`input-cmr` may select the 45-point batch grid instead of the local harness
CSV: `icmr_klt` = `{files: {envelope, request, bench_body},
regression_reference}`, each file with its sha256. The batch record is minted
by the bench itself: `sim/input-cmr/klt/record.py` derives
`records/<id>.csv` and `.md`, the DUT snapshot `netlist-snapshots/<id>/` and
the selection entry `klt/records/<id>.record.json` from the run's own
envelope, as the slew-rate and input-noise runners do. Every cell is either
an envelope measurement copied verbatim or derived by a function of that
module (`vcm_v`, the `icmr_span_v` cross-check, `contains_vcm` and the three
validity flags), and definition check `icmr_klt_audit` (`ICMR_KLT_AUDIT_RULE`
in the generated report, emitted only when a record selects the family)
re-applies the same functions to the pinned envelope.

The definition does not change with the evidence: DR-0006's input-stage range,
lower bound the `v(tail) = Vdsat(M5)` crossing and upper bound the
pair-saturation crossing at each sample's own body bias. The ICMR row stays
Measured (not yet ratified). What the audit adds on top of the summary:

- the envelope decides all 45 corners exactly once, ran as a batch job, names
  one ngspice version admitted by the `sim/pdk.json` floor, and simulated the
  selected DUT snapshot and the pinned bench body at the pinned model deck;
- the request carries the documented sweep (`dc Vcsw 0 1.32 250u`), every
  published measurement, and every integrity measurement with its limits
  unrelaxed (pinned literally in `common.ICMR_KLT_LIMITS` from
  `make_requests.py`);
- the envelope passes the bench writer's own integrity gate
  (`compare.index_envelope`): no limit here is ratified, so a failed
  measurement is an artifact and an error, never a failing row;
- because both bounds are read off replica cards, each replica in the pinned
  deck is held to the DUT card it stands in for on model, w, l, ng and m --
  the bench's own gate (`replica_geometry.py`), re-applied here, so a redrawn
  DUT can never be measured against another device's edge;
- `regression_reference` pins PR #680's same-DUT comparison of this `klt sim`
  form against the local harness that defined the bounds
  (`klt/records/20261215-040944-10113ba8.compare.json`, 45 of 45 points
  `agree`); it must still read `agree` over the 45 points. The harness record
  is not a control for a different DUT: a re-run's own comparison with it is
  reported by the bench, never hidden.

`valid_when` is `op_pass`, `lo_located` and `hi_converged` (each `== 1`);
`op_pass` is the harness's own centre-operating-point rule (the output is
expected to be railed in this open-loop bench, so it is not part of it).
`contains_vcm` -- DR-0006's low-rail finding, the points whose measured range
excludes the nominal `Vcm = VDD/2` -- is row context, audited against the
pinned bounds. `test_generate.py`'s `IcmrKltAudit` is the control suite: it
stages the committed first grid envelope through the bench's writer and
covers every refusal above; `sim/input-cmr/klt/test_record.py` covers the
writer itself.

### Slew-rate from batch evidence (issue #501)

A slew record may pin the batch `klt sim` evidence instead of (or beside) the
local waveforms: `slew_klt` = `{files: {envelope, request, bench_body}}`, each
with its sha256, plus definition check `slew_klt_audit` (`SLEW_KLT_AUDIT_RULE`
in the generated report). The envelope returns no waveform, so the audit
recomputes both edge rates, the inner rates, linearity and `min(rise, fall)`
from the four measured window crossings, derives the op / linearity / traverse
/ drive flags from the reported quantities and the request's unrelaxed
limits, and requires the 45 corners to be decided exactly once, on the
selected DUT and the pinned bench body, with one consistent ngspice version.
Rates match within `sim/slew-rate/klt/compare.py`'s 2e-3 relative tolerance
(a different circuit simply yields different numbers); a corner below the
bound is a failing row, never an error. `slew_raw` stays accepted.

**The summary record (issue #497).** The envelope alone was never selectable:
a selection entry needs a `csv`, an `md` and a `netlist_snapshot`. `sim/slew-rate/klt/run.sh`
now derives them through `sim/slew-rate/slew_post.py write-record` -- the rates
from the four measured crossings (`klt_rates`), the four validity flags from
the reported quantities and the request's limits (`klt_flags`), the two
functions `slew_klt_audit` itself applies, so bench and audit share one
definition -- and publishes `records/<id>.{csv,md}`, the DUT snapshot
`netlist-snapshots/<id>/opamp_core.spice` and the selection entry
`klt/records/<id>.record.json` **before** the harness comparison runs. A changed
DUT that disagrees with the old harness record therefore still gets its record;
the disagreement is the comparison's exit 5, reported after the fact. The CSV
carries only audited columns (no waveform extrema, window limits or supply
currents, which the envelope cannot derive), every cell at printf %.9g; the
Markdown states the load and names no simulator (the envelope carries the
version, admitted by the `sim/pdk.json` floor policy). The writer refuses what
the audit would refuse: an undecided, missing, duplicate or diagnostic-bearing
corner, a non-positive crossing interval, a reported rate off its own
crossings, a request lacking a flag's limits, and a DUT or bench body that is
not the one the envelope simulated (a netlist edited during the run stages
nothing). `SlewKltAudit` selects the writer's output in a fixture copy; it
reproduces the harness record's flags at all 45 points and its rates within
compare.py's tolerance.

The new CSV has no `op_pass` / `gm_status` columns and names `iq_a` where the
old one named `ivdd_total_a`. Nothing was deleted to make it fit: the record
selects `klt_raw` (six sha256-pinned files: the AC and OP `klt sim` envelopes,
the `klt pex --measure-command` measurement document, both requests and the
bench body) and runs definition check `open_loop_klt_audit`
(`KLT_AUDIT_RULE` in the generated report). Column mapping:

| CSV column | recomputed from |
|---|---|
| `av0_db` | AC envelope `av0_db` (`find vdb(out) at=1`) |
| `gbw_hz` | AC envelope `gbw_hz` (`when vdb(out)=0`) |
| `pm_deg` | `180 + degrees(phase_at_ugf_rad)` |
| `iq_a` | OP envelope `ivdd_total_a` (`-i(vdd)`), which **includes** the bench's 10 µA `Iibias` reference |

Operating-point sanity (Vcm = VDD/2, |Vout - VDD/2| <= 0.15 VDD, Vout within
0.02 VDD of neither rail) is recomputed from the raw OP values. The legacy
check on the internal nodes `vd1`/`vd2`/`vtail` and the gain-margin status are
not re-measured by the corrected bench; the audit joins the superseded
record's `op_pass` as disclosed evidence (the AC ground element does not change
the DC operating point, confirmed by Vout and total VDD current agreeing to
10 µV and 10 nA), and says so in the report caveats. The envelopes ran on the
batch fleet, whose worker could not read the PDK release stamp, so the record's
PDK provenance stays legacy/unverified.
