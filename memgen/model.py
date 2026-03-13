from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class LogicalMemory:
    module_name: str
    depth: int
    width: int
    masked: bool
    mask_granularity: int | None
    readwrite: int
    extra_ports: list[str]
    hierarchy: list[str]

    @property
    def addr_width(self) -> int:
        return (self.depth - 1).bit_length()

    @property
    def logical_mask_width(self) -> int:
        if not self.masked or not self.mask_granularity:
            return 0
        return self.width // self.mask_granularity


@dataclass(frozen=True)
class MacroSpec:
    name: str
    depth: int
    width: int
    masked: bool
    mask_granularity: int | None
    connections: dict[str, str]
    conditional_connections: list[tuple[str, dict[str, str]]]

    @property
    def addr_width(self) -> int:
        return (self.depth - 1).bit_length()

    @property
    def mask_width(self) -> int:
        if not self.masked or not self.mask_granularity:
            return 0
        return self.width // self.mask_granularity


@dataclass(frozen=True)
class SearchConfig:
    enable_width_to_depth: bool = True
    enable_depth_for_width_prefix: bool = True


@dataclass(frozen=True)
class GenerationConfig:
    seq_mems_path: Path
    library_path: Path
    output_verilog: Path
    output_report: Path
    include_patterns: list[str]
    exclude_patterns: list[str]
    banner: str
    search: SearchConfig


@dataclass(frozen=True)
class LanePlan:
    lane_index: int
    logical_bit_start: int
    logical_bit_width: int
    group_start: int
    group_count: int
    prefix_value: int


@dataclass(frozen=True)
class MixedWidthLanePlan:
    lane_index: int
    macro: MacroSpec
    logical_bit_start: int
    logical_bit_width: int
    addr_pad_bits: int


@dataclass(frozen=True)
class MappingPlan:
    memory: LogicalMemory
    macro: MacroSpec
    pack_factor: int
    slice_width_bits: int
    effective_depth: int
    depth_banks: int
    bank_depth: int
    bank_addr_width: int
    pack_bits: int
    phys_row_addr_width: int
    addr_pad_bits: int
    lane_prefix_bits: int
    lanes: list[LanePlan]
    masked_group_width: int | None
    physical_group_width: int | None
    physical_mask_bits_per_group: int | None
    lane_logical_mask_width: int
    instances: int
    waste_bits: int
    padding_bits: int
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class MixedWidthMappingPlan:
    memory: LogicalMemory
    depth_banks: int
    bank_depth: int
    bank_addr_width: int
    lanes: list[MixedWidthLanePlan]
    instances: int
    waste_bits: int
    padding_bits: int
    notes: list[str] = field(default_factory=list)


ResolvedPlan = MappingPlan | MixedWidthMappingPlan
