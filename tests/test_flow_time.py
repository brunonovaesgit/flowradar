from __future__ import annotations

import pandas as pd
import pytest

from flowradar.analysis.flow_time import (
    build_flow_time_summary,
    build_squad_flow_table,
    correlate_criticality_with_delay,
    describe_flow_time_summary,
    has_flow_time_data,
    prepare_flow_items,
    summarize_dependency_delay,
)
from flowradar.graph_builder.prepare_dependency_network import (
    build_squad_relationships_table,
)
from flowradar.pipeline.input_contract_validation import validate_optional_date_columns


# ==========================================================
# TESTES DE TEMPO DE FLUXO
# ==========================================================


def make_dataset(
    cross: int = 40,
    internal: int = 40,
    none: int = 40,
    cross_days: float = 50.0,
    internal_days: float = 20.0,
    none_days: float = 5.0,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """
    Squad A tem itens em três perfis:
    - A-C*: dependem de itens da squad B (cross_squad)
    - A-I*: dependem de um item da própria A (internal)
    - A-N*: não dependem de nada (none)
    """
    start = pd.Timestamp("2026-01-01", tz="UTC")
    items = [
        {"item_id": "B-1", "team": "B", "created_at": start, "resolved_at": None},
        {"item_id": "A-base", "team": "A", "created_at": start, "resolved_at": None},
    ]
    relationships = []

    groups = [
        ("C", cross, cross_days, "B-1"),
        ("I", internal, internal_days, "A-base"),
        ("N", none, none_days, None),
    ]
    for prefix, count, days, target in groups:
        for index in range(count):
            item_id = f"A-{prefix}{index}"
            items.append(
                {
                    "item_id": item_id,
                    "team": "A",
                    "created_at": start,
                    "started_at": start + pd.Timedelta(days=1),
                    # pequena variação para o teste estatístico ter dispersão
                    "resolved_at": start + pd.Timedelta(days=days + index % 5),
                }
            )
            if target:
                relationships.append({"source_item": item_id, "target_item": target})

    work_items = pd.DataFrame(items)
    for column in ["created_at", "started_at", "resolved_at"]:
        work_items[column] = pd.to_datetime(work_items[column], utc=True).dt.strftime(
            "%Y-%m-%dT%H:%M:%SZ"
        )
    return work_items, pd.DataFrame(relationships)


def test_has_flow_time_data() -> None:
    work_items, _ = make_dataset()
    assert has_flow_time_data(work_items)
    assert not has_flow_time_data(work_items.drop(columns=["resolved_at"]))
    assert not has_flow_time_data(work_items.assign(resolved_at=None))


def test_prepare_flow_items_assigns_profiles_and_times() -> None:
    work_items, relationships = make_dataset()
    squad_relationships = build_squad_relationships_table(work_items, relationships)

    flow = prepare_flow_items(work_items, squad_relationships).set_index("item_id")

    assert flow.loc["A-C0", "dependency_profile"] == "cross_squad"
    assert flow.loc["A-I0", "dependency_profile"] == "internal"
    assert flow.loc["A-N0", "dependency_profile"] == "none"
    assert flow.loc["A-C0", "lead_time_days"] == pytest.approx(50.0)
    assert flow.loc["A-C0", "cycle_time_days"] == pytest.approx(49.0)
    assert pd.isna(flow.loc["B-1", "lead_time_days"])


def test_cross_squad_wins_over_internal_for_the_same_item() -> None:
    work_items, _ = make_dataset(cross=1, internal=0, none=0)
    relationships = pd.DataFrame(
        [
            {"source_item": "A-C0", "target_item": "B-1"},
            {"source_item": "A-C0", "target_item": "A-base"},
        ]
    )
    squad_relationships = build_squad_relationships_table(work_items, relationships)

    flow = prepare_flow_items(work_items, squad_relationships).set_index("item_id")

    assert flow.loc["A-C0", "dependency_profile"] == "cross_squad"


def test_negative_durations_are_ignored() -> None:
    work_items = pd.DataFrame(
        [
            {
                "item_id": "X",
                "team": "A",
                "created_at": "2026-02-01T00:00:00Z",
                "resolved_at": "2026-01-01T00:00:00Z",
            }
        ]
    )
    flow = prepare_flow_items(
        work_items,
        pd.DataFrame(columns=["source_item", "target_item", "source_squad", "target_squad"]),
    )
    assert pd.isna(flow.loc[0, "lead_time_days"])


def test_dependency_delay_detects_slower_cross_squad_items() -> None:
    work_items, relationships = make_dataset()
    squad_relationships = build_squad_relationships_table(work_items, relationships)
    flow = prepare_flow_items(work_items, squad_relationships)

    result = summarize_dependency_delay(flow, "lead_time_days")["groups"]

    assert result["cross_squad"]["median_days"] == pytest.approx(52.0)
    assert result["none"]["median_days"] == pytest.approx(7.0)
    assert result["cross_squad"]["times_slower_than_none"] == pytest.approx(52 / 7, rel=0.01)
    assert result["cross_squad"]["significant"] is True
    assert result["cross_squad"]["sample"] == "solid"


def test_small_groups_are_not_compared() -> None:
    work_items, relationships = make_dataset(cross=4)
    squad_relationships = build_squad_relationships_table(work_items, relationships)
    flow = prepare_flow_items(work_items, squad_relationships)

    result = summarize_dependency_delay(flow, "lead_time_days")["groups"]["cross_squad"]

    assert result["sample"] == "insufficient"
    assert result["times_slower_than_none"] is None
    assert result["significant"] is False


def test_squad_flow_table_measures_cost_imposed_on_other_squads() -> None:
    work_items, relationships = make_dataset()
    squad_relationships = build_squad_relationships_table(work_items, relationships)
    flow = prepare_flow_items(work_items, squad_relationships)

    table = build_squad_flow_table(flow, squad_relationships).set_index("squad")

    # 40 itens de A dependem de B; nenhum item de B foi resolvido
    assert table.loc["B", "dependent_resolved_items"] == 40
    assert table.loc["B", "own_resolved_items"] == 0
    assert table.loc["B", "dependent_median_lead_time_days"] == pytest.approx(52.0)
    # dependências internas de A não contam como custo imposto a outros
    assert table.loc["A", "dependent_resolved_items"] == 0


def test_correlation_needs_enough_squads() -> None:
    table = pd.DataFrame(
        {
            "squad": list("ABCDEF"),
            "dependent_resolved_items": [5, 5, 5, 5, 5, 5],
            "dependent_median_lead_time_days": [10, 20, 30, 40, 50, 60],
            "structural_criticality_score": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6],
        }
    )

    result = correlate_criticality_with_delay(table)
    assert result["squads"] == 6
    assert result["spearman_rho"] == pytest.approx(1.0)
    assert result["sample"] == "indicative"

    too_few = correlate_criticality_with_delay(table.head(4))
    assert too_few["spearman_rho"] is None
    assert too_few["sample"] == "insufficient"


def test_summary_sentences_do_not_overstate_small_samples() -> None:
    work_items, relationships = make_dataset(cross=4)
    squad_relationships = build_squad_relationships_table(work_items, relationships)
    flow = prepare_flow_items(work_items, squad_relationships)
    table = build_squad_flow_table(flow, squad_relationships)

    lines = describe_flow_time_summary(build_flow_time_summary(flow, table))

    assert "Not enough to compare" in lines[0]
    assert "No squad has" in lines[-1]


def test_date_validation_warns_without_blocking() -> None:
    work_items = pd.DataFrame(
        {
            "item_id": ["1", "2", "3"],
            "team": ["A", "A", "A"],
            "created_at": ["2026-01-10", "not a date", "2026-01-01"],
            "resolved_at": ["2026-01-01", "2026-01-05", "2026-01-03"],
        }
    )

    warnings = validate_optional_date_columns(work_items)

    assert any("inválido" in warning for warning in warnings)
    assert any("anterior a created_at" in warning for warning in warnings)
    assert validate_optional_date_columns(work_items[["item_id", "team"]]) == []


# ----------------------------------------------------------
# Comparação dentro do mesmo time
# ----------------------------------------------------------


def _items_for(team: str, profile: str, days: float, count: int) -> list[dict]:
    return [
        {
            "item_id": f"{team}-{profile}-{n}",
            "team": team,
            "dependency_profile": profile,
            "lead_time_days": days + n % 3,
            "cycle_time_days": days + n % 3,
        }
        for n in range(count)
    ]


def test_within_team_detects_real_effect() -> None:
    from flowradar.analysis.flow_time import summarize_within_team

    flow = pd.DataFrame(
        _items_for("Fast", "none", 10, 40)
        + _items_for("Fast", "cross_squad", 30, 15)
        + _items_for("Slow", "none", 50, 40)
        + _items_for("Slow", "cross_squad", 150, 15)
    )

    result = summarize_within_team(flow)

    assert result["teams_compared"] == 2
    assert result["teams_slower"] == 2
    assert result["teams_significant"] == 2
    assert result["weighted_ratio"] == pytest.approx(3.0, rel=0.1)


def test_within_team_exposes_simpson_paradox() -> None:
    """
    Dentro de cada time, depender de outra squad não muda nada.
    Mas o time lento concentra as dependências, então a média geral
    sugere um efeito que não existe.
    """
    from flowradar.analysis.flow_time import summarize_within_team

    flow = pd.DataFrame(
        _items_for("Fast", "none", 10, 60)
        + _items_for("Fast", "cross_squad", 10, 10)
        + _items_for("Slow", "none", 100, 10)
        + _items_for("Slow", "cross_squad", 100, 60)
    )

    pooled = summarize_dependency_delay(flow, "lead_time_days")["groups"]["cross_squad"]
    within = summarize_within_team(flow)

    assert pooled["times_slower_than_none"] > 5
    assert within["weighted_ratio"] == pytest.approx(1.0, abs=0.05)

    summary = {
        "lead_time": {"groups": summarize_dependency_delay(flow, "lead_time_days")["groups"]},
        "lead_time_within_team": within,
        "criticality_vs_dependent_lead_time": {"squads": 0, "spearman_rho": None},
    }
    lines = describe_flow_time_summary(summary)
    assert "differences between teams, not from the dependencies" in " ".join(lines)
