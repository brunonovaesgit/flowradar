from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import pandas as pd

from flowradar.graph_builder.prepare_dependency_network import build_dependency_graph
from flowradar.metrics.system_metrics import (
    compute_coordination_cost_index,
    compute_external_dependency_ratio,
    compute_flow_fragility_index,
)
from flowradar.visualizations.visual_style import (
    LAYOUT,
    PALETTE,
    TYPOGRAPHY,
    build_standard_subtitle,
    build_standard_title,
)


# ==========================================================
# MÓDULO: TREND METRICS
# ==========================================================
#
# Evolução dos índices sistêmicos por período (trimestre por padrão).
#
# Pergunta: "a reorganização reduziu a fragilidade?",
#           "estamos criando mais dependências entre times?"
#
# Cada dependência é atribuída ao período em que o item dependente
# (source_item) foi criado. O Jira não guarda quando o link foi criado
# de forma confiável, então essa é a melhor aproximação disponível.
#
# Períodos com poucas dependências são marcados: índices calculados
# sobre 3 ou 4 dependências oscilam por acaso.
# ==========================================================

MIN_DEPENDENCIES_PER_PERIOD = 10


def build_trend_table(
    work_items: pd.DataFrame,
    squad_relationships: pd.DataFrame,
    frequency: str = "Q",
) -> pd.DataFrame:
    """
    Uma linha por período com:
    - active_squads: squads com itens criados no período
    - item_dependencies: dependências entre squads diferentes
    - internal_dependencies: dependências dentro da mesma squad
    - flow_fragility_index, coordination_cost_index, external_dependency_ratio
    - reliable: período com dependências suficientes para leitura
    """
    if "created_at" not in work_items.columns:
        return pd.DataFrame()

    items = work_items[["item_id", "team", "created_at"]].copy()
    items["item_id"] = items["item_id"].astype(str)
    items["created_at"] = pd.to_datetime(items["created_at"], utc=True, errors="coerce")
    items = items.dropna(subset=["created_at"])

    if items.empty:
        return pd.DataFrame()

    items["period"] = (
        items["created_at"].dt.tz_localize(None).dt.to_period(frequency).astype(str)
    )

    relationships = squad_relationships.copy()
    relationships["source_item"] = relationships["source_item"].astype(str)
    relationships = relationships.merge(
        items[["item_id", "period"]],
        left_on="source_item",
        right_on="item_id",
        how="inner",
    )

    rows = []
    for period, period_items in items.groupby("period"):
        period_relationships = relationships[relationships["period"] == period]
        graph = build_dependency_graph(
            period_relationships,
            squads=period_items["team"].dropna().astype(str).unique().tolist(),
        )
        external = int(graph.size(weight="weight"))
        internal = int(
            (period_relationships["source_squad"] == period_relationships["target_squad"]).sum()
        )

        rows.append(
            {
                "period": period,
                "active_squads": int(period_items["team"].nunique()),
                "items_created": int(len(period_items)),
                "item_dependencies": external,
                "internal_dependencies": internal,
                "flow_fragility_index": round(compute_flow_fragility_index(graph), 4),
                "coordination_cost_index": round(compute_coordination_cost_index(graph), 4),
                "external_dependency_ratio": round(compute_external_dependency_ratio(graph), 4),
                "reliable": external >= MIN_DEPENDENCIES_PER_PERIOD,
            }
        )

    return pd.DataFrame(rows).sort_values("period").reset_index(drop=True)


def describe_trend(
    trend: pd.DataFrame,
    partial_scope: bool = False,
    from_jira_extraction: bool = False,
) -> list[str]:
    """
    Resumo da tendência, com os avisos que mudam a leitura:

    - partial_scope: há squads vistas só por links. Os índices de cada
      período descrevem o recorte, não a organização.
    - from_jira_extraction: os dados vieram do conector. Se o JQL filtrou
      por data de atualização (updated >= ...), os períodos antigos só têm
      os itens que ainda estavam em movimento, o que distorce a comparação.
    """
    lines = _describe_trend_values(trend)

    if partial_scope:
        lines.append(
            "Partial scope: each period describes the extracted slice, not the whole "
            "organization."
        )
    if from_jira_extraction:
        lines.append(
            "If the extraction JQL filters by update date (updated >= ...), older periods "
            "only contain items that were still being worked on, which can create a trend "
            "that is not real. To compare periods, extract with a creation date filter "
            "(created >= ...)."
        )
    return lines


def _describe_trend_values(trend: pd.DataFrame) -> list[str]:
    reliable = trend[trend["reliable"]] if not trend.empty else trend

    if len(reliable) < 2:
        return [
            "Not enough periods with at least "
            f"{MIN_DEPENDENCIES_PER_PERIOD} dependencies between squads to read a trend."
        ]

    first, last = reliable.iloc[0], reliable.iloc[-1]
    lines = []

    def direction(before: float, after: float, up: str, down: str) -> str:
        if abs(after - before) < 0.02:
            return "stayed stable"
        return up if after > before else down

    lines.append(
        f"From {first['period']} to {last['period']}, fragility (FFI) "
        f"{direction(first['flow_fragility_index'], last['flow_fragility_index'], 'went up', 'went down')} "
        f"({first['flow_fragility_index']:.2f} to {last['flow_fragility_index']:.2f})."
    )
    lines.append(
        f"The share of dependencies crossing squad boundaries "
        f"{direction(first['external_dependency_ratio'], last['external_dependency_ratio'], 'went up', 'went down')} "
        f"({first['external_dependency_ratio'] * 100:.0f}% to {last['external_dependency_ratio'] * 100:.0f}%)."
    )

    skipped = int((~trend["reliable"]).sum())
    if skipped:
        lines.append(
            f"{skipped} period(s) with fewer than {MIN_DEPENDENCIES_PER_PERIOD} dependencies "
            "are shown but not used in this reading."
        )
    return lines


def export_trend_chart(trend: pd.DataFrame, output_file: str | Path) -> Path | None:
    if trend.empty or len(trend) < 2:
        return None

    output_path = Path(output_file)
    metrics = [
        ("flow_fragility_index", "Flow Fragility (FFI)"),
        ("coordination_cost_index", "Coordination Cost (CCI)"),
        ("external_dependency_ratio", "Cross-squad dependency ratio"),
    ]

    figure, axes = plt.subplots(
        len(metrics), 1, figsize=(LAYOUT.figure_width, 8), sharex=True
    )
    positions = range(len(trend))

    for axis, (column, label) in zip(axes, metrics):
        axis.plot(positions, trend[column], color=PALETTE.light_gray, linewidth=1.5, zorder=1)
        reliable = trend["reliable"].tolist()
        axis.scatter(
            [p for p, ok in zip(positions, reliable) if ok],
            [v for v, ok in zip(trend[column], reliable) if ok],
            color=PALETTE.blue,
            s=36,
            zorder=2,
            label="Enough dependencies",
        )
        axis.scatter(
            [p for p, ok in zip(positions, reliable) if not ok],
            [v for v, ok in zip(trend[column], reliable) if not ok],
            facecolors="none",
            edgecolors=PALETTE.mid_gray,
            s=36,
            zorder=2,
            label=f"Fewer than {MIN_DEPENDENCIES_PER_PERIOD} dependencies",
        )
        axis.set_ylabel(label, fontsize=TYPOGRAPHY.label_size)
        axis.spines[["top", "right"]].set_visible(False)

    axes[0].legend(loc="upper left", fontsize=TYPOGRAPHY.legend_size, frameon=False)

    step = max(1, len(trend) // 16)
    axes[-1].set_xticks(list(positions)[::step])
    axes[-1].set_xticklabels(trend["period"].tolist()[::step], rotation=45, ha="right")

    figure.suptitle(
        build_standard_title("System Indices Over Time"),
        fontsize=TYPOGRAPHY.title_size,
        fontweight=TYPOGRAPHY.title_weight,
    )
    axes[0].set_title(
        build_standard_subtitle(
            "Each dependency is dated by when the dependent item was created."
        ),
        fontsize=TYPOGRAPHY.subtitle_size,
        color=PALETTE.mid_gray,
    )

    figure.tight_layout()
    figure.savefig(output_path, dpi=LAYOUT.dpi)
    plt.close(figure)
    return output_path
