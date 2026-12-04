from __future__ import annotations

import json
import math
from pathlib import Path

import pandas as pd
from scipy.stats import mannwhitneyu, spearmanr


# ==========================================================
# FLOW TIME
# ==========================================================
#
# Liga a estrutura de dependências ao tempo de entrega.
#
# Pergunta central do FlowRadar:
#   "Itens que dependem de outras squads demoram mais?"
#   "Depender de squads estruturalmente críticas custa mais tempo?"
#
# Medidas (em dias):
# - lead_time  = resolved_at - created_at
# - cycle_time = resolved_at - started_at
#
# Perfil de dependência de cada item (A -> B = "A depende de B"):
# - cross_squad: o item depende de ao menos um item de outra squad
# - internal:    o item depende só de itens da própria squad
# - none:        o item não depende de nenhum item
#
# Amostras pequenas são sinalizadas: a análise mostra o tamanho
# de cada grupo e não declara diferença sem evidência suficiente.
# ==========================================================

DEPENDENCY_PROFILES = ["cross_squad", "internal", "none"]

# Abaixo disso, a mediana do grupo não é exibida como conclusão.
MIN_GROUP_SIZE = 10
# Abaixo disso, o resultado é apresentado como indicativo.
SOLID_GROUP_SIZE = 30
SIGNIFICANCE_LEVEL = 0.05
# Squads precisam de pelo menos esta quantidade de itens dependentes
# resolvidos para entrar na correlação criticidade x tempo.
MIN_DEPENDENT_ITEMS_PER_SQUAD = 3


def has_flow_time_data(work_items: pd.DataFrame) -> bool:
    return {"created_at", "resolved_at"}.issubset(work_items.columns) and bool(
        work_items["resolved_at"].notna().any()
    )


def prepare_flow_items(
    work_items: pd.DataFrame,
    squad_relationships: pd.DataFrame,
) -> pd.DataFrame:
    """
    Calcula lead time, cycle time e perfil de dependência por item.

    Retorna todos os itens; os sem resolved_at válido ficam com tempo
    vazio e não entram nas estatísticas.
    """
    items = work_items.copy()
    items["item_id"] = items["item_id"].astype(str)

    for column in ["created_at", "started_at", "resolved_at"]:
        if column in items.columns:
            items[column] = pd.to_datetime(items[column], utc=True, errors="coerce")
        else:
            items[column] = pd.Series(
                pd.NaT, index=items.index, dtype="datetime64[ns, UTC]"
            )

    seconds_per_day = 86400.0
    items["lead_time_days"] = (
        items["resolved_at"] - items["created_at"]
    ).dt.total_seconds() / seconds_per_day
    items["cycle_time_days"] = (
        items["resolved_at"] - items["started_at"]
    ).dt.total_seconds() / seconds_per_day

    items.loc[items["lead_time_days"] < 0, "lead_time_days"] = float("nan")
    items.loc[items["cycle_time_days"] < 0, "cycle_time_days"] = float("nan")

    relationships = squad_relationships.copy()
    relationships["source_item"] = relationships["source_item"].astype(str)
    is_cross = relationships["source_squad"] != relationships["target_squad"]

    cross_items = set(relationships.loc[is_cross, "source_item"])
    internal_items = set(relationships.loc[~is_cross, "source_item"]) - cross_items

    items["dependency_profile"] = "none"
    items.loc[items["item_id"].isin(internal_items), "dependency_profile"] = "internal"
    items.loc[items["item_id"].isin(cross_items), "dependency_profile"] = "cross_squad"

    return items


def _sample_label(size: int) -> str:
    if size < MIN_GROUP_SIZE:
        return "insufficient"
    if size < SOLID_GROUP_SIZE:
        return "indicative"
    return "solid"


def _correlation_sample_label(squads: int) -> str:
    if squads < 5:
        return "insufficient"
    if squads < 15:
        return "indicative"
    return "solid"


def _clean(value: float | None, digits: int = 2) -> float | None:
    if value is None or (isinstance(value, float) and math.isnan(value)):
        return None
    return round(float(value), digits)


def summarize_dependency_delay(
    flow_items: pd.DataFrame,
    metric: str = "lead_time_days",
) -> dict:
    """
    Compara o tempo dos itens por perfil de dependência.

    Para cada perfil: tamanho da amostra, mediana e percentil 85.
    Compara cross_squad e internal contra none com o teste de
    Mann-Whitney (não supõe distribuição normal, adequado para tempos
    de entrega, que têm cauda longa).
    """
    groups: dict[str, pd.Series] = {
        profile: flow_items.loc[
            flow_items["dependency_profile"] == profile, metric
        ].dropna()
        for profile in DEPENDENCY_PROFILES
    }

    baseline = groups["none"]
    baseline_median = baseline.median() if len(baseline) else float("nan")

    result: dict = {"metric": metric, "groups": {}}

    for profile, values in groups.items():
        size = int(len(values))
        median = values.median() if size else float("nan")
        group = {
            "items": size,
            "sample": _sample_label(size),
            "median_days": _clean(median),
            "p85_days": _clean(values.quantile(0.85) if size else float("nan")),
        }

        if profile != "none":
            comparable = size >= MIN_GROUP_SIZE and len(baseline) >= MIN_GROUP_SIZE
            if comparable and baseline_median and baseline_median > 0:
                group["times_slower_than_none"] = _clean(median / baseline_median)
                group["p_value_vs_none"] = float(
                    f"{mannwhitneyu(values, baseline, alternative='two-sided').pvalue:.3g}"
                )
                group["significant"] = bool(
                    group["p_value_vs_none"] < SIGNIFICANCE_LEVEL
                )
            else:
                group["times_slower_than_none"] = None
                group["p_value_vs_none"] = None
                group["significant"] = False

        result["groups"][profile] = group

    return result


def summarize_within_team(
    flow_items: pd.DataFrame,
    metric: str = "lead_time_days",
) -> dict:
    """
    Compara itens com e sem dependência de outra squad DENTRO de cada time.

    A comparação geral mistura times com ritmos diferentes: se o time mais
    lento também é o que mais depende de outros, a média geral exagera o
    efeito da dependência (paradoxo de Simpson). Aqui cada time é comparado
    só com ele mesmo.

    Resultado consolidado:
    - teams_compared: times com pelo menos MIN_GROUP_SIZE itens em cada grupo
    - teams_slower: times em que quem depende de outra squad é mais lento
    - weighted_ratio: média geométrica das razões, ponderada pelo número de
      itens com dependência de cada time
    """
    teams: list[dict] = []
    skipped = 0

    for team, team_items in flow_items.groupby("team"):
        cross = team_items.loc[team_items["dependency_profile"] == "cross_squad", metric].dropna()
        none = team_items.loc[team_items["dependency_profile"] == "none", metric].dropna()

        if len(cross) == 0:
            continue
        if len(cross) < MIN_GROUP_SIZE or len(none) < MIN_GROUP_SIZE:
            skipped += 1
            continue

        none_median = none.median()
        if not none_median or none_median <= 0:
            skipped += 1
            continue

        p_value = mannwhitneyu(cross, none, alternative="two-sided").pvalue
        teams.append(
            {
                "team": str(team),
                "cross_squad_items": int(len(cross)),
                "no_dependency_items": int(len(none)),
                "cross_squad_median_days": _clean(cross.median()),
                "no_dependency_median_days": _clean(none_median),
                "times_slower": _clean(cross.median() / none_median),
                "p_value": float(f"{p_value:.3g}"),
                "significant": bool(p_value < SIGNIFICANCE_LEVEL),
            }
        )

    result = {
        "metric": metric,
        "teams_compared": len(teams),
        "teams_skipped_small_sample": skipped,
        "teams_slower": sum(1 for team in teams if (team["times_slower"] or 0) > 1),
        "teams_significant": sum(1 for team in teams if team["significant"]),
        "weighted_ratio": None,
        "teams": sorted(teams, key=lambda team: -team["cross_squad_items"]),
    }

    if teams:
        weights = [team["cross_squad_items"] for team in teams]
        logs = [math.log(team["times_slower"]) for team in teams]
        result["weighted_ratio"] = _clean(
            math.exp(sum(w * l for w, l in zip(weights, logs)) / sum(weights))
        )

    return result


def build_squad_flow_table(
    flow_items: pd.DataFrame,
    squad_relationships: pd.DataFrame,
    structural_metrics: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """
    Tempo de fluxo por squad, em duas leituras:

    - own_*: itens da própria squad
    - dependent_*: itens de OUTRAS squads que dependem desta squad.
      É o custo que a squad impõe ao resto da organização.
    """
    resolved = flow_items.dropna(subset=["lead_time_days"])

    own = resolved.groupby("team").agg(
        own_resolved_items=("item_id", "count"),
        own_median_lead_time_days=("lead_time_days", "median"),
        own_median_cycle_time_days=("cycle_time_days", "median"),
    )

    relationships = squad_relationships.copy()
    relationships["source_item"] = relationships["source_item"].astype(str)
    cross = relationships[
        relationships["source_squad"] != relationships["target_squad"]
    ][["source_item", "target_squad"]].drop_duplicates()

    dependent = cross.merge(
        resolved[["item_id", "lead_time_days", "cycle_time_days"]],
        left_on="source_item",
        right_on="item_id",
        how="inner",
    )

    dependent_by_squad = dependent.groupby("target_squad").agg(
        dependent_resolved_items=("item_id", "nunique"),
        dependent_median_lead_time_days=("lead_time_days", "median"),
        dependent_median_cycle_time_days=("cycle_time_days", "median"),
    )

    table = own.join(dependent_by_squad, how="outer")
    table.index.name = "squad"
    table = table.reset_index()

    for column in ["own_resolved_items", "dependent_resolved_items"]:
        table[column] = table[column].fillna(0).astype(int)

    if structural_metrics is not None and not structural_metrics.empty:
        table = table.merge(
            structural_metrics[["squad", "structural_criticality_score"]],
            on="squad",
            how="left",
        )

    return table.sort_values(
        by=["dependent_resolved_items", "own_resolved_items"],
        ascending=False,
    ).reset_index(drop=True)


def correlate_criticality_with_delay(
    squad_flow_table: pd.DataFrame,
    metric: str = "dependent_median_lead_time_days",
) -> dict:
    """
    Correlação de Spearman entre a criticidade estrutural da squad e o
    tempo dos itens que dependem dela.

    Spearman compara ordens (rankings), não valores, então é robusto a
    tempos extremos. Positivo = squads mais críticas estão associadas a
    itens dependentes mais lentos.
    """
    if "structural_criticality_score" not in squad_flow_table.columns:
        return {"squads": 0, "spearman_rho": None, "p_value": None, "sample": "insufficient"}

    eligible = squad_flow_table[
        squad_flow_table["dependent_resolved_items"] >= MIN_DEPENDENT_ITEMS_PER_SQUAD
    ].dropna(subset=["structural_criticality_score", metric])

    size = int(len(eligible))
    result = {
        "squads": size,
        "min_dependent_items_per_squad": MIN_DEPENDENT_ITEMS_PER_SQUAD,
        "spearman_rho": None,
        "p_value": None,
        "sample": _correlation_sample_label(size),
    }

    if size < 5:
        return result

    correlation = spearmanr(eligible["structural_criticality_score"], eligible[metric])
    result["spearman_rho"] = _clean(correlation.statistic, 3)
    result["p_value"] = _clean(correlation.pvalue, 4)
    return result


def build_flow_time_summary(
    flow_items: pd.DataFrame,
    squad_flow_table: pd.DataFrame,
) -> dict:
    resolved = flow_items["lead_time_days"].notna()
    return {
        "resolved_items": int(resolved.sum()),
        "items_with_cycle_time": int(flow_items["cycle_time_days"].notna().sum()),
        "lead_time": summarize_dependency_delay(flow_items, "lead_time_days"),
        "lead_time_within_team": summarize_within_team(flow_items, "lead_time_days"),
        "cycle_time": summarize_dependency_delay(flow_items, "cycle_time_days"),
        "criticality_vs_dependent_lead_time": correlate_criticality_with_delay(
            squad_flow_table
        ),
    }


def describe_flow_time_summary(summary: dict) -> list[str]:
    """
    Frases curtas, para terminal e relatório, que nunca afirmam mais
    do que a amostra permite.
    """
    lines: list[str] = []
    lead = summary["lead_time"]["groups"]
    cross = lead["cross_squad"]
    none = lead["none"]

    within = summary.get("lead_time_within_team")
    if within and within["teams_compared"]:
        compared = within["teams_compared"]
        lines.append(
            f"Within the same team, items that depend on another squad are slower in "
            f"{within['teams_slower']} of {compared} team(s) with enough data "
            f"(weighted {within['weighted_ratio']}x; statistically significant in "
            f"{within['teams_significant']})."
        )
        pooled_ratio = cross.get("times_slower_than_none")
        if (
            pooled_ratio
            and pooled_ratio > 1.5
            and (within["weighted_ratio"] or 0) < 1.2
        ):
            lines.append(
                "The overall difference below comes mostly from differences between "
                "teams, not from the dependencies themselves."
            )
    elif within is not None and cross["sample"] != "insufficient":
        lines.append(
            f"No team has at least {MIN_GROUP_SIZE} resolved items in each group "
            "(depends on another squad / no dependency): the comparison below mixes "
            "teams that may simply work at different paces."
        )

    if cross["sample"] == "insufficient":
        lines.append(
            f"Only {cross['items']} resolved item(s) depend on another squad. "
            "Not enough to compare flow times."
        )
    else:
        ratio = cross.get("times_slower_than_none")
        qualifier = "statistically significant" if cross.get("significant") else "not statistically significant"
        sample_note = " (small sample, read as an indication)" if cross["sample"] == "indicative" else ""
        lines.append(
            f"Items that depend on another squad have a median lead time of "
            f"{cross['median_days']:.0f} days, versus {none['median_days']:.0f} days for "
            f"items with no dependency: {ratio}x, {qualifier}{sample_note}."
        )

    internal = lead["internal"]
    if internal["sample"] != "insufficient":
        lines.append(
            f"Items that depend only on their own squad: median of "
            f"{internal['median_days']:.0f} days ({internal['items']} items)."
        )

    correlation = summary["criticality_vs_dependent_lead_time"]
    if correlation["spearman_rho"] is None:
        squads_text = (
            "No squad has"
            if correlation["squads"] == 0
            else f"Only {correlation['squads']} squad(s) have"
        )
        lines.append(
            f"{squads_text} at least "
            f"{MIN_DEPENDENT_ITEMS_PER_SQUAD} resolved dependent items. "
            "Not enough to correlate criticality with delay."
        )
    else:
        direction = "slower" if correlation["spearman_rho"] > 0 else "faster"
        significance = (
            "statistically significant"
            if correlation["p_value"] < SIGNIFICANCE_LEVEL
            else "not statistically significant"
        )
        sample_note = (
            " Few squads: read as an indication, not a conclusion."
            if correlation["sample"] == "indicative"
            else ""
        )
        lines.append(
            f"Across {correlation['squads']} squads, higher structural criticality "
            f"goes with {direction} dependent items (Spearman rho = "
            f"{correlation['spearman_rho']}, {significance}).{sample_note}"
        )

    return lines


def export_flow_time_outputs(
    flow_items: pd.DataFrame,
    squad_flow_table: pd.DataFrame,
    summary: dict,
    output_dir: str | Path,
) -> None:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    item_columns = [
        "item_id",
        "team",
        "dependency_profile",
        "created_at",
        "started_at",
        "resolved_at",
        "lead_time_days",
        "cycle_time_days",
    ]
    flow_items.loc[flow_items["lead_time_days"].notna(), item_columns].to_csv(
        output_path / "flow_time_items.csv",
        index=False,
        encoding="utf-8-sig",
    )

    squad_flow_table.round(2).to_csv(
        output_path / "flow_time_by_squad.csv",
        index=False,
        encoding="utf-8-sig",
    )

    with (output_path / "flow_time_summary.json").open("w", encoding="utf-8") as file:
        json.dump(
            {**summary, "insights": describe_flow_time_summary(summary)},
            file,
            ensure_ascii=False,
            indent=2,
        )
