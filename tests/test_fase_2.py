from __future__ import annotations

import pandas as pd
import pytest

from flowradar.graph_builder.prepare_dependency_network import (
    build_dependency_graph,
    build_squad_relationships_table,
)
from flowradar.metrics.cluster_metrics import (
    build_group_summary,
    build_group_table,
    describe_group_summary,
    find_split_groups,
    suggest_grouping,
)
from flowradar.metrics.trend_metrics import build_trend_table, describe_trend
from flowradar.pipeline.anonymize import (
    anonymize_folder,
    apply_anonymization,
    build_anonymization_map,
)


# ==========================================================
# TESTES DA FASE 2: anonimização, clusters e tendência
# ==========================================================


def squad_relationships(*pairs: tuple[str, str, int]) -> pd.DataFrame:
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
# Anonimização
# ----------------------------------------------------------


def sample_input() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    work_items = pd.DataFrame(
        {
            "item_id": ["PAY-1", "PAY-2", "CHK-7"],
            "team": ["Pagamentos", "Pagamentos", "Checkout"],
            "created_at": ["2026-01-01T00:00:00Z"] * 3,
        }
    )
    relationships = pd.DataFrame({"source_item": ["CHK-7"], "target_item": ["PAY-1"]})
    team_mapping = pd.DataFrame(
        {
            "team": ["Pagamentos", "Checkout"],
            "cluster": ["Financeiro", "Vendas"],
            "tribe": ["Acme", "Acme"],
        }
    )
    return work_items, relationships, team_mapping


def test_anonymization_removes_every_real_name() -> None:
    work_items, relationships, team_mapping = sample_input()
    mapping = build_anonymization_map(work_items, relationships, team_mapping)

    tables = apply_anonymization(work_items, relationships, team_mapping, mapping)
    text = "".join(table.to_csv(index=False) for table in tables)

    for real_name in ["PAY", "CHK", "Pagamentos", "Checkout", "Financeiro", "Vendas", "Acme"]:
        assert real_name not in text


def test_anonymization_keeps_structure_and_dates() -> None:
    work_items, relationships, team_mapping = sample_input()
    mapping = build_anonymization_map(work_items, relationships, team_mapping)

    anon_items, anon_relationships, anon_mapping = apply_anonymization(
        work_items, relationships, team_mapping, mapping
    )

    assert anon_items["team"].value_counts().sort_values().tolist() == [1, 2]
    assert anon_items["created_at"].tolist() == work_items["created_at"].tolist()
    assert anon_relationships.iloc[0]["target_item"] == mapping["item"]["PAY-1"]
    assert set(anon_items["team"]) == set(anon_mapping["team"])
    assert anon_items["item_id"].str.match(r"^ITEM-[0-9a-f]{8,}$").all()


def test_anonymize_folder_writes_private_key(tmp_path) -> None:
    work_items, relationships, team_mapping = sample_input()
    source = tmp_path / "prod"
    source.mkdir()
    work_items.to_csv(source / "work_items.csv", index=False)
    relationships.to_csv(source / "relationships.csv", index=False)
    team_mapping.to_csv(source / "team_mapping.csv", index=False)

    key_file = anonymize_folder(source, tmp_path / "anon")
    key = pd.read_csv(key_file)

    assert {"team", "cluster", "tribe", "item"} == set(key["kind"])
    assert "Pagamentos" in set(key["original"])
    assert (tmp_path / "anon" / "work_items.csv").exists()


# ----------------------------------------------------------
# Clusters e tribos
# ----------------------------------------------------------


def two_cluster_graph():
    """
    Dois grupos que dependem fortemente entre si (A-B-C e X-Y-Z),
    ligados por uma única dependência fraca.
    """
    return build_dependency_graph(
        squad_relationships(
            ("A", "B", 5), ("B", "C", 5), ("C", "A", 5),
            ("X", "Y", 5), ("Y", "Z", 5), ("Z", "X", 5),
            ("C", "X", 1),
        )
    )


def test_group_summary_when_clusters_follow_dependencies() -> None:
    graph = two_cluster_graph()
    mapping = pd.DataFrame(
        {"team": list("ABCXYZ"), "cluster": ["Um"] * 3 + ["Dois"] * 3, "tribe": ["T"] * 6}
    )

    summary = build_group_summary(graph, mapping, "cluster")
    suggested, _ = suggest_grouping(graph)
    suggested["current_cluster"] = suggested["squad"].map(mapping.set_index("team")["cluster"])

    assert summary["within_share"] == pytest.approx(30 / 31, abs=1e-3)
    assert summary["modularity"] > 0.3
    assert find_split_groups(suggested, "cluster") == []
    assert "follow the dependencies" in describe_group_summary(summary, [])[1]


def test_group_summary_detects_boundaries_cutting_the_flow() -> None:
    graph = two_cluster_graph()
    # organograma mistura os dois grupos
    mapping = pd.DataFrame(
        {"team": list("ABCXYZ"), "cluster": ["Um", "Dois"] * 3, "tribe": ["T"] * 6}
    )

    summary = build_group_summary(graph, mapping, "cluster")
    suggested, _ = suggest_grouping(graph)
    suggested["current_cluster"] = suggested["squad"].map(mapping.set_index("team")["cluster"])
    split = find_split_groups(suggested, "cluster")

    assert summary["within_share"] < 0.5
    assert len(split) == 2
    assert "split across clusters" in describe_group_summary(summary, split)[1]


def test_group_table_counts_cross_cluster_dependencies() -> None:
    graph = two_cluster_graph()
    mapping = pd.DataFrame(
        {"team": list("ABCXYZ"), "cluster": ["Um"] * 3 + ["Dois"] * 3, "tribe": ["T"] * 6}
    )

    table = build_group_table(graph, mapping, "cluster").set_index("cluster")

    assert table.loc["Um", "within_dependencies"] == 15
    assert table.loc["Um", "generated_to_other_groups"] == 1
    assert table.loc["Dois", "received_from_other_groups"] == 1
    assert table.loc["Um", "squads"] == 3


def test_single_tribe_is_reported_without_comparison() -> None:
    graph = two_cluster_graph()
    mapping = pd.DataFrame({"team": list("ABCXYZ"), "cluster": ["C"] * 6, "tribe": ["T"] * 6})

    summary = build_group_summary(graph, mapping, "tribe")

    assert summary["groups"] == 1
    assert summary["modularity"] is None
    assert "Only one tribe" in describe_group_summary(summary, [])[0]


# ----------------------------------------------------------
# Evolução no tempo
# ----------------------------------------------------------


def growing_concentration_dataset() -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Q1: dependências espalhadas entre 4 squads.
    Q2: todas as dependências caem sobre a Plataforma.
    """
    items, relationships = [], []
    squads = ["A", "B", "C", "Plataforma"]

    for squad in squads:
        for n in range(20):
            items.append({"item_id": f"{squad}-T{n}", "team": squad, "created_at": "2025-12-01"})

    def add(quarter_date: str, source: str, target: str, n: int) -> None:
        item_id = f"{source}-{quarter_date}-{n}"
        items.append({"item_id": item_id, "team": source, "created_at": quarter_date})
        relationships.append({"source_item": item_id, "target_item": f"{target}-T{n}"})

    for n in range(12):  # 2026Q1: anel A -> B -> C -> Plataforma -> A
        source = squads[n % 4]
        target = squads[(n + 1) % 4]
        add("2026-02-01", source, target, n)

    for n in range(12):  # 2026Q2: todos dependem da Plataforma
        add("2026-05-01", squads[n % 3], "Plataforma", n)

    return pd.DataFrame(items), pd.DataFrame(relationships)


def test_trend_shows_rising_fragility() -> None:
    work_items, relationships = growing_concentration_dataset()
    squad_rel = build_squad_relationships_table(work_items, relationships)

    trend = build_trend_table(work_items, squad_rel, "Q").set_index("period")

    assert trend.loc["2026Q1", "flow_fragility_index"] == pytest.approx(0.0)
    assert trend.loc["2026Q2", "flow_fragility_index"] == pytest.approx(1.0)
    assert bool(trend.loc["2026Q1", "reliable"]) is True
    assert bool(trend.loc["2025Q4", "reliable"]) is False

    lines = describe_trend(trend.reset_index())
    assert "went up" in lines[0]
    assert "1 period(s) with fewer than" in lines[-1]


def test_trend_without_dates_is_empty() -> None:
    work_items, relationships = growing_concentration_dataset()
    squad_rel = build_squad_relationships_table(work_items, relationships)

    assert build_trend_table(work_items.drop(columns=["created_at"]), squad_rel).empty


# ----------------------------------------------------------
# Escopo parcial
# ----------------------------------------------------------


def test_partial_scope_squads_are_detected() -> None:
    from flowradar.metrics.system_metrics import find_partial_scope_squads

    work_items = pd.DataFrame(
        {
            "item_id": ["A-1", "A-2", "B-1", "C-9"],
            "team": ["A", "A", "B", "C"],
            "in_scope": [True, True, True, False],
        }
    )

    assert find_partial_scope_squads(work_items) == ["C"]
    # lido de CSV, o booleano vira texto
    assert find_partial_scope_squads(work_items.astype({"in_scope": str})) == ["C"]
    assert find_partial_scope_squads(work_items.drop(columns=["in_scope"])) == []
    assert find_partial_scope_squads(None) == []


# ----------------------------------------------------------
# Correções da Fase 2.1
# ----------------------------------------------------------


def test_cluster_analysis_is_skipped_when_each_squad_is_its_own_cluster(tmp_path) -> None:
    from flowradar.metrics.cluster_metrics import export_group_outputs, has_one_squad_per_group

    graph = two_cluster_graph()
    mapping = pd.DataFrame(
        {"team": list("ABCXYZ"), "cluster": list("ABCXYZ"), "tribe": ["T"] * 6}
    )

    assert has_one_squad_per_group(graph, mapping, "cluster") is True

    summary = export_group_outputs(graph, mapping, tmp_path)["cluster"]

    assert summary["one_squad_per_group"] is True
    assert summary["split_groups"] == []
    assert "no cluster boundaries to evaluate" in summary["insights"][0]


def test_cluster_analysis_runs_when_clusters_group_squads(tmp_path) -> None:
    from flowradar.metrics.cluster_metrics import export_group_outputs

    graph = two_cluster_graph()
    mapping = pd.DataFrame(
        {"team": list("ABCXYZ"), "cluster": ["Um"] * 3 + ["Dois"] * 3, "tribe": ["T"] * 6}
    )

    summary = export_group_outputs(graph, mapping, tmp_path)["cluster"]

    assert summary["one_squad_per_group"] is False
    assert "follow the dependencies" in " ".join(summary["insights"])


def test_trend_warns_about_partial_scope_and_update_window() -> None:
    work_items, relationships = growing_concentration_dataset()
    trend = build_trend_table(
        work_items, build_squad_relationships_table(work_items, relationships), "Q"
    )

    plain = describe_trend(trend)
    warned = describe_trend(trend, partial_scope=True, from_jira_extraction=True)

    assert not any("Partial scope" in line for line in plain)
    assert any("Partial scope" in line for line in warned)
    assert any("created >=" in line for line in warned)
