# T1 signoff — the graded verdict of record

This block's position on the klayout-tools **design-evidence ladder** is not
prose in this file. It is
[`block-manifest.json`](block-manifest.json) — what this block claims, and the
evidence envelope backing each claim — graded mechanically by `klt signoff
--manifest`, with the graded output committed under
[`reports/`](reports/) as append-only evidence.

Read the newest record in `reports/` for the current per-item verdict. Nothing
in this file restates it, on purpose: a hand-maintained checkbox list goes
stale the moment either the evidence or the checklist moves, and both move.
(The checklist itself grew an eleventh item — power delivery (structural) — on
2026-09-17, 2AMLogic/klayout-tools#2025, which invalidated every hand-read T1
claim in the fleet at a stroke. That is exactly the failure mode this
register replaces.)

```bash
bash signoff/regenerate.sh --dry-run      # render the report, write nothing
bash signoff/regenerate.sh                # mint a new record under reports/
python3 signoff/check_signoff.py          # offline: pins + record consistency
python3 signoff/check_inventories.py      # offline: item 1/9/10 inventory entries
python3 signoff/check_signoff.py --run-klt  # + re-grade and diff vs the record
```

`klt signoff --manifest` exits **3** when the block is not yet T1 and **0**
only at full T1 — both mean the report rendered. Exit 1/2 mean no report was
produced. The scripts above encode that distinction; a caller of `klt` that
treats 3 as failure cannot run on a block that is not already finished.

`regenerate.sh` publishes atomically: the JSON pass is written to a hidden
`reports/.staging.*` file (never matching `*.signoff.json`), validated, and
hard-linked into place only if klt exited 0/3 and the document parses. A failed
or malformed run, or a concurrent run with the same record id, never leaves a
partial verdict that `check_signoff.py` would pick as the latest report.
Offline tests: run by CI's signoff test discovery (see "Offline test discovery"); alone: `python3 -m unittest discover -s signoff -p 'test_regenerate.py'`.

- **Checklist** (the item skeleton, parsed at run time):
  `klayout-tools/docs/design-evidence-tiers.md`
- **Grader contract** (manifest shape, reasons, what is and is not graded):
  `klayout-tools/docs/cli/signoff.md`
- **klt revision this repo grades against**: pinned in
  [`klt-pin.txt`](klt-pin.txt) — floating `main` would make the committed
  record disagree with a re-run for reasons unrelated to this block's evidence.

**How the register's entry points pick their `klt`.** `check_signoff.py --run-klt`
and `regenerate.sh` share one selection rule, `klt_command()` in
`check_signoff.py` (`regenerate.sh` reads it through `python3
signoff/check_signoff.py --print-klt-command`). By default both always run the
pinned revision via `uvx --from git+https://github.com/2AMLogic/klayout-tools@<pin> klt`,
**even if a global `klt` is on `PATH`** (a different revision would grade a
different checklist). If `uvx` (or the pin) is unavailable both refuse with a
setup message; neither falls back to an unverified global `klt`. The first run
may need network access to populate the uv cache. `KLT_SIGNOFF_CMD` (space
separated command) overrides this for controlled environments; whoever sets it
owns revision correctness. CI sets `KLT_SIGNOFF_CMD=klt` because the preceding
step installs the pinned revision with pip. Selection is covered offline by
`KltCommandTest` in `test_check_signoff.py`, and its reach into `regenerate.sh`
by `test_regenerate.py`.

## Block kind: `analog`

Confirmed against the block, not assumed: this repository is the plain-CMOS
twin of its gf180/sky130 counterparts (per `CLAUDE.md`, CMOS only unless a
decision record opens the HBT stretch — none has), `design/opamp_core.sch`
holds a hand-captured two-stage Miller op-amp schematic, the netlist under
`design/netlist/` is regenerated from that schematic rather than synthesized,
and there is no RTL, no gate-level netlist and no partition boundary to
declare — so this is a single-kind `analog` manifest, graded against the
Analog column of the per-kind items (1, 2, 5, 7 and 11), not a
`mixed-signal` one.

Consequence worth stating: for an analog partition, **item 7 accepts a `klt
pex` report and nothing else**, and item 5 accepts `klt sim` and nothing else.
A clean DRC, or any pre-layout corner sweep — however thorough — renders
`wrong_kind`, not `met`.

## What the manifest cites, and what it deliberately does not

**The manifest cites nine items: 1, 9 and 10 (the inventories below),
5 (the `klt sim` envelopes, with declared gaps; see "Item 5 envelope
coverage" below),
8 (the characterization report, below) and 2 (Layout), 3 (DRC clean),
4 (LVS clean) and 11 (Power delivery, structural).** The layout items are about the same
committed stream, `layout/opamp_core/opamp_core.gds`, and every one of them
pins that stream's own sha256 — because a `drc`, `lvs` or `erc` envelope all
record the sha256 of the layout they ran on in `provenance.input`:

| Item | Envelope cited | Produced by |
|---|---|---|
| 2, 3 | `layout/opamp_core/drc_report.json` | `klt drc --deck sg13g2` |
| 4 | `layout/opamp_core/lvs_report.json` | `layout/opamp_core/run_lvs.sh` |
| 11 | **both** `layout/opamp_core/erc_report.json` *and* the same LVS report | `layout/opamp_core/run_erc.sh` (+ the LVS run above) |

Items 5, 6 and 7 still render `unmet` with reason `no_evidence`, which
remains the honest graded result rather than a placeholder. For item 7 the
`klt pex` report on the drawn netlist (2026-12-27) fails the phase-margin
bound on the extracted leg and carries one corner with no extracted value,
so it is not cited (see "Item 7" below). Item 8 is cited
but renders `unmet` with reason `check_failed`. Its envelope truthfully
carries `status: "fail"`, because the characterization report it wraps grades
three ratified rows FAIL (see below and
[#101](https://github.com/2AMLogic/sg13g2-opamp/issues/101)).

**Why a `drc` envelope is a legitimate citation for item 2, and not
borrowed-green.** Item 2 has no `klt` verb of its own, so the grader scores it
on "some passing envelope was cited at all", never on topical relevance — a
passing envelope for anything would render `met` and the tool would have no
basis to object. That is exactly why the citation has to earn its place by
argument, here:

- The envelope's `provenance.input.content_hash` **is** the committed GDS's
  own sha256. The envelope does not merely pass; it names the artifact item 2
  is about, by content.
- `pinned-inputs.json` maps that pin to `layout/opamp_core/opamp_core.gds`
  and `check_signoff.py` re-hashes the file offline, so the chain "the record
  says `met`" → "because this envelope passed" → "on exactly the stream
  committed in this repo" is closed on both ends and fails CI if either end
  moves.
- The half item 2 asks for that no envelope can carry — "reproducibly
  generated or with documented provenance" — **this block claims the
  documented-provenance alternative, and since #201 the "reproducibly
  generated" half is additionally CI-enforced.** The register's citation
  still rests on the documented-provenance chain — `layout/README.md`'s
  revision table (exact `klt` revision, curated-deck hash and PDK release
  the committed bytes were produced with) and its "Determinism" section —
  but the regeneration itself is no longer only a human-verified property:
  `.github/workflows/signoff.yml`'s `layout-regen` job provisions the
  pinned PDK (shared `setup-sg13g2-pdk` composite action with the
  netlist-regen job) and runs `python3 layout/opamp_core/generate.py
  --check` on every push, PR and merge-group (merge queue) run, installing
  `klt` at
  `layout/klt-pin.txt`'s tag commit in its own environment — deliberately
  not this register's grading pin, `signoff/klt-pin.txt`, which governs how
  the checklist is parsed, not how the evidence is produced — plus
  `klayout==0.30.10` under the job interpreter, the same two-environment
  split the committed bytes were made with. A byte drift, a DRC-report
  drift, a missing `klt` or a failed PDK fetch all fail the job; nothing is
  downgraded to a pass. The offline re-hash above and the regeneration gate
  are complementary: the first closes "someone hand-edited the stream", the
  second closes "the generator stopped reproducing it".
- The one assumption identified as most likely to break silently — that
  `klt gen mos_array`'s common-centroid unit ordering is what makes the
  block's `B A A B` interdigitation actually common-centroid, via
  `assert_common_centroid()` inside `generate.py` itself — is asserted at
  every regeneration and every `--check` run, so a `klt` behaviour change
  that broke it now fails the CI regeneration gate directly rather than
  only surfacing as an unexplained byte diff.
- The earlier deferral — "standing up a second CI job that installs `klt`
  **and** the pinned PDK was considered and deferred as materially higher
  cost", recorded in
  [#50](https://github.com/2AMLogic/sg13g2-opamp/issues/50) — was reversed
  by [#201](https://github.com/2AMLogic/sg13g2-opamp/issues/201): #190 had
  already added the pinned-PDK provisioning for the netlist-regen job, and
  factoring that fetch into the shared composite action removed the
  duplication cost.

**Item 3's coverage disclosure is in `layout/README.md`**, quoted verbatim
from the cited report's own `coverage` block: `deck_scope` (19 rule
families), `layers_in_stream_without_rules` (`30/25`, `63/0`, `99/50`,
`129/0`, `189/0` — the matched arrays' dummy-column marker and the MIM
plate's `Vmim` cut among them), `unchecked_rules` (`NW.b1`, net-aware, not
run by this engine) and `rules_skipped` (6 of 62, all
`no_applicable_geometry`). `klt signoff` reports those fields but does not
grade them, so a `met` verdict on item 3 is **not** evidence the gaps were
disclosed; read the disclosure, not the verdict. The deck itself is
klayout-tools' own curated 62-rule starter deck (43 rules through the
`v0.6.0` layout pin, when the n-wells, the tap implants and the MIM plate
were still unchecked), **not IHP's foundry signoff deck** — see
`layout/README.md` → "Curated deck vs. IHP's foundry deck".

**Items 1, 9 and 10 are cited through artifact-anchored `generic` envelopes**
(klayout-tools#2718, available from the pinned revision on). These items have
no `klt` verb, so the old advice was to leave them visibly `unmet` rather than
borrow a passing DRC report. The grader now accepts a `generic` envelope that
declares `"t1_item": <id>`, names the audited file in `provenance.input.path`,
records its `content_hash`, and is pinned by the manifest at the same hash;
`klt signoff` re-hashes that file, so an edit after the attestation renders the
row `unmet` / `stale_evidence`. The three audited files are plain-text
inventories under [`evidence/`](evidence/):

| Item | Envelope | Inventory it is bound to | What the inventory attests |
|---|---|---|---|
| 1 Design sources | [`design-sources.json`](evidence/design-sources.json) | [`design-sources.txt`](evidence/design-sources.txt) | the schematic, symbol, committed netlist and the `xschem` command that regenerates the netlist; the netlist was regenerated from the schematic against PDK v0.3.0 and matched the committed one byte for byte except the `** sch_path:` header comment |
| 9 Testbenches shipped | [`testbenches.json`](evidence/testbenches.json) | [`testbenches.txt`](evidence/testbenches.txt) | one line per ratified measurement row of `spec/target-spec.md` section 2: its `sim/` bench, cold-start command, committed record and the pinned PDK revision (`sim/pdk.json`) |
| 10 Repo hygiene | [`hygiene.json`](evidence/hygiene.json) | [`hygiene.txt`](evidence/hygiene.txt) | the README sections (what the block is, the spec table, how to reproduce), `LICENSE` and the CI workflow `.github/workflows/signoff.yml` |

**What that does and does not mean.** `status: "pass"` in each envelope is the
author's assertion, bound to bytes. It is not a re-audit by the tool: `klt
signoff` verifies that the inventory still has the hash the envelope named, not
that its contents are true. The audit behind the assertion is stated in each
inventory's header. In particular the item 9 audit was *static* (scripts,
templates, READMEs, committed records and the PDK/OSDI preflight were checked;
the PVT and Monte Carlo grids were not re-executed for the attestation), and
`Area` (`[TBD-12]`) is not a ratified row, claims no measurement and has no
bench. Refresh an envelope (and its manifest pin) whenever the inventory it
names changes; `check_signoff.py` fails offline if the pin and the file
disagree, and `--run-klt` fails with `stale_evidence` if only the inventory
moved.

**What CI re-checks in those inventories, and what stays a dated audit.**
A hash binds the inventory *text*; it does not notice a cited record being
deleted or a runner losing its executable bit while the text stands still.
[`check_inventories.py`](check_inventories.py) (offline, stdlib-only, run in
the offline half of the `signoff` job) reads the three inventories through a
documented parseable subset of their existing format — `key: value` lines in
`design-sources.txt` / `hygiene.txt`, `row | bench | command | record` lines
in `testbenches.txt`; the grammar is in the script's docstring — and on every
push, PR and merge-group (merge queue) run verifies:

| Continuously checked (CI) | Inventory |
|---|---|
| schematic, symbol, committed netlist, `xschemrc` and sizing basis exist; `netlist-origin` names the listed schematic; the `regenerate` command's `cd`/`--rcfile`/`-o`/schematic arguments resolve to the listed `xschemrc`, netlist directory and schematic, and the netlist file name is the schematic stem + `.spice`; `design/README.md` has the "Running xschem / regenerating the netlist" heading; `sim/pdk.json` exists | `design-sources.txt` |
| per row: bench dir exists; the cold-start runner lives in it, exists, has the executable mode, and parses with `bash -n`; every `${EXPERIMENT_DIR}/testbench/…` template it references exists; the bench README has a "Cold-start invocation" section that names the runner; the cited record exists under `<bench>/records/`, is non-empty and has its `.md` companion. Shared harness files exist (`.sh` ones parse); `sim/tools/build-osdi.sh` is executable; the stated PDK pin agrees with `sim/pdk.json`'s `source`/`release_tag` | `testbenches.txt` |
| `README.md` has the "Why this block, on this PDK", "Target specification", "Reproducing the results" and "License" headings. `spec/target-spec.md` has a section 2 heading and every bench README has "Cold-start invocation". `design/README.md`, `signoff/README.md`, `LICENSE` (with its Apache License 2.0 header) and the workflow exist. The workflow triggers on push, pull_request and merge_group, invokes the shared offline runner (which runs `check_signoff.py` and this validator) and runs `check_signoff.py --run-klt`. | `hygiene.txt` |
| in a git checkout: every path above is tracked, and every runner's *committed* mode is `100755` | all three |

Negative controls ([`test_check_inventories.py`](test_check_inventories.py),
also in the offline half) build a throwaway fixture tree from what the
inventories name — never touching the real checkout — and assert the exact
diagnostic for a deleted cited record, a runner without its executable bit
(working tree and committed mode), invalid shell syntax, a missing design
source, a missing hygiene artifact, a missing heading, template, shared
harness file, workflow step or offline validator, and a PDK pin that disagrees.

**Still dated manual audits (2026-10-08), not machine-checked:** that the
committed netlist is what `xschem` generates from the schematic (the
regeneration diff needs xschem and the PDK; a path existing says nothing about
equivalence); byte freshness of any source, record or README (only
existence, headings and the cited command are checked — record *contents*
for item 8 are pinned separately by `characterization/selection.json`); that
any PVT/MC grid ran as recorded or would reproduce today; that the PDK v0.3.0
install and OSDI build resolve (`build-osdi.sh --check` needs the PDK); and
that README prose is accurate beyond carrying the named headings. Limits of
the parse itself: a template whose path is built some other way than
`${EXPERIMENT_DIR}/testbench/<name>` is not seen, and a `${var}` inside a
template name is matched as a glob (at least one file must match). Changing an
inventory's wording outside the documented subset fails this check rather
than being skipped; changing it at all still needs the envelope, the
`pinned-inputs.json`/manifest pin and a new signoff record refreshed together.

Item 2 is still cited through the native `drc` envelope, which the grader
accepts without being able to judge its relevance (`topic: not bound` in the
report); binding it with a `generic` envelope over the GDS is a possible
follow-up and is not done here.

**Item 7 (post-layout verification) is NOT cited. The `klt pex` report on the
drawn netlist (2026-12-27) fails the phase-margin bound on the extracted leg
and carries one corner with no extracted value.** Both legs use the drawn
fingering (DR 0008, #237) and the bench AC-grounds `inn` (#241). At
`mos_ff/1.32 V/125 C` the extracted leg has 59.81 deg of phase margin against
the ratified 60 deg; at `mos_tt/1.08 V/27 C` both extracted legs graded the
corner inconclusive and its four rows carry no value. Item 7 stays
`unmet / no_evidence`: a report exists, but it does not clear every bound.
The design margin is tracked in
[#767](https://github.com/2AMLogic/sg13g2-opamp/issues/767).

*What was run.* `bash layout/opamp_core/run_pex.sh` from `e235e5e9`, host
`klt 0.10.14.dev1248`, fleet runner `klt 0.10.0`, IHP-Open-PDK 0.3.0:
`klt pex --deck sg13g2` over the committed GDS with `--measure-command
sim/post-layout/measure_openloop_ac.sh` and reference
`design/netlist/opamp_core.spice` (`reference_netlist_sha256` `6f210710…`).
The 45-point PVT grid (5 MOS corners x -40/27/125 C x 1.08/1.20/1.32 V,
CL = 2 pF) went to the Spot batch fleet as four `klt sim` requests, no local
ngspice loop: schematic AC `klt-sim-a9b53bc8d059` (done, 12 s), schematic OP
`klt-sim-3d835b441fb4` (done, 12 s), extracted AC `klt-sim-3088a4d091e3`
(exit 4, 11 s: 43 pass / 1 fail / 1 inconclusive) and extracted OP
`klt-sim-801ea101d9c4` (exit 4, 13 s: 44 pass / 1 inconclusive). All four
were admitted without a capacity refusal. `klt pex` wrote
`layout/opamp_core/pex_report.json` (`measurement.mode: command`, 180
`delta[]` rows over 45 corners, `status: error`: 176 pass, 0 fail, 4 error)
and exited 4. Evidence:
[`sim/post-layout/records/20261227-225831-e235e5e9/`](../sim/post-layout/records/20261227-225831-e235e5e9/README.md)
-- the four client envelopes, each with its batch job id in
`environment.remote`.

*Per-row verdict (`sim/post-layout/check_bounds.py`, exit 1; no bound
moved).* 44 of the 45 corners carry an extracted value. The bounds are
`spec/target-spec.md` Sec 2 (DR-2 worst case, CL = 2 pF).

| Row | Schematic worst | Extracted worst | Extracted vs schematic | Bound | Extracted verdict |
|---|---|---|---|---|---|
| DC gain | 42.68 dB | 42.68 dB | +0.00074 to +0.00158 dB | >= 37.8 dB | within bound at 44/44 graded corners; FAIL on 1 unresolved corner |
| GBW into 2 pF | 8.23 MHz | 8.18 MHz | -0.75 to -0.60 % | >= 4.74 MHz | within bound at 44/44 graded corners; FAIL on 1 unresolved corner |
| Phase margin | 60.46 deg | **59.81 deg** | -0.69 to -0.45 deg | >= 60 deg | **FAIL** at `mos_ff/1.32 V/125 C` (1 of 44 graded corners); 1 unresolved corner |
| Quiescent current | 84.85 uA | 84.85 uA | -7.7 to -4.4 nA | <= 119.7 uA | within bound at 44/44 graded corners; FAIL on 1 unresolved corner |

At the fast/hot corner the extracted phase at unity gain is -2.09765 rad
against a minimum of -2.09440 rad. Phase margin fell by 0.64 deg from the
schematic reading to the extracted reading, calculated before rounding; the
schematic leg clears the bound there by 0.46 deg. The next three lowest
extracted corners (`mos_ff/1.32 V/27 C` 60.12 deg, `mos_sf/1.32 V/125 C`
60.08 deg, `mos_ss/1.32 V/125 C` 60.27 deg) are within 0.27 deg of the
bound. The extracted netlist expands the schematic's `m`/`ng` fingers,
supplies explicit diffusion areas and perimeters, and adds interconnect R/C.
The run measures their combined effect. In the earlier AC-grounded control at
1.20 V and 27 C, GBW dropped by 0.36–0.39% with R/C stripped and by a further
0.38–0.41% with R/C restored. Isolating the R/C contribution at the failing
corner would require the same control there.
[DR 0008](../spec/decision-records/0008-drawn-fingering-device-representation.md)

*The unresolved corner.* At `mos_tt/1.08 V/0.54 V/27 C`, ngspice reported
`nonconvergence` during dynamic gmin stepping and recovered the DC point by
source stepping, on the extracted AC leg and again on the extracted OP leg.
The bench's `options.fail_on_diagnostic` grades each corner inconclusive, so
`klt sim` exited 4 on both. The raw extracted readings (45.55 dB, 10.47 MHz,
64.03 deg, 78.88 uA) meet their numeric limits, but none is cited: the
measure command wrote the corner's four rows with `value: null` (#768, so
that the leg is carried instead of aborting the run) and `klt pex` graded
them `error`. The schematic leg passed that corner. The report says nothing
about that corner, and that is a finding too: a citing run needs every
corner graded.

*Report fields, read from this run's own report.* `body_bias.status:
"biased"`: 0 unbiased devices, no unbiased nets, no unbiased PMOS body
nets. `extraction.model` is a **quasi-static lumped RC** model: one
frequency-independent R and C per net; resistance a single lumped series
resistance per net, from conductor sheet resistance only, distributed as a
star across the net's device terminals (not a per-segment RC ladder;
`--distributed-rc` / `--critical-net` were not used); capacitance
net-to-ground from each net's own area/perimeter plus net-to-net for
vertical-overlap (crossover) coupling. Lateral same-layer coupling is
modelled only for declared `--critical-net` nets, and none were declared, so
**no lateral coupling is in this result**; fringe shielding, skin effect and
distributed transmission-line behaviour are not modelled. **Contact and via
(cut) resistance is not included** in the written net (the report's own
`resistance` text, `klt 0.10.14.dev1248`, as 0.10.12.dev16 said in #751), so
each net's written series resistance under-counts the drawn net's.
`parasitic_integrity`: 9 nets checked, 0 findings. `klt pex` with
`--measure-command` reports `pin_count_mismatch` and `flat_dut_mismatch` as
`null` by construction; its `model_mismatch` block for this extraction is
`kind: "count_only"` (both legs instantiate `sg13_lv_nmos`, `sg13_lv_pmos`
and `cap_cmim`; the counts differ by finger decomposition only, with `m`/`ng`
expanded into explicit instances), not a `model_set` divergence;
`instance_params_not_carried` is `m`, `ng` (`m` alone for `cap_cmim`), and
`device_delta` lists `l` and `w` between the two netlists' cards for the
same reason and nothing else. The extraction deck is `sg13g2` with
`deck.released: false` (the curated starter deck, not the foundry deck). The
source/drain implant layers are not drawn by `klt gen mos_array`
(klayout-tools#2580, see `layout/README.md`); this extraction still finds
all 32 devices and `body_bias` reports every body biased, so the undrawn
implants do not change the extracted device list or the body biasing, but
whether they change junction capacitance was not investigated (the curated
deck has no implant rule to extract it from). Neither the starter-deck nor
the implant caveat has been quantified.

*Rows covered vs not covered post-layout.* Covered by the run: DC gain, GBW,
phase margin and quiescent current at 44 graded corners of the 45-point
grid. **Not covered post-layout:** the four rows at the unresolved corner,
slew rate, input-referred noise, offset (including its statistical basis),
CMRR, PSRR and output swing. A future item 7 `met` will say nothing about
the rows beyond the four AC/OP ones either. Tracker:
[#3](https://github.com/2AMLogic/sg13g2-opamp/issues/3).

*Earlier runs.* The 2026-12-27 16:28 run (`b24fc56e`, host `klt
0.10.14.dev890`) reached the same extracted AC verdict (43 pass / 1 fail /
1 inconclusive, 59.81 deg at the same corner) but wrote no report, because
the harness then refused a document for a leg with an inconclusive corner
(#768, fixed by #770) and the extracted OP leg was never submitted; its
runner reports are kept under
`sim/post-layout/records/20261227-162805-b24fc56e/`. The extracted netlist
is byte-identical between the two runs (`e1e454e5…`, 32 devices, 9 nets).

*History: the #236 report.* The `pex_report.json` and `opamp_core_pex.spice`
beside the GDS were the #236 run (host `klt 0.7.1`, 38 devices with dummy
columns, 180 `delta[]` rows all `pass`, `check_bounds.py` exit 0: gain
42.19 dB, GBW 5.956 MHz, PM 75.19 deg, Iq 84.84 uA) until the 2026-12-27
report replaced them. That run is superseded and must not be cited: its
schematic leg simulated lumped `ng=1` devices against the drawn fingers,
which carried the Iq delta (-25 %) and most of the gain delta
(`sim/fingering-probe/`), and its bench left `inn` AC-floating before #241.
It stays in the history of those two paths as the record of that run only.

**Item 11 is the one compound citation, and what it does and does not
prove.** T1 item 11 (power delivery, structural — klayout-tools#2025) is the
first item no single artifact proves, so its manifest entry is a *list*: the
`klt erc` supply run plus the LVS report item 4 already cites. The supply
spec that run grades against is
[`layout/opamp_core/erc_supply_spec.json`](../layout/opamp_core/erc_supply_spec.json),
which carries an inline justification for every `stackup` entry, every
`label_layer` and both `ties[]` entries; the run is
[`layout/opamp_core/run_erc.sh`](../layout/opamp_core/run_erc.sh). What the
graded verdict rests on, stated here rather than left in the envelope:

- **Two supplies, `vdd` and `vss`** — this block's entire supply set — each
  declared `"kind": "supply"` with `islands: 1`, each resolving to exactly
  one labelled island, with zero `erc.unconnected_net`, zero
  `erc.supply_short` and zero `erc.missing_tie` (`erc_status: "clean"`,
  `erc_finding_count: 0`).
- **Both supplies are paired to a reference-side net** in the cited LVS
  report's `net_correspondence` (`vdd` → `VDD`, `vss` → `VSS`, both
  `pin: true`), which is the analog branch of the item — the block cites no
  `place-and-route` response, so `power_connectivity: "unchecked"` is the
  right and sufficient state here, exactly as it is for item 4.
- **Ties are declared, not disclosed away.** klayout-tools#2169 — where a
  declared `ties[]` entry collapsed a routed design into one island and
  reported a *false* `erc.supply_short` — is fixed in the `klt` that produced
  the committed report (`provenance.klt_version`), so the honest move is to
  declare the ties and let them be computed, not to file a
  `ties_disclosure` that item 11 would (correctly) render `unmet`. Both ties
  are graded as `checked` work, neither is `skipped`.
- **The n-well tie is derived from drawn geometry; the substrate tie is a
  caller assertion.** SG13G2 draws no p-substrate layer, so `psub_tie_vss`
  uses `well_layer: null` + `well_boxes` (klayout-tools#2255) naming the
  three NMOS guard-ring extents one at a time. The report says so itself in
  `erc_coverage.checked_by_well_assertion`. That is weaker provenance than
  the drawn `NWell` the `vdd` tie uses, and it is stated rather than buried.
- **What a clean `erc.unconnected_net` here is *not* evidence of.** The rule
  counts islands *carrying the declared label* (klayout-tools#2497), and this
  stream draws exactly one label per port — so it cannot, even in principle,
  report a severed-but-unlabelled rail fragment. `nets[].matched_islands: 1`
  in the report is that bound made visible. The independent evidence that no
  fragment is orphaned is the cited LVS compare (9/9 nets, 32/32 devices,
  `status: "match"`) and the generator's own connectivity self-check — not
  this rule.
- **The antenna half of the same envelope checked nothing.** `klt` ships an
  antenna-ratio limit table for sky130 only, so every one of the 49
  gate×level antenna work items is in `coverage.skipped` with reason
  `missing_antenna_pdk` and the envelope's own `status` is `not_checked`.
  Item 11 deliberately does not grade that field (it grades the supply rules
  directly), and antenna is tracked separately as klayout-tools#1994 — but a
  reader should not mistake the `met` row for an antenna verdict.

The layout generator also runs a connectivity **self-check** — it re-extracts
the drawn metal and asserts the nine nets are wired as
`design/netlist/opamp_core.spice` says, with no open, no short and nothing
floating — but that is not LVS (no device recognition, extraction stops at
Metal1) and is deliberately **not** cited as item 4 or item 11.

**Item 5 is cited as a multi-row list of committed `klt sim` envelopes with
declared gaps (issue #266, klayout-tools#2959); item 6 is still uncited.**
Item 5 renders `unmet` / `check_failed`, not `no_evidence`: see "Item 5
envelope coverage, per ratified row" below. Item 6 accepts only a `klt
yield` envelope and this repo's Monte Carlo records are harness-native
artifacts, so until an envelope-producing bench lands or a wrapper is
introduced upstream, it correctly renders `no_evidence`.

Item 6: the Monte Carlo campaigns now exist (offset random half, issue #17,
`sim/input-offset/records/mc-20260921-174056-0a509fb*`; mismatch-inclusive
CMRR, issue #26, `sim/cmrr-mismatch/records/20260921-172304-65f5fb4.csv`),
but no `klt yield` report is cited, for three recorded reasons: the spec
ratifies no per-draw limit or `target_yield` for either row (#108), the CMRR
record holds per-point summaries only, not per-draw samples (#107), and the
offset draws need a reshape into a sample-set document
([`yield-inputs/`](yield-inputs/README.md)). Item 6 stays `unmet`
until those close.

**Item 8 is cited through a `generic` envelope over a generated
characterization report** — [`characterization/`](characterization/README.md).
`characterization/generate.py` reads an explicit, hash-pinned record selection
(`characterization/selection.json`: the same records
[`evidence/testbenches.txt`](evidence/testbenches.txt) maps, checked against
it) and renders, for every claimed spec row, units, load and conditions, the
ratified bound and its decision record, the measured worst case and binding
point, the source record and its sha256, expected-versus-observed grid
coverage and a verdict. Minted records under `characterization/reports/` are
append-only; [`evidence/characterization.json`](evidence/characterization.json)
(`"kind": "generic"`, `"t1_item": 8`) binds the newest JSON record by repo path
and hash, and the manifest and `pinned-inputs.json` pin that same hash.
Regenerating it needs no ngspice, no PDK and no network:

```bash
python3 signoff/characterization/generate.py          # render; writes nothing
python3 signoff/characterization/generate.py --check  # cited record reproduces
```

That re-reads committed evidence; it is **not** a re-run of the simulations
(each bench README's "Cold-start invocation" is). What the item 8 row does and
does not mean:

- The generator writes the envelope's `status`. It writes `"pass"` only when
  the report's overall verdict is `PASS`: every ratified bound met, full valid
  grid coverage on every selected record, no input in error. Otherwise it
  writes `"fail"`, and klt then grades item 8 `unmet` (`check_failed`).
  `check_signoff.py` re-derives the cited record from its selected evidence
  (`generate.py --check`). A record that moved, or an envelope that no longer
  matches the newest report and its verdict, fails offline.
- **Bounds are compared literally, and the current report is FAIL.** Every raw
  grid value must meet the ratified bound as written. No rounding or
  precision convention is applied, because no ratification record defines
  one. Four rows miss the literal bound: DC gain, integrated noise,
  systematic offset and swing span, by 0.0188 dB, 0.049 µVrms, 0.027 mV and
  0.042 mV respectively. Their raw worst cases come from the very records
  DR-0002 cites, and only round onto the bounds it wrote. Whether to restate
  those bounds or ratify a comparison convention is a spec decision for the
  keys ([#101](https://github.com/2AMLogic/sg13g2-opamp/issues/101)), not
  something this tooling settles. Until then item 8 stays `unmet`.
- The first minted record, `characterization/reports/20261009-005750-622fb9c`,
  and the verdict of record graded from it, `reports/20261009-005834-69b7b63`
  (8/11, item 8 `met`), used a rounding rule that has since been withdrawn.
  Both are kept unedited as append-only history, but they are superseded and
  must not be read as the current verdict.
- Unratified measured quantities (offset mismatch 3σ `[P]`, ICMR) are
  reported in their own section with no pass/fail, the superseded systematic
  CMRR floor is context only, and Area stays `PENDING`. The offset Monte
  Carlo campaign's fixed 1.20 V supply is carried with its numbers.
- **It is item 8 evidence only.** It is an offline aggregation of
  harness-native records, not a `klt sim` / `klt yield` envelope, and is not
  cited for item 5 or 6 — `check_signoff.py` fails if the manifest cites it
  under any other item. Every number in it is pre-layout.

### Item 5 envelope coverage, per ratified row

Item 5 asks for "every spec row at its bound corners". The manifest cites
the committed envelopes as a list, each naming the rows it covers, against
`spec_rows."5"`, the ratified rows of `signoff/characterization/selection.json`
(`class: ratified`). Rows no envelope measures are declared `gap`, which keeps
the item `unmet` / `partial_coverage` and is never read as covered. Since #237
(DR 0008) every citation is an envelope of the **drawn** netlist, the evidence
behind item 8 report `20261224-230059-47ee3d2`; through `c09e5104` they were the
lumped-netlist envelopes named in the history paragraph below. The item renders
`unmet` / `check_failed`: the output-swing fine envelope is a recorded bound
miss, attributed to every row it covers (`failed_rows` = `swing_headroom_vdd`,
`swing_headroom_vss`, `swing_span`; the envelope itself misses on the two
headrooms and passes the span), and `detail.declared_gaps` lists exactly one row:
`cmrr_mismatch` (statistical reduction, item-6 form #105). A failing citation is
attributed to **every** row in its `rows` list; the per-row verdicts are in the
envelope, not in `failed_rows`. `psrr` is cited by the direct envelope (PSRR+ as
one `klt sim` measurement carrying the ratified 1.87 dB bound, #307); the direct
CMRR envelope behind the `cmrr_systematic` context row is not cited (superseded
by DR-4). Not declared: `cmrr_systematic`, `offset_mc_3sigma`, `offset_mc_total`
(`UNVERIFIED` on the drawn netlist, DR-0015), `icmr_*` (measured, unratified) and
`area` (pending). Per row, today:

| Ratified row | Bench | `klt sim` request | Envelope committed | Tracker |
|---|---|---|---|---|
| Open-loop DC gain ≥ 37.8 dB | `sim/open-loop-ac/` | yes, `sim/open-loop-ac/klt/` (AC request; `inn` AC-grounded, issue #241) | **yes**: `sim/open-loop-ac/klt/records/20261224-223422-47ee3d29.ac.sim.json` (fleet job `klt-sim-c966c5f876d6`: 45 unique points, status pass; binding corner `mos_fs`/125 °C/1.08 V, 42.6755 dB vs ≥ 37.8) | [#85](https://github.com/2AMLogic/sg13g2-opamp/issues/85) |
| GBW ≥ 4.74 MHz | `sim/open-loop-ac/` | yes (same AC request) | **yes**: same envelope; binding corner `mos_ss`/−40 °C/1.08 V, 8.2282 MHz | #85 |
| Phase margin ≥ 60° | `sim/open-loop-ac/` | yes (same AC request; graded as the phase at the 0 dB crossing) | **yes**: same envelope; binding corner `mos_ff`/125 °C/1.32 V, PM 60.4569° | #85 |
| Quiescent current ≤ 119.7 µA | `sim/open-loop-ac/` | yes (companion OP request) | **yes**: `sim/open-loop-ac/klt/records/20261224-223422-47ee3d29.op.sim.json` (fleet job `klt-sim-2963c2149a5e`: 45 unique points, status pass); binding corner `mos_ff`/125 °C/1.32 V, 84.8524 µA | #85 |
| Slew rate ≥ 7.51 V/µs (worse of the two edges) | `sim/slew-rate/` | yes, `sim/slew-rate/klt/` (one measurement per edge, each carrying the bound) | **yes**: `sim/slew-rate/klt/records/20261224-223520-47ee3d29.sim.json` (fleet job `klt-sim-2f232679ca44`: 45 unique points, status pass; binding corner `mos_ss`/−40 °C/1.08 V, 7.5132 V/µs vs ≥ 7.51) | [#95](https://github.com/2AMLogic/sg13g2-opamp/issues/95) |
| Input-referred noise ≤ 108.9 µVrms | `sim/input-noise/` | yes, `sim/input-noise/klt/` | **yes**: `sim/input-noise/klt/records/20261224-223520-47ee3d29.sim.json` (45 corners, fleet job `klt-sim-4dcea51ef444`; verdict **pass**: `mos_fs`/125 °C/1.08 V = 105.53 µVrms) | [#96](https://github.com/2AMLogic/sg13g2-opamp/issues/96) |
| Offset (systematic) ≤ +21.9 mV | `sim/input-offset/` | yes, `sim/input-offset/klt/` (the harness's primary open-loop null-sweep method, window `dc Vid -0.034 0.034 4u` since #237; `vos_null_v` carries the bound as a two-sided limit ±0.0219 V) | **yes**: `sim/input-offset/klt/records/20261224-225009-47ee3d29.sim.json` (45 unique points, fleet job `klt-sim-7c56357919bd`; verdict **pass**: largest |Vos| 2.811 mV, `mos_ss`/−40 °C/1.08 V) | [#97](https://github.com/2AMLogic/sg13g2-opamp/issues/97) |
| CMRR ≥ 26.68 dB (mismatch-inclusive [DR-4]) | `sim/cmrr-mismatch/` | no | no; `UNVERIFIED` on the drawn netlist | [#98](https://github.com/2AMLogic/sg13g2-opamp/issues/98) |
| PSRR ≥ 1.87 dB (DC shelf) | `sim/cmrr-psrr/` | yes, `sim/cmrr-psrr/klt/psrr_direct.request.json`: two DUT copies in one deck, PSRR+ = Av0 − Avs0 as one `klt sim` measurement with `limits.min` 1.87 | **yes**: direct envelope `sim/cmrr-psrr/klt/records/20261224-223555-47ee3d29.direct.sim.json` (five Spot shards, 45 of 45 pass; worst 43.264 dB at `mos_ss`/−40 °C/1.08 V) | [#99](https://github.com/2AMLogic/sg13g2-opamp/issues/99) |
| Output swing (headroom ≥ 251/141 mV, span ≥ 0.571 V) | `sim/output-swing/` | yes, `sim/output-swing/klt/` (45-point two-pass `run.sh grid` on the batch backend; the fine pass grades all three literal bounds) | **yes, cited in the manifest**: `sim/output-swing/klt/records/20261224-223555-47ee3d29.fine.sim.json` (fleet job `klt-sim-af19908a8c45`, coarse `klt-sim-805a0b1b07e4`; verdict **fail**: 30 of 45 corners miss a bound. Headroom 200.34 mV from VDD at `mos_ff`/−40 °C/1.08 V vs ≥ 251 mV and 125.81 mV from VSS at `mos_fs`/−40 °C/1.08 V vs ≥ 141 mV; span passes, 0.6335 V). No same-DUT harness baseline exists | [#100](https://github.com/2AMLogic/sg13g2-opamp/issues/100) |

The paragraphs from here to the next heading are the history of the
lumped-netlist citations (`c09e5104` and earlier), kept as written.

Nine of ten rows have a complete `klt sim` request — every row but mismatch-inclusive CMRR — and since #353 every one of those nine is cited by a committed envelope: request coverage was never the evidence, and the gap between the two is now closed for every row a `klt sim` request can express. **The open-loop AC bench (four rows: DC gain, GBW, phase margin, Iq), slew-rate (job `klt-sim-9649fa050398`), input-noise and input-offset (systematic) rows have complete committed envelopes; PSRR is covered by the direct single-request envelope (#307, below); the output-swing envelope (#100, a recorded span miss) is committed and cited; CMRR is not covered. Eleven of the twelve rows declared in `spec_rows."5"` are cited in item 5 — three of the seven cited envelopes carry recorded bound misses, attributing five rows — and only `cmrr_mismatch` remains a declared gap in the manifest.** The open-loop request was first submitted to the batch fleet on 2026-10-09 and rejected before simulating, because the fleet runner's klt (0.5.0) was older than the client (`batch_runner_version_mismatch`, exit 87; 2AMLogic/2am#2193, since closed with the runner pinned to 0.7.0). It was re-run on 2026-10-16 (client 0.7.1.dev, runner 0.7.0, ngspice-46 on the fleet) through `sim/open-loop-ac/klt/run.sh`: all four rows pass at all 45 corners, on the grounded-`inn` bench, and the envelopes are compared with the grounded-`inn` record `sim/open-loop-ac/records/20261015-103057-895d555.csv` (the floating-`inn` record `20260910-221601-22feaba` is superseded: its Av0 worst case of 37.7812 dB, a miss, was a property of that bench's floating `inn`, not of the amplifier; the shift to 38.2293 dB is attributed in `sim/open-loop-ac/README.md`). The slew-rate request was rejected the same way on 2026-10-09 (job `klt-sim-994a710c60f3`), then ran on 2026-10-15 once the runner matched; `sim/slew-rate/README.md` → "The `klt sim` path" has the history, including the fleet thread-oversubscription timeout and its `set num_threads=1` workaround (2AMLogic/klayout-tools#2970). The PSRR direct request (`sim/cmrr-psrr/klt/psrr_direct.request.json`, #307) puts two DUT copies in one deck, so one AC solve carries both excitations and `psrr_db` is a single `klt sim` measurement graded against the ratified bound; it ran on the fleet in five shard jobs (client and runner klt 0.7.0, `remote.hosts: 5`), 45 of 45 pass (worst 26.90 dB at `mos_fs`/125 °C/1.08 V) and agrees with the join below to 3.1e-7 dB (`sim/cmrr-psrr/klt/records/20261027-011449-f8ef0ba.direct.compare.json`). The earlier #99 request measures the supply gain only, so its row is a two-envelope join, not a single `klt sim` ratio, and is kept as the cross-check: the same-point Av0 comes from the committed open-loop `klt sim` AC envelope (`av0_db`), and the ratified bound is applied offline by `compare.py`. The grounded-`inn` supply-gain envelope `20261015-103521-0f41068` (worst 26.90 dB, 0 of 45 failing) supersedes the floating-`inn` `20261010-094256-469573d`; the join check against the open-loop CSV passes (`20261016-171154-ff5ee9a.compare.json`). Unlike the two above, the original (floating-`inn`) run did run on the fleet: the one-request form cannot run on the klt 0.5.0 runner, so the 45-point grid ran as five per-process shard jobs (`sim/cmrr-psrr/klt/shard.py`, client klt 0.6.0) and the merged envelope (45 unique points, 44 pass, one plateau-guard limit miss kept) is committed with its comparison against the harness record (`sim/cmrr-psrr/README.md` → "Measured comparison"). The input-noise request ran on the fleet in one 45-point job (client and runner klt 0.7.0) and its envelope is committed with its harness comparison (`sim/input-noise/README.md` → "Comparison tolerance (measured)"); the verdict is a recorded bound miss at one corner, not a pass, and the earlier one-corner local prototype never counted toward coverage. The input-offset (systematic) request also ran on the fleet in one 45-point job (client and runner klt 0.7.0) and its envelope is committed with its harness comparison (`sim/input-offset/README.md` → "The `klt sim` path"); its verdict is likewise a recorded bound miss at one corner (+21.927 mV against the ratified +21.9 mV), not relaxed. That run was submitted with `klt sim` directly, not through `run.sh`, because this dispatch host's preflight cannot pass (ngspice-42, no OSDI build), so that record has no `.env.json` sidecar. These envelopes are cited by the manifest as item 5 (pin `3a75c3a` → `44cc423`, which carries klayout-tools#2959, → `c572046`; the newest record is the first graded at the committed `c572046` pin).

## Disclosures that travel with the current claim

- **Item 3's DRC coverage gaps are disclosed in `layout/README.md`** →
  "What the DRC verdict is worth", quoted verbatim from the cited report's
  own `coverage` block. This was the honesty note this register was opened
  with ("when item 3 first goes `met`, its coverage gaps must be stated in
  the claim — a `met` verdict alone is not evidence that coverage was
  disclosed"), and it is now discharged.
- **Item 2's provenance is disclosed in the same file** → "Determinism":
  which `klt` revision produced the bytes, what would legitimately change
  them, and the fact that changing them fails this register's own offline
  check until the pins are refreshed.
- **The source/drain implants are not drawn.** `klt gen mos_array` emits no
  `nSD`/`pSD` on this family, the curated deck has no implant rule, and
  neither the DRC verdict nor the signoff record can see it. Stated in
  `layout/README.md` and filed upstream as
  [`2AMLogic/klayout-tools#2580`](https://github.com/2AMLogic/klayout-tools/issues/2580).
  Nothing in this register should be read as a claim that the committed
  stream is a manufacturable mask set.
- **Item 11's three caveats are in "What the manifest cites" above** — the
  asserted (rather than drawn) substrate region behind the `vss` tie, the
  single-label bound on `erc.unconnected_net`, and the fact that the same
  envelope's antenna half checked nothing on this PDK. This discharges the
  honesty note the item was opened with: a `met` power-delivery row is a
  statement about the declared supplies' continuity in *metal*, not a
  statement that every rail fragment was found or that antenna was graded.

- **On the drawn netlist (DR 0008, #237) the report misses two output-swing
  bounds**: headroom from VDD 200.34 mV against ≥ 251 mV and headroom from VSS
  125.81 mV against ≥ 141 mV, both at −40 °C and 1.08 V. The three rows that
  missed literally on the lumped records (input noise, systematic offset,
  tracking span) pass. No bound was moved. Three rows read `UNVERIFIED`:
  `cmrr_mismatch`, `offset_mc_3sigma` and `offset_mc_total` rest on Monte Carlo
  records of the lumped netlist, kept as superseded evidence under DR-0015 until
  #105 yields drawn-netlist statistics. The overall verdict is `FAIL`.

One honesty note still pending, from the issue that introduced this register:

- When item 7 first goes `met`, its `body_bias` statement must be read and
  restated against that run's own report: an unexamined `body_bias` field is
  no statement that "every device body was biased". The 2026-12-27 runs
  (#86) did not go `met` -- the extracted leg fails phase margin and one
  corner is unresolved -- so the note stays open, but the statements it asks
  for have now been read once, from the command-mode report itself, and are
  in "Item 7" above: `body_bias.status: "biased"` (0 unbiased devices),
  `extraction.model` (lumped quasi-static R/C per net, no lateral coupling,
  no contact or via resistance), the undrawn source/drain implants
  (klayout-tools#2580: the device list and body biasing are unaffected;
  junction capacitance not investigated), the curated starter deck (not the
  foundry deck), and the rows covered post-layout (the AC rows and quiescent
  current, at 44 of 45 corners) against those not (slew rate, noise, offset,
  CMRR, PSRR, output swing). The citing run must restate them from its own
  report.

## How this is kept from rotting

`klt signoff` compares a manifest pin against the *cited envelope's own*
recorded input hash. It never opens the repo artifact that hash is supposed
to be the hash **of** — so a pin can go stale in a way the grader structurally
cannot see. [`pinned-inputs.json`](pinned-inputs.json) names the artifact
behind every pin and [`check_signoff.py`](check_signoff.py) re-hashes it,
which closes that gap. Every layout pin — including both parts of item 11's
compound citation, whose `pinned-inputs.json` entry is a list with one
artifact per part — resolves to `layout/opamp_core/opamp_core.gds`, so
regenerating the layout without also refreshing the DRC, LVS and ERC reports,
every pin and the graded record fails the offline half of CI — by design.
Item 8's pin resolves to the minted characterization record, and the same
offline half re-derives that record from the `sim/` evidence it selects. The
checker also enforces the converse: it gathers a row for every new pin, and
rejects a `pinned-inputs.json` entry for an item the manifest does not cite.

The ERC *supply spec* is a second document the `klt erc` envelope merely
names (`spec`) and hashes into `provenance.spec.content_hash`. The checker
resolves the item-11 part of kind `erc`, requires a repo-contained readable
spec and a well-formed recorded hash, and re-hashes the spec; a missing or
malformed hash, an escaping path or a changed `erc_supply_spec.json` fails the
offline build with a pointer to re-run `layout/opamp_core/run_erc.sh` and
`signoff/regenerate.sh`.

CI runs both halves
([`.github/workflows/signoff.yml`](../.github/workflows/signoff.yml)), on
every push, PR and merge-group (merge queue) run:

| Check | Where | Needs |
|---|---|---|
| Manifest shape, pins vs. committed artifacts, record consistency, item 8 report reproduces | offline half of the `signoff` job, via `check_signoff.py` | python3 only |
| Item 1/9/10 inventory entries still hold (paths, runner modes, `bash -n`, records, doc headings) | offline half of the `signoff` job, via `check_inventories.py` | python3 + bash (+ git for the tracked/mode checks) |
| All offline `signoff/` tests (inventory, checker, integrator-contract and regenerate fixtures; characterization; yield-input converter) | offline half of the `signoff` job, automatic per-directory discovery (see below) | python3 + bash + git |
| Re-grade with the pinned `klt` and diff against the committed record | online half of the `signoff` job, via `check_signoff.py --run-klt` | network (installs `klt` at `klt-pin.txt`'s revision) |

So a manifest citing an artifact that has since changed, a record that no
longer matches what `klt` would say today, and a mis-keyed evidence entry
that `klt` would silently ignore all fail a build instead of rotting
quietly.

### Offline test discovery

For the **full offline gate**, run `pnpm check:ci` (also `pnpm check:all`)
or `bash scripts/check-offline.sh` from the repo root. The `signoff` job
runs [the same script](../scripts/check-offline.sh) before installing
`klt`. It needs a Git checkout, Bash and Python 3 with its standard library.
The earlier CI comparison for append-only evidence uses event SHAs and
stays separate.

`pnpm test` runs test discovery under `sim/`, `signoff/` and `scripts/` plus
the artifact manifest validator. The full gate also checks signoff records,
call signatures, inventories, integrator data, grid refusals, ICMR evidence
and offset sample-set reproduction. Neither command needs a PDK, simulator
or `klt`.

To run **only the signoff tests**, use the discovery helper directly.

```bash
bash sim/tools/run-offline-tests.sh signoff
```

The helper discovers `test_*.py` per directory so it can include directories
like `signoff/yield-inputs/` that are not importable packages. New modules
and nested suites run automatically. A failed enumeration, an empty root or
a failing test stops the gate.

## LVS reference freshness

Items 4 and 11 (LVS part) cite `layout/opamp_core/lvs_report.json`, and the
manifest pin binds that citation to the GDS only. The chain that keeps the
recorded match from outliving its reference is:

1. `design/netlist/opamp_core.spice` (schematic) is cross-checked against the
   layout device tables, and the expanded reference
   `layout/opamp_core/opamp_core.lvs_reference.spice` is derived from them:
   `python3 layout/opamp_core/lvs_reference.py --check` (CI, after the klt
   install supplies `klayout`) fails on any schematic/table inconsistency or
   on a committed reference that differs from the regenerated text.
2. `signoff/check_signoff.py` hashes the reference named by
   `layout/opamp_core/lvs_request.json` and compares it to
   `environment.reference_sha256` in every cited `kind: lvs` envelope (item 4
   and the LVS part of compound item 11, in any list order). A missing or
   malformed hash, a missing reference, a differing reference name or a hash
   disagreement fails.

Refresh after a schematic/table change: run `lvs_reference.py` (regenerates),
re-run `klt lvs` (`layout/opamp_core/run_lvs.sh`), then
`signoff/regenerate.sh`. Historical records under `signoff/reports/` and
`sim/` are never edited to clear a failure; a new record is added.

## Fleet roll-up

`block` is required in this manifest (klt itself calls it optional) because it
is how this block's row is identified in the fleet roll-up,
[2AMLogic/2am#956](https://github.com/2AMLogic/2am/issues/956), which
consumes this exact file via `klt signoff --fleet`.
