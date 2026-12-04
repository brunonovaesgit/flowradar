from __future__ import annotations

from pathlib import Path
from typing import Optional

import networkx as nx
import pandas as pd


# ==========================================================
# MÓDULO: NETWORK CENTRALITY
# ==========================================================
#
# Este módulo reúne as métricas estruturais centrais do
# FlowRadar.
#
# Aqui calculamos:
# - in-degree / out-degree
# - betweenness centrality
# - pagerank
# - structural_criticality_score
# - system_impact_score (nome conceitual oficial)
# - dependency_load_score
#
# A intenção é manter o código simples de ler, fácil de
# evoluir e sem quebrar compatibilidade com os artefatos
# já gerados pelo projeto.
# ==========================================================


def calculate_in_out_degree(dependency_graph: nx.DiGraph) -> pd.DataFrame:
    """
    Calcula dependências recebidas e geradas por cada squad.

    Saída:
    - dependencies_received_in_degree: quantas squads dependem desta
    - dependencies_generated_out_degree: de quantas squads esta depende
    - dependencies_received_weighted: quantos itens de outras squads
      dependem de itens desta squad (soma dos pesos de entrada)
    - dependencies_generated_weighted: quantos itens desta squad
      dependem de itens de outras squads (soma dos pesos de saída)
    - internal_dependencies: dependências entre itens da própria squad
    """
    rows: list[dict] = []

    for squad_name in dependency_graph.nodes():
        rows.append(
            {
                "squad": squad_name,
                "dependencies_received_in_degree": dependency_graph.in_degree(
                    squad_name
                ),
                "dependencies_generated_out_degree": dependency_graph.out_degree(
                    squad_name
                ),
                "dependencies_received_weighted": dependency_graph.in_degree(
                    squad_name, weight="weight"
                ),
                "dependencies_generated_weighted": dependency_graph.out_degree(
                    squad_name, weight="weight"
                ),
                "internal_dependencies": dependency_graph.nodes[squad_name].get(
                    "internal_dependencies", 0
                ),
            }
        )

    return pd.DataFrame(
        rows,
        columns=[
            "squad",
            "dependencies_received_in_degree",
            "dependencies_generated_out_degree",
            "dependencies_received_weighted",
            "dependencies_generated_weighted",
            "internal_dependencies",
        ],
    )


def _has_distance_attribute(dependency_graph: nx.DiGraph) -> bool:
    return any(
        "distance" in data for _, _, data in dependency_graph.edges(data=True)
    )


def calculate_betweenness_centrality(
    dependency_graph: nx.DiGraph,
) -> pd.DataFrame:
    """
    Calcula betweenness centrality para cada squad.

    Essa métrica ajuda a identificar squads que funcionam
    como ponte no fluxo entre outras partes da rede.

    Quando as arestas têm o atributo distance (1 / weight), ele é usado:
    caminhos com mais dependências entre itens contam como mais curtos,
    porque são os caminhos por onde mais trabalho de fato passa.
    """
    weight_attribute = (
        "distance" if _has_distance_attribute(dependency_graph) else None
    )

    betweenness_by_squad = nx.betweenness_centrality(
        dependency_graph,
        normalized=True,
        weight=weight_attribute,
    )

    return pd.DataFrame(
        [
            {
                "squad": squad_name,
                "betweenness_centrality": centrality_value,
            }
            for squad_name, centrality_value in betweenness_by_squad.items()
        ],
        columns=["squad", "betweenness_centrality"],
    )


def calculate_pagerank(dependency_graph: nx.DiGraph) -> pd.DataFrame:
    """
    Calcula PageRank ponderado para cada squad.

    Com A -> B significando "A depende de B", o PageRank se acumula
    nas squads das quais muita gente depende, direta ou indiretamente.
    """
    if dependency_graph.number_of_nodes() == 0:
        return pd.DataFrame(columns=["squad", "pagerank"])

    pagerank_by_squad = nx.pagerank(dependency_graph, weight="weight")

    return pd.DataFrame(
        [
            {
                "squad": squad_name,
                "pagerank": pagerank_value,
            }
            for squad_name, pagerank_value in pagerank_by_squad.items()
        ],
        columns=["squad", "pagerank"],
    )


def _normalize_series(values: pd.Series) -> pd.Series:
    """
    Normaliza uma série dividindo pelo máximo (faixa 0 a 1).

    Diferente do min-max, preserva a proporção entre as squads:
    uma squad com metade das dependências da maior fica com 0.5,
    e a menor não é forçada a zero.

    Quando o máximo é zero, retorna zeros.
    """
    maximum_value = values.max() if len(values) else 0

    if not maximum_value or maximum_value <= 0:
        return pd.Series([0.0] * len(values), index=values.index)

    return values.astype(float) / float(maximum_value)


def calculate_structural_criticality_score(
    centrality_table: pd.DataFrame,
    in_degree_weight: float = 0.40,
    betweenness_weight: float = 0.35,
    pagerank_weight: float = 0.25,
) -> pd.DataFrame:
    """
    Calcula um score composto de criticidade estrutural.

    Fórmula-base:
        structural_criticality_score =
            0.40 * dependências recebidas ponderadas (normalizado) +
            0.35 * betweenness ponderado (normalizado) +
            0.25 * pagerank ponderado (normalizado)

    Cada termo é normalizado pelo máximo da organização, então o
    score é relativo: 1.0 seria a squad que lidera os três critérios.

    Observação:
    Esse score também representa, conceitualmente, o
    System Impact Score (SIS) do FlowRadar.
    """
    required_columns = {
        "dependencies_received_in_degree",
        "betweenness_centrality",
        "pagerank",
    }

    missing_columns = required_columns - set(centrality_table.columns)
    if missing_columns:
        missing_str = ", ".join(sorted(missing_columns))
        raise ValueError(
            f"Centrality table is missing required columns: {missing_str}"
        )

    result = centrality_table.copy()

    received_column = (
        "dependencies_received_weighted"
        if "dependencies_received_weighted" in result.columns
        else "dependencies_received_in_degree"
    )

    result["in_degree_normalized"] = _normalize_series(result[received_column])
    result["betweenness_normalized"] = _normalize_series(
        result["betweenness_centrality"]
    )
    result["pagerank_normalized"] = _normalize_series(result["pagerank"])

    result["structural_criticality_score"] = (
        in_degree_weight * result["in_degree_normalized"]
        + betweenness_weight * result["betweenness_normalized"]
        + pagerank_weight * result["pagerank_normalized"]
    )

    # Nome conceitual oficial do FlowRadar.
    # Mantemos também o nome antigo para não quebrar compatibilidade.
    result["system_impact_score"] = result["structural_criticality_score"]

    return result


def calculate_dependency_load_score(
    centrality_table: pd.DataFrame,
    received_dependencies_weight: float = 0.60,
    generated_dependencies_weight: float = 0.40,
) -> pd.DataFrame:
    """
    Calcula a carga de dependências de cada squad.

    Fórmula:
        dependency_load_score_raw =
            0.60 * dependências recebidas (ponderadas por itens) +
            0.40 * dependências geradas (ponderadas por itens)

    Depois disso, a coluna é normalizada para gerar:
        dependency_load_score

    Ideia da métrica:
    - dependências recebidas tendem a pressionar mais o nó
    - dependências geradas também importam, mas com peso menor
    """
    required_columns = {
        "dependencies_received_in_degree",
        "dependencies_generated_out_degree",
    }

    missing_columns = required_columns - set(centrality_table.columns)
    if missing_columns:
        missing_str = ", ".join(sorted(missing_columns))
        raise ValueError(
            f"Centrality table is missing required columns: {missing_str}"
        )

    result = centrality_table.copy()

    received_column = (
        "dependencies_received_weighted"
        if "dependencies_received_weighted" in result.columns
        else "dependencies_received_in_degree"
    )
    generated_column = (
        "dependencies_generated_weighted"
        if "dependencies_generated_weighted" in result.columns
        else "dependencies_generated_out_degree"
    )

    result["dependency_load_score_raw"] = (
        received_dependencies_weight * result[received_column]
        + generated_dependencies_weight * result[generated_column]
    )

    result["dependency_load_score"] = _normalize_series(
        result["dependency_load_score_raw"]
    )

    return result


def build_structural_metrics_table(
    dependency_graph: nx.DiGraph,
    sort_descending: bool = True,
) -> pd.DataFrame:
    """
    Constrói a tabela consolidada de métricas estruturais.

    Essa tabela é a base analítica principal do FlowRadar
    para leitura de criticidade, impacto e carga relacional.
    """
    degree_table = calculate_in_out_degree(dependency_graph)
    betweenness_table = calculate_betweenness_centrality(dependency_graph)
    pagerank_table = calculate_pagerank(dependency_graph)

    consolidated_table = (
        degree_table.merge(betweenness_table, on="squad", how="left")
        .merge(pagerank_table, on="squad", how="left")
        .fillna(0)
    )

    consolidated_table = calculate_structural_criticality_score(
        consolidated_table
    )

    consolidated_table = calculate_dependency_load_score(
        consolidated_table
    )

    if sort_descending:
        consolidated_table = consolidated_table.sort_values(
            by="structural_criticality_score",
            ascending=False,
        ).reset_index(drop=True)

    return consolidated_table


def export_structural_metrics_table(
    structural_metrics_table: pd.DataFrame,
    output_file: str | Path,
) -> Path:
    """
    Exporta a tabela consolidada para CSV.
    """
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    structural_metrics_table.to_csv(
        output_path,
        index=False,
        encoding="utf-8-sig",
    )

    return output_path


def calculate_and_export_structural_metrics(
    dependency_graph: nx.DiGraph,
    output_file: Optional[str | Path] = None,
) -> pd.DataFrame:
    """
    Calcula todas as métricas estruturais e exporta opcionalmente.
    """
    structural_metrics_table = build_structural_metrics_table(
        dependency_graph=dependency_graph
    )

    if output_file is not None:
        export_structural_metrics_table(
            structural_metrics_table=structural_metrics_table,
            output_file=output_file,
        )

    return structural_metrics_table