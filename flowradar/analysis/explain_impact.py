from __future__ import annotations

import json
from pathlib import Path

import networkx as nx

from flowradar.metrics.network_centrality import calculate_betweenness_centrality
from flowradar.simulations.impact_simulation import find_affected_squads


# ==========================================================
# EXPLAIN IMPACT
# ==========================================================
#
# Explica, em linguagem direta, por que uma squad é
# estruturalmente crítica.
#
# Convenção: A -> B significa "A depende de B".
# - direct_dependents: squads que dependem desta
# - direct_dependencies: squads das quais esta depende
# - cascade_impact: squads que dependem desta por uma cadeia
#   (não diretamente)
# ==========================================================


def build_impact_summary(
    squad: str,
    direct_dependents: list[str],
    direct_dependencies: list[str],
    cascade_impact: list[str],
    received_item_dependencies: int,
    betweenness_score: float,
) -> str:
    return (
        f"{len(direct_dependents)} squad(s) depend directly on {squad} "
        f"({received_item_dependencies} item-level dependencies), and "
        f"{len(cascade_impact)} more depend on it through a chain. "
        f"{squad} depends on {len(direct_dependencies)} squad(s). "
        f"Its betweenness centrality is {betweenness_score:.4f}, which shows "
        f"how often it sits on the path between other squads."
    )


def explain_squad_impact(
    dependency_graph: nx.DiGraph,
    squad: str,
) -> dict:
    """
    Explica por que uma squad é estruturalmente crítica.
    """
    if squad not in dependency_graph:
        return {
            "squad": squad,
            "error": "Squad not found in graph.",
        }

    direct_dependents = sorted(dependency_graph.predecessors(squad))
    direct_dependencies = sorted(dependency_graph.successors(squad))

    betweenness_table = calculate_betweenness_centrality(dependency_graph)
    betweenness_row = betweenness_table[betweenness_table["squad"] == squad]
    betweenness_score = (
        float(betweenness_row["betweenness_centrality"].iloc[0])
        if not betweenness_row.empty
        else 0.0
    )

    cascade_impact = find_affected_squads(dependency_graph, squad)["indirect"]
    received_item_dependencies = int(
        dependency_graph.in_degree(squad, weight="weight")
    )

    return {
        "squad": squad,
        "direct_dependents": direct_dependents,
        "direct_dependencies": direct_dependencies,
        "in_degree": int(dependency_graph.in_degree(squad)),
        "out_degree": int(dependency_graph.out_degree(squad)),
        "received_item_dependencies": received_item_dependencies,
        "generated_item_dependencies": int(
            dependency_graph.out_degree(squad, weight="weight")
        ),
        "betweenness_centrality": round(betweenness_score, 4),
        "cascade_impact": cascade_impact,
        "summary": build_impact_summary(
            squad=squad,
            direct_dependents=direct_dependents,
            direct_dependencies=direct_dependencies,
            cascade_impact=cascade_impact,
            received_item_dependencies=received_item_dependencies,
            betweenness_score=betweenness_score,
        ),
    }


def export_impact_explanation(
    explanation: dict,
    output_file: str | Path,
) -> Path:
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(explanation, file, ensure_ascii=False, indent=2)

    return output_path
