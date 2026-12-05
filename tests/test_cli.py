from __future__ import annotations

from pathlib import Path

import pytest

from flowradar import __version__
from flowradar.cli import main
from flowradar.runner import EXAMPLE_DATA_DIR, resolve_input_directory


# ==========================================================
# TESTES DO COMANDO flowradar
# ==========================================================


def test_example_data_ships_inside_the_package() -> None:
    for name in ["example_work_items.csv", "example_relationships.csv", "example_team_mapping.csv"]:
        assert (EXAMPLE_DATA_DIR / name).exists()


def test_default_input_is_the_bundled_example() -> None:
    assert resolve_input_directory(None, None) == EXAMPLE_DATA_DIR
    assert resolve_input_directory(None, "prod") == Path("data/raw/prod")
    assert resolve_input_directory("my/folder", "prod") == Path("my/folder")


def test_help_and_version(capsys) -> None:
    assert main([]) == 0
    assert "usage: flowradar <command>" in capsys.readouterr().out

    assert main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == f"flowradar {__version__}"


def test_unknown_command_fails(capsys) -> None:
    assert main(["nope"]) == 2
    assert "unknown command" in capsys.readouterr().err


def test_run_fails_with_missing_input(tmp_path, capsys) -> None:
    code = main(["run", "--input", str(tmp_path / "missing"), "--output", str(tmp_path / "out")])

    assert code == 1
    assert "Execução interrompida" in capsys.readouterr().out


def test_run_and_compare_on_example(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("MPLBACKEND", "Agg")
    output = tmp_path / "out"

    assert main(["run", "--output", str(output)]) == 0
    assert (output / "flowradar_report.html").exists()

    assert main(["run", "--output", str(output), "--simulate-squad", "Cassandra Legacy"]) == 0
    assert main(["compare", "--output", str(output)]) == 0
    assert (output / "simulation_comparison.csv").exists()


@pytest.mark.parametrize("command", ["run", "compare", "jira", "anonymize"])
def test_each_command_has_help(command, capsys) -> None:
    with pytest.raises(SystemExit) as exit_info:
        main([command, "--help"])

    assert exit_info.value.code == 0
    assert f"flowradar {command}" in capsys.readouterr().out
