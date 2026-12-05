from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
import pandas as pd
import pytest

from flowradar.analysis.explain_impact import explain_squad_impact
from flowradar.graph_builder.prepare_dependency_network import build_dependency_graph
from flowradar.metrics.network_centrality import build_structural_metrics_table
from flowradar.metrics.system_metrics import (
    build_system_summary,
    classify_coordination_cost,
    classify_flow_fragility,
    compute_coordination_cost_index,
    compute_effective_critical_squads,
    compute_external_dependency_ratio,
    compute_flow_fragility_index,
    compute_top_dependency_share,
)
from flowradar.simulations.impact_simulation import (
    calculate_impact_score,
    find_affected_squads,
    simulate_squad_removal_impact,
)
from flowradar.simulations.simulation_comparator import (
    calculate_simulation_comparison,
)


# ==========================================================
# TESTES DA REDE PONDERADA, ÍNDICES SISTÊMICOS E SIMULAÇÃO
# ==========================================================
#
# Convenção: A -> B significa "A depende de B".
# ==========================================================


def relationships(*pairs: tuple[str, str, int]) -> pd.DataFrame:
    """
    Gera a tabela squad -> squad repetindo cada par `count` vezes,
    como se fossem `count` dependências entre itens.
    """
    rows = []
    for source, target, count in pairs:
        for index in range(count):
            rows.append(
                {
                    "source_item": f"{source}-{target}-{index}",
                    "target_item": f"{target}-{index}",
                    "source_squad": source,
                    "target_squad": target,
                }
            )
    return pd.DataFrame(rows)


# ----------------------------------------------------------
# Construção do grafo
# ----------------------------------------------------------


def test_internal_dependencies_do_not_become_edges() -> None:
    graph = build_dependency_graph(
        relationships(("A", "A", 5), ("A", "B", 2))
    )

    assert not graph.has_edge("A", "A")
    assert graph.number_of_edges() == 1
    assert graph.nodes["A"]["internal_dependencies"] == 5
    assert graph["A"]["B"]["weight"] == 2
    assert graph["A"]["B"]["distance"] == pytest.approx(0.5)


def test_squads_without_external_dependencies_are_kept_as_nodes() -> None:
    graph = build_dependency_graph(
        relationships(("A", "B", 1)),
        squads=["A", "B", "C"],
    )

    assert set(graph.nodes()) == {"A", "B", "C"}
    assert graph.degree("C") == 0


# ----------------------------------------------------------
# Criticidade ponderada
# ----------------------------------------------------------


def test_criticality_uses_item_volume_not_only_squad_count() -> None:
    """
    Plataforma e Identidade recebem dependências das mesmas 3 squads,
    mas Plataforma recebe 10 vezes mais itens. Ela precisa liderar.
    """
    graph = build_dependency_graph(
        relationships(
            ("A", "Plataforma", 20),
            ("B", "Plataforma", 20),
            ("C", "Plataforma", 20),
            ("A", "Identidade", 2),
            ("B", "Identidade", 2),
            ("C", "Identidade", 2),
        )
    )

    table = build_structural_metrics_table(graph).set_index("squad")

    assert table.loc["Plataforma", "dependencies_received_weighted"] == 60
    assert table.loc["Identidade", "dependencies_received_weighted"] == 6
    assert (
        table.loc["Plataforma", "structural_criticality_score"]
        > table.loc["Identidade", "structural_criticality_score"]
    )
    assert table.index[0] == "Plataforma"


def test_normalization_preserves_proportion() -> None:
    graph = build_dependency_graph(
        relationships(("A", "X", 4), ("A", "Y", 2))
    )

    table = build_structural_metrics_table(graph).set_index("squad")

    assert table.loc["X", "in_degree_normalized"] == pytest.approx(1.0)
    assert table.loc["Y", "in_degree_normalized"] == pytest.approx(0.5)


# ----------------------------------------------------------
# Índices sistêmicos
# ----------------------------------------------------------


def test_ffi_is_one_when_everything_lands_on_one_squad() -> None:
    graph = build_dependency_graph(
        relationships(("A", "Hub", 3), ("B", "Hub", 3), ("C", "Hub", 3))
    )

    assert compute_flow_fragility_index(graph) == pytest.approx(1.0)
    assert compute_effective_critical_squads(graph) == pytest.approx(1.0)
    assert classify_flow_fragility(1.0) == "high"


def test_ffi_is_zero_when_dependencies_are_evenly_spread() -> None:
    graph = build_dependency_graph(
        relationships(("A", "B", 2), ("B", "C", 2), ("C", "D", 2), ("D", "A", 2))
    )

    assert compute_flow_fragility_index(graph) == pytest.approx(0.0)
    assert compute_effective_critical_squads(graph) == pytest.approx(4.0)
    assert classify_flow_fragility(0.0) == "low"


def test_ffi_ignores_internal_dependencies() -> None:
    graph = build_dependency_graph(
        relationships(("A", "B", 1), ("B", "A", 1), ("A", "A", 50))
    )

    assert compute_flow_fragility_index(graph) == pytest.approx(0.0)


def test_top_dependency_share() -> None:
    graph = build_dependency_graph(
        relationships(("A", "Hub", 8), ("Hub", "B", 2)),
        squads=["A", "B", "C", "D", "Hub"],
    )

    # 5 squads, top 20% = 1 squad (Hub) recebe 8 de 10 dependências
    assert compute_top_dependency_share(graph) == pytest.approx(0.8)


def test_cci_counts_squad_pairs_per_squad_and_skips_internal() -> None:
    graph = build_dependency_graph(
        relationships(
            ("A", "B", 10),
            ("A", "C", 1),
            ("B", "C", 1),
            ("C", "C", 7),
        )
    )

    assert compute_coordination_cost_index(graph) == pytest.approx(1.0)
    assert classify_coordination_cost(1.0) == "low"
    assert classify_coordination_cost(2.0) == "moderate"
    assert classify_coordination_cost(4.0) == "high"


def test_external_dependency_ratio() -> None:
    graph = build_dependency_graph(
        relationships(("A", "B", 3), ("A", "A", 1))
    )

    assert compute_external_dependency_ratio(graph) == pytest.approx(0.75)


def test_system_summary_on_empty_graph() -> None:
    summary = build_system_summary(nx.DiGraph(), pd.DataFrame())

    assert summary["total_squads"] == 0
    assert summary["flow_fragility_index"] == 0.0
    assert summary["coordination_cost_index"] == 0.0
    assert summary["top_bottleneck"] is None


# ----------------------------------------------------------
# Simulação de impacto
# ----------------------------------------------------------


def chain_graph() -> nx.DiGraph:
    """
    Mobile -> Checkout -> Pagamentos -> Plataforma
    Dados  -> Plataforma
    Marketing (isolada)
    """
    return build_dependency_graph(
        relationships(
            ("Mobile", "Checkout", 1),
            ("Checkout", "Pagamentos", 3),
            ("Pagamentos", "Plataforma", 2),
            ("Dados", "Plataforma", 4),
        ),
        squads=["Marketing"],
    )


def test_find_affected_squads_follows_dependency_chain() -> None:
    affected = find_affected_squads(chain_graph(), "Pagamentos")

    assert affected["direct"] == ["Checkout"]
    assert affected["indirect"] == ["Mobile"]


def test_impact_score_differentiates_squads() -> None:
    graph = chain_graph()  # 6 squads, N - 1 = 5

    assert calculate_impact_score(graph, "Plataforma") == pytest.approx(4 / 5)
    assert calculate_impact_score(graph, "Pagamentos") == pytest.approx(2 / 5)
    assert calculate_impact_score(graph, "Mobile") == pytest.approx(0.0)
    assert calculate_impact_score(graph, "Marketing") == pytest.approx(0.0)
    assert calculate_impact_score(graph, "Inexistente") == pytest.approx(0.0)


def test_simulation_reports_blocked_items_and_affected_squads() -> None:
    result = simulate_squad_removal_impact(chain_graph(), "Plataforma")

    assert result["blocked_item_dependencies"] == 6
    assert result["directly_affected_squads"] == ["Dados", "Pagamentos"]
    assert result["indirectly_affected_squads"] == ["Checkout", "Mobile"]
    assert result["affected_nodes_count"] == 4
    assert result["remaining_nodes_count"] == 5


def test_comparator_breaks_ties_by_blocked_items(tmp_path: Path) -> None:
    for squad, score, blocked in [("A", 0.5, 2), ("B", 0.5, 9), ("C", 0.9, 1)]:
        payload = {
            "removed_squad": squad,
            "impact_score": score,
            "blocked_item_dependencies": blocked,
        }
        (tmp_path / f"impact_simulation_{squad}.json").write_text(
            json.dumps(payload), encoding="utf-8"
        )

    comparison = calculate_simulation_comparison(tmp_path)

    assert comparison["removed_squad"].tolist() == ["C", "B", "A"]


# ----------------------------------------------------------
# Explain impact
# ----------------------------------------------------------


def test_explain_impact_uses_dependency_direction() -> None:
    explanation = explain_squad_impact(chain_graph(), "Pagamentos")

    assert explanation["direct_dependents"] == ["Checkout"]
    assert explanation["direct_dependencies"] == ["Plataforma"]
    assert explanation["cascade_impact"] == ["Mobile"]
    assert explanation["received_item_dependencies"] == 3
    assert explanation["betweenness_centrality"] > 0


def test_explain_impact_unknown_squad() -> None:
    explanation = explain_squad_impact(chain_graph(), "Nenhuma")

    assert "error" in explanation
