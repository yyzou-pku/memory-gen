from __future__ import annotations

from pathlib import Path

import pytest

from memgen.library import load_generation_config, load_macro_library


def write_yaml(path: Path, body: str) -> Path:
    path.write_text(body, encoding="utf-8")
    return path


def test_library_loader_merges_default_and_macro_connections(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "library.yaml",
        """
defaults:
  connections:
    clk: ${rw_clk}
    ce: ${enable}
    addr: ${addr}
    din: ${din}
    dout: ${dout}
macros:
  - name: demo_macro
    depth: 256
    width: 32
    masked: false
    connections:
      we: ${write_enable}
""".strip(),
    )

    [macro] = load_macro_library(path)

    assert macro.connections == {
        "clk": "${rw_clk}",
        "ce": "${enable}",
        "addr": "${addr}",
        "din": "${din}",
        "dout": "${dout}",
        "we": "${write_enable}",
    }


def test_library_loader_rejects_unknown_template_variables(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "bad_unknown.yaml",
        """
macros:
  - name: bad_macro
    depth: 256
    width: 32
    masked: false
    connections:
      clk: ${rw_clk}
      ce: ${chip_enable}
""".strip(),
    )

    with pytest.raises(ValueError, match="unknown template variable"):
        load_macro_library(path)


def test_library_loader_requires_masked_macro_to_reference_wmask(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "bad_masked.yaml",
        """
macros:
  - name: bad_masked_macro
    depth: 64
    width: 24
    masked: true
    mask_granularity: 8
    connections:
      clk: ${rw_clk}
      ce: ${enable}
      we: ${write_enable}
      addr: ${addr}
      din: ${din}
      dout: ${dout}
""".strip(),
    )

    with pytest.raises(ValueError, match="masked macro must reference"):
        load_macro_library(path)


def test_library_loader_rejects_unmasked_macro_using_wmask(tmp_path: Path) -> None:
    path = write_yaml(
        tmp_path / "bad_unmasked.yaml",
        """
macros:
  - name: bad_unmasked_macro
    depth: 256
    width: 32
    masked: false
    connections:
      clk: ${rw_clk}
      ce: ${enable}
      addr: ${addr}
      wmask: ${wmask}
""".strip(),
    )

    with pytest.raises(ValueError, match="unmasked macro may not reference"):
        load_macro_library(path)


def test_generation_config_resolves_example_local_and_project_default_paths(tmp_path: Path) -> None:
    project = tmp_path / "memory-gen"
    examples = project / "examples"
    libraries = project / "libraries"
    out = project / "out"
    examples.mkdir(parents=True)
    libraries.mkdir()
    out.mkdir()

    config_path = write_yaml(
        examples / "saturn.yaml",
        """
seq_mems: saturn_seq_mems.json
library: demo.yaml
generation:
  output_verilog: wrappers.sv
  output_report: report.md
  banner: test
""".strip(),
    )

    config = load_generation_config(config_path)

    assert config.seq_mems_path == (examples / "saturn_seq_mems.json").resolve()
    assert config.library_path == (libraries / "demo.yaml").resolve()
    assert config.output_verilog == (out / "wrappers.sv").resolve()
    assert config.output_report == (out / "report.md").resolve()
