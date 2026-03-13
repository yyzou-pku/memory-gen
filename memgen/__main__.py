from __future__ import annotations

import argparse
from pathlib import Path

from .emitter import render_outputs
from .library import (
    filter_logical_memories,
    load_generation_config,
    load_logical_memories,
    load_macro_library,
)
from .solver import solve_memories


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Generate memory wrappers from seq_mems.json")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("examples/saturn.yaml"),
        help="YAML config file",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    config = load_generation_config(args.config.resolve())

    logical_memories = load_logical_memories(config.seq_mems_path)
    logical_memories = filter_logical_memories(
        logical_memories, config.include_patterns, config.exclude_patterns
    )
    macros = load_macro_library(config.library_path)
    plans = solve_memories(logical_memories, macros, config.search)
    template_dir = Path(__file__).resolve().parents[1] / "templates"
    verilog, report = render_outputs(plans, template_dir, config.banner)

    config.output_verilog.parent.mkdir(parents=True, exist_ok=True)
    config.output_report.parent.mkdir(parents=True, exist_ok=True)
    config.output_verilog.write_text(verilog, encoding="utf-8")
    config.output_report.write_text(report, encoding="utf-8")
    return 0
