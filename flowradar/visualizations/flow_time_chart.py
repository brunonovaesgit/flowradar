from __future__ import annotations

from pathlib import Path

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from matplotlib.ticker import FuncFormatter, NullFormatter

from flowradar.visualizations.visual_style import (
    LAYOUT,
    PALETTE,
    TYPOGRAPHY,
    build_standard_subtitle,
    build_standard_title,
)

PROFILE_LABELS = {
    "cross_squad": "Depends on another squad",
    "internal": "Depends only on own squad",
    "none": "No dependency",
}
PROFILE_COLORS = {
    "cross_squad": PALETTE.red,
    "internal": PALETTE.orange,
    "none": PALETTE.blue,
}


def export_flow_time_chart(
    flow_items: pd.DataFrame,
    output_file: str | Path,
    metric: str = "lead_time_days",
) -> Path | None:
    """
    Distribuição do tempo por perfil de dependência.

    Escala logarítmica, porque tempos de entrega têm cauda longa: um
    eixo linear esconderia a diferença entre medianas. Cada ponto é um
    item; a linha preta marca a mediana do grupo.
    """
    output_path = Path(output_file)
    profiles = ["none", "internal", "cross_squad"]

    groups = {
        profile: flow_items.loc[
            flow_items["dependency_profile"] == profile, metric
        ].dropna()
        for profile in profiles
    }
    groups = {k: v[v > 0] for k, v in groups.items() if len(v[v > 0])}

    if not groups:
        return None

    figure, axis = plt.subplots(figsize=(LAYOUT.figure_width, 6))
    rng = np.random.default_rng(seed=7)

    for row, (profile, values) in enumerate(groups.items()):
        jitter = rng.uniform(-0.18, 0.18, size=len(values))
        axis.scatter(
            values,
            np.full(len(values), row) + jitter,
            s=10 if len(values) > 200 else 28,
            alpha=0.25 if len(values) > 200 else 0.8,
            color=PROFILE_COLORS[profile],
            edgecolors="none",
        )
        median = values.median()
        axis.plot([median, median], [row - 0.3, row + 0.3], color=PALETTE.dark_gray, linewidth=2.5)
        axis.text(
            median,
            row + 0.36,
            f"median {median:.0f} days",
            ha="center",
            va="bottom",
            fontsize=TYPOGRAPHY.label_size,
            color=PALETTE.dark_gray,
        )

    axis.set_yticks(range(len(groups)))
    axis.set_yticklabels(
        [f"{PROFILE_LABELS[p]}\n(n = {len(v)})" for p, v in groups.items()],
        fontsize=TYPOGRAPHY.label_size,
    )
    axis.set_xscale("log")
    plain_days = FuncFormatter(lambda value, _: f"{value:g}")
    axis.xaxis.set_major_formatter(plain_days)
    low, high = axis.get_xlim()
    # Rótulos intermediários (20, 30, 40...) só quando a escala é curta;
    # em várias ordens de grandeza eles se sobrepõem.
    axis.xaxis.set_minor_formatter(
        plain_days if low > 0 and high / low <= 100 else NullFormatter()
    )
    axis.set_xlabel(
        "Lead time in days (log scale)" if metric == "lead_time_days" else "Cycle time in days (log scale)",
        fontsize=TYPOGRAPHY.label_size,
    )
    axis.set_ylim(-0.6, len(groups) - 0.2)
    axis.spines[["top", "right"]].set_visible(False)

    figure.suptitle(
        build_standard_title("Flow Time by Dependency"),
        fontsize=TYPOGRAPHY.title_size,
        fontweight=TYPOGRAPHY.title_weight,
    )
    axis.set_title(
        build_standard_subtitle(
            "Each dot is a resolved item. Groups below 30 items are indicative only."
        ),
        fontsize=TYPOGRAPHY.subtitle_size,
        color=PALETTE.mid_gray,
    )

    figure.tight_layout()
    figure.savefig(output_path, dpi=LAYOUT.dpi)
    plt.close(figure)
    return output_path
