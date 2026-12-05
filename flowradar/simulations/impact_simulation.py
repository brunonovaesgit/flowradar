from __future__ import annotations

import json
from pathlib import Path

import networkx as nx


# ==========================================================
# SIMULAÇÃO DE IMPACTO
# ==========================================================
#
# Este módulo mede o que acontece com a estrutura da rede
# quando uma squad é removida.
#
# A ideia aqui não é sugerir remoção literal de time, mas
# estimar criticidade estrutural.
# ==========================================================


def measure_graph_structure(dependency_graph: nx.DiGraph) -> dict:
    """
    Mede propriedades estruturais básicas da rede direcionada.
    """
    return {
        "number_of_nodes": dependency_graph.number_of_nodes(),
        "number_of_edges": dependency_graph.number_of_edges(),
        "density": nx.density(dependency_graph),
        "number_of_weakly_connected_components": nx.number_weakly_connected_components(
            dependency_graph
        ),
    }


def measure_global_connectivity_metrics(dependency_graph: nx.DiGraph) -> dict:
    """
    Mede propriedades globais adicionais da rede, convertendo para
    grafo não direcionado para avaliar conectividade estrutural.
    """
    undirected_graph = dependency_graph.to_undirected()

    if undirected_graph.number_of_nodes() == 0:
        return {
            "number_of_connected_components": 0,
            "largest_connected_component_size": 0,
            "average_betweenness_centrality": 0.0,
        }

    connected_components = list(nx.connected_components(undirected_graph))
    largest_connected_component_size = len(max(connected_components, key=len))

    betweenness = nx.betweenness_centrality(undirected_graph)
    average_betweenness = (
        sum(betweenness.values()) / len(betweenness)
        if betweenness
        else 0.0
    )

    return {
        "number_of_connected_components": nx.number_connected_components(
            undirected_graph
        ),
        "largest_connected_component_size": largest_connected_component_size,
        "average_betweenness_centrality": average_betweenness,
    }


def find_affected_squads(
    dependency_graph: nx.DiGraph,
    squad: str,
) -> dict[str, list[str]]:
    """
    Encontra quem é afetado se uma squad parar.

    Com A -> B significando "A depende de B":
    - diretamente afetadas: squads com aresta apontando para a squad
    - indiretamente afetadas: squads que dependem dela por uma cadeia
      (A depende de B, que depende da squad)
    """
    if squad not in dependency_graph:
        return {"direct": [], "indirect": []}

    direct = set(dependency_graph.predecessors(squad))
    all_dependents = nx.ancestors(dependency_graph, squad)
    direct.discard(squad)
    all_dependents.discard(squad)

    return {
        "direct": sorted(direct),
        "indirect": sorted(all_dependents - direct),
    }


def calculate_impact_score(
    dependency_graph: nx.DiGraph,
    squad: str,
) -> float:
    """
    Impacto sistêmico da parada de uma squad, entre 0 e 1.

    Fórmula:
        impact_score = squads afetadas (direta ou indiretamente) / (N - 1)

    Leitura: 0.4 significa que 40% das outras squads têm trabalho que
    depende, em algum ponto da cadeia, desta squad.
    """
    total_other_squads = dependency_graph.number_of_nodes() - 1

    if squad not in dependency_graph or total_other_squads <= 0:
        return 0.0

    affected = find_affected_squads(dependency_graph, squad)
    affected_count = len(affected["direct"]) + len(affected["indirect"])

    return round(affected_count / total_other_squads, 4)


def simulate_squad_removal_impact(
    dependency_graph: nx.DiGraph,
    squad_to_remove: str,
) -> dict:
    """
    Simula o impacto estrutural da parada de uma squad.

    A ideia não é sugerir remoção literal de time, e sim responder:
    "se esta squad atrasar ou parar, quem mais sente?".
    """
    original_graph = dependency_graph.copy()
    simulated_graph = dependency_graph.copy()

    original_metrics = measure_graph_structure(original_graph)
    original_connectivity_metrics = measure_global_connectivity_metrics(
        original_graph
    )

    affected = find_affected_squads(original_graph, squad_to_remove)
    impact_score = calculate_impact_score(original_graph, squad_to_remove)

    blocked_item_dependencies = 0
    if original_graph.has_node(squad_to_remove):
        blocked_item_dependencies = int(
            original_graph.in_degree(squad_to_remove, weight="weight")
        )
        simulated_graph.remove_node(squad_to_remove)

    simulated_metrics = measure_graph_structure(simulated_graph)
    simulated_connectivity_metrics = measure_global_connectivity_metrics(
        simulated_graph
    )

    affected_nodes = affected["direct"] + affected["indirect"]

    impact = {
        "removed_squad": squad_to_remove,
        "impact_score": impact_score,
        "directly_affected_squads": affected["direct"],
        "indirectly_affected_squads": affected["indirect"],
        "affected_nodes_count": len(affected_nodes),
        "remaining_nodes_count": simulated_metrics["number_of_nodes"],
        "blocked_item_dependencies": blocked_item_dependencies,
        "original_metrics": original_metrics,
        "original_connectivity_metrics": original_connectivity_metrics,
        "simulated_metrics": simulated_metrics,
        "simulated_connectivity_metrics": simulated_connectivity_metrics,
        "delta": {
            "nodes": simulated_metrics["number_of_nodes"]
            - original_metrics["number_of_nodes"],
            "edges": simulated_metrics["number_of_edges"]
            - original_metrics["number_of_edges"],
            "density": simulated_metrics["density"]
            - original_metrics["density"],
            "weakly_connected_components": (
                simulated_metrics["number_of_weakly_connected_components"]
                - original_metrics["number_of_weakly_connected_components"]
            ),
            "connected_components": (
                simulated_connectivity_metrics["number_of_connected_components"]
                - original_connectivity_metrics["number_of_connected_components"]
            ),
            "largest_connected_component_size": (
                simulated_connectivity_metrics["largest_connected_component_size"]
                - original_connectivity_metrics["largest_connected_component_size"]
            ),
            "average_betweenness_centrality": (
                simulated_connectivity_metrics["average_betweenness_centrality"]
                - original_connectivity_metrics["average_betweenness_centrality"]
            ),
        },
    }

    return impact


def export_simulation_result(
    simulation_result: dict,
    output_file: str | Path,
) -> Path:
    """
    Exporta o resultado da simulação para JSON.
    """
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(simulation_result, file, ensure_ascii=False, indent=2)

    return output_path