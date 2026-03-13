from __future__ import annotations

from memgen.model import (
    LogicalMemory,
    MappingPlan,
    MacroSpec,
    MixedWidthMappingPlan,
    SearchConfig,
)
from memgen.solver import solve_memory


def logical(
    module_name: str,
    depth: int,
    width: int,
    *,
    masked: bool = False,
    mask_granularity: int | None = None,
) -> LogicalMemory:
    return LogicalMemory(
        module_name=module_name,
        depth=depth,
        width=width,
        masked=masked,
        mask_granularity=mask_granularity,
        readwrite=1,
        extra_ports=[],
        hierarchy=[],
    )


def macro(
    name: str,
    depth: int,
    width: int,
    *,
    masked: bool = False,
    mask_granularity: int | None = None,
) -> MacroSpec:
    connections = {
        "clk": "${rw_clk}",
        "ce": "${enable}",
        "we": "${write_enable}",
        "addr": "${addr}",
        "din": "${din}",
        "dout": "${dout}",
    }
    if masked:
        connections["wmask"] = "${wmask}"

    return MacroSpec(
        name=name,
        depth=depth,
        width=width,
        masked=masked,
        mask_granularity=mask_granularity,
        connections=connections,
        conditional_connections=[],
    )


def test_pure_width_widening_uses_parallel_lanes() -> None:
    plan = solve_memory(
        logical("logical_256x512", 256, 512),
        [macro("macro_256x128", 256, 128)],
        SearchConfig(),
    )

    assert plan.depth_banks == 1
    assert len(plan.lanes) == 4
    assert plan.pack_factor == 1
    assert plan.instances == 4
    assert plan.lane_prefix_bits == 0


def test_pure_depth_widening_uses_serial_banks() -> None:
    plan = solve_memory(
        logical("logical_2048x32", 2048, 32),
        [macro("macro_512x32", 512, 32)],
        SearchConfig(),
    )

    assert plan.depth_banks == 4
    assert len(plan.lanes) == 1
    assert plan.pack_factor == 1
    assert plan.instances == 4


def test_combined_serial_parallel_tiling() -> None:
    plan = solve_memory(
        logical("logical_1024x64", 1024, 64),
        [macro("macro_256x32", 256, 32)],
        SearchConfig(),
    )

    assert plan.depth_banks == 4
    assert len(plan.lanes) == 2
    assert plan.pack_factor == 1
    assert plan.instances == 8


def test_mixed_width_parallel_lanes_can_use_64_plus_32() -> None:
    plan = solve_memory(
        logical("logical_256x96", 256, 96),
        [
            macro("macro_256x64", 256, 64),
            macro("macro_256x32", 256, 32),
        ],
        SearchConfig(enable_width_to_depth=False),
    )

    assert isinstance(plan, MixedWidthMappingPlan)
    assert plan.depth_banks == 1
    assert [lane.logical_bit_width for lane in plan.lanes] == [64, 32]
    assert plan.instances == 2


def test_mixed_width_falls_back_when_one_card_depth_is_not_available() -> None:
    plan = solve_memory(
        logical("logical_1024x96", 1024, 96),
        [
            macro("macro_256x64", 256, 64),
            macro("macro_256x32", 256, 32),
        ],
        SearchConfig(enable_width_to_depth=False),
    )

    assert isinstance(plan, MappingPlan)
    assert plan.depth_banks == 4
    assert len(plan.lanes) == 3
    assert plan.instances == 12


def test_width_for_depth_tradeoff_uses_pack_factor() -> None:
    plan = solve_memory(
        logical("logical_512x8", 512, 8),
        [macro("macro_256x32", 256, 32)],
        SearchConfig(),
    )

    assert plan.depth_banks == 1
    assert len(plan.lanes) == 1
    assert plan.pack_factor == 4
    assert plan.slice_width_bits == 8
    assert any("width-for-depth packing factor 4" in note for note in plan.notes)


def test_width_for_depth_plus_depth_banking_handles_128x32_to_1024x16() -> None:
    plan = solve_memory(
        logical("logical_1024x16", 1024, 16),
        [macro("macro_128x32", 128, 32)],
        SearchConfig(),
    )

    assert isinstance(plan, MappingPlan)
    assert plan.pack_factor == 2
    assert plan.slice_width_bits == 16
    assert plan.effective_depth == 256
    assert plan.depth_banks == 4
    assert len(plan.lanes) == 1
    assert plan.instances == 4
    assert any("width-for-depth packing factor 2" in note for note in plan.notes)


def test_depth_for_width_prefix_tradeoff_uses_lane_prefix_bits() -> None:
    plan = solve_memory(
        logical("logical_256x128", 256, 128),
        [macro("macro_1024x64", 1024, 64)],
        SearchConfig(),
    )

    assert plan.depth_banks == 1
    assert len(plan.lanes) == 2
    assert plan.pack_factor == 1
    assert plan.lane_prefix_bits == 1
    assert [lane.prefix_value for lane in plan.lanes] == [0, 1]
    assert any("depth-for-width style fixed address prefixes" in note for note in plan.notes)


def test_masked_mapping_tracks_padding_and_mask_expansion() -> None:
    plan = solve_memory(
        logical("logical_64x22_masked", 64, 22, masked=True, mask_granularity=22),
        [macro("macro_64x24_masked", 64, 24, masked=True, mask_granularity=8)],
        SearchConfig(),
    )

    assert plan.depth_banks == 1
    assert len(plan.lanes) == 1
    assert plan.pack_factor == 1
    assert plan.padding_bits == 64 * 2
    assert plan.physical_group_width == 24
    assert plan.physical_mask_bits_per_group == 3
