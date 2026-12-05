from __future__ import annotations

from pathlib import Path
import json

import networkx as nx
import pandas as pd


# ==========================================================
# MÓDULO: SYSTEM METRICS
# ==========================================================
#
# Este módulo calcula métricas sistêmicas do FlowRadar,
# olhando para a rede como um todo, e não apenas para
# squads individualmente.
#
# Métricas:
# - Flow Fragility Index (FFI)
# - Coordination Cost Index (CCI)
# - External Dependency Ratio (EDR)
# - Top 20% dependency share
#
# As faixas de interpretação ficam aqui, num único lugar,
# para que relatório e README usem a mesma régua.
# ==========================================================


# FFI usa como ponto de partida as faixas usuais do índice
# Herfindahl-Hirschman (HHI) para concentração: abaixo de 0.15 é
# desconcentrado, acima de 0.25 é altamente concentrado.
# Essas faixas ainda precisam ser calibradas com dados reais de times.
FFI_MODERATE_THRESHOLD = 0.15
FFI_HIGH_THRESHOLD = 0.25

# CCI: número médio de outras squads das quais cada squad depende.
CCI_MODERATE_THRESHOLD = 2.0
CCI_HIGH_THRESHOLD = 4.0


def classify_flow_fragility(flow_fragility_index: float) -> str:
    if flow_fragility_index >= FFI_HIGH_THRESHOLD:
        return "high"
    if flow_fragility_index >= FFI_MODERATE_THRESHOLD:
        return "moderate"
    return "low"


def classify_coordination_cost(coordination_cost_index: float) -> str:
    if coordination_cost_index >= CCI_HIGH_THRESHOLD:
        return "high"
    if coordination_cost_index >= CCI_MODERATE_THRESHOLD:
        return "moderate"
    return "low"


def _received_dependencies(dependency_graph: nx.DiGraph) -> pd.Series:
    return pd.Series(
        dict(dependency_graph.in_degree(weight="weight")),
        dtype=float,
    )


def compute_flow_fragility_index(dependency_graph: nx.DiGraph) -> float:
    """
    Mede o quanto as dependências recebidas estão concentradas em
    poucas squads.

    Fórmula (HHI normalizado):
        sᵢ  = dependências recebidas pela squad i / total de dependências
        HHI = Σ sᵢ²
        FFI = (HHI - 1/N) / (1 - 1/N)

    Leitura:
    - 0: dependências distribuídas igualmente entre todas as squads
    - 1: todas as dependências caem sobre uma única squad

    A normalização torna o índice comparável entre organizações
    com quantidades diferentes de squads.
    """
    received = _received_dependencies(dependency_graph)
    total_nodes = len(received)
    total_received = received.sum()

    if total_nodes <= 1 or total_received == 0:
        return 0.0

    shares = received / total_received
    hhi = float((shares**2).sum())
    minimum_hhi = 1.0 / total_nodes

    return float((hhi - minimum_hhi) / (1.0 - minimum_hhi))


def compute_effective_critical_squads(dependency_graph: nx.DiGraph) -> float:
    """
    Número efetivo de squads que concentram as dependências (1 / HHI).

    Leitura: 3.0 significa que as dependências se comportam como se
    estivessem divididas igualmente entre 3 squads, mesmo que a
    organização tenha 50. Quanto menor, mais frágil.
    """
    received = _received_dependencies(dependency_graph)
    total_received = received.sum()

    if total_received == 0:
        return 0.0

    hhi = float(((received / total_received) ** 2).sum())
    return float(1.0 / hhi)


def compute_top_dependency_share(
    dependency_graph: nx.DiGraph,
    top_ratio: float = 0.20,
) -> float:
    """
    Fração das dependências recebidas que cai sobre os top N% squads.
    Leitura direta para executivos: "20% das squads recebem X% das
    dependências".
    """
    received = _received_dependencies(dependency_graph).sort_values(
        ascending=False
    )

    if received.empty or received.sum() == 0:
        return 0.0

    top_n = max(1, round(len(received) * top_ratio))
    return float(received.head(top_n).sum() / received.sum())


def compute_coordination_cost_index(dependency_graph: nx.DiGraph) -> float:
    """
    Mede o custo estrutural médio de coordenação do sistema.

    Fórmula:
        CCI = pares (squad A depende de squad B, com A ≠ B) / N

    Leitura: em média, cada squad depende de CCI outras squads para
    entregar. Dependências internas não contam.
    """
    total_nodes = dependency_graph.number_of_nodes()

    if total_nodes == 0:
        return 0.0

    external_edges = sum(
        1 for source, target in dependency_graph.edges() if source != target
    )

    return float(external_edges / total_nodes)


def compute_external_dependency_ratio(dependency_graph: nx.DiGraph) -> float:
    """
    Fração das dependências entre itens que cruza a fronteira de uma squad.

    Fórmula:
        EDR = dependências entre squads / (entre squads + internas)

    Leitura: 0.7 significa que 70% das dependências exigem coordenação
    com outro time.
    """
    external = sum(
        data.get("weight", 1)
        for source, target, data in dependency_graph.edges(data=True)
        if source != target
    )
    internal = sum(
        data.get("internal_dependencies", 0)
        for _, data in dependency_graph.nodes(data=True)
    )

    if external + internal == 0:
        return 0.0

    return float(external / (external + internal))


def find_partial_scope_squads(work_items: pd.DataFrame | None) -> list[str]:
    """
    Squads vistas só através de links: nenhum item delas está no escopo
    da extração (coluna in_scope do conector Jira).

    Para essas squads o FlowRadar só enxerga as dependências que tocam o
    escopo. As dependências delas com o resto da organização ficam
    invisíveis, então rankings e índices tendem a colocar as squads do
    escopo no centro da rede.
    """
    if work_items is None or "in_scope" not in work_items.columns:
        return []

    in_scope = work_items["in_scope"].astype(str).str.lower().isin({"true", "1", "yes"})
    teams_in_scope = set(work_items.loc[in_scope, "team"].astype(str))
    all_teams = set(work_items["team"].dropna().astype(str))
    return sorted(all_teams - teams_in_scope)


def build_system_summary(
    dependency_graph: nx.DiGraph,
    structural_metrics_table: pd.DataFrame,
    top_ratio: float = 0.20,
    work_items: pd.DataFrame | None = None,
) -> dict:
    """
    Consolida um resumo sistêmico do FlowRadar.
    """
    total_squads = int(dependency_graph.number_of_nodes())
    total_dependencies = int(dependency_graph.number_of_edges())
    total_item_dependencies = int(dependency_graph.size(weight="weight"))

    flow_fragility_index = compute_flow_fragility_index(dependency_graph)
    coordination_cost_index = compute_coordination_cost_index(dependency_graph)

    if structural_metrics_table.empty:
        top_bottleneck = None
        top_bottleneck_score = 0.0
    else:
        if "system_impact_score" in structural_metrics_table.columns:
            score_column = "system_impact_score"
        else:
            score_column = "structural_criticality_score"

        top_row = structural_metrics_table.sort_values(
            by=score_column,
            ascending=False,
        ).iloc[0]

        top_bottleneck = top_row["squad"]
        top_bottleneck_score = float(top_row[score_column])

    return {
        "total_squads": total_squads,
        "total_dependencies": total_dependencies,
        "total_item_dependencies": total_item_dependencies,
        "flow_fragility_index": round(flow_fragility_index, 4),
        "flow_fragility_level": classify_flow_fragility(flow_fragility_index),
        "coordination_cost_index": round(coordination_cost_index, 4),
        "coordination_cost_level": classify_coordination_cost(
            coordination_cost_index
        ),
        "effective_critical_squads": round(
            compute_effective_critical_squads(dependency_graph), 2
        ),
        "external_dependency_ratio": round(
            compute_external_dependency_ratio(dependency_graph), 4
        ),
        "top_20pct_dependency_share": round(
            compute_top_dependency_share(dependency_graph, top_ratio), 4
        ),
        "top_bottleneck": top_bottleneck,
        "top_bottleneck_score": round(top_bottleneck_score, 4),
        "partial_scope_squads": find_partial_scope_squads(work_items),
    }


def export_system_summary(
    system_summary: dict,
    output_file: str | Path,
) -> Path:
    """
    Exporta o resumo sistêmico para JSON.
    """
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    with output_path.open("w", encoding="utf-8") as file:
        json.dump(system_summary, file, ensure_ascii=False, indent=2)

    return output_path
