#!/usr/bin/env bash
set -euo pipefail

if [[ $# -lt 4 || $# -gt 5 ]]; then
    echo "Usage: bash $0 ENTRIES SEGMENTS LIBERTY OUTPUT_DIR [PAGE_BYTES]" >&2
    exit 2
fi

entries=$1
segments=$2
page_bytes=${5:-4096}
mode=${MODE:-stream}
case "$mode" in
  legacy) mode_value=0 ;;
  fixed) mode_value=1 ;;
  split) mode_value=2 ;;
  stream) mode_value=3 ;;
  direct) mode_value=4 ;;
  *) echo "MODE must be legacy, fixed, split, stream or direct" >&2; exit 2 ;;
esac
commit=${SINGLE_PAGE_COMMIT:-$((mode_value == 4))}
[[ $commit =~ ^[01]$ && ( $commit == 0 || $mode_value -ge 2 ) ]] || { echo "Invalid SINGLE_PAGE_COMMIT" >&2; exit 2; }
liberty=$(realpath "$3")
rtl=$(realpath "$(dirname "$0")/ltcm_manager.sv")
mkdir -p "$4"
cd "$4"

sha256sum "$rtl" "$liberty" > inputs.sha256
yosys -V > tools.txt
sta -version >> tools.txt
cat > abc.constr <<'EOF'
set_driving_cell BUF_X1
set_load 5.0
EOF
# Preserve the original mapping recipe for reproducing historical runs.
synth="synth -top ltcm_manager -noabc"
abc="abc"
if [[ $mode_value != 0 && ${REFERENCE_MAP:-0} == 0 ]]; then
    synth+=" -run :fine
memory_map
opt -fast
techmap
opt_expr
opt_clean"
    # Use a tighter internal mapping target. STA always uses the 1 ns clock.
    echo 'strash; &get -n; &nf -D 700; &put; buffer; upsize -D 700; dnsize -D 700' > fast.abc
    abc+=" -script fast.abc"
fi
cat > map.ys <<EOF
read_verilog -sv "$rtl"
chparam -set LTCM_MODE $mode_value -set SINGLE_PAGE_COMMIT $commit -set SLOTS $entries -set SEGMENTS $segments -set PAGE_BYTES $page_bytes ltcm_manager
$synth
dfflibmap -liberty "$liberty"
$abc -liberty "$liberty" -constr abc.constr -D 1000
clean
read_liberty -lib "$liberty"
check -assert
stat -liberty "$liberty"
write_verilog -noattr -noexpr -simple-lhs mapped.v
EOF
yosys -s map.ys > synthesis.log 2>&1

cat > timing.tcl <<EOF
read_liberty "$liberty"
read_verilog mapped.v
link_design ltcm_manager
create_clock -name ltcm -period 1.0 [get_ports clk]
foreach port [all_inputs] {
    if {[get_full_name \$port] != "clk"} {
        set_input_delay -clock ltcm 0 \$port
        set_driving_cell -lib_cell BUF_X1 \$port
    }
}
set_output_delay -clock ltcm 0 [all_outputs]
set_load 5.0 [all_outputs]
set_case_analysis 1 [get_ports rst_n]
check_setup -verbose
report_checks -path_delay max -format full_clock_expanded -group_count 4 -digits 4 -fields {capacitance slew}
report_checks -path_delay min -digits 4
report_tns -digits 4
report_worst_slack -digits 4
exit
EOF
if [[ $mode_value -ge 3 || ${RESIZE_DRIVERS:-0} == 1 ]]; then
    # Preserve the initial mapping and actual path report. Delay only direct
    # port-to-D connections, and resize loaded drivers using the same library.
    sed '/^report_checks/,$d' timing.tcl > sizing.tcl
    echo 'report_checks -path_delay max -group_count 3000 -digits 4 -fields {capacitance slew}
exit' >> sizing.tcl
    sta -exit sizing.tcl > sizing.log 2>&1
    mv mapped.v initial.v
    python3 "$(dirname "$rtl")/drive_stream.py" "$liberty" initial.v sizing.log mapped.v "${DRIVE_THRESHOLD:-9}" > sizing_area.log
fi
sta -exit timing.tcl > timing.log 2>&1
if grep -q '^Error:' timing.log || ! grep -q '^worst slack ' timing.log; then
    exit 1
fi
