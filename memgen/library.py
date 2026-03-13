from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

from .model import GenerationConfig, LogicalMemory, MacroSpec, SearchConfig


_ALLOWED_TEMPLATE_VARS = frozenset(
    {
        "rw_clk",
        "enable",
        "read_enable",
        "write_enable",
        "addr",
        "din",
        "dout",
        "wmask",
    }
)
_TEMPLATE_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _project_root_from_config(path: Path) -> Path:
    if path.parent.name == "examples":
        return path.parent.parent
    return path.parent


def _resolve_relative_to(base: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    return (base / path).resolve()


def _resolve_library_path(config_path: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    if len(path.parts) == 1:
        return (_project_root_from_config(config_path) / "libraries" / path).resolve()
    return (config_path.parent / path).resolve()


def _resolve_output_path(config_path: Path, value: str) -> Path:
    path = Path(value)
    if path.is_absolute():
        return path
    if len(path.parts) == 1:
        return (_project_root_from_config(config_path) / "out" / path).resolve()
    return (config_path.parent / path).resolve()


def _validate_connection_map(
    macro_name: str,
    group_name: str,
    connections: dict[str, str],
) -> None:
    if not connections:
        raise ValueError(f"{macro_name}: {group_name} must not be empty")

    for port_name, expression in connections.items():
        if not isinstance(port_name, str) or not port_name:
            raise ValueError(f"{macro_name}: invalid port name in {group_name}")
        if not isinstance(expression, str) or not expression:
            raise ValueError(f"{macro_name}: port {port_name} in {group_name} needs a string expression")

        unknown_vars = sorted(set(_TEMPLATE_VAR_RE.findall(expression)) - _ALLOWED_TEMPLATE_VARS)
        if unknown_vars:
            unknown = ", ".join(unknown_vars)
            raise ValueError(
                f"{macro_name}: port {port_name} in {group_name} uses unknown template variable(s): {unknown}"
            )


def _connection_map_uses_wmask(connections: dict[str, str]) -> bool:
    return any("wmask" in _TEMPLATE_VAR_RE.findall(expression) for expression in connections.values())


def load_logical_memories(path: Path) -> list[LogicalMemory]:
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)

    result: list[LogicalMemory] = []
    for entry in raw:
        result.append(
            LogicalMemory(
                module_name=entry["module_name"],
                depth=int(entry["depth"]),
                width=int(entry["width"]),
                masked=bool(entry["masked"]),
                mask_granularity=(
                    int(entry["mask_granularity"])
                    if entry.get("mask_granularity") is not None
                    else None
                ),
                readwrite=int(entry.get("readwrite", 0)),
                extra_ports=list(entry.get("extra_ports", [])),
                hierarchy=list(entry.get("hierarchy", [])),
            )
        )
    return result


def load_macro_library(path: Path) -> list[MacroSpec]:
    raw = _load_yaml(path)
    defaults = raw.get("defaults", {})
    default_connections = dict(defaults.get("connections", {}))
    default_conditional_connections = list(defaults.get("conditional_connections", []))

    if default_connections:
        _validate_connection_map(str(path), "defaults.connections", default_connections)
    for index, group in enumerate(default_conditional_connections):
        ifdef = str(group["ifdef"])
        _validate_connection_map(
            str(path),
            f"defaults.conditional_connections[{index}] ({ifdef})",
            dict(group.get("connections", {})),
        )

    macros: list[MacroSpec] = []
    for entry in raw.get("macros", []):
        connections = dict(default_connections)
        connections.update(entry.get("connections", {}))

        conditional_connections: list[tuple[str, dict[str, str]]] = []
        for group in default_conditional_connections + list(
            entry.get("conditional_connections", [])
        ):
            conditional_connections.append(
                (str(group["ifdef"]), dict(group.get("connections", {})))
            )

        macro_name = str(entry["name"])
        if connections:
            _validate_connection_map(macro_name, "connections", connections)
        for ifdef, port_map in conditional_connections:
            _validate_connection_map(macro_name, f"conditional_connections({ifdef})", port_map)
        if not connections and not conditional_connections:
            raise ValueError(f"{macro_name}: macro must define at least one connection")

        uses_wmask = _connection_map_uses_wmask(connections) or any(
            _connection_map_uses_wmask(port_map) for _, port_map in conditional_connections
        )
        is_masked = bool(entry.get("masked", False))
        if is_masked and not uses_wmask:
            raise ValueError(f"{macro_name}: masked macro must reference ${{wmask}} in its connections")
        if not is_masked and uses_wmask:
            raise ValueError(f"{macro_name}: unmasked macro may not reference ${{wmask}}")

        macros.append(
            MacroSpec(
                name=macro_name,
                depth=int(entry["depth"]),
                width=int(entry["width"]),
                masked=is_masked,
                mask_granularity=(
                    int(entry["mask_granularity"])
                    if entry.get("mask_granularity") is not None
                    else None
                ),
                connections=connections,
                conditional_connections=conditional_connections,
            )
        )

    return macros


def load_generation_config(path: Path) -> GenerationConfig:
    raw = _load_yaml(path)
    base = path.parent
    filters = raw.get("filters", {})
    generation = raw.get("generation", {})
    search = raw.get("search", {})

    return GenerationConfig(
        seq_mems_path=_resolve_relative_to(base, raw["seq_mems"]),
        library_path=_resolve_library_path(path, raw["library"]),
        output_verilog=_resolve_output_path(path, generation["output_verilog"]),
        output_report=_resolve_output_path(path, generation["output_report"]),
        include_patterns=list(filters.get("include", [])),
        exclude_patterns=list(filters.get("exclude", [])),
        banner=str(generation.get("banner", "")),
        search=SearchConfig(
            enable_width_to_depth=bool(search.get("enable_width_to_depth", True)),
            enable_depth_for_width_prefix=bool(
                search.get("enable_depth_for_width_prefix", True)
            ),
        ),
    )


def filter_logical_memories(
    memories: list[LogicalMemory], include_patterns: list[str], exclude_patterns: list[str]
) -> list[LogicalMemory]:
    include_res = [re.compile(pat) for pat in include_patterns]
    exclude_res = [re.compile(pat) for pat in exclude_patterns]

    result: list[LogicalMemory] = []
    for memory in memories:
        if include_res and not any(regex.search(memory.module_name) for regex in include_res):
            continue
        if any(regex.search(memory.module_name) for regex in exclude_res):
            continue
        result.append(memory)
    return result
