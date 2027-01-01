#!/usr/bin/env bash
# Cold-start invocation:
#
#   export PDK_ROOT=/path/to/ihp-open-pdk   # parent dir containing ihp-sg13g2/
#   export PDK=ihp-sg13g2
#   sim/tools/build-osdi.sh                 # one-time: build the OSDI models
#   sim/input-noise/run_noise_sweep.sh
#
# (PDK_ROOT/PDK may also be left unset if the PDK is installed under one of
# the usual prefixes sim/env.sh checks.) Requires ngspice on PATH plus the
# OSDI device models sim/tools/build-osdi.sh builds; does not require
# xschem or klt at run time (design/netlist/opamp_core.spice is committed,
# pre-netlisted -- see design/README.md for the xschem command that
# regenerates it from design/opamp_core.sch). Full methodology, the chosen
# measurement band and why, and the pinned PDK revision are documented in
# README.md and sim/pdk.json -- read those first if a result here looks
# surprising.
#
# Input-referred noise characterization of design/opamp_core.spice in a
# unity-gain (voltage-follower) closed-loop configuration -- see
# testbench/tb_noise.spice.tmpl's own header for why closed loop and not
# sim/open-loop-ac/'s Lbreak trick. Runs an ngspice `.noise` analysis over
# the chosen band (100 Hz - 1 MHz, integrated + five spot densities)
# across the full cornerMOSlv.lib process x temperature x supply grid
# (mos_tt/ss/ff/sf/fs x -40/27/125 C x 1.08/1.20/1.32 V = 45 points),
# into CL = 2 pF [DR-1]. Writes append-only evidence under
# corners/<record-id>/, netlist-snapshots/<record-id>/ and
# records/<record-id>.{csv,md} -- same fleet convention as
# sim/open-loop-ac/run_pvt_sweep.sh in this repo -- plus
# records/<record-id>.env.json, the run-time PDK/model identity sidecar
# (issue #191), captured BEFORE the first solver launch (the units check)
# and published only if a fresh capture after the sweep still matches it
# (issue #214, the same #209 lifecycle run_pvt_sweep.sh and the klt
# wrappers use; see sim/env-identity.sh for the before/after limitation).
#
# Exit status: 0 record written; 1 the units check failed or no point
# passed (no summary written); 3 preflight failed or the before-run
# identity capture failed (nothing simulated); 4 the PDK/model identity
# drifted during the sweep (or its sidecar could not be published) -- the
# record is NOT finalized: no records/<id>.{csv,md,env.json} is written,
# the raw per-point results stay in corners/<id>/ and
# records/<id>.csv.raw, and the begin capture in the scratch dir named on
# stderr, for inspection.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SIM_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck disable=SC2034  # consumed by sim/preflight.sh once sourced below
REPO_ROOT="$(cd "${SIM_DIR}/.." && pwd)"

# shellcheck source=/dev/null
source "${SIM_DIR}/preflight.sh"
sg13g2_preflight_require_netlist

OSDI_DIR="${SG13G2_OSDI_DIR}"
sg13g2_preflight_record_paths

# Run-time PDK/model identity, BEFORE the first solver launch -- here the
# units check (issue #209 lifecycle, wired into this bench by #214):
# captured into private scratch outside records/; rechecked against a fresh
# capture after the sweep, before anything in records/ is finalized.
ENV_SCRATCH="$(mktemp -d "${TMPDIR:-/tmp}/input-noise-${RECORD_ID}.XXXXXX")"
ENV_BEGIN="${ENV_SCRATCH}/${RECORD_ID}.env.json"
sg13g2_env_identity_begin "${RECORD_ID}" "${ENV_BEGIN}"

DUT_NETLIST_SNAPSHOT="${SNAPSHOTS_OUT}/opamp_core.spice"
cp "${DUT_NETLIST_SRC}" "${DUT_NETLIST_SNAPSHOT}"

# --- Measurement band ----------------------------------------------------
# Chosen in this experiment's README.md ("Choosing the band"): integrated
# 100 Hz - 1 MHz, plus spot densities at 100 Hz / 1 kHz / 10 kHz / 100 kHz
# / 1 MHz. These constants exist here only so the record/summary text can
# state them; the swept range itself is written into the testbench
# template (a `noise ... dec 20 100 1meg` line), and the post-processing
# below re-derives each spot frequency from the written CSV and asserts it
# rather than trusting index arithmetic.
BAND_LO_HZ="100"
BAND_HI_HZ="1e6"

# --- Units check ---------------------------------------------------------
# Pin ngspice's `noise` output units against a closed-form 4kTR reference
# BEFORE simulating any DUT point -- see
# testbench/tb_noise_units_check.spice for the derivation of the expected
# numbers. A version of ngspice reporting V^2/Hz densities or mean-square
# totals would otherwise silently rescale every recorded number.
UNITS_LOG="${CORNERS_OUT}/units_check.log"
ngspice -b "${EXPERIMENT_DIR}/testbench/tb_noise_units_check.spice" > "${UNITS_LOG}" 2>&1 || {
  echo "run_noise_sweep.sh: units-check deck failed to run -- see ${UNITS_LOG}" >&2
  exit 1
}
units_in_spectrum="$(grep '^UNITS_INOISE_SPECTRUM ' "${UNITS_LOG}" | awk '{print $2}')"
units_out_spectrum="$(grep '^UNITS_ONOISE_SPECTRUM ' "${UNITS_LOG}" | awk '{print $2}')"
units_in_total="$(grep '^UNITS_INOISE_TOTAL ' "${UNITS_LOG}" | awk '{print $2}')"
if ! python3 - "${units_in_spectrum}" "${units_out_spectrum}" "${units_in_total}" > "${CORNERS_OUT}/units_check.txt" <<'PYEOF'
import math, sys

sp_in, sp_out, tot_in = (float(x) for x in sys.argv[1:4])
k, T, R, gain = 1.380649e-23, 300.0, 1e3, 100.0
en = math.sqrt(4 * k * T * R)              # V/sqrt(Hz)
expect = {
    "inoise_spectrum_v_per_rthz": (sp_in, en),
    "onoise_spectrum_v_per_rthz": (sp_out, en * gain),
    "inoise_total_vrms": (tot_in, en * math.sqrt(10e3 - 1e3)),
}
ok = True
for name, (got, want) in expect.items():
    rel = abs(got - want) / want
    status = "OK" if rel <= 5e-3 else "FAIL"
    if status == "FAIL":
        ok = False
    print(f"{name},{got:.6g},{want:.6g},{rel:.3g},{status}")
sys.exit(0 if ok else 1)
PYEOF
then
  echo "run_noise_sweep.sh: ngspice noise-analysis UNITS CHECK FAILED -- refusing to record numbers whose units are not the ones this bench's math assumes:" >&2
  cat "${CORNERS_OUT}/units_check.txt" >&2
  exit 1
fi

# --- Sweep grid ----------------------------------------------------------
# Process corner grid: cornerMOSlv.lib's five sections [DR-1].
CORNERS=("${SG13G2_MOS_CORNERS[@]}")
# Temperature x supply grid: spec/target-spec.md Sec 1 ("Operating
# temperature", "Supply voltage, VDD") -- the same 45-point grid
# sim/open-loop-ac/run_pvt_sweep.sh runs.
TEMPS=("${SG13G2_TEMPS[@]}")
VDDS=("${SG13G2_VDDS[@]}")
# shellcheck disable=SC2034  # consumed by sg13g2_render_netlist (sim/preflight.sh) after this point
CL_F="${SG13G2_CL_F}"

echo "point_id,corner,temp_c,vdd_v,vcm_v,op_pass,vout_dc_v,vd1_dc_v,vd2_dc_v,vtail_dc_v,vibias_dc_v,ivdd_total_a,clgain_100hz,clgain_1mhz,vni_int_vrms,vni_int_crosscheck_ratio,vni_100hz_v_rthz,vni_1khz_v_rthz,vni_10khz_v_rthz,vni_100khz_v_rthz,vni_1mhz_v_rthz,flicker_coeff_v2,thermal_floor_v_rthz,flicker_corner_hz,flicker_frac_of_msq" > "${CSV_OUT}.raw"

total=0
passed=0
op_fail_points=()
sim_fail_points=()
declare -A log_fields

for corner in "${CORNERS[@]}"; do
  for temp in "${TEMPS[@]}"; do
    for vdd in "${VDDS[@]}"; do
      total=$((total + 1))
      point_id="${corner}_${temp}C_${vdd}V"
      vcm="$(python3 -c "print(${vdd}/2)")"
      netlist="${SNAPSHOTS_OUT}/${point_id}.spice"
      log="${CORNERS_OUT}/${point_id}.log"
      noise_csv="${CORNERS_OUT}/${point_id}_noise.csv"
      noise_wide_csv="${CORNERS_OUT}/${point_id}_noise_wide.csv"

      sg13g2_render_netlist --vcm "${vcm}" "${EXPERIMENT_DIR}/testbench/tb_noise.spice.tmpl" "${netlist}" \
        "${corner}" "${temp}" "${vdd}" \
        -e "s|@@NOISE_CSV@@|${noise_csv}|g" \
        -e "s|@@NOISE_WIDE_CSV@@|${noise_wide_csv}|g"

      rc=0
      ngspice -b "${netlist}" > "${log}" 2>&1 || rc=$?

      if sg13g2_sim_broken "${rc}" "${log}" "${noise_csv}"; then
        echo "run_noise_sweep.sh: SIM FAILED ${point_id} (rc=${rc}) -- see ${log}" >&2
        sim_fail_points+=("${point_id}")
        continue
      fi

      # One scan of the log for every OP_*/NOISE_*/AC_* field this bench
      # records (the shared reader, issue #471): a marker missing from a
      # point's log reports through the status and lands in the per-point
      # failure accounting, instead of exiting the sweep under set -e.
      if ! sg13g2_read_log_fields log_fields "${log}" OP_VOUT OP_VD1 OP_VD2 OP_VTAIL OP_VIBIAS OP_IVDD NOISE_INOISE_TOTAL AC_CLGAIN_100HZ AC_CLGAIN_1MHZ; then
        echo "run_noise_sweep.sh: SIM FAILED ${point_id} -- missing OP_*/NOISE_*/AC_* line(s), see ${log}" >&2
        sim_fail_points+=("${point_id}")
        continue
      fi
      vout="${log_fields[OP_VOUT]}"
      vd1="${log_fields[OP_VD1]}"
      vd2="${log_fields[OP_VD2]}"
      vtail="${log_fields[OP_VTAIL]}"
      vibias="${log_fields[OP_VIBIAS]}"
      ivdd="${log_fields[OP_IVDD]}"
      vni_int="${log_fields[NOISE_INOISE_TOTAL]}"
      clgain_lo="${log_fields[AC_CLGAIN_100HZ]}"
      clgain_hi="${log_fields[AC_CLGAIN_1MHZ]}"

      # --- Per-point sanity check. Two parts, both documented in
      # README.md "Per-point sanity checks":
      #   (a) the shared sg13g2_op_sanity rule (sim/preflight.sh), the
      #       same DC-operating-point gate every evidence-producing bench
      #       applies (output near mid-rail, no internal node railed), so
      #       a non-regulating point cannot read as a plausible noise
      #       figure;
      #   (b) a noise-gain guard specific to this bench -- the closed-loop
      #       gain must still be ~1 at BOTH band edges, otherwise the
      #       input-referral at the band top is dividing by a collapsed
      #       gain and the reported density is inflated rather than
      #       measured. Deliberately composed at this call site, not
      #       folded into the shared gate: no other bench applies it
      #       (same pattern as sg13g2_sim_broken's --extra hook).
      op_pass="$(sg13g2_op_sanity "${vdd}" "${vcm}" "${vout}" "${vd1}" "${vd2}" "${vtail}")"
      if [[ "${op_pass}" == "1" ]]; then
        op_pass="$(python3 -c "
glo=${clgain_lo}; ghi=${clgain_hi}
print('1' if all(0.9 <= g <= 1.1 for g in (glo, ghi)) else '0')
")"
      fi

      # --- Noise post-processing: spot densities at the five stated
      # frequencies (each re-derived from the CSV and asserted, never
      # implied by index arithmetic), a weighted least-squares split of
      # the in-band spectrum into a flicker (A/f) and a thermal (B) term,
      # the resulting flicker corner, and a trapezoidal cross-check of
      # ngspice's own integrated figure.
      # The definitions live in noise_post.py (stdlib only), shared with the
      # offline raw-evidence audit in signoff/characterization/generate.py
      # (issue #213) so the bench and the audit cannot diverge.
      # Its one output line is the header's last ten columns as a group
      # (SPECTRUM_FIELDS order, space-delimited, count checked there), and
      # its exit status is tested directly: a rejected spectrum prints
      # nothing and lands in the per-point failure accounting, instead of
      # exiting the sweep under set -e at an unguarded read (issue #703).
      if ! spectrum_cells="$(python3 "${EXPERIMENT_DIR}/noise_post.py" "${noise_csv}" "${vni_int}")"; then
        echo "run_noise_sweep.sh: SIM FAILED ${point_id} -- noise post-processing rejected ${noise_csv}" >&2
        sim_fail_points+=("${point_id}")
        continue
      fi

      echo "${point_id},${corner},${temp},${vdd},${vcm},${op_pass},${vout},${vd1},${vd2},${vtail},${vibias},${ivdd},${clgain_lo},${clgain_hi},${vni_int},${spectrum_cells// /,}" >> "${CSV_OUT}.raw"

      if [[ "${op_pass}" != "1" ]]; then
        op_fail_points+=("${point_id}")
      fi

      passed=$((passed + 1))
    done
  done
done

if [[ ${passed} -eq 0 ]]; then
  echo "run_noise_sweep.sh: no points passed -- refusing to write a summary." >&2
  exit 1
fi

# Model-identity recheck (issue #209 lifecycle, #214), right after the last
# solver and before any record file is finalized: on drift this exits 4
# leaving only the incomplete records/<id>.csv.raw and corners/<id>/ -- no
# .csv, .md or .env.json. On a match it publishes the BEGIN capture
# (no-clobber) as records/<id>.env.json, the sidecar describing what the
# sweep started with.
sg13g2_env_identity_finalize "${RECORD_ID}" "${ENV_BEGIN}" "${RECORDS_DIR}/${RECORD_ID}.env.json"
rm -f "${ENV_BEGIN}"
rmdir "${ENV_SCRATCH}" 2>/dev/null || true

mv "${CSV_OUT}.raw" "${CSV_OUT}"

{
  echo "op_pass_count,${passed} of ${total}, op_sane failures: ${#op_fail_points[@]} (${op_fail_points[*]:-none})"
  echo "sim_fail_count,${#sim_fail_points[@]} (${sim_fail_points[*]:-none})"
} > "${CORNERS_OUT}/sanity_checks.txt"

# --- Completeness: all 45 (corner, temp, vdd) cells must have run. -------
n_rows=$(($(wc -l < "${CSV_OUT}") - 1))
expected=$(( ${#CORNERS[@]} * ${#TEMPS[@]} * ${#VDDS[@]} ))
if [[ "${n_rows}" -ne "${expected}" ]]; then
  echo "run_noise_sweep.sh: WARNING -- ${n_rows} rows written, expected ${expected} (${#sim_fail_points[@]} sim failures)" >&2
fi

# --- Worst-corner summary (per metric) for the record's README-style table.
WORST="$(PYTHONPATH="${SIM_DIR}/tools" python3 - "${CSV_OUT}" <<'PYEOF'
import csv, sys

from csv_summary import numeric

rows = list(csv.DictReader(open(sys.argv[1])))

def line(label, pairs, worst):
    if not pairs:
        print(f"{label}: n/a")
        return
    v, r = worst(pairs, key=lambda t: t[0])
    print(f"{label}: {v:.4g} at {r['point_id']}")

line("worst_vni_int_vrms", numeric(rows, "vni_int_vrms"), max)
line("best_vni_int_vrms", numeric(rows, "vni_int_vrms"), min)
line("worst_vni_100hz_v_rthz", numeric(rows, "vni_100hz_v_rthz"), max)
line("worst_vni_1khz_v_rthz", numeric(rows, "vni_1khz_v_rthz"), max)
line("worst_vni_1mhz_v_rthz", numeric(rows, "vni_1mhz_v_rthz"), max)
line("worst_thermal_floor_v_rthz", numeric(rows, "thermal_floor_v_rthz"), max)
line("highest_flicker_corner_hz", numeric(rows, "flicker_corner_hz"), max)
line("lowest_flicker_corner_hz", numeric(rows, "flicker_corner_hz"), min)
line("lowest_flicker_frac_of_msq", numeric(rows, "flicker_frac_of_msq"), min)
line("worst_int_crosscheck_ratio_dev",
     [(abs(v - 1.0), r) for v, r in numeric(rows, "vni_int_crosscheck_ratio")], max)
PYEOF
)"

cat > "${MD_OUT}" <<EOF
# input-noise record ${RECORD_ID}

Generated by \`sim/input-noise/run_noise_sweep.sh\` against
\`design/netlist/opamp_core.spice\` (snapshot:
\`netlist-snapshots/${RECORD_ID}/opamp_core.spice\`), ${NGSPICE_VERSION},
PDK \`${PDK}\` rooted at \`${PDK_ROOT}\` (pin: see \`sim/pdk.json\`), OSDI
models from \`${OSDI_DIR}\` (built by \`sim/tools/build-osdi.sh\`); run-time
PDK/model identity: \`records/${RECORD_ID}.env.json\`.

Configuration: unity-gain (voltage-follower) closed loop, \`CL = ${CL_F} F\`
[DR-1], 10 uA external \`ibias\` -- see \`README.md\` "Why closed loop".

Band: input-referred noise integrated over **${BAND_LO_HZ} Hz - ${BAND_HI_HZ} Hz**
(\`vni_int_vrms\`, RMS volts), plus spot densities (V/sqrt(Hz)) at
100 Hz / 1 kHz / 10 kHz / 100 kHz / 1 MHz -- see \`README.md\`
"Choosing the band".

Grid: cornerMOSlv.lib \`mos_tt/ss/ff/sf/fs\` [DR-1] x temperature
\`{-40, 27, 125} C\` x supply \`{1.08, 1.20, 1.32} V\` = ${expected} points.
${passed} of ${total} points simulated successfully;
${#sim_fail_points[@]} simulation failure(s) (${sim_fail_points[*]:-none});
${#op_fail_points[@]} point(s) failed the per-point sanity check
(${op_fail_points[*]:-none}) -- see "Per-point sanity checks" in
\`README.md\` for what that check does and does not verify.

ngspice \`noise\` units were re-verified against the closed-form 4kTR
reference in \`testbench/tb_noise_units_check.spice\` before this sweep ran
(\`corners/${RECORD_ID}/units_check.txt\`).

## Worst-corner summary

\`\`\`
${WORST}
\`\`\`

Full per-point data (integrated noise, five spot densities, flicker/thermal
split and flicker corner, closed-loop gain guard at both band edges, DC
operating point, Iq) is in \`records/${RECORD_ID}.csv\`. Raw per-point
ngspice logs, in-band noise spectra and the reference-only wide
(1 Hz - 100 MHz) spectra are in \`corners/${RECORD_ID}/\`.
EOF

echo "run_noise_sweep.sh: wrote ${CSV_OUT} and ${MD_OUT} (${passed}/${total} points, ${#op_fail_points[@]} sanity failures)"
