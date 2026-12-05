from __future__ import annotations

import json
from pathlib import Path

import networkx as nx
from collections import Counter
import pandas as pd


# ==========================================================
# MÓDULO: CLUSTER METRICS
# ==========================================================
#
# Olha a rede um nível acima das squads: clusters e tribos.
#
# Pergunta de desenho organizacional:
#   "As fronteiras dos clusters seguem as dependências reais?"
#
# Se a maior parte das dependências entre squads fica dentro do
# mesmo cluster, o cluster é coeso: dá para coordenar ali dentro.
# Se a maior parte cruza clusters, o desenho obriga coordenação
# entre áreas para quase tudo.
#
# Medidas:
# - within_share: fração das dependências entre squads que fica
#   dentro do mesmo cluster
# - modularity: modularidade da partição (Newman). Acima de ~0.3
#   costuma indicar grupos bem definidos; perto de 0, a partição não
#   é melhor que uma divisão aleatória.
# - suggested grouping: agrupamento das squads pelas dependências
#   (Louvain), para comparar com o desenho atual.
# - split groups: grupos de squads que dependem entre si mas estão
#   em clusters diferentes. É onde a fronteira corta o fluxo.
# ==========================================================

MIN_GROUPS_FOR_ANALYSIS = 2


def _squad_to_group(team_mapping: pd.DataFrame, level: str) -> dict[str, str]:
    return (
        team_mapping.dropna(subset=["team", level])
        .astype({"team": str, level: str})
        .drop_duplicates(subset=["team"])
        .set_index("team")[level]
        .to_dict()
    )


def _modularity(dependency_graph: nx.DiGraph, groups: dict[str, str]) -> float | None:
    undirected = dependency_graph.to_undirected()
    if undirected.size(weight="weight") == 0:
        return None

    communities: dict[str, set[str]] = {}
    for node in undirected.nodes():
        communities.setdefault(groups.get(node, f"__alone__{node}"), set()).add(node)

    return float(
        nx.community.modularity(undirected, communities.values(), weight="weight")
    )


def build_group_table(
    dependency_graph: nx.DiGraph,
    team_mapping: pd.DataFrame,
    level: str = "cluster",
) -> pd.DataFrame:
    """
    Uma linha por cluster (ou tribo), com dependências entre itens:
    - within: entre squads do mesmo grupo
    - received_from_other_groups / generated_to_other_groups
    """
    groups = _squad_to_group(team_mapping, level)

    rows: dict[str, dict] = {}

    def row(name: str) -> dict:
        return rows.setdefault(
            name,
            {
                level: name,
                "squads": 0,
                "within_dependencies": 0,
                "received_from_other_groups": 0,
                "generated_to_other_groups": 0,
            },
        )

    for squad in dependency_graph.nodes():
        row(groups.get(squad, "Unmapped"))["squads"] += 1

    for source, target, data in dependency_graph.edges(data=True):
        weight = int(data.get("weight", 1))
        source_group = groups.get(source, "Unmapped")
        target_group = groups.get(target, "Unmapped")

        if source_group == target_group:
            row(source_group)["within_dependencies"] += weight
        else:
            row(source_group)["generated_to_other_groups"] += weight
            row(target_group)["received_from_other_groups"] += weight

    table = pd.DataFrame(rows.values())
    if table.empty:
        return table

    cross = table["received_from_other_groups"] + table["generated_to_other_groups"]
    involved = table["within_dependencies"] + cross
    table["within_share"] = (table["within_dependencies"] / involved.where(involved > 0)).round(3)

    return table.sort_values(
        by=["received_from_other_groups", "squads"],
        ascending=False,
    ).reset_index(drop=True)


def build_group_summary(
    dependency_graph: nx.DiGraph,
    team_mapping: pd.DataFrame,
    level: str = "cluster",
) -> dict:
    groups = _squad_to_group(team_mapping, level)
    distinct_groups = {groups.get(node, "Unmapped") for node in dependency_graph.nodes()}

    within = 0
    total = 0
    for source, target, data in dependency_graph.edges(data=True):
        weight = int(data.get("weight", 1))
        total += weight
        if groups.get(source, "Unmapped") == groups.get(target, "Unmapped"):
            within += weight

    summary = {
        "level": level,
        "groups": len(distinct_groups),
        "squad_dependencies": total,
        "within_share": round(within / total, 4) if total else None,
        "modularity": None,
    }

    if len(distinct_groups) >= MIN_GROUPS_FOR_ANALYSIS and total:
        modularity = _modularity(dependency_graph, groups)
        summary["modularity"] = round(modularity, 4) if modularity is not None else None

    return summary


def suggest_grouping(
    dependency_graph: nx.DiGraph,
    seed: int = 7,
) -> tuple[pd.DataFrame, float | None]:
    """
    Agrupa as squads pelas dependências reais (algoritmo de Louvain).

    Não é uma recomendação de reorganização: é um espelho. Mostra quais
    squads já trabalham como um grupo, independente do organograma.
    Squads sem dependências externas ficam de fora.
    """
    undirected = dependency_graph.to_undirected()
    undirected.remove_nodes_from(list(nx.isolates(undirected)))

    if undirected.size(weight="weight") == 0:
        return pd.DataFrame(columns=["squad", "suggested_group"]), None

    communities = nx.community.louvain_communities(undirected, weight="weight", seed=seed)
    communities = sorted(communities, key=lambda group: (-len(group), sorted(group)[0]))

    rows = [
        {"squad": squad, "suggested_group": f"Group {index + 1}"}
        for index, community in enumerate(communities)
        for squad in sorted(community)
    ]
    modularity = nx.community.modularity(undirected, communities, weight="weight")
    return pd.DataFrame(rows), round(float(modularity), 4)


def has_one_squad_per_group(
    dependency_graph: nx.DiGraph,
    team_mapping: pd.DataFrame,
    level: str,
) -> bool:
    """
    Cada squad está sozinha no seu cluster (ou tribo). Acontece, por
    exemplo, quando o conector usa o projeto do Jira como time e como
    cluster ao mesmo tempo. Nesse caso não há fronteira para avaliar:
    toda dependência entre squads cruza cluster por definição.
    """
    groups = _squad_to_group(team_mapping, level)
    counts = Counter(groups.get(node, f"__alone__{node}") for node in dependency_graph.nodes())
    return len(counts) > 1 and max(counts.values()) == 1


def find_split_groups(suggested: pd.DataFrame, level: str) -> list[dict]:
    """
    Grupos de squads que dependem entre si, mas estão espalhados por
    mais de um cluster (ou tribo). É onde a fronteira atual corta o fluxo.
    """
    column = f"current_{level}"
    if suggested.empty or column not in suggested.columns:
        return []

    split = []
    for group, members in suggested.groupby("suggested_group"):
        current = sorted(members[column].dropna().astype(str).unique())
        if len(current) > 1:
            split.append(
                {
                    "suggested_group": group,
                    f"current_{level}s": current,
                    "squads": sorted(members["squad"].astype(str)),
                }
            )
    return split


def describe_group_summary(summary: dict, split_groups: list[dict]) -> list[str]:
    level = summary["level"]
    if summary["within_share"] is None or summary["groups"] < MIN_GROUPS_FOR_ANALYSIS:
        return [f"Only one {level} in the data: nothing to compare between {level}s."]

    lines = [
        f"{summary['within_share'] * 100:.0f}% of the dependencies between squads stay "
        f"inside the same {level} ({summary['groups']} {level}s)."
    ]

    if split_groups:
        examples = "; ".join(
            f"{', '.join(group['squads'][:4])}{'...' if len(group['squads']) > 4 else ''} "
            f"(across {', '.join(group[f'current_{level}s'])})"
            for group in split_groups[:3]
        )
        lines.append(
            f"{len(split_groups)} group(s) of squads that depend on each other are split "
            f"across {level}s: {examples}. These are the boundaries that force "
            f"coordination between {level}s."
        )
    else:
        lines.append(
            f"Every group of squads that depend on each other sits inside a single {level}: "
            f"the current {level} boundaries follow the dependencies."
        )
    return lines


def export_group_outputs(
    dependency_graph: nx.DiGraph,
    team_mapping: pd.DataFrame,
    output_dir: str | Path,
) -> dict:
    """
    Gera cluster_metrics.csv, tribe_metrics.csv, suggested_grouping.csv e
    group_summary.json. Retorna o resumo.
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    suggested, suggested_modularity = suggest_grouping(dependency_graph)
    groups_by_squad = {
        level: _squad_to_group(team_mapping, level) for level in ("cluster", "tribe")
    }
    if not suggested.empty:
        suggested["current_cluster"] = suggested["squad"].map(groups_by_squad["cluster"])
        suggested["current_tribe"] = suggested["squad"].map(groups_by_squad["tribe"])
    suggested.to_csv(output_path / "suggested_grouping.csv", index=False, encoding="utf-8-sig")

    result: dict = {"suggested_grouping_modularity": suggested_modularity}
    for level in ("cluster", "tribe"):
        build_group_table(dependency_graph, team_mapping, level).to_csv(
            output_path / f"{level}_metrics.csv",
            index=False,
            encoding="utf-8-sig",
        )
        summary = build_group_summary(dependency_graph, team_mapping, level)
        if has_one_squad_per_group(dependency_graph, team_mapping, level):
            summary["one_squad_per_group"] = True
            summary["split_groups"] = []
            summary["insights"] = [
                f"Each squad is alone in its own {level}, so there are no {level} "
                f"boundaries to evaluate. To use this analysis, fill the {level} column "
                "of team_mapping.csv with the real groups (for example, which teams form "
                "the same area)."
            ]
        else:
            summary["one_squad_per_group"] = False
            split_groups = find_split_groups(suggested, level)
            summary["split_groups"] = split_groups
            summary["insights"] = describe_group_summary(summary, split_groups)
        result[level] = summary

    with (output_path / "group_summary.json").open("w", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)

    return result
