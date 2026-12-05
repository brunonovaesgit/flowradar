from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from flowradar.metrics.system_metrics import (
    classify_coordination_cost,
    classify_flow_fragility,
)


def _read_json(file_path: Path) -> dict:
    """
    Lê um arquivo JSON e devolve dicionário vazio se ele não existir.
    """
    if not file_path.exists():
        return {}

    with file_path.open("r", encoding="utf-8") as file:
        return json.load(file)


def _read_csv(file_path: Path) -> pd.DataFrame:
    """
    Lê um CSV com suporte a UTF-8 BOM.
    Se o arquivo não existir, devolve DataFrame vazio.
    """
    if not file_path.exists():
        return pd.DataFrame()

    return pd.read_csv(file_path, encoding="utf-8-sig")


def _build_table_html(df: pd.DataFrame, max_rows: int = 10) -> str:
    """
    Converte um DataFrame em tabela HTML simples para o relatório.
    """
    if df.empty:
        return "<p class='empty'>No data available.</p>"

    safe_df = df.head(max_rows).copy()

    return safe_df.to_html(
        index=False,
        classes="flowradar-table",
        border=0,
        justify="left",
    )


def _image_block(title: str, image_name: str, subtitle: str = "") -> str:
    """
    Gera um card padrão com título, subtítulo e imagem.
    """
    return f"""
    <section class="card">
        <h2>{title}</h2>
        <p class="section-subtitle">{subtitle}</p>
        <img src="{image_name}" alt="{title}" class="chart-image" />
    </section>
    """


def _extract_simulated_squad_from_report_name(file_name: str) -> str | None:
    """
    Extrai a squad do nome do relatório, se ele seguir o padrão:
    flowradar_report_simulation_<SQUAD>.html
    """
    prefix = "flowradar_report_simulation_"
    suffix = ".html"

    if file_name.startswith(prefix) and file_name.endswith(suffix):
        return file_name[len(prefix) : -len(suffix)]

    return None


def _format_list_as_html(items: list[str]) -> str:
    """
    Formata uma lista simples para exibição no relatório.
    """
    if not items:
        return "<span class='muted'>None</span>"

    return ", ".join(items)


def _lookup_structural_criticality_score(
    structural_metrics: pd.DataFrame,
    squad: str,
) -> float:
    """
    Busca o structural_criticality_score de uma squad.
    """
    if structural_metrics.empty or "squad" not in structural_metrics.columns:
        return 0.0

    if "structural_criticality_score" not in structural_metrics.columns:
        return 0.0

    row = structural_metrics.loc[structural_metrics["squad"] == squad]

    if row.empty:
        return 0.0

    return float(row.iloc[0]["structural_criticality_score"])


def _normalize_impact_score(raw_impact_score: float) -> float:
    """
    Normaliza o impact_score para a faixa 0..1.

    Como os cenários atuais já saem em uma escala relativamente
    controlada, aqui usamos um clamp simples em 1.0 para manter
    a leitura executiva objetiva.
    """
    if raw_impact_score <= 0:
        return 0.0

    return min(raw_impact_score, 1.0)


def _build_system_insight(
    flow_fragility_index: float,
    coordination_cost_index: float,
) -> str:
    """
    Gera leitura executiva do sistema (nível diretoria).
    """

    if flow_fragility_index == 0.0 and coordination_cost_index == 0.0:
        return "<p class='muted'>System-level insights unavailable.</p>"

    insights: list[str] = []

    # -----------------------------
    # 1. DIAGNÓSTICO DE FRAGILIDADE
    # -----------------------------
    ffi_level = classify_flow_fragility(flow_fragility_index)
    cci_level = classify_coordination_cost(coordination_cost_index)

    if ffi_level == "high":
        fragility = "highly fragile"
        fragility_msg = (
            "The system shows a strong concentration of critical dependencies "
            "in a small number of squads, creating structural fragility."
        )
    elif ffi_level == "moderate":
        fragility = "moderately fragile"
        fragility_msg = (
            "Critical dependencies are partially distributed, but there are "
            "still relevant concentration points that can act as bottlenecks."
        )
    else:
        fragility = "resilient"
        fragility_msg = (
            "Critical dependencies are well distributed across squads, "
            "indicating a structurally resilient system."
        )

    # -----------------------------
    # 2. DIAGNÓSTICO DE COORDENAÇÃO
    # -----------------------------
    if cci_level == "high":
        coordination_msg = (
            "Coordination cost is high, meaning squads depend heavily on each other "
            "to deliver value."
        )
    elif cci_level == "moderate":
        coordination_msg = (
            "Coordination cost is moderate, requiring regular alignment between squads."
        )
    else:
        coordination_msg = (
            "Coordination cost is low, enabling greater autonomy and faster delivery cycles."
        )

    # -----------------------------
    # 3. IMPLICAÇÃO EXECUTIVA
    # -----------------------------
    if ffi_level != "low" and cci_level == "high":
        implication = (
            "This combination increases the risk of systemic delays, "
            "as critical squads become overloaded and dependencies amplify coordination overhead."
        )
    elif ffi_level == "low" and cci_level == "low":
        implication = (
            "The system is well balanced, with good autonomy and low structural risk."
        )
    else:
        implication = (
            "There is a balance between autonomy and coordination, "
            "but attention is required to prevent future bottlenecks."
        )

    # -----------------------------
    # 4. RECOMENDAÇÃO
    # -----------------------------
    if ffi_level == "high":
        recommendation = "Reduce dependency concentration and redistribute responsibilities."
    elif cci_level == "high":
        recommendation = "Simplify dependency chains and improve decoupling between squads."
    else:
        recommendation = "Maintain current structure and monitor dependency evolution."

    return f"""
    <div style="line-height:1.6;">
        <p><b>System condition:</b> {fragility}</p>
        <p>{fragility_msg}</p>
        <p>{coordination_msg}</p>

        <div style="margin-top:12px; padding:12px; background:#F8FAFC; border-radius:10px;">
            <b>Executive implication:</b>
            <p style="margin:6px 0 0;">{implication}</p>
        </div>

        <div style="margin-top:12px;">
            <b>Recommendation:</b>
            <p style="margin:6px 0 0;">{recommendation}</p>
        </div>
    </div>
    """


def _format_p_value(p_value) -> str:
    if p_value is None:
        return "-"
    if float(p_value) < 0.0001:
        return "&lt; 0.0001"
    return f"{float(p_value):.4f}"


def _build_trend_block(output_path: Path) -> str:
    insights_file = output_path / "system_trend_insights.json"
    if not insights_file.exists():
        return ""

    payload = _read_json(insights_file)
    insights = "".join(f"<li>{line}</li>" for line in payload.get("insights", []))
    image_html = (
        '<img src="system_trend.png" alt="System indices over time" class="chart-image" />'
        if (output_path / "system_trend.png").exists()
        else ""
    )

    return f"""
        <section class="card">
            <h2>System Indices Over Time</h2>
            <p class="section-subtitle">
                Fragility, coordination cost and cross-squad dependencies per {payload.get("period", "period")}.
                Full table in system_trend.csv.
            </p>
            <ul>{insights}</ul>
            {image_html}
        </section>
    """


def _build_group_block(output_path: Path) -> str:
    """
    Seção de clusters e tribos: as fronteiras atuais seguem as
    dependências reais?
    """
    summary_file = output_path / "group_summary.json"
    if not summary_file.exists():
        return ""

    summary = _read_json(summary_file)
    insights = "".join(
        f"<li>{line}</li>"
        for level in ("cluster", "tribe")
        for line in summary.get(level, {}).get("insights", [])
    )
    cluster_table = _read_csv(output_path / "cluster_metrics.csv")
    cluster_table_html = (
        ""
        if summary.get("cluster", {}).get("one_squad_per_group")
        else _build_table_html(cluster_table, max_rows=15)
    )

    return f"""
        <section class="card">
            <h2>Clusters and Tribes</h2>
            <p class="section-subtitle">
                Do the current boundaries follow how work actually depends?
                Dependencies counted between items of different squads.
            </p>
            <ul>{insights}</ul>
            {cluster_table_html}
            <p class="section-subtitle">
                suggested_grouping.csv groups squads by their real dependencies. It is a mirror
                of how work flows today, not a reorganization proposal.
            </p>
        </section>
    """


def _build_flow_time_block(output_path: Path) -> str:
    """
    Seção de tempo de fluxo. Só aparece quando a análise foi gerada,
    ou seja, quando os work items têm datas.
    """
    summary_file = output_path / "flow_time_summary.json"
    if not summary_file.exists():
        return ""

    summary = _read_json(summary_file)
    labels = {
        "cross_squad": "Depends on another squad",
        "internal": "Depends only on own squad",
        "none": "No dependency",
    }
    sample_labels = {
        "solid": "solid",
        "indicative": "indicative (small sample)",
        "insufficient": "insufficient",
    }

    rows = []
    for metric_key, metric_label in [("lead_time", "Lead time"), ("cycle_time", "Cycle time")]:
        groups = summary.get(metric_key, {}).get("groups", {})
        for profile in ["cross_squad", "internal", "none"]:
            group = groups.get(profile)
            if not group:
                continue
            ratio = group.get("times_slower_than_none")
            p_value = group.get("p_value_vs_none")
            rows.append(
                "<tr>"
                f"<td>{metric_label}</td>"
                f"<td>{labels[profile]}</td>"
                f"<td>{group['items']}</td>"
                f"<td>{group['median_days'] if group['median_days'] is not None else '-'}</td>"
                f"<td>{group['p85_days'] if group['p85_days'] is not None else '-'}</td>"
                f"<td>{f'{ratio}x' if ratio is not None else '-'}</td>"
                f"<td>{_format_p_value(p_value)}</td>"
                f"<td>{sample_labels[group['sample']]}</td>"
                "</tr>"
            )

    insights = "".join(f"<li>{line}</li>" for line in summary.get("insights", []))

    within = summary.get("lead_time_within_team", {})
    within_rows = "".join(
        "<tr>"
        f"<td>{team['team']}</td>"
        f"<td>{team['cross_squad_items']}</td>"
        f"<td>{team['cross_squad_median_days']}</td>"
        f"<td>{team['no_dependency_items']}</td>"
        f"<td>{team['no_dependency_median_days']}</td>"
        f"<td>{team['times_slower']}x</td>"
        f"<td>{_format_p_value(team['p_value'])}</td>"
        "</tr>"
        for team in within.get("teams", [])
    )
    within_html = (
        f"""
            <h3>Same team comparison (lead time)</h3>
            <p class="section-subtitle">
                Each team compared only with itself, so differences in pace between teams
                do not inflate the effect. Teams need at least 10 items in each group.
            </p>
            <table class="flowradar-table">
                <thead><tr>
                    <th>Team</th><th>Items depending on another squad</th><th>Median</th>
                    <th>Items with no dependency</th><th>Median</th><th>Ratio</th><th>p-value</th>
                </tr></thead>
                <tbody>{within_rows}</tbody>
            </table>
        """
        if within_rows
        else ""
    )

    image_exists = (output_path / "flow_time_by_dependency.png").exists()
    image_html = (
        '<img src="flow_time_by_dependency.png" alt="Flow time by dependency" class="chart-image" />'
        if image_exists
        else ""
    )

    return f"""
        <section class="card">
            <h2>Flow Time and Dependencies</h2>
            <p class="section-subtitle">
                Do items that depend on other squads take longer? Times in days.
                p-value: Mann-Whitney test against items with no dependency.
            </p>
            <ul>{insights}</ul>
            <table class="flowradar-table">
                <thead><tr>
                    <th>Measure</th><th>Group</th><th>Items</th><th>Median</th>
                    <th>P85</th><th>vs. no dependency</th><th>p-value</th><th>Sample</th>
                </tr></thead>
                <tbody>{''.join(rows)}</tbody>
            </table>
            {within_html}
            {image_html}
            <p class="section-subtitle">
                Association, not proof of cause: items that need other teams may also be
                larger or more complex.
            </p>
        </section>
    """


def _get_kpi_color(value: float, metric: str) -> str:
    """
    Define cor baseada no risco do KPI.
    """

    level_colors = {
        "high": "#D62728",  # vermelho
        "moderate": "#F28E2B",  # laranja
        "low": "#2CA02C",  # verde
    }

    if metric == "ffi":
        return level_colors[classify_flow_fragility(value)]

    if metric == "cci":
        return level_colors[classify_coordination_cost(value)]

    return "#4C78A8"


def _build_explain_impact_block(
    explanation: dict,
    structural_criticality_score: float = 0.0,
    simulated_impact_score: float = 0.0,
) -> str:
    """
    Gera o bloco executivo de Explain Impact para relatórios de simulação.
    """
    if not explanation:
        return ""

    if explanation.get("error"):
        return f"""
        <section class="card">
            <h2>Explain Impact</h2>
            <p class="section-subtitle">Impact analysis unavailable.</p>
            <p class="empty">{explanation["error"]}</p>
        </section>
        """

    squad = explanation.get("squad", "-")
    direct_dependents = explanation.get("direct_dependents", [])
    direct_dependencies = explanation.get("direct_dependencies", [])
    in_degree = explanation.get("in_degree", 0)
    out_degree = explanation.get("out_degree", 0)
    betweenness = float(explanation.get("betweenness_centrality", 0.0))
    cascade_impact = explanation.get("cascade_impact", [])

    cascade_count = len(cascade_impact)
    cascade_score = min(cascade_count / 10.0, 1.0)
    # impact_score já vem entre 0 e 1 (fração de squads afetadas)
    impact_score_normalized = _normalize_impact_score(simulated_impact_score)

    explain_score = (
        float(structural_criticality_score) * 0.5
        + cascade_score * 0.2
        + impact_score_normalized * 0.3
    )

    if explain_score >= 0.8:
        level = "CRÍTICO"
        color = "#D62728"
    elif explain_score >= 0.6:
        level = "ALTO IMPACTO"
        color = "#F28E2B"
    elif explain_score >= 0.4:
        level = "MODERADO"
        color = "#E3B505"
    else:
        level = "BAIXO"
        color = "#2CA02C"

    insights: list[str] = []

    if structural_criticality_score >= 0.8:
        insights.append("A squad ocupa posição estrutural crítica na rede.")

    if impact_score_normalized >= 0.5:
        insights.append("A remoção simulada gera disrupção sistêmica relevante.")

    if betweenness > 0.10:
        insights.append(
            "Atua como ponte relevante entre diferentes partes do fluxo."
        )

    # Convenção: in_degree = squads que dependem desta;
    # out_degree = squads das quais esta depende.
    if in_degree >= out_degree and in_degree >= 5:
        insights.append(
            "Alta responsabilidade sistêmica: múltiplas squads dependem desta."
        )

    if out_degree > in_degree and out_degree >= 5:
        insights.append(
            "Alta dependência externa: risco de bloqueio por outras squads."
        )

    if cascade_count >= 5:
        insights.append(
            "Possui alto potencial de efeito cascata na organização."
        )

    if not insights:
        insights.append("Impacto estrutural mais localizado e controlado.")

    recommendations: list[str] = []

    if level in ["CRÍTICO", "ALTO IMPACTO"]:
        recommendations.append("Reduzir acoplamento estrutural entre squads.")
        recommendations.append(
            "Criar contingência operacional para falhas ou atrasos."
        )
        recommendations.append(
            "Distribuir responsabilidades hoje concentradas nessa squad."
        )
    elif level == "MODERADO":
        recommendations.append(
            "Monitorar a evolução das dependências ao longo do tempo."
        )
        recommendations.append(
            "Evitar crescimento descontrolado de acoplamento."
        )
    else:
        recommendations.append(
            "Manter monitoramento contínuo da criticidade estrutural."
        )
        recommendations.append(
            "Preservar autonomia e evitar centralização futura."
        )

    return f"""
    <section class="card">
        <h2>Explain Impact</h2>
        <p class="section-subtitle">
            Avaliação executiva da criticidade estrutural da squad.
        </p>

        <div style="margin-bottom:16px;">
            <span style="
                background:{color};
                color:white;
                padding:6px 12px;
                border-radius:8px;
                font-weight:bold;
                font-size:14px;
            ">
                {level}
            </span>
        </div>

        <div class="explain-grid">
            <div class="explain-item">
                <div class="explain-label">Squad</div>
                <div class="explain-value">{squad}</div>
            </div>
            <div class="explain-item">
                <div class="explain-label">In degree</div>
                <div class="explain-value">{in_degree}</div>
            </div>
            <div class="explain-item">
                <div class="explain-label">Out degree</div>
                <div class="explain-value">{out_degree}</div>
            </div>
            <div class="explain-item">
                <div class="explain-label">Centralidade</div>
                <div class="explain-value">{round(betweenness, 3)}</div>
            </div>
        </div>

        <div class="explain-grid">
            <div class="explain-item">
                <div class="explain-label">Criticality score</div>
                <div class="explain-value">{round(structural_criticality_score, 3)}</div>
            </div>
            <div class="explain-item">
                <div class="explain-label">Simulation impact</div>
                <div class="explain-value">{round(simulated_impact_score, 3)}</div>
            </div>
            <div class="explain-item">
                <div class="explain-label">Cascade impact</div>
                <div class="explain-value">{cascade_count}</div>
            </div>
            <div class="explain-item">
                <div class="explain-label">Explain score</div>
                <div class="explain-value">{round(explain_score, 3)}</div>
            </div>
        </div>

        <div class="explain-section">
            <div class="explain-label">Direct dependents</div>
            <div class="explain-text">{_format_list_as_html(direct_dependents)}</div>
        </div>

        <div class="explain-section">
            <div class="explain-label">Direct dependencies</div>
            <div class="explain-text">{_format_list_as_html(direct_dependencies)}</div>
        </div>

        <div class="explain-section">
            <div class="explain-label">Impacto em cascata</div>
            <div class="explain-text">{cascade_count} squads potencialmente afetadas</div>
        </div>

        <div class="explain-summary">
            <div class="explain-label">Leitura executiva</div>
            <p>{" ".join(insights)}</p>
        </div>

        <div class="explain-summary">
            <div class="explain-label">Recomendação</div>
            <ul>
                {''.join(f"<li>{r}</li>" for r in recommendations)}
            </ul>
        </div>
    </section>
    """


def generate_executive_report(
    output_dir: str | Path,
    file_name: str = "flowradar_report.html",
) -> Path:
    """
    Gera o relatório executivo HTML do FlowRadar.

    O relatório pode funcionar em dois modos:
    - baseline
    - simulação (quando o nome do arquivo indicar uma squad simulada)
    """
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)

    summary = _read_json(output_path / "summary.json")
    system_summary = _read_json(output_path / "system_summary.json")

    structural_metrics = _read_csv(output_path / "structural_metrics.csv")
    risk_analysis = _read_csv(output_path / "risk_analysis.csv")

    top_structural = (
        structural_metrics.sort_values(
            by="structural_criticality_score",
            ascending=False,
        ).head(5)
        if not structural_metrics.empty
        else pd.DataFrame()
    )

    top_risks = (
        risk_analysis.sort_values(
            by="risk_score",
            ascending=False,
        ).head(5)
        if not risk_analysis.empty
        else pd.DataFrame()
    )

    total_squads = summary.get("total_squads", "-")
    total_dependencies = summary.get("total_dependencies", "-")
    top_bottleneck = summary.get("top_bottleneck", "-")
    top_bottleneck_score = summary.get("top_bottleneck_score", "-")

    flow_fragility_index = float(
        system_summary.get("flow_fragility_index", 0)
    )
    coordination_cost_index = float(
        system_summary.get("coordination_cost_index", 0)
    )

    def _as_percent(value) -> str:
        if value is None:
            return "-"
        return f"{float(value) * 100:.0f}%"

    external_dependency_ratio_label = _as_percent(
        system_summary.get("external_dependency_ratio")
    )
    top_share_label = _as_percent(
        system_summary.get("top_20pct_dependency_share")
    )

    partial_squads = system_summary.get("partial_scope_squads") or []
    partial_scope_block = (
        f"""
        <section class="card" style="border-left: 4px solid #F28E2B;">
            <h2>Partial scope</h2>
            <p>
                {len(partial_squads)} squad(s) appear only through links with the extracted
                scope: {", ".join(partial_squads)}. Their dependencies with the rest of the
                organization were not read, so the criticality ranking and the system indices
                describe this slice, not the whole organization. Flow times compare items
                within the same team and are not affected.
            </p>
        </section>
        """
        if partial_squads
        else ""
    )

    flow_time_block = _build_flow_time_block(output_path)
    group_block = _build_group_block(output_path)
    trend_block = _build_trend_block(output_path)

    # Esse bloco precisa existir sempre, com ou sem simulação.
    system_insight_html = _build_system_insight(
        flow_fragility_index=flow_fragility_index,
        coordination_cost_index=coordination_cost_index,
    )

    simulated_squad = _extract_simulated_squad_from_report_name(file_name)

    impact_block = ""
    explain_impact_block = ""

    if simulated_squad:
        impact_image_name = f"dependency_graph_impact_{simulated_squad}.png"
        impact_image_path = output_path / impact_image_name

        if impact_image_path.exists():
            impact_block = _image_block(
                title="Impact Simulation",
                image_name=impact_image_name,
                subtitle=(
                    f"Simulation of structural impact after removing "
                    f"{simulated_squad}."
                ),
            )

        explanation_file = (
            output_path / f"impact_explanation_{simulated_squad}.json"
        )
        explanation = _read_json(explanation_file)

        simulation_file = (
            output_path / f"impact_simulation_{simulated_squad}.json"
        )
        simulation_result = _read_json(simulation_file)
        simulated_impact_score = float(
            simulation_result.get("impact_score", 0.0)
        )

        if explanation:
            structural_score = _lookup_structural_criticality_score(
                structural_metrics=structural_metrics,
                squad=simulated_squad,
            )

            explain_impact_block = _build_explain_impact_block(
                explanation=explanation,
                structural_criticality_score=structural_score,
                simulated_impact_score=simulated_impact_score,
            )

    html = f"""
<!DOCTYPE html>
<html lang="en">
<head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width=device-width, initial-scale=1" />
    <title>FlowRadar Report</title>
    <style>
        :root {{
            --blue: #4C78A8;
            --orange: #F28E2B;
            --red: #D62728;
            --dark-gray: #2F2F2F;
            --mid-gray: #666666;
            --light-gray: #EAEAEA;
            --white: #FFFFFF;
            --bg: #F7F8FA;
        }}

        * {{
            box-sizing: border-box;
        }}

        body {{
            margin: 0;
            padding: 0;
            font-family: Arial, Helvetica, sans-serif;
            background: var(--bg);
            color: var(--dark-gray);
        }}

        .container {{
            width: min(1200px, 92%);
            margin: 32px auto 48px;
        }}

        .hero {{
            background: var(--white);
            border-radius: 18px;
            padding: 28px 32px;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.06);
            margin-bottom: 24px;
        }}

        .hero h1 {{
            margin: 0 0 8px;
            font-size: 32px;
        }}

        .hero p {{
            margin: 0;
            color: var(--mid-gray);
            font-size: 16px;
        }}

        .kpis {{
            display: grid;
            grid-template-columns: repeat(6, minmax(0, 1fr));
            gap: 16px;
            margin-top: 24px;
        }}

        .kpi {{
            background: var(--white);
            border-radius: 16px;
            padding: 20px;
            box-shadow: 0 4px 14px rgba(0, 0, 0, 0.05);
        }}

        .kpi-label {{
            font-size: 13px;
            color: var(--mid-gray);
            margin-bottom: 8px;
        }}

        .kpi-value {{
            font-size: 28px;
            font-weight: bold;
        }}

        .grid-2 {{
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 20px;
            margin-top: 24px;
        }}

        .grid-1 {{
            display: grid;
            grid-template-columns: 1fr;
            gap: 20px;
            margin-top: 24px;
        }}

        .card {{
            background: var(--white);
            border-radius: 18px;
            padding: 22px 24px;
            box-shadow: 0 6px 18px rgba(0, 0, 0, 0.06);
            overflow: hidden;
        }}

        .card h2 {{
            margin: 0 0 8px;
            font-size: 22px;
        }}

        .section-subtitle {{
            margin: 0 0 16px;
            color: var(--mid-gray);
            font-size: 14px;
        }}

        .chart-image {{
            width: 100%;
            height: auto;
            border-radius: 12px;
            border: 1px solid var(--light-gray);
            background: var(--white);
        }}

        .flowradar-table {{
            width: 100%;
            border-collapse: collapse;
            font-size: 14px;
        }}

        .flowradar-table th {{
            text-align: left;
            background: #F1F4F8;
            padding: 10px 12px;
        }}

        .flowradar-table td {{
            padding: 10px 12px;
            border-top: 1px solid #ECEFF3;
        }}

        .explain-grid {{
            display: grid;
            grid-template-columns: repeat(4, minmax(0, 1fr));
            gap: 14px;
            margin-bottom: 18px;
        }}

        .explain-item {{
            background: #F8FAFC;
            border: 1px solid #EDF1F5;
            border-radius: 12px;
            padding: 14px;
        }}

        .explain-label {{
            font-size: 12px;
            color: var(--mid-gray);
            margin-bottom: 6px;
            font-weight: bold;
            text-transform: uppercase;
            letter-spacing: 0.02em;
        }}

        .explain-value {{
            font-size: 20px;
            font-weight: bold;
        }}

        .explain-section {{
            margin-top: 14px;
        }}

        .explain-text {{
            margin-top: 6px;
            font-size: 14px;
            line-height: 1.5;
        }}

        .explain-summary {{
            margin-top: 18px;
            padding: 16px;
            border-radius: 12px;
            background: #F8FAFC;
            border: 1px solid #EDF1F5;
        }}

        .explain-summary p {{
            margin: 8px 0 0;
            line-height: 1.6;
        }}

        .muted {{
            color: var(--mid-gray);
            font-style: italic;
        }}

        .empty {{
            color: var(--mid-gray);
            font-style: italic;
        }}

        .footer {{
            margin-top: 24px;
            text-align: center;
            color: var(--mid-gray);
            font-size: 13px;
        }}

        @media (max-width: 1100px) {{
            .kpis {{
                grid-template-columns: repeat(3, minmax(0, 1fr));
            }}
        }}

        @media (max-width: 900px) {{
            .grid-2 {{
                grid-template-columns: 1fr;
            }}

            .kpis {{
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }}

            .explain-grid {{
                grid-template-columns: repeat(2, minmax(0, 1fr));
            }}
        }}

        @media (max-width: 560px) {{
            .kpis {{
                grid-template-columns: 1fr;
            }}

            .explain-grid {{
                grid-template-columns: 1fr;
            }}

            .hero h1 {{
                font-size: 26px;
            }}
        }}
    </style>
</head>
<body>
    <div class="container">
        <section class="hero">
            <h1>FlowRadar — Report</h1>
            <p>
                Systemic analysis of organizational dependencies, structural criticality, and operational risk.
            </p>

            <div class="kpis">
                <div class="kpi">
                    <div class="kpi-label">Total squads</div>
                    <div class="kpi-value">{total_squads}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Dependencies between squads</div>
                    <div class="kpi-value">{total_dependencies}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Top bottleneck</div>
                    <div class="kpi-value">{top_bottleneck}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Bottleneck score</div>
                    <div class="kpi-value">{top_bottleneck_score}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Flow Fragility</div>
                    <div class="kpi-value" style="color:{_get_kpi_color(flow_fragility_index, 'ffi')}">
                        {round(flow_fragility_index, 3)}
                    </div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Coordination Cost</div>
                    <div class="kpi-value" style="color:{_get_kpi_color(coordination_cost_index, 'cci')}">
                        {round(coordination_cost_index, 2)}
                    </div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Cross-squad dependencies</div>
                    <div class="kpi-value">{external_dependency_ratio_label}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Effective critical squads</div>
                    <div class="kpi-value">{system_summary.get("effective_critical_squads", "-")}</div>
                </div>
                <div class="kpi">
                    <div class="kpi-label">Share on top 20% squads</div>
                    <div class="kpi-value">{top_share_label}</div>
                </div>
            </div>
        </section>

        {partial_scope_block}

        <section class="card">
            <h2>System Overview</h2>
            <p class="section-subtitle">
                High-level interpretation of system fragility and coordination cost.
            </p>
            {system_insight_html}
        </section>

        {flow_time_block}

        {group_block}

        {trend_block}

        <div class="grid-2">
            <section class="card">
                <h2>Top Structural Criticality</h2>
                <p class="section-subtitle">
                    Highest structural criticality scores in the dependency network.
                </p>
                {_build_table_html(top_structural)}
            </section>

            <section class="card">
                <h2>Top Organizational Risks</h2>
                <p class="section-subtitle">
                    Highest risk scores based on structural criticality and dependency concentration.
                </p>
                {_build_table_html(top_risks)}
            </section>
        </div>

        <div class="grid-2">
            {_image_block(
                title="Criticality Ranking",
                image_name="criticality_ranking.png",
                subtitle="Relative structural importance of squads in the dependency network.",
            )}

            {_image_block(
                title="Dependency Heatmap",
                image_name="dependency_heatmap.png",
                subtitle="Rows represent dependent squads; columns represent providers.",
            )}
        </div>

        <div class="grid-2">
            {_image_block(
                title="Executive Dependency Graph",
                image_name="dependency_graph.png",
                subtitle="Node size reflects structural criticality; edge width reflects dependency volume.",
            )}

            {impact_block}
        </div>

        <div class="grid-1">
            {explain_impact_block}
        </div>

        <div class="footer">
            Generated automatically by FlowRadar
        </div>
    </div>
</body>
</html>
"""

    report_file = output_path / file_name
    report_file.write_text(html, encoding="utf-8")

    return report_file