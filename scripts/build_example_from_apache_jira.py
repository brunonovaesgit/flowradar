"""
Builds the FlowRadar example dataset from a public Apache Jira extraction.

Input: an items CSV extracted from https://issues.apache.org/jira with at least
the columns `chave` (issue key), `projeto` (project key), `componentes`
(components separated by "|") and `links` (links separated by "|", each one
formatted as "<link type>:<entrada|saida>:<other issue key>").

Output (written to data/raw/example):
- example_work_items.csv     item_id, team
- example_relationships.csv  source_item, target_item
- example_team_mapping.csv   team, cluster, tribe

Only structural fields are kept. No titles, descriptions, comments or people
identifiers are written to the example dataset.

Modeling choices:
- team    = first component of the issue. For CASSANDRA, components look like
            "Area/Subarea", so the top-level area is used ("Local/Compaction"
            becomes "Local").
- cluster = Jira project (KAFKA or CASSANDRA)
- tribe   = "Apache"
- Only links that express dependency are used:
  * "Blocker" / "Blocked" (outward: "blocks")
  * "dependent" / "Dependency" / "Dependent" (outward: "depends upon")
  Reference, Duplicate, Cloners and similar links are ignored.
- FlowRadar convention: source_item -> target_item means
  "source_item depends on target_item".

Usage:
    python scripts/build_example_from_apache_jira.py path/to/itens.csv
"""

from __future__ import annotations

import argparse
from pathlib import Path

import pandas as pd

BLOCKING_LINK_TYPES = {"Blocker", "Blocked"}
DEPENDS_ON_LINK_TYPES = {"dependent", "Dependency", "Dependent"}
TRIBE_NAME = "Apache"


def derive_team(project: str, components: str | float) -> str | None:
    if not isinstance(components, str) or not components.strip():
        return None

    first_component = components.split("|")[0].strip()

    if project == "CASSANDRA":
        first_component = first_component.split("/")[0].strip()

    return f"{project.title()} {first_component}"


def parse_dependency_links(items: pd.DataFrame) -> pd.DataFrame:
    rows: list[tuple[str, str]] = []

    for _, item in items[["chave", "links"]].dropna().iterrows():
        for raw_link in str(item["links"]).split("|"):
            parts = raw_link.split(":", 2)
            if len(parts) != 3:
                continue

            link_type, direction, other_key = parts

            if link_type in BLOCKING_LINK_TYPES:
                # outward "blocks": this item blocks the other one,
                # so the other item depends on this item.
                if direction == "saida":
                    rows.append((other_key, item["chave"]))
                else:
                    rows.append((item["chave"], other_key))

            elif link_type in DEPENDS_ON_LINK_TYPES:
                # outward "depends upon": this item depends on the other one.
                if direction == "saida":
                    rows.append((item["chave"], other_key))
                else:
                    rows.append((other_key, item["chave"]))

    relationships = pd.DataFrame(rows, columns=["source_item", "target_item"])
    relationships = relationships[
        relationships["source_item"] != relationships["target_item"]
    ]
    return relationships.drop_duplicates().reset_index(drop=True)


def build_example_dataset(items_csv: Path, output_dir: Path) -> None:
    items = pd.read_csv(items_csv, low_memory=False)

    items["team"] = [
        derive_team(project, components)
        for project, components in zip(items["projeto"], items["componentes"])
    ]
    items = items.dropna(subset=["team"])

    work_items = (
        items[["chave", "team"]]
        .rename(columns={"chave": "item_id"})
        .sort_values("item_id")
        .reset_index(drop=True)
    )

    known_items = set(work_items["item_id"])
    relationships = parse_dependency_links(items)
    relationships = relationships[
        relationships["source_item"].isin(known_items)
        & relationships["target_item"].isin(known_items)
    ].sort_values(["source_item", "target_item"])

    team_mapping = (
        items[["team", "projeto"]]
        .drop_duplicates(subset=["team"])
        .rename(columns={"projeto": "cluster"})
        .assign(tribe=TRIBE_NAME)
        .sort_values(["cluster", "team"])
        .reset_index(drop=True)
    )

    output_dir.mkdir(parents=True, exist_ok=True)
    work_items.to_csv(output_dir / "example_work_items.csv", index=False)
    relationships.to_csv(output_dir / "example_relationships.csv", index=False)
    team_mapping.to_csv(output_dir / "example_team_mapping.csv", index=False)

    print(f"work items   : {len(work_items)}")
    print(f"relationships: {len(relationships)}")
    print(f"teams        : {len(team_mapping)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    parser.add_argument("items_csv", type=Path)
    parser.add_argument(
        "--output",
        type=Path,
        default=Path("data/raw/example"),
    )
    args = parser.parse_args()
    build_example_dataset(args.items_csv, args.output)
