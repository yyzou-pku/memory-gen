# Memory Generator

`memory-gen` is a small, PDK-agnostic wrapper generator for FIRRTL/CIRCT `seq_mems.json`.

It combines:

- logical memories from `seq_mems.json`
- a physical macro library described in YAML
- a Python solver/emitter

and emits Verilog wrappers plus a Markdown mapping report.

## Supported memory shape

This version targets:

- one readwrite port: `RW0_*`
- one clock
- optional write mask
- no extra side ports

## Features

- width widening
- depth widening
- width-for-depth exchange
- depth-for-width style address-prefix allocation for 1RW memories
- width-first heterogeneous lane composition for single-card cases, with fallback to homogeneous tiling

For 1RW memories, depth-for-width cannot reduce the number of parallel macro instances needed for a read. The tool documents this explicitly in the report.

## Layout

```text
memory-gen/
  DESIGN_PLAN.md
  README.md
  pixi.toml
  generate.py
  memgen/
  templates/
  libraries/
  examples/
  out/
```

## Quick start

```bash
cd memory-gen
pixi run memgen --config examples/saturn.yaml
```

This reads:

- `examples/saturn_seq_mems.json`
- `libraries/sram22_sky130.yaml`

and writes:

- `out/saturn_seq_mems_wrappers.sv`
- `out/saturn_seq_mems_report.md`

## Tests

Regression is meant to cover:

- width widening only
- depth widening only
- combined serial-plus-parallel tiling
- single-card mixed-width lane selection and fallback behavior
- width-for-depth packing
- depth-for-width prefix allocation
- masked padding and mask expansion
- library-template validation and emission

Run it with:

```bash
cd memory-gen
pixi run test
```

## Config file

Example:

```yaml
seq_mems: saturn_seq_mems.json
library: sram22_sky130.yaml
generation:
  output_verilog: saturn_seq_mems_wrappers.sv
  output_report: saturn_seq_mems_report.md
  banner: "Generated from seq_mems.json."
search:
  enable_width_to_depth: true
  enable_depth_for_width_prefix: true
```

Both absolute and relative paths are supported.
- `seq_mems` relative paths are resolved against the config file directory.
- bare `library` filenames are resolved under `libraries/`.
- bare output filenames are resolved under `out/`.

## Output style

The generator emits one wrapper module per selected `seq_mems.json` entry. Each emitted module keeps the logical interface and instantiates one or more physical macros according to the chosen tiling.

Filters are optional. The default Saturn example intentionally generates all memories described in `seq_mems.json`, not only cache arrays.

## Library schema

The library YAML now owns the instantiation style. Each library provides port-connection templates using these variables:

- `${rw_clk}`
- `${enable}`
- `${read_enable}`
- `${write_enable}`
- `${addr}`
- `${din}`
- `${dout}`
- `${wmask}`

The loader validates these templates. Unknown variables are rejected, and masked libraries must reference `${wmask}` explicitly instead of relying on Python-side special cases.

For mixed-width composition, the generator now only uses heterogeneous lanes when a single-card width-first solution beats homogeneous `*n` on horizontal waste, or ties on waste while using fewer lanes. If single-card depth is not available, it falls back to the regular homogeneous search.

Examples:

- [sram22_sky130.yaml](libraries/sram22_sky130.yaml)
- [asap7_1rw.yaml](libraries/asap7_1rw.yaml)
- [ihp130_1p_bm_bist.yaml](libraries/ihp130_1p_bm_bist.yaml)

## Notes

- Powers-of-two are assumed for the meaningful exchange factors.
- Mask expansion supports `physical_mask_granularity <= logical_mask_granularity`.
- Padding bits introduced by physical macros are zero-filled on write and truncated on read.
