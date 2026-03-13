from __future__ import annotations

from pathlib import Path
from string import Template

from jinja2 import Environment, FileSystemLoader, StrictUndefined

from .model import LanePlan, MappingPlan, MixedWidthMappingPlan, ResolvedPlan


def _sv_range(width: int) -> str:
    return f"[{width - 1}:0] " if width > 1 else ""


def _sv_zero(width: int) -> str:
    return f"{width}'b0"


def _indent(text: str, spaces: int) -> str:
    prefix = " " * spaces
    return "\n".join(prefix + line if line else line for line in text.splitlines())


def _concat(parts: list[str]) -> str:
    filtered = [part for part in parts if part]
    if not filtered:
        return ""
    if len(filtered) == 1:
        return filtered[0]
    return "{" + ", ".join(filtered) + "}"


def _lane_write_slice_expr(plan: MappingPlan, lane: LanePlan) -> str:
    if not plan.memory.masked:
        return f"RW0_wdata[{lane.logical_bit_start + lane.logical_bit_width - 1}:{lane.logical_bit_start}]"

    assert plan.masked_group_width is not None
    assert plan.physical_group_width is not None
    pad_bits = plan.physical_group_width - plan.masked_group_width

    groups: list[str] = []
    for group_offset in reversed(range(lane.group_count)):
        bit_start = (lane.group_start + group_offset) * plan.masked_group_width
        bit_end = bit_start + plan.masked_group_width - 1
        data_ref = f"RW0_wdata[{bit_end}:{bit_start}]"
        if pad_bits > 0:
            groups.append("{" + f"{pad_bits}'b0, {data_ref}" + "}")
        else:
            groups.append(data_ref)
    return _concat(groups)


def _lane_read_data_expr(plan: MappingPlan, slice_name: str, lane: LanePlan) -> str:
    if not plan.memory.masked:
        return f"{slice_name}[{lane.logical_bit_width - 1}:0]"

    assert plan.masked_group_width is not None
    assert plan.physical_group_width is not None

    parts: list[str] = []
    for group_offset in reversed(range(lane.group_count)):
        bit_start = group_offset * plan.physical_group_width
        bit_end = bit_start + plan.masked_group_width - 1
        parts.append(f"{slice_name}[{bit_end}:{bit_start}]")
    return _concat(parts)


def _lane_write_mask_expr(plan: MappingPlan, lane: LanePlan) -> str:
    macro = plan.macro
    if not macro.masked:
        return ""

    if not plan.memory.masked:
        slice_mask_width = macro.mask_width // plan.pack_factor
        return f"{slice_mask_width}'b" + "1" * slice_mask_width

    assert plan.physical_mask_bits_per_group is not None
    parts: list[str] = []
    for group_offset in reversed(range(lane.group_count)):
        logical_mask_index = lane.group_start + group_offset
        logical_mask_ref = f"RW0_wmask[{logical_mask_index}]"
        repl = plan.physical_mask_bits_per_group
        parts.append("{" + f"{repl}{{{logical_mask_ref}}}" + "}")
    return _concat(parts)


def _addr_expr(plan: MappingPlan, lane: LanePlan) -> str:
    parts: list[str] = []
    if plan.lane_prefix_bits > 0:
        parts.append(f"{plan.lane_prefix_bits}'d{lane.prefix_value}")
    if plan.addr_pad_bits > 0:
        parts.append(_sv_zero(plan.addr_pad_bits))
    if plan.phys_row_addr_width > 0:
        parts.append("rw0_phys_row_addr")
    if not parts:
        return _sv_zero(plan.macro.addr_width)
    return _concat(parts)


def _emit_pack_write_logic(plan: MappingPlan, wire_name: str, value_name: str, width: int) -> str:
    if plan.pack_factor == 1:
        return f"assign {wire_name} = {value_name};"

    lines: list[str] = [
        "always @* begin",
        f"  {wire_name} = {width}'b0;",
        "  case (rw0_slice_sel)",
    ]
    for index in range(plan.pack_factor):
        high = (index + 1) * plan.slice_width_bits - 1
        low = index * plan.slice_width_bits
        lines.append(f"    {plan.pack_bits}'d{index}: {wire_name}[{high}:{low}] = {value_name};")
    lines.extend(["    default: begin end", "  endcase", "end"])
    return "\n".join(lines)


def _emit_pack_read_logic(plan: MappingPlan, wire_name: str, source_name: str) -> str:
    width = plan.slice_width_bits
    if plan.pack_factor == 1:
        return f"assign {wire_name} = {source_name};"

    lines: list[str] = [
        "always @* begin",
        f"  {wire_name} = {width}'b0;",
        "  case (rw0_slice_q)",
    ]
    for index in range(plan.pack_factor):
        high = (index + 1) * width - 1
        low = index * width
        lines.append(f"    {plan.pack_bits}'d{index}: {wire_name} = {source_name}[{high}:{low}];")
    lines.extend(["    default: begin end", "  endcase", "end"])
    return "\n".join(lines)


def _emit_generic_instance(
    macro,
    enable_name: str,
    read_enable_name: str,
    write_enable_name: str,
    addr_name: str,
    din_name: str,
    dout_name: str,
    wmask_name: str | None,
) -> str:
    connections: list[str] = []
    context = {
        "rw_clk": "RW0_clk",
        "enable": enable_name,
        "read_enable": read_enable_name,
        "write_enable": write_enable_name,
        "addr": addr_name,
        "din": din_name,
        "dout": dout_name,
        "wmask": wmask_name or "",
    }

    for ifdef, port_map in macro.conditional_connections:
        connections.append(f"`ifdef {ifdef}")
        for port_name, expression in port_map.items():
            rendered = Template(expression).substitute(context)
            connections.append(f"  .{port_name}({rendered}),")
        connections.append("`endif")

    for port_name, expression in macro.connections.items():
        rendered = Template(expression).substitute(context)
        connections.append(f"  .{port_name}({rendered}),")

    if connections and connections[-1].endswith(","):
        connections[-1] = connections[-1][:-1]

    return "\n".join(connections)


def _emit_uniform_module(plan: MappingPlan) -> str:
    memory = plan.memory
    macro = plan.macro
    lines: list[str] = []

    ports = [
        f"input  {_sv_range(memory.addr_width)}RW0_addr",
        "input          RW0_clk",
        f"input  {_sv_range(memory.width)}RW0_wdata",
        f"output {_sv_range(memory.width)}RW0_rdata",
        "input          RW0_en",
        "input          RW0_wmode",
    ]
    if memory.masked:
        ports.append(f"input  {_sv_range(memory.logical_mask_width)}RW0_wmask")
    lines.append(f"module {memory.module_name}(")
    for index, port in enumerate(ports):
        suffix = "," if index != len(ports) - 1 else ""
        lines.append(f"  {port}{suffix}")
    lines.append(");")
    lines.append("")
    lines.append(f"// Selected macro: {macro.name}")
    lines.append(
        f"// Mapping: {plan.depth_banks} depth bank(s), {len(plan.lanes)} width lane(s), pack_factor={plan.pack_factor}"
    )
    for note in plan.notes:
        lines.append(f"// Note: {note}")
    lines.append("")

    lane_count = len(plan.lanes)
    bank_count = plan.depth_banks
    first_lane = plan.lanes[0]
    lane_logical_width = first_lane.logical_bit_width

    if plan.depth_banks > 1:
        lines.append(f"wire [{(plan.depth_banks - 1).bit_length() - 1}:0] rw0_bank_sel = RW0_addr[{memory.addr_width - 1}:{plan.bank_addr_width}];")
        lines.append(f"reg  [{(plan.depth_banks - 1).bit_length() - 1}:0] rw0_bank_q;")
    if plan.pack_factor > 1:
        lines.append(f"wire [{plan.pack_bits - 1}:0] rw0_slice_sel = RW0_addr[{plan.pack_bits - 1}:0];")
        lines.append(f"reg  [{plan.pack_bits - 1}:0] rw0_slice_q;")
    if plan.phys_row_addr_width > 0:
        upper = plan.bank_addr_width - 1
        lower = plan.pack_bits
        lines.append(f"wire [{plan.phys_row_addr_width - 1}:0] rw0_phys_row_addr = RW0_addr[{upper}:{lower}];")
    lines.append("")

    if plan.depth_banks > 1 or plan.pack_factor > 1:
        lines.append("always @(posedge RW0_clk) begin")
        lines.append("  if (RW0_en & ~RW0_wmode) begin")
        if plan.depth_banks > 1:
            lines.append("    rw0_bank_q <= rw0_bank_sel;")
        if plan.pack_factor > 1:
            lines.append("    rw0_slice_q <= rw0_slice_sel;")
        lines.append("  end")
        lines.append("end")
        lines.append("")

    lines.append(f"wire [{macro.addr_width - 1}:0] lane_addr [0:{lane_count - 1}];")
    lines.append(f"wire [{plan.slice_width_bits - 1}:0] lane_write_slice [0:{lane_count - 1}];")
    lines.append(f"logic [{macro.width - 1}:0] lane_din [0:{lane_count - 1}];")
    if macro.masked:
        lines.append(
            f"wire [{macro.mask_width // plan.pack_factor - 1}:0] lane_write_mask_slice [0:{lane_count - 1}];"
        )
        lines.append(f"logic [{macro.mask_width - 1}:0] lane_wmask [0:{lane_count - 1}];")
    lines.append(f"wire bank_en [0:{bank_count - 1}];")
    lines.append(f"wire [{macro.width - 1}:0] bank_lane_rdata [0:{bank_count - 1}][0:{lane_count - 1}];")
    lines.append(
        f"logic [{plan.slice_width_bits - 1}:0] bank_lane_read_slice [0:{bank_count - 1}][0:{lane_count - 1}];"
    )
    lines.append(
        f"wire [{lane_logical_width - 1}:0] bank_lane_logical_rdata [0:{bank_count - 1}][0:{lane_count - 1}];"
    )
    lines.append(f"wire [{memory.width - 1}:0] bank_logical_rdata [0:{bank_count - 1}];")
    lines.append("")

    for lane in plan.lanes:
        lines.append(f"assign lane_addr[{lane.lane_index}] = {_addr_expr(plan, lane)};")
        lines.append(
            f"assign lane_write_slice[{lane.lane_index}] = {_lane_write_slice_expr(plan, lane)};"
        )
        lines.append(_emit_pack_write_logic(plan, f"lane_din[{lane.lane_index}]", f"lane_write_slice[{lane.lane_index}]", macro.width))
        if macro.masked:
            lines.append(
                f"assign lane_write_mask_slice[{lane.lane_index}] = {_lane_write_mask_expr(plan, lane)};"
            )
            lines.append(
                _emit_pack_write_logic(
                    plan,
                    f"lane_wmask[{lane.lane_index}]",
                    f"lane_write_mask_slice[{lane.lane_index}]",
                    macro.mask_width,
                )
            )
    lines.append("")

    for bank_index in range(bank_count):
        if bank_count > 1:
            lines.append(
                f"assign bank_en[{bank_index}] = RW0_en & (rw0_bank_sel == {(bank_count - 1).bit_length()}'d{bank_index});"
            )
        else:
            lines.append(f"assign bank_en[{bank_index}] = RW0_en;")
    lines.append("")

    lines.append("genvar bank_idx, lane_idx;")
    lines.append("generate")
    lines.append(f"  for (bank_idx = 0; bank_idx < {bank_count}; bank_idx = bank_idx + 1) begin : gen_bank")
    lines.append(f"    for (lane_idx = 0; lane_idx < {lane_count}; lane_idx = lane_idx + 1) begin : gen_lane")
    instance_body = _emit_generic_instance(
        macro,
        "bank_en[bank_idx]",
        "bank_en[bank_idx] & ~RW0_wmode",
        "bank_en[bank_idx] & RW0_wmode",
        "lane_addr[lane_idx]",
        "lane_din[lane_idx]",
        "bank_lane_rdata[bank_idx][lane_idx]",
        "lane_wmask[lane_idx]" if macro.masked else None,
    )
    lines.append(f"      {macro.name} u_macro (")
    lines.append(_indent(instance_body, 8))
    lines.append("      );")
    lines.append("    end")
    lines.append("  end")
    lines.append("endgenerate")
    lines.append("")

    for bank_index in range(bank_count):
        for lane in plan.lanes:
            read_slice_name = f"bank_lane_read_slice[{bank_index}][{lane.lane_index}]"
            rdata_name = f"bank_lane_rdata[{bank_index}][{lane.lane_index}]"
            logical_rdata_name = f"bank_lane_logical_rdata[{bank_index}][{lane.lane_index}]"
            lines.append(_emit_pack_read_logic(plan, read_slice_name, rdata_name))
            lines.append(
                f"assign {logical_rdata_name} = {_lane_read_data_expr(plan, read_slice_name, lane)};"
            )
        lane_concat = ", ".join(
            f"bank_lane_logical_rdata[{bank_index}][{lane.lane_index}]"
            for lane in reversed(plan.lanes)
        )
        lines.append(f"assign bank_logical_rdata[{bank_index}] = {{{lane_concat}}};")
        lines.append("")

    if bank_count == 1:
        lines.append("assign RW0_rdata = bank_logical_rdata[0];")
    else:
        lines.append(f"reg [{memory.width - 1}:0] rw0_rdata_mux;")
        lines.append("always @* begin")
        lines.append(f"  rw0_rdata_mux = {memory.width}'b0;")
        lines.append("  case (rw0_bank_q)")
        bank_bits = (bank_count - 1).bit_length()
        for bank_index in range(bank_count):
            lines.append(f"    {bank_bits}'d{bank_index}: rw0_rdata_mux = bank_logical_rdata[{bank_index}];")
        lines.append("    default: begin end")
        lines.append("  endcase")
        lines.append("end")
        lines.append("assign RW0_rdata = rw0_rdata_mux;")

    lines.append("endmodule")
    return "\n".join(lines)


def _emit_mixed_width_module(plan: MixedWidthMappingPlan) -> str:
    memory = plan.memory
    lines: list[str] = []

    ports = [
        f"input  {_sv_range(memory.addr_width)}RW0_addr",
        "input          RW0_clk",
        f"input  {_sv_range(memory.width)}RW0_wdata",
        f"output {_sv_range(memory.width)}RW0_rdata",
        "input          RW0_en",
        "input          RW0_wmode",
    ]
    lines.append(f"module {memory.module_name}(")
    for index, port in enumerate(ports):
        suffix = "," if index != len(ports) - 1 else ""
        lines.append(f"  {port}{suffix}")
    lines.append(");")
    lines.append("")
    lines.append("// Selected macros:")
    for lane in plan.lanes:
        lines.append(
            f"//   lane {lane.lane_index}: {lane.macro.name} ({lane.macro.depth} x {lane.macro.width})"
        )
    lines.append(
        f"// Mapping: {plan.depth_banks} depth bank(s), {len(plan.lanes)} heterogeneous width lane(s)"
    )
    for note in plan.notes:
        lines.append(f"// Note: {note}")
    lines.append("")

    for lane in plan.lanes:
        high = lane.logical_bit_start + lane.logical_bit_width - 1
        low = lane.logical_bit_start
        addr_expr = "RW0_addr"
        if lane.addr_pad_bits > 0:
            addr_expr = "{" + f"{lane.addr_pad_bits}'b0, RW0_addr" + "}"
        lines.append(f"wire {_sv_range(lane.macro.addr_width)}lane_addr_{lane.lane_index} = {addr_expr};")
        lines.append(
            f"wire {_sv_range(lane.macro.width)}lane_write_slice_{lane.lane_index} = "
            + (
                f"RW0_wdata[{high}:{low}];"
                if lane.logical_bit_width == lane.macro.width
                else "{"
                + f"{lane.macro.width - lane.logical_bit_width}'b0, RW0_wdata[{high}:{low}]"
                + "};"
            )
        )
        lines.append(f"wire {_sv_range(lane.macro.width)}lane_rdata_{lane.lane_index};")
    lines.append("")

    for lane in plan.lanes:
        instance_body = _emit_generic_instance(
            lane.macro,
            "RW0_en",
            "RW0_en & ~RW0_wmode",
            "RW0_en & RW0_wmode",
            f"lane_addr_{lane.lane_index}",
            f"lane_write_slice_{lane.lane_index}",
            f"lane_rdata_{lane.lane_index}",
            None,
        )
        lines.append(f"{lane.macro.name} u_lane_{lane.lane_index} (")
        lines.append(_indent(instance_body, 2))
        lines.append(");")
    lines.append("")

    for lane in plan.lanes:
        if lane.logical_bit_width == lane.macro.width:
            lines.append(
                f"wire {_sv_range(lane.logical_bit_width)}lane_logical_rdata_{lane.lane_index} = lane_rdata_{lane.lane_index};"
            )
        else:
            lines.append(
                f"wire {_sv_range(lane.logical_bit_width)}lane_logical_rdata_{lane.lane_index} = "
                f"lane_rdata_{lane.lane_index}[{lane.logical_bit_width - 1}:0];"
            )
    lines.append("")

    lane_concat = ", ".join(
        f"lane_logical_rdata_{lane.lane_index}" for lane in reversed(plan.lanes)
    )
    lines.append(f"assign RW0_rdata = {{{lane_concat}}};")

    lines.append("endmodule")
    return "\n".join(lines)


def emit_module(plan: ResolvedPlan) -> str:
    if isinstance(plan, MappingPlan):
        return _emit_uniform_module(plan)
    return _emit_mixed_width_module(plan)


def _report_entry(plan: ResolvedPlan) -> dict[str, object]:
    if isinstance(plan, MappingPlan):
        return {
            "module_name": plan.memory.module_name,
            "logical_shape": f"{plan.memory.depth} x {plan.memory.width}",
            "physical_macros": [f"{plan.macro.name} ({plan.macro.depth} x {plan.macro.width})"],
            "instances": plan.instances,
            "depth_banks": plan.depth_banks,
            "width_lanes": len(plan.lanes),
            "pack_factor": str(plan.pack_factor),
            "waste_bits": plan.waste_bits,
            "padding_bits": plan.padding_bits,
            "notes": plan.notes,
        }

    return {
        "module_name": plan.memory.module_name,
        "logical_shape": f"{plan.memory.depth} x {plan.memory.width}",
        "physical_macros": [
            f"{lane.macro.name} ({lane.macro.depth} x {lane.macro.width})" for lane in plan.lanes
        ],
        "instances": plan.instances,
        "depth_banks": plan.depth_banks,
        "width_lanes": len(plan.lanes),
        "pack_factor": "1 (mixed-width lanes only)",
        "waste_bits": plan.waste_bits,
        "padding_bits": plan.padding_bits,
        "notes": plan.notes,
    }


def render_outputs(
    plans: list[ResolvedPlan],
    template_dir: Path,
    banner: str,
) -> tuple[str, str]:
    env = Environment(
        loader=FileSystemLoader(str(template_dir)),
        undefined=StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
    )
    wrapper_template = env.get_template("wrapper.sv.j2")
    report_template = env.get_template("report.md.j2")

    modules = [emit_module(plan) for plan in plans]
    report_entries = [_report_entry(plan) for plan in plans]
    verilog = wrapper_template.render(banner=banner, modules=modules)
    report = report_template.render(entries=report_entries)
    return verilog, report
