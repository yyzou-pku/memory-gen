from __future__ import annotations

from pathlib import Path

from memgen.emitter import emit_module, render_outputs
from memgen.model import LogicalMemory, MacroSpec, SearchConfig
from memgen.solver import solve_memory


def logical(module_name: str, depth: int, width: int) -> LogicalMemory:
    return LogicalMemory(
        module_name=module_name,
        depth=depth,
        width=width,
        masked=False,
        mask_granularity=None,
        readwrite=1,
        extra_ports=[],
        hierarchy=[],
    )


def test_emitter_uses_generate_loops_for_combined_banking() -> None:
    macro = MacroSpec(
        name="macro_256x32",
        depth=256,
        width=32,
        masked=False,
        mask_granularity=None,
        connections={
            "clk": "${rw_clk}",
            "ce": "${enable}",
            "we": "${write_enable}",
            "addr": "${addr}",
            "din": "${din}",
            "dout": "${dout}",
        },
        conditional_connections=[],
    )
    plan = solve_memory(logical("logical_1024x64", 1024, 64), [macro], SearchConfig())

    verilog = emit_module(plan)

    assert "genvar bank_idx, lane_idx;" in verilog
    assert "for (bank_idx = 0; bank_idx < 4; bank_idx = bank_idx + 1)" in verilog
    assert "for (lane_idx = 0; lane_idx < 2; lane_idx = lane_idx + 1)" in verilog
    assert (
        "assign bank_logical_rdata[0] = {bank_lane_logical_rdata[0][1], bank_lane_logical_rdata[0][0]};"
        in verilog
    )


def test_emitter_renders_library_defined_port_templates() -> None:
    macro = MacroSpec(
        name="SRAM1RW256x32",
        depth=256,
        width=32,
        masked=False,
        mask_granularity=None,
        connections={
            "CE": "${rw_clk}",
            "WEB": "~(${write_enable})",
            "OEB": "~(${read_enable})",
            "CSB": "~(${enable})",
            "A": "${addr}",
            "I": "${din}",
            "O": "${dout}",
        },
        conditional_connections=[],
    )
    plan = solve_memory(logical("logical_256x32", 256, 32), [macro], SearchConfig())

    verilog = emit_module(plan)

    assert ".CE(RW0_clk)" in verilog
    assert ".WEB(~(bank_en[bank_idx] & RW0_wmode))" in verilog
    assert ".OEB(~(bank_en[bank_idx] & ~RW0_wmode))" in verilog
    assert ".CSB(~(bank_en[bank_idx]))" in verilog


def test_emitter_shows_depth_for_width_prefix_in_lane_addresses() -> None:
    macro = MacroSpec(
        name="macro_1024x64",
        depth=1024,
        width=64,
        masked=False,
        mask_granularity=None,
        connections={
            "clk": "${rw_clk}",
            "ce": "${enable}",
            "we": "${write_enable}",
            "addr": "${addr}",
            "din": "${din}",
            "dout": "${dout}",
        },
        conditional_connections=[],
    )
    plan = solve_memory(logical("logical_256x128", 256, 128), [macro], SearchConfig())

    verilog = emit_module(plan)

    assert "assign lane_addr[0] = {1'd0, 1'b0, rw0_phys_row_addr};" in verilog
    assert "assign lane_addr[1] = {1'd1, 1'b0, rw0_phys_row_addr};" in verilog


def test_emitter_handles_mixed_width_lanes_without_pack_tradeoff() -> None:
    plan = solve_memory(
        logical("logical_256x96", 256, 96),
        [
            MacroSpec(
                name="macro_256x64",
                depth=256,
                width=64,
                masked=False,
                mask_granularity=None,
                connections={
                    "clk": "${rw_clk}",
                    "ce": "${enable}",
                    "we": "${write_enable}",
                    "addr": "${addr}",
                    "din": "${din}",
                    "dout": "${dout}",
                },
                conditional_connections=[],
            ),
            MacroSpec(
                name="macro_256x32",
                depth=256,
                width=32,
                masked=False,
                mask_granularity=None,
                connections={
                    "clk": "${rw_clk}",
                    "ce": "${enable}",
                    "we": "${write_enable}",
                    "addr": "${addr}",
                    "din": "${din}",
                    "dout": "${dout}",
                },
                conditional_connections=[],
            ),
        ],
        SearchConfig(enable_width_to_depth=False),
    )

    verilog = emit_module(plan)

    assert "macro_256x64 u_lane_0 (" in verilog
    assert "macro_256x32 u_lane_1 (" in verilog
    assert "assign RW0_rdata = {lane_logical_rdata_1, lane_logical_rdata_0};" in verilog


def test_report_includes_width_first_selection_reason() -> None:
    plan = solve_memory(
        logical("logical_256x96", 256, 96),
        [
            MacroSpec(
                name="macro_256x64",
                depth=256,
                width=64,
                masked=False,
                mask_granularity=None,
                connections={
                    "clk": "${rw_clk}",
                    "ce": "${enable}",
                    "we": "${write_enable}",
                    "addr": "${addr}",
                    "din": "${din}",
                    "dout": "${dout}",
                },
                conditional_connections=[],
            ),
            MacroSpec(
                name="macro_256x32",
                depth=256,
                width=32,
                masked=False,
                mask_granularity=None,
                connections={
                    "clk": "${rw_clk}",
                    "ce": "${enable}",
                    "we": "${write_enable}",
                    "addr": "${addr}",
                    "din": "${din}",
                    "dout": "${dout}",
                },
                conditional_connections=[],
            ),
        ],
        SearchConfig(enable_width_to_depth=False),
    )

    _, report = render_outputs([plan], Path("/home/zyy/aps-mlir/dc_eval/memory-gen/templates"), "")

    assert "Width-first mixed-width selected" in report
    assert "horizontal cost" in report


def test_report_includes_width_first_fallback_reason() -> None:
    plan = solve_memory(
        logical("logical_1024x96", 1024, 96),
        [
            MacroSpec(
                name="macro_256x64",
                depth=256,
                width=64,
                masked=False,
                mask_granularity=None,
                connections={
                    "clk": "${rw_clk}",
                    "ce": "${enable}",
                    "we": "${write_enable}",
                    "addr": "${addr}",
                    "din": "${din}",
                    "dout": "${dout}",
                },
                conditional_connections=[],
            ),
            MacroSpec(
                name="macro_256x32",
                depth=256,
                width=32,
                masked=False,
                mask_granularity=None,
                connections={
                    "clk": "${rw_clk}",
                    "ce": "${enable}",
                    "we": "${write_enable}",
                    "addr": "${addr}",
                    "din": "${din}",
                    "dout": "${dout}",
                },
                conditional_connections=[],
            ),
        ],
        SearchConfig(enable_width_to_depth=False),
    )

    _, report = render_outputs([plan], Path("/home/zyy/aps-mlir/dc_eval/memory-gen/templates"), "")

    assert "Width-first mixed-width fallback" in report
    assert "single card" in report or "single-card" in report
