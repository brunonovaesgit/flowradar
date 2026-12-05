from __future__ import annotations

import networkx as nx
import pandas as pd
import matplotlib.pyplot as plt


# ==========================================================
# CONSTRUÇÃO DA REDE DE DEPENDÊNCIAS
# ==========================================================
#
# Convenção adotada:
# Se Squad A -> Squad B
# significa:
# Squad A depende de Squad B
# ==========================================================


def build_squad_relationships_table(
    work_items: pd.DataFrame,
    relationships: pd.DataFrame,
) -> pd.DataFrame:
    """
    Constrói uma tabela de dependências entre squads a partir de:
    - work items
    - relationships entre itens

    Entrada esperada:
    work_items:
    - item_id
    - team

    relationships:
    - source_item
    - target_item

    Returns
    -------
    pd.DataFrame
        Tabela com:
        - source_item
        - target_item
        - source_squad
        - target_squad
    """
    source_side = relationships.merge(
        work_items[["item_id", "team"]],
        left_on="source_item",
        right_on="item_id",
        how="left",
    ).rename(columns={"team": "source_squad"})

    full_table = source_side.merge(
        work_items[["item_id", "team"]],
        left_on="target_item",
        right_on="item_id",
        how="left",
        suffixes=("_source", "_target"),
    ).rename(columns={"team": "target_squad"})

    result = full_table[
        ["source_item", "target_item", "source_squad", "target_squad"]
    ].copy()

    result = result.dropna(subset=["source_squad", "target_squad"])

    return result


def split_internal_and_external_relationships(
    squad_relationships_table: pd.DataFrame,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Separa dependências internas (item de uma squad ligado a outro item
    da mesma squad) das externas (entre squads diferentes).

    Dependência interna não exige coordenação entre times, então não
    entra nas métricas de rede. Ela é preservada como atributo do nó.
    """
    is_internal = (
        squad_relationships_table["source_squad"]
        == squad_relationships_table["target_squad"]
    )
    return (
        squad_relationships_table[is_internal].copy(),
        squad_relationships_table[~is_internal].copy(),
    )


def build_dependency_graph(
    squad_relationships_table: pd.DataFrame,
    squads: list[str] | None = None,
) -> nx.DiGraph:
    """
    Constrói um grafo direcionado entre squads.

    Regras:
    - A -> B significa "A depende de B"
    - weight = quantidade de relações entre itens que geram a aresta
    - distance = 1 / weight, usado em métricas de caminho
      (mais dependências = squads "mais próximas" no fluxo)
    - dependências internas (A -> A) não viram aresta; ficam no
      atributo internal_dependencies do nó
    - squads informadas em `squads` entram como nós mesmo sem
      dependências externas, para que N reflita a organização real

    Parameters
    ----------
    squad_relationships_table : pd.DataFrame
        Tabela contendo:
        - source_squad
        - target_squad
    squads : list[str] | None
        Lista opcional de todas as squads da organização.

    Returns
    -------
    nx.DiGraph
        Grafo direcionado de dependências.
    """
    dependency_graph = nx.DiGraph()

    if squads:
        dependency_graph.add_nodes_from(sorted(set(squads)))

    internal, external = split_internal_and_external_relationships(
        squad_relationships_table
    )

    grouped = (
        external
        .groupby(["source_squad", "target_squad"])
        .size()
        .reset_index(name="weight")
    )

    for _, row in grouped.iterrows():
        weight = int(row["weight"])

        dependency_graph.add_edge(
            row["source_squad"],
            row["target_squad"],
            weight=weight,
            distance=1.0 / weight,
        )

    internal_counts = internal.groupby("source_squad").size().to_dict()

    for node in dependency_graph.nodes():
        dependency_graph.nodes[node]["internal_dependencies"] = int(
            internal_counts.get(node, 0)
        )

    for squad, count in internal_counts.items():
        if squad not in dependency_graph:
            dependency_graph.add_node(squad, internal_dependencies=int(count))

    return dependency_graph


def _build_node_size_map(
    dependency_graph: nx.DiGraph,
    structural_metrics_table: pd.DataFrame | None = None,
) -> dict[str, float]:
    """
    Cria mapa de tamanho dos nós.

    Prioridade:
    1. structural_criticality_score, se disponível
    2. fallback para degree centrality simples
    """
    node_size_map: dict[str, float] = {}

    if (
        structural_metrics_table is not None
        and not structural_metrics_table.empty
        and "squad" in structural_metrics_table.columns
        and "structural_criticality_score" in structural_metrics_table.columns
    ):
        metrics_indexed = structural_metrics_table.set_index("squad")

        for node in dependency_graph.nodes():
            if node in metrics_indexed.index:
                score = float(
                    metrics_indexed.loc[node, "structural_criticality_score"]
                )
            else:
                score = 0.0

            node_size_map[node] = 1800 + (score * 4200)

        return node_size_map

    degree_map = dict(dependency_graph.degree())

    if not degree_map:
        return node_size_map

    max_degree = max(degree_map.values()) or 1

    for node, degree in degree_map.items():
        normalized_degree = degree / max_degree
        node_size_map[node] = 1800 + (normalized_degree * 4200)

    return node_size_map


def _build_node_color_map(
    dependency_graph: nx.DiGraph,
    structural_metrics_table: pd.DataFrame | None = None,
) -> dict[str, str]:
    """
    Define cores dos nós com foco executivo:
    - top 1: vermelho
    - top 2 e top 3: laranja
    - demais: azul
    """
    default_color = "#4C78A8"
    top_1_color = "#D62728"
    top_2_3_color = "#F28E2B"

    color_map = {node: default_color for node in dependency_graph.nodes()}

    if (
        structural_metrics_table is None
        or structural_metrics_table.empty
        or "squad" not in structural_metrics_table.columns
        or "structural_criticality_score" not in structural_metrics_table.columns
    ):
        return color_map

    ranking = structural_metrics_table.sort_values(
        by="structural_criticality_score",
        ascending=False,
    )["squad"].tolist()

    if len(ranking) >= 1:
        color_map[ranking[0]] = top_1_color

    for squad in ranking[1:3]:
        color_map[squad] = top_2_3_color

    return color_map


def _filter_graph_for_executive_view(
    dependency_graph: nx.DiGraph,
    structural_metrics_table: pd.DataFrame | None = None,
    min_edge_weight: int = 2,
    keep_top_n_squads: int = 5,
) -> nx.DiGraph:
    """
    Cria uma visão executiva do grafo:
    - remove self-loops
    - mantém arestas com peso >= min_edge_weight
    - preserva conexões das squads mais críticas, mesmo se a aresta for menor
    """
    graph_for_plot = dependency_graph.copy()

    self_loops = list(nx.selfloop_edges(graph_for_plot))
    graph_for_plot.remove_edges_from(self_loops)

    top_squads: set[str] = set()

    if (
        structural_metrics_table is not None
        and not structural_metrics_table.empty
        and "squad" in structural_metrics_table.columns
        and "structural_criticality_score" in structural_metrics_table.columns
    ):
        top_squads = set(
            structural_metrics_table.sort_values(
                by="structural_criticality_score",
                ascending=False,
            )["squad"].head(keep_top_n_squads).tolist()
        )

    filtered_graph = nx.DiGraph()
    filtered_graph.add_nodes_from(graph_for_plot.nodes(data=True))

    for source, target, data in graph_for_plot.edges(data=True):
        weight = int(data.get("weight", 1))

        should_keep = (
            weight >= min_edge_weight
            or source in top_squads
            or target in top_squads
        )

        if should_keep:
            filtered_graph.add_edge(source, target, **data)

    isolated_nodes = list(nx.isolates(filtered_graph))
    filtered_graph.remove_nodes_from(isolated_nodes)

    return filtered_graph


def export_dependency_graph_visual(
    dependency_graph: nx.DiGraph,
    output_file: str,
    structural_metrics_table: pd.DataFrame | None = None,
) -> None:
    """
    Gera visual executivo do grafo de dependências entre squads.

    Melhorias visuais:
    - tamanho dos nós pela criticidade estrutural
    - destaque automático do top 3
    - remoção de self-loops da visualização principal
    - filtro de arestas para reduzir ruído
    - layout mais legível
    """
    executive_graph = _filter_graph_for_executive_view(
        dependency_graph=dependency_graph,
        structural_metrics_table=structural_metrics_table,
        min_edge_weight=2,
        keep_top_n_squads=5,
    )

    plt.figure(figsize=(14, 10))

    if len(executive_graph.nodes()) == 0:
        plt.title("Squad Dependency Graph - Executive View")
        plt.axis("off")
        plt.tight_layout()
        plt.savefig(output_file, dpi=150)
        plt.close()
        return

    pos = nx.kamada_kawai_layout(executive_graph)

    edge_weights = [
        executive_graph[u][v].get("weight", 1)
        for u, v in executive_graph.edges()
    ]

    max_weight = max(edge_weights) if edge_weights else 1
    edge_widths = [
        1.4 + (weight / max_weight) * 5.5
        for weight in edge_weights
    ]

    node_size_map = _build_node_size_map(
        dependency_graph=executive_graph,
        structural_metrics_table=structural_metrics_table,
    )
    node_sizes = [
        node_size_map.get(node, 1800)
        for node in executive_graph.nodes()
    ]

    node_color_map = _build_node_color_map(
        dependency_graph=executive_graph,
        structural_metrics_table=structural_metrics_table,
    )
    node_colors = [
        node_color_map.get(node, "#4C78A8")
        for node in executive_graph.nodes()
    ]

    nx.draw_networkx_nodes(
        executive_graph,
        pos,
        node_size=node_sizes,
        node_color=node_colors,
        alpha=0.95,
        edgecolors="white",
        linewidths=1.5,
    )

    nx.draw_networkx_edges(
        executive_graph,
        pos,
        width=edge_widths,
        arrows=True,
        arrowstyle="->",
        arrowsize=22,
        alpha=0.55,
        edge_color="#2F2F2F",
        connectionstyle="arc3,rad=0.08",
        min_source_margin=15,
        min_target_margin=15,
    )

    nx.draw_networkx_labels(
        executive_graph,
        pos,
        font_size=10,
        font_weight="bold",
    )

    plt.title("Squad Dependency Graph - Executive View")
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(output_file, dpi=150)
    plt.close()


def export_impact_graph_visual(
    dependency_graph: nx.DiGraph,
    removed_squad: str,
    output_file: str,
    structural_metrics_table: pd.DataFrame | None = None,
) -> None:
    """
    Gera visual executivo do impacto da remoção de uma squad.

    Classificação de impacto (A -> B significa "A depende de B"):
    - alto impacto: depende diretamente da squad removida
    - médio impacto: depende dela por uma cadeia
    - baixo / sem impacto: não depende dela

    Cores:
    - vermelho: squad removida (legenda)
    - laranja: alto impacto
    - cinza: médio impacto
    - azul: baixo / sem impacto
    """

    if removed_squad not in dependency_graph.nodes():
        return

    original_graph = dependency_graph.copy()

    # grafo após remoção
    graph_after_removal = original_graph.copy()
    graph_after_removal.remove_node(removed_squad)

    # visão executiva
    graph_after_removal = _filter_graph_for_executive_view(
        dependency_graph=graph_after_removal,
        structural_metrics_table=structural_metrics_table,
        min_edge_weight=2,
        keep_top_n_squads=5,
    )

    if len(graph_after_removal.nodes()) == 0:
        plt.figure(figsize=(14, 10))
        plt.title(f"Impact Simulation - Removing {removed_squad}")
        plt.axis("off")
        plt.tight_layout()
        plt.savefig(output_file, dpi=150)
        plt.close()
        return

    # quem depende da squad removida (direta ou indiretamente)
    direct_dependents = set(original_graph.predecessors(removed_squad))
    all_dependents = nx.ancestors(original_graph, removed_squad)
    high_impact_nodes = direct_dependents
    medium_impact_nodes = all_dependents - direct_dependents

    plt.figure(figsize=(14, 10))

    pos = nx.kamada_kawai_layout(graph_after_removal)

    node_size_map = _build_node_size_map(
        dependency_graph=graph_after_removal,
        structural_metrics_table=structural_metrics_table,
    )

    node_sizes = []
    node_colors = []

    for node in graph_after_removal.nodes():
        node_sizes.append(node_size_map.get(node, 1800))

        if node in high_impact_nodes:
            node_colors.append("#F28E2B")  # alto impacto
        elif node in medium_impact_nodes:
            node_colors.append("#A0A0A0")  # médio impacto
        else:
            node_colors.append("#4C78A8")  # baixo / sem impacto

    edge_weights = [
        graph_after_removal[u][v].get("weight", 1)
        for u, v in graph_after_removal.edges()
    ]

    max_weight = max(edge_weights) if edge_weights else 1
    edge_widths = [
        1.2 + (weight / max_weight) * 5.0
        for weight in edge_weights
    ]

    nx.draw_networkx_nodes(
        graph_after_removal,
        pos,
        node_size=node_sizes,
        node_color=node_colors,
        alpha=0.95,
        edgecolors="white",
        linewidths=1.5,
    )

    nx.draw_networkx_edges(
        graph_after_removal,
        pos,
        width=edge_widths,
        arrows=True,
        arrowstyle="->",
        arrowsize=20,
        alpha=0.45,
        edge_color="#666666",
        connectionstyle="arc3,rad=0.08",
    )

    nx.draw_networkx_labels(
        graph_after_removal,
        pos,
        font_size=10,
        font_weight="bold",
    )

    # legenda visual
    plt.scatter([], [], color="red", label=f"Removed: {removed_squad}")
    plt.scatter([], [], color="#F28E2B", label="Depends directly")
    plt.scatter([], [], color="#A0A0A0", label="Depends through a chain")
    plt.scatter([], [], color="#4C78A8", label="Not affected")

    plt.title(f"Impact Simulation - Removing {removed_squad}")
    plt.legend()
    plt.axis("off")
    plt.tight_layout()
    plt.savefig(output_file, dpi=150)
    plt.close()