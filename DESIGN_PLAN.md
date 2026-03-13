# Memory Generator Design Plan

## Goal

Build a PDK-agnostic memory wrapper generator that:

- Takes Chipyard/CIRCT-style `seq_mems.json` as the logical memory input.
- Takes a YAML macro-library description as the physical memory input.
- Emits Verilog wrappers that implement the logical memories using the physical macros.
- Handles:
  - width widening
  - depth widening
  - width-for-depth exchange
  - depth-for-width style address-prefix allocation
- Assumes powers-of-two for the meaningful exchange factors.

## Scope

This first version targets the SRAM shape that appears in the current repo:

- single-clock, single readwrite port (`RW0_*`)
- optional write mask
- no extra ports
- synchronous macro-style wrappers

The generator should be independent from a specific PDK. The PDK-specific part lives in YAML plus a small Verilog/Jinja template layer.

## Input Model

### 1. Logical memories

Read from `seq_mems.json`. Each entry provides:

- `module_name`
- `depth`
- `width`
- `masked`
- `mask_granularity`
- `readwrite`

This is enough to reconstruct the wrapper interface and the logical storage shape.

### 2. Physical macro library

Read from YAML. Each macro entry defines:

- macro module name
- depth
- width
- masked/unmasked
- mask granularity
- port-connection templates
- optional conditional connection groups such as power pins

The library file is the only PDK-specific source of truth.
Different PDKs can use different connection templates, such as:

- SRAM22 style: `clk/ce/we/wmask/addr/din/dout`
- ASAP7 style: `CE/WEB/OEB/CSB/A/I/O`
- IHP130 style: `A_CLK/A_MEN/A_WEN/A_REN/A_BM/...`

### 3. Generation config

Read from YAML. This controls:

- which memories to include/exclude from `seq_mems.json`
- macro library path
- search preferences
- output file names
- comments/banner text

## Output Model

The tool emits:

- one Verilog file containing all selected wrappers
- one Markdown mapping report

Optional later extension:

- one JSON manifest with the chosen decomposition per memory

## Mapping Strategy

### A. Width widening

Use multiple macros in parallel on the same logical address.

Example:

- target `256 x 512`
- macro `256 x 128`
- result: `4` macros across width

### B. Depth widening

Use multiple macros as banks selected by high address bits.

Example:

- target `2048 x 32`
- macro `512 x 32`
- result: `4` macros across depth

### C. Width-for-depth exchange

If a macro is wider than needed, split one physical word into multiple logical rows by consuming low address bits as an in-word slice select.

Example:

- target `512 x 8`
- macro `256 x 32`
- one macro can cover `1024 x 8` logically
- the logical low `2` address bits select one `8-bit` slice inside the `32-bit` macro word

This is a real capacity exchange for 1RW memories and should be implemented directly.

### D. Depth-for-width support

For a 1RW memory, extra depth cannot reduce required read bandwidth. One physical macro still returns one physical word per access.

So in this version:

- depth-for-width is supported as an address-prefix allocation mode
- the generator may assign fixed high address prefixes to width lanes when the macro is deeper than needed
- this is useful to describe the decomposition explicitly
- this does not reduce the number of parallel macro instances required for a 1RW logical read

This limitation should be documented in the report instead of hidden.

## Mask Handling

For masked logical memories:

- logical `mask_granularity` may not equal physical `mask_granularity`
- the generator supports `physical_mask_granularity <= logical_mask_granularity`
- logical mask bits are expanded to one or more physical mask bits
- any padded physical bits are written with zero and truncated on readback

Example:

- logical group width `22`
- physical granularity `8`
- physical storage used per logical group: `24`
- one logical mask bit expands to `3` physical mask bits

## Search Heuristic

For each logical memory:

1. enumerate compatible macros
2. enumerate power-of-two width-for-depth packing factors
3. compute resulting logical chunk shape
4. tile the logical memory across width and depth
5. score candidates by:
   - fewer instances
   - lower wasted bits
   - fewer padded bits
   - simpler decomposition

The chosen mapping is emitted into the report.

## Folder Layout

```text
memory-gen/
  DESIGN_PLAN.md
  README.md
  pixi.toml
  generate.py
  memgen/
    __init__.py
    model.py
    library.py
    solver.py
    emitter.py
  templates/
    wrapper.sv.j2
    report.md.j2
  libraries/
    sram22_sky130.yaml
    asap7_1rw.yaml
    ihp130_1p_bm_bist.yaml
  examples/
    saturn.yaml
  out/
```

## Verification Plan

1. Run the generator with `examples/saturn.yaml`, which points at `examples/saturn_seq_mems.json`.
2. Emit a generated wrapper file into `memory-gen/out/`.
3. Lint the generated Verilog directly with stub SRAM macros.
4. Confirm the emitted module interfaces match the `seq_mems.json` logical memories.

## Non-Goals For This Version

- multi-port SRAMs
- asymmetric read/write ports
- ECC-specific side ports
- arbitrary non-power-of-two exchange ratios
- timing-aware cost modeling
