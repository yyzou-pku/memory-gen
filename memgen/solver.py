from __future__ import annotations

import math
from dataclasses import replace
from .model import (
    LanePlan,
    LogicalMemory,
    MacroSpec,
    MappingPlan,
    MixedWidthLanePlan,
    MixedWidthMappingPlan,
    ResolvedPlan,
    SearchConfig,
)


def ceil_div(lhs: int, rhs: int) -> int:
    return (lhs + rhs - 1) // rhs


def is_power_of_two(value: int) -> bool:
    return value > 0 and (value & (value - 1)) == 0


def power_of_two_factors(value: int) -> list[int]:
    factors: list[int] = []
    current = 1
    while current <= value:
        if value % current == 0:
            factors.append(current)
        current <<= 1
    return factors


def _try_candidate(
    memory: LogicalMemory, macro: MacroSpec, pack_factor: int, search: SearchConfig
) -> MappingPlan | None:
    if memory.readwrite != 1 or memory.extra_ports:
        return None

    if not is_power_of_two(memory.depth):
        return None
    if not is_power_of_two(macro.depth):
        return None
    if pack_factor < 1 or not is_power_of_two(pack_factor):
        return None
    if macro.width % pack_factor != 0:
        return None
    if not search.enable_width_to_depth and pack_factor != 1:
        return None

    pack_bits = (pack_factor - 1).bit_length()
    slice_width_bits = macro.width // pack_factor
    effective_depth = macro.depth * pack_factor

    if effective_depth < memory.depth and memory.depth % effective_depth != 0:
        return None

    depth_banks = max(1, ceil_div(memory.depth, effective_depth))
    if depth_banks > 1 and not is_power_of_two(depth_banks):
        return None
    if memory.depth % depth_banks != 0:
        return None
    bank_depth = memory.depth // depth_banks
    bank_addr_width = (bank_depth - 1).bit_length()
    if bank_addr_width < pack_bits:
        return None

    phys_row_addr_width = max(0, bank_addr_width - pack_bits)

    if memory.masked:
        if not macro.masked or not macro.mask_granularity or not memory.mask_granularity:
            return None
        if macro.mask_granularity > memory.mask_granularity:
            return None

        logical_group_width = memory.mask_granularity
        group_count = memory.width // logical_group_width
        physical_group_width = ceil_div(
            logical_group_width, macro.mask_granularity
        ) * macro.mask_granularity
        if slice_width_bits % physical_group_width != 0:
            return None

        groups_per_lane = slice_width_bits // physical_group_width
        if groups_per_lane == 0:
            return None
        if group_count % groups_per_lane != 0:
            return None

        lane_count = group_count // groups_per_lane
        lane_logical_width = groups_per_lane * logical_group_width
        physical_mask_bits_per_group = physical_group_width // macro.mask_granularity
        lane_logical_mask_width = groups_per_lane
        padding_bits = memory.depth * group_count * (physical_group_width - logical_group_width)
    else:
        logical_group_width = None
        physical_group_width = None
        physical_mask_bits_per_group = None

        if macro.masked and macro.mask_granularity:
            if slice_width_bits % macro.mask_granularity != 0:
                return None
        if memory.width % slice_width_bits != 0:
            return None

        lane_count = memory.width // slice_width_bits
        lane_logical_width = slice_width_bits
        lane_logical_mask_width = 0
        padding_bits = 0

    lane_prefix_bits = 0
    addr_pad_bits = macro.addr_width - phys_row_addr_width
    if addr_pad_bits < 0:
        return None
    if search.enable_depth_for_width_prefix and lane_count > 1 and addr_pad_bits > 0:
        lane_prefix_bits = min(addr_pad_bits, (lane_count - 1).bit_length())
    addr_pad_bits -= lane_prefix_bits

    lanes: list[LanePlan] = []
    if memory.masked and logical_group_width is not None:
        groups_per_lane = lane_logical_mask_width
        for lane_index in range(lane_count):
            lanes.append(
                LanePlan(
                    lane_index=lane_index,
                    logical_bit_start=lane_index * lane_logical_width,
                    logical_bit_width=lane_logical_width,
                    group_start=lane_index * groups_per_lane,
                    group_count=groups_per_lane,
                    prefix_value=lane_index % (1 << lane_prefix_bits) if lane_prefix_bits else 0,
                )
            )
    else:
        for lane_index in range(lane_count):
            lanes.append(
                LanePlan(
                    lane_index=lane_index,
                    logical_bit_start=lane_index * lane_logical_width,
                    logical_bit_width=lane_logical_width,
                    group_start=0,
                    group_count=0,
                    prefix_value=lane_index % (1 << lane_prefix_bits) if lane_prefix_bits else 0,
                )
            )

    instances = lane_count * depth_banks
    waste_bits = instances * macro.depth * macro.width - memory.depth * memory.width

    notes: list[str] = []
    if pack_factor > 1:
        notes.append(
            f"Uses width-for-depth packing factor {pack_factor}: "
            f"one macro word stores {pack_factor} logical rows."
        )
    if lane_prefix_bits > 0:
        notes.append(
            "Uses depth-for-width style fixed address prefixes across width lanes. "
            "This does not reduce required parallel read instances for 1RW memories."
        )

    return MappingPlan(
        memory=memory,
        macro=macro,
        pack_factor=pack_factor,
        slice_width_bits=slice_width_bits,
        effective_depth=effective_depth,
        depth_banks=depth_banks,
        bank_depth=bank_depth,
        bank_addr_width=bank_addr_width,
        pack_bits=pack_bits,
        phys_row_addr_width=phys_row_addr_width,
        addr_pad_bits=addr_pad_bits,
        lane_prefix_bits=lane_prefix_bits,
        lanes=lanes,
        masked_group_width=logical_group_width,
        physical_group_width=physical_group_width,
        physical_mask_bits_per_group=physical_mask_bits_per_group,
        lane_logical_mask_width=lane_logical_mask_width,
        instances=instances,
        waste_bits=waste_bits,
        padding_bits=padding_bits,
        notes=notes,
    )


def _choose_better_width_combo(
    current: list[MacroSpec] | None, candidate: list[MacroSpec]
) -> list[MacroSpec]:
    if current is None:
        return candidate

    current_names = tuple(macro.name for macro in current)
    candidate_names = tuple(macro.name for macro in candidate)
    if len(candidate) < len(current):
        return candidate
    if len(candidate) == len(current) and candidate_names < current_names:
        return candidate
    return current


def _find_best_width_cover(target_width: int, macros: list[MacroSpec]) -> tuple[int, list[MacroSpec]] | None:
    if not macros:
        return None

    max_width = max(macro.width for macro in macros)
    limit = target_width + max_width - 1
    best: list[list[MacroSpec] | None] = [None] * (limit + 1)
    best[0] = []

    for total_width in range(1, limit + 1):
        best_combo: list[MacroSpec] | None = None
        for macro in macros:
            if macro.width > total_width:
                continue
            prev_combo = best[total_width - macro.width]
            if prev_combo is None:
                continue
            best_combo = _choose_better_width_combo(best_combo, prev_combo + [macro])
        best[total_width] = best_combo

    for total_width in range(target_width, limit + 1):
        combo = best[total_width]
        if combo is not None:
            return total_width - target_width, combo
    return None


def _is_mixed_width_combo(combo: list[MacroSpec]) -> bool:
    return len({macro.width for macro in combo}) > 1 or len({macro.name for macro in combo}) > 1


def _try_mixed_width_one_card(
    memory: LogicalMemory, macros: list[MacroSpec]
) -> tuple[MixedWidthMappingPlan | None, str]:
    if memory.readwrite != 1 or memory.extra_ports or memory.masked:
        return None, "Width-first mixed-width check skipped: only unmasked 1RW memories are eligible."

    eligible_macros = sorted(
        [macro for macro in macros if not macro.masked and macro.depth >= memory.depth],
        key=lambda macro: (-macro.width, macro.depth, macro.name),
    )
    if not eligible_macros:
        return None, "Width-first mixed-width fallback: no macro can cover the logical depth in a single card."

    best_homogeneous_waste: int | None = None
    best_homogeneous_lanes: int | None = None
    best_homogeneous_macro: MacroSpec | None = None
    for macro in eligible_macros:
        lane_count = ceil_div(memory.width, macro.width)
        horizontal_waste = lane_count * macro.width - memory.width
        if (
            best_homogeneous_waste is None
            or horizontal_waste < best_homogeneous_waste
            or (
                horizontal_waste == best_homogeneous_waste
                and best_homogeneous_lanes is not None
                and lane_count < best_homogeneous_lanes
            )
        ):
            best_homogeneous_waste = horizontal_waste
            best_homogeneous_lanes = lane_count
            best_homogeneous_macro = macro

    mixed_cover = _find_best_width_cover(memory.width, eligible_macros)
    if mixed_cover is None or best_homogeneous_waste is None or best_homogeneous_lanes is None:
        return None, "Width-first mixed-width fallback: no legal single-card width composition was found."

    mixed_waste, mixed_combo = mixed_cover
    if not mixed_combo or not _is_mixed_width_combo(mixed_combo):
        return (
            None,
            "Width-first mixed-width fallback: no heterogeneous single-card width composition beats the homogeneous option.",
        )
    if mixed_waste > best_homogeneous_waste:
        return (
            None,
            "Width-first mixed-width fallback: heterogeneous width composition wastes more horizontal bits "
            f"({mixed_waste}) than homogeneous replication ({best_homogeneous_waste}).",
        )
    if mixed_waste == best_homogeneous_waste and len(mixed_combo) >= best_homogeneous_lanes:
        return (
            None,
            "Width-first mixed-width fallback: heterogeneous width composition ties homogeneous replication on "
            f"horizontal waste ({mixed_waste}) but does not reduce lane count ({len(mixed_combo)} vs {best_homogeneous_lanes}).",
        )
    mixed_combo = sorted(mixed_combo, key=lambda macro: (-macro.width, macro.depth, macro.name))

    lanes: list[MixedWidthLanePlan] = []
    logical_bit_start = 0
    for lane_index, macro in enumerate(mixed_combo):
        logical_bit_width = min(macro.width, memory.width - logical_bit_start)
        lanes.append(
            MixedWidthLanePlan(
                lane_index=lane_index,
                macro=macro,
                logical_bit_start=logical_bit_start,
                logical_bit_width=logical_bit_width,
                addr_pad_bits=macro.addr_width - memory.addr_width,
            )
        )
        logical_bit_start += logical_bit_width
        if logical_bit_start >= memory.width:
            break

    macro_names = ", ".join(lane.macro.name for lane in lanes)
    assert best_homogeneous_macro is not None
    return (
        MixedWidthMappingPlan(
            memory=memory,
            depth_banks=1,
            bank_depth=memory.depth,
            bank_addr_width=memory.addr_width,
            lanes=lanes,
            instances=len(lanes),
            waste_bits=mixed_waste * memory.depth,
            padding_bits=0,
            notes=[
                "Uses heterogeneous width lanes without width-for-depth packing.",
                f"Width lane macros: {macro_names}.",
                "Width-first mixed-width selected: heterogeneous width composition beats homogeneous replication on "
                f"single-card horizontal cost ({mixed_waste} waste bits across width, {len(lanes)} lanes) "
                f"vs {best_homogeneous_macro.name} replicated ({best_homogeneous_waste} waste bits across width, "
                f"{best_homogeneous_lanes} lanes).",
            ],
        ),
        "",
    )


def _plan_sort_key(plan: ResolvedPlan) -> tuple:
    if isinstance(plan, MappingPlan):
        return (
            plan.instances,
            plan.waste_bits,
            plan.padding_bits,
            plan.pack_factor != 1,
            0,
            plan.macro.depth * plan.macro.width,
            plan.macro.name,
        )

    macro_area = sum(lane.macro.depth * lane.macro.width for lane in plan.lanes)
    macro_names = ",".join(lane.macro.name for lane in plan.lanes)
    return (
        plan.instances,
        plan.waste_bits,
        plan.padding_bits,
        False,
        1,
        macro_area,
        macro_names,
    )


def solve_memory(
    memory: LogicalMemory, macros: list[MacroSpec], search: SearchConfig
) -> ResolvedPlan:
    width_first_plan, width_first_reason = _try_mixed_width_one_card(memory, macros)
    if width_first_plan is not None:
        return width_first_plan

    candidates: list[ResolvedPlan] = []
    for macro in macros:
        for pack_factor in power_of_two_factors(macro.width):
            plan = _try_candidate(memory, macro, pack_factor, search)
            if plan is not None:
                candidates.append(plan)

    if not candidates:
        raise RuntimeError(f"No legal mapping found for {memory.module_name}")

    candidates.sort(key=_plan_sort_key)
    selected = candidates[0]
    if isinstance(selected, MappingPlan):
        return replace(selected, notes=selected.notes + [width_first_reason])
    return selected


def solve_memories(
    memories: list[LogicalMemory], macros: list[MacroSpec], search: SearchConfig
) -> list[ResolvedPlan]:
    return [solve_memory(memory, macros, search) for memory in memories]
