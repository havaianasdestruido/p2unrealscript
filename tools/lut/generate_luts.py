#!/usr/bin/env python3
"""Deterministic generator and verifier for the P2EMathLUT lookup tables.

POSTAL 2 / UnrealScript source-embedded lookup tables must be:

  * deterministic   -- same output for every run, on every machine;
  * reviewable      -- plain decimal constants embedded in .uc sources;
  * reproducible    -- regenerate with `python3 tools/lut/generate_luts.py generate`
                       and confirm the tree does not change;
  * verified        -- `python3 tools/lut/generate_luts.py verify` parses the
                       committed .uc file and checks every table entry against
                       IEEE-754 libm, then dense-samples the interpolated
                       approximation against libm across the full domain.

No third-party dependencies; Python 3.6+ stdlib only (math).

Table design (see docs/optimization/LUT.md for the full report):

  * domain          : angles in radians, wrapped to [0, 2*pi) by % (native(173));
  * table size      : 256 entries, sample period h = 2*pi/256 ~= 0.02454 rad;
  * entries         : SIN_TABLE[i] = sin(i * 2*pi / 256), i in [0, 255];
  * precision       : sin/cos are ~7 significant decimal digits in the engine's
                      32-bit float pipeline; entries are printed with %.10f,
                      which round-trips a 32-bit float exactly;
  * indexing        : idx = int(wrapped_phase * (256 / 2*pi)); linear
                      interpolation against entry (idx+1) & 255;
  * memory          : 256 floats * 4 bytes = 1 KiB of script constants;
  * max abs error   : ~7.6e-5 (h^2/8 bound for linear interpolation of sin),
                      measured exactly by `verify` below.
"""

import math
import re
import sys

TABLE_SIZE = 256
TWO_PI = 2.0 * math.pi
STEP = TWO_PI / TABLE_SIZE
# Printed with %.10f: more than enough to round-trip a 32-bit float
# (FLT_EPSILON ~= 1.19e-7) while staying plain decimal for the UE2 parser.
FMT = "%.10f"

UC_REL_PATH = "Postal2Extras/Classes/P2EMathLUT.uc"
TABLE_NAME = "SinTable"
LINE_TEMPLATE = "\tSinTable({index})={value}\n"


def table_values():
    return [math.sin(i * STEP) for i in range(TABLE_SIZE)]


def format_table():
    lines = []
    for i, v in enumerate(table_values()):
        # Normalize -0.0 to 0.0 so the output is canonical.
        if v == 0.0:
            v = 0.0
        lines.append(LINE_TEMPLATE.format(index=i, value=FMT % v))
    return "".join(lines)


def generate():
    return format_table()


def parse_committed_table(text):
    """Parse committed `SinTable(i)=value` lines from a .uc file body."""
    found = {}
    pattern = re.compile(r"SinTable\((\d+)\)\s*=\s*(-?[0-9]+(?:\.[0-9]+)?)")
    for m in pattern.finditer(text):
        idx = int(m.group(1))
        val = float(m.group(2))
        if idx in found:
            raise SystemExit("duplicate SinTable entry at index %d" % idx)
        found[idx] = val
    missing = [i for i in range(TABLE_SIZE) if i not in found]
    if missing:
        raise SystemExit(
            "committed table is missing %d entries (first missing index %d)"
            % (len(missing), missing[0]))
    extra = sorted(i for i in found if i >= TABLE_SIZE)
    if extra:
        raise SystemExit("committed table has out-of-range entries: %s" % extra)
    return [found[i] for i in range(TABLE_SIZE)]


def approx_sin(phase_over_2pi, table):
    """Vector-free reference of the in-engine lookup, for error measurement.

    phase_over_2pi is x in [0, 1); returns the linear-interpolated table value.
    """
    phase = phase_over_2pi * TABLE_SIZE
    i0 = int(phase) & (TABLE_SIZE - 1)
    frac = phase - int(phase)
    i1 = (i0 + 1) & (TABLE_SIZE - 1)
    return table[i0] + frac * (table[i1] - table[i0])


def measure_errors(table, samples=2_000_000):
    """Dense scan across the full domain plus adversarial edge inputs.

    Returns (max_abs_err, max_rel_err_where_meaningful, worst_input).
    Relative error is only meaningful away from sin()'s zero crossings, so it
    is reported only where |sin(x)| >= 1e-3.
    """
    worst_abs = 0.0
    worst_rel = 0.0
    worst_x = 0.0
    for k in range(samples + 1):
        x_norm = k / samples           # [0, 1]
        approx = approx_sin(x_norm % 1.0, table)
        exact = math.sin(x_norm * TWO_PI)
        err = abs(approx - exact)
        if err > worst_abs:
            worst_abs = err
            worst_x = x_norm * TWO_PI
        if abs(exact) >= 1e-3:
            rel = err / abs(exact)
            if rel > worst_rel:
                worst_rel = rel
    # Signed-wrap edge cases: negative and >2*pi inputs must reduce correctly.
    for x in (-1.0, -math.pi, -TWO_PI, -1000.0, TWO_PI, 1e6 % TWO_PI, 3.5, 100.0):
        wrapped = math.fmod(x, TWO_PI)
        if wrapped < 0.0:
            wrapped += TWO_PI
        approx = approx_sin(wrapped / TWO_PI, table)
        exact = math.sin(x)
        err = abs(approx - exact)
        if err > worst_abs:
            worst_abs = err
            worst_x = x
        if abs(exact) >= 1e-3:
            worst_rel = max(worst_rel, err / abs(exact))
    return worst_abs, worst_rel, worst_x


def verify():
    with open(UC_REL_PATH, "r", encoding="utf-8") as fh:
        text = fh.read()

    expected = table_values()
    committed = parse_committed_table(text)

    mismatch = [i for i, (a, b) in enumerate(zip(expected, committed))
                if abs(a - b) > 5e-11]
    if mismatch:
        print("FAIL: committed table differs from generator output at %d indices, "
              "e.g. %s" % (len(mismatch), mismatch[:8]))
        return 1
    print("OK: committed table matches generator output (%d entries)" % TABLE_SIZE)

    max_abs, max_rel, worst_x = measure_errors(committed)
    bound = STEP * STEP / 8.0
    print("dense domain scan (full [0, 2*pi), 2M samples):")
    print("  h^2/8 theoretical bound : %.3e" % bound)
    print("  max abs error           : %.3e (at x ~= %.6f)" % (max_abs, worst_x))
    print("  max rel error (|sin|>=1e-3): %.3e" % max_rel)
    if max_abs > bound:
        print("FAIL: measured error exceeds the linear-interpolation bound")
        return 1
    print("OK: error bounds satisfied")
    return 0


def main(argv):
    if len(argv) == 2 and argv[1] == "generate":
        sys.stdout.write(generate())
        return 0
    if len(argv) == 2 and argv[1] == "verify":
        return verify()
    print(__doc__)
    print("usage: generate_luts.py [generate|verify]")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
