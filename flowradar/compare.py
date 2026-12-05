from __future__ import annotations

import argparse
from pathlib import Path

from flowradar.simulations.simulation_comparator import (
    build_simulation_insights,
    calculate_simulation_comparison,
    export_simulation_comparison_chart,
    export_simulation_comparison_summary,
    export_simulation_comparison_table,
)

DEFAULT_OUTPUT_DIR = Path("data/outputs")


def compare_simulations(output_dir: str | Path = DEFAULT_OUTPUT_DIR) -> list[str]:
    """
    Compara todas as simulações de impacto já geradas na pasta de saída
    (arquivos impact_simulation_*.json) e exporta tabela, resumo e gráfico.
    """
    output_path = Path(output_dir)
    comparison = calculate_simulation_comparison(output_path)

    export_simulation_comparison_table(
        comparison,
        output_path / "simulation_comparison.csv",
    )
    export_simulation_comparison_summary(
        comparison,
        output_path / "simulation_comparison_summary.json",
    )
    export_simulation_comparison_chart(
        comparison,
        output_path / "simulation_comparison.png",
    )

    insights = build_simulation_insights(comparison)
    print("\n[FlowRadar] Simulation comparison generated.\n")
    for insight in insights:
        print(f"- {insight}")
    return insights


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="flowradar compare",
        description="Compare the impact simulations already generated.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT_DIR,
        help="Folder with the impact_simulation_*.json files (default: data/outputs)",
    )
    args = parser.parse_args(argv)
    compare_simulations(args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
