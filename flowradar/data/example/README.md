# Example dataset (public Apache Jira data)

This folder holds a small, real-world dataset so FlowRadar can run right after cloning.

## Source

Issues from the public Apache Software Foundation Jira (https://issues.apache.org/jira), projects **KAFKA** and **CASSANDRA**, covering issues updated in the 12 months before December 2026 or still open at that time.

Only structural fields were kept: issue key, component, dependency links and dates. There are no titles, descriptions, comments or people identifiers in these files.

## How it maps to FlowRadar

| FlowRadar | Apache Jira |
|-----------|-------------|
| `team` | First component of the issue, prefixed by the project (`Kafka streams`, `Cassandra Local`). For Cassandra, only the top-level area of the component is used. |
| `cluster` | Jira project (`KAFKA`, `CASSANDRA`) |
| `tribe` | `Apache` |
| `created_at` | Issue creation |
| `started_at` | First status change out of a waiting status (Open, Triage, Reopened) into a working one (In Progress, Patch Available) |
| `resolved_at` | Resolution date, only for issues resolved as "Fixed". Duplicates, won't fix, epics and sub-tasks have no `resolved_at`, so they do not distort flow times. |
| `source_item -> target_item` | `source_item` depends on `target_item`, taken from "blocks" and "depends upon" links |

Reference, duplicate and clone links are ignored, since they do not express dependency.

## Caveats

- Open source projects are organized by component, not by team. Treat each component as a stand-in for a squad.
- Many links point to issues outside the extraction window and are dropped, so the network is sparse.
- Kafka and Cassandra are separate projects with almost no links between them, so the graph has two separate regions.

## Rebuilding

```bash
python scripts/build_example_from_apache_jira.py path/to/itens.csv --transitions path/to/transicoes.csv
```
