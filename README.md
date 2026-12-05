# FlowRadar — Organizational Flow Diagnostics

## 🧠 Overview

FlowRadar is an analytical model designed to diagnose organizational flow through the lens of **dependencies and system structure**.

Instead of focusing only on execution metrics (like lead time or throughput), FlowRadar reveals:

- where the system actually depends  
- how fragile the structure is  
- how coordination impacts delivery  

It shifts the perspective from managing work to **understanding the system behind it**.

---

## 🔍 What is this?

FlowRadar is not a tool or a dashboard.

It is a model that answers questions such as:

- Where are the real bottlenecks?
- Is the system structurally fragile?
- How much coordination is required to deliver value?

---

## 🚀 Installation

**Requirements:** Python 3.10 or newer. Check with `python3 --version`.

> **macOS:** the `python3` that comes with Apple's developer tools is often 3.9, which is too old. Install a newer one with Homebrew (`brew install python@3.12`) or from [python.org](https://www.python.org/downloads/macos/), then create the virtual environment with it (`python3.12 -m venv venv`).

### Quick install (just use it)

```bash
python3 -m venv venv
source venv/bin/activate          # Windows: venv\Scripts\activate
pip install git+https://github.com/brunonovaesgit/flowradar.git

flowradar run                      # analyzes the bundled example dataset
```

The report is written to `data/outputs/flowradar_report.html`, inside the folder where you ran the command. Run `flowradar --help` to see every command.

### Development install (change the code)

#### 1. Clone the repository

```bash
git clone https://github.com/brunonovaesgit/flowradar.git
cd flowradar
```

> Before cloning, pick a local folder where you want to store the project.

---

#### 2. Set up a virtual environment

```bash
python3 -m venv venv      # use python3.12 (or 3.10+) if python3 is older
source venv/bin/activate  # Linux / Mac

# or
venv\Scripts\activate     # Windows
```

---

#### 3. Install dependencies
```bash
python --version          # inside the venv: must show 3.10 or newer
pip install -e ".[dev]"   # installs FlowRadar in editable mode, plus pytest
```

`pip install -r requirements.txt -r requirements-dev.txt` also works, with the exact versions used in CI.

If `pip install` fails with a message about `networkx` and your Python version, the virtual environment was created with Python 3.9 or older. Delete the `venv` folder and create it again with a newer Python.

---

## ▶️ Running

The repository ships with a small example dataset built from public Apache Jira data (Kafka and Cassandra). See [`flowradar/data/example/README.md`](flowradar/data/example/README.md) for how it was built.

Run the main analysis on the example data:
```bash
flowradar run
```

Simulate what happens if one squad stops (repeat for as many squads as you like):
```bash
flowradar run --simulate-squad "Cassandra Legacy"
```

Compare all simulations you ran:
```bash
flowradar compare
```

In a cloned repository, `python run_flowradar.py` and `python compare_simulations.py` still work and are equivalent to `flowradar run` and `flowradar compare`.

Run on your own data:
```bash
flowradar run --input path/to/your/folder
flowradar run --input path/to/your/folder --output path/to/results   # choose where the report goes
```

Your folder needs three files: `work_items.csv` (`item_id`, `team`), `relationships.csv` (`source_item`, `target_item`, meaning *source depends on target*) and `team_mapping.csv` (`team`, `cluster`, `tribe`). Everything under `data/raw/` and `data/outputs/` is ignored by git, so your data and results stay local.

Optional columns in `work_items.csv` turn on the flow time analysis: `created_at`, `resolved_at` and, for cycle time, `started_at` (ISO 8601, for example `2026-03-15T14:30:00Z`).

---

## 🔌 Connecting to Jira

The connector reads your Jira and writes the three files above, with dates and dependency links. It reads only structure: issue keys, team, dates, issue type and links. Titles, descriptions, comments and people are never read.

```bash
# Jira Cloud: create an API token at https://id.atlassian.com/manage-profile/security/api-tokens
export JIRA_EMAIL="you@company.com"
read -s JIRA_TOKEN && export JIRA_TOKEN   # paste the token, it will not be shown

flowradar jira \
  --url https://your-site.atlassian.net \
  --jql "project in (ABC, DEF) AND updated >= -365d"

flowradar run --input data/raw/prod
```

- **Jira Data Center / Server:** use `export JIRA_PAT=...` instead of email and token.
- **Public Jira sites** (for example `https://issues.apache.org/jira`): no credentials needed.
- **Where the team comes from:** `--team-field components` (default), `project`, `labels` or a custom field such as `--team-field customfield_10001` (the Atlassian "Team" field, for instance).
- **Which links count as dependency:** link types whose description says "blocks" or "depends on". "Relates to", duplicates and clones are ignored, and the connector tells you how many.
- **Linked issues outside your JQL** are read only to find out their team, so a dependency on another project is not lost.
- **Flow time:** `resolved_at` is filled only for issues actually delivered. Duplicates, won't fix, epics and sub-tasks keep `created_at` but not `resolved_at`.
- The output goes to `data/raw/prod`, which git ignores. Keep it that way for company data.

**Before reading anything, the connector:**

1. checks the login and stops with a clear message if the token is wrong or expired;
2. counts how many issues the JQL matches and asks for confirmation. Keep the JQL narrow (`project in (ABC, DEF) AND updated >= -180d`): a JQL without `project` reads every project you can see.

Use `--yes` to skip the confirmation in scripts.

**Read-only token.** The connector only reads, but a regular API token can do anything you can do in Jira. For extra safety, create the token with **Create API token with scopes** and select only `read:jira-work`.

**Partial scope.** Squads that appear only through links (their issues are outside the JQL) are flagged in the terminal and in the report. Their dependencies with the rest of the organization were not read, so the criticality ranking and the system indices describe the slice you extracted. Flow times, which compare items within the same team, are not affected.

---

## 🕶️ Anonymizing

To show results without revealing team, project or issue names:

```bash
# at extraction time
flowradar jira --url ... --jql ... --anonymize

# or on a folder you already have
flowradar anonymize --input data/raw/prod --output data/raw/prod-anon
```

Teams become `Squad 01`, `Squad 02`..., clusters `Cluster A`..., tribes `Tribe A`... and issue keys `ITEM-1a2b3c4d` (keys like `PAY-123` reveal the project). Codes are assigned in random order. Dates and dependencies stay the same, so every result is identical.

A key file, `anonymization_key.csv`, is written next to the files so you can map codes back. Keep it private and never share it with the anonymized files.

---

## 🧪 Testing

Run all tests:
```bash
pytest
```

Run with more detailed output:
```bash
pytest -vv
```

## 📊 What you get

Depending on your scenario, FlowRadar will generate:

- Dependency network between squads (`squad_relationships.csv`, `dependency_graph.png`)
- Impact ranking (who actually matters in the flow)
- Dependency concentration heatmaps
- Simulations of squad removal or changes
- Structural explanations of system behavior
- Flow time by dependency profile, overall and within each team, when work items have dates (`flow_time_summary.json`, `flow_time_by_squad.csv`, `flow_time_by_dependency.png`)
- Cluster and tribe boundaries versus real dependencies (`cluster_metrics.csv`, `suggested_grouping.csv`)
- System indices over time (`system_trend.csv`, `system_trend.png`)

---

## 📈 What you start to see

After using FlowRadar, some things become pretty clear:

- Why features get stuck for weeks
- Why splitting stories doesn’t always help
- Why some teams “always seem delayed”
- Why good metrics don’t necessarily mean a healthy flow

---

## ⚠️ The necessary discomfort

FlowRadar won’t give you comfortable answers.

It might show that:

The problem isn’t the team
The problem isn’t the process
The problem is how the work is structured

---

## 📊 Project structure

```bash
.
├── flowradar/              # the package (what pip installs)
│   ├── cli.py              # the flowradar command
│   ├── runner.py           # full pipeline (flowradar run)
│   ├── compare.py          # simulation comparison (flowradar compare)
│   ├── analysis/           # explain impact, flow time
│   ├── connectors/         # Jira connector (flowradar jira)
│   ├── data/example/       # public example dataset (Apache Kafka and Cassandra)
│   ├── graph_builder/
│   ├── metrics/
│   ├── pipeline/           # input validation, anonymization
│   ├── reports/
│   ├── simulations/
│   └── visualizations/
│
├── tests/
├── scripts/                # dataset builders
├── data/                   # your data (raw/) and results (outputs/), ignored by git
│
├── run_flowradar.py        # shortcut for flowradar run
├── compare_simulations.py  # shortcut for flowradar compare
├── pyproject.toml
├── requirements.txt
├── requirements-dev.txt
└── README.md
```

---

## 🧩 Core Concept

Organizations can be modeled as a **network of dependencies**:

- Nodes → squads / teams  
- Edges → dependencies between them  

```bash
G = (V,E)
```

Where:

- `V` = set of squads  
- `E` = set of dependencies, where `A → B` means **A depends on B**  
- each edge has a `weight` = number of item-level dependencies behind it  

Dependencies between items of the same squad are **internal**: they do not need coordination with another team, so they are kept out of the network metrics and reported separately.

This allows us to move from isolated metrics to **system-level analysis**.

---

## ⚠️ Criticality

Each squad gets a structural criticality score:

```bash
Cᵢ = 0.40 · ReceivedDependenciesᵢ + 0.35 · Betweennessᵢ + 0.25 · PageRankᵢ
```

Where:

- `ReceivedDependencies` = how many item-level dependencies from other squads land on this squad (weighted in-degree)  
- `Betweenness` = how often the squad sits on the path between other squads (path length = 1 / weight)  
- `PageRank` = influence through chains of dependency (weighted)  

Each term is divided by the highest value in the organization, so `Cᵢ` is relative: it compares squads within the same analysis, not across organizations.

High criticality indicates potential bottlenecks.

---

## 🔥 Flow Fragility Index (FFI)

How concentrated the received dependencies are. It is the normalized Herfindahl-Hirschman index:

```bash
sᵢ  = received dependencies of squad i / all dependencies
HHI = Σ sᵢ²
FFI = (HHI − 1/N) / (1 − 1/N)
```

`FFI = 0` means dependencies are spread evenly across all squads. `FFI = 1` means every dependency lands on a single squad.

FlowRadar also reports two easier readings of the same idea:

- **Effective critical squads** = `1 / HHI`. A value of 3 means dependencies behave as if they were shared equally by 3 squads.  
- **Share on top 20% squads** = fraction of dependencies received by the top 20% squads.  

### Interpretation

| Range         | Meaning                      |
|---------------|------------------------------|
| < 0.15        | Distributed (low fragility)  |
| 0.15 – 0.25   | Moderate concentration       |
| ≥ 0.25        | High fragility               |

The ranges follow the usual HHI bands for concentration. They are a starting point and still need calibration with real team data.

---

## 🔄 Coordination Cost Index (CCI)

```bash
CCI = number of (A depends on B) squad pairs, A ≠ B / N
```

Where:

- `N` = number of squads  

### What it measures

On average, how many other squads each squad depends on to deliver.

### Interpretation

| Range  | Meaning                     |
|--------|-----------------------------|
| < 2    | Low coordination            |
| 2 – 4  | Moderate                    |
| ≥ 4    | High coordination overhead  |

---

## 🔀 External Dependency Ratio

```bash
EDR = dependencies between squads / (between squads + internal)
```

The share of dependencies that crosses a team boundary. `0.7` means 70% of the dependencies require coordinating with another team.

---

## 💥 Impact Simulation

"If this squad stops or falls behind, who feels it?"

```bash
impact_score = squads that depend on it, directly or through a chain / (N − 1)
```

The simulation also lists which squads are affected directly and which through a chain, and how many item-level dependencies would be blocked. When two squads tie (for example, because they sit in the same dependency cycle), the comparison ranks first the one with more blocked items.

---

## ⏱️ Flow Time and Dependencies

When work items have dates, FlowRadar connects structure to delivery time and answers: *do items that depend on other squads take longer?*

```bash
lead_time  = resolved_at − created_at
cycle_time = resolved_at − started_at
```

Each resolved item falls into one profile:

- **cross squad:** depends on at least one item of another squad  
- **internal:** depends only on items of its own squad  
- **none:** depends on nothing  

For each profile FlowRadar reports the median and the 85th percentile, how many times slower it is than items with no dependency, and a Mann-Whitney p-value (a test that does not assume normal distributions, which delivery times never follow).

It also measures, per squad, the lead time of **other squads' items that depend on it**: the cost a squad imposes on the rest of the organization. A Spearman correlation then checks whether more critical squads go with slower dependent items.

Small samples are flagged instead of hidden: groups under 10 items are not compared, and groups under 30 items are reported as indicative.

**Same-team comparison.** Comparing all items together can mislead: if the slowest team is also the one that depends most on others, the overall numbers exaggerate the effect of dependencies (Simpson's paradox). FlowRadar therefore also compares, inside each team, items that depend on another squad with items that depend on nothing, and reports in how many teams the dependent items are slower, a weighted ratio across teams and the significance per team. When the overall difference disappears inside the teams, the report says so.

**Association is not cause.** Items that need other teams may also be larger or more complex. FlowRadar shows where the signal is; confirming the cause takes a conversation with the teams.

**What the example data shows.** In the public Apache Kafka and Cassandra issues, items that depend on another component have a median lead time of 160 days, against 20 days for items with no dependency. Only 12 items fall in that group, so it reads as an indication, not a conclusion.

---

## 🏢 Clusters and Tribes

Do the current boundaries follow how work actually depends?

- **Within share:** fraction of dependencies between squads that stays inside the same cluster (or tribe). High means coordination can happen inside the cluster.
- **Modularity:** how well the current clusters separate the network (Newman modularity). Above roughly 0.3 suggests well-defined groups.
- **Suggested grouping** (`suggested_grouping.csv`): squads grouped by their real dependencies (Louvain algorithm). It is a mirror of how work flows today, not a reorganization proposal.
- **Split groups:** squads that depend on each other but sit in different clusters. These are the boundaries that force coordination between clusters, and the report names them.

Outputs: `cluster_metrics.csv`, `tribe_metrics.csv`, `suggested_grouping.csv`, `group_summary.json`.

When every squad is alone in its cluster (for example, with `--team-field project`, where the Jira project is both the team and the cluster), there are no boundaries to evaluate and the analysis is skipped with a note. Fill the `cluster` column of `team_mapping.csv` with the real groups to use it.

---

## 📅 System Indices Over Time

With `created_at` in the work items, FlowRadar recalculates FFI, CCI and the cross-squad dependency ratio per period (quarter by default):

```bash
flowradar run --input data/raw/prod --trend-period month   # month, quarter or year
```

Each dependency is dated by when the dependent item was created, since Jira does not reliably record when a link was added.

To compare periods, extract with a creation date filter (`created >= -365d`), not an update filter. With `updated >= ...`, older periods only contain items that were still being worked on, and the trend can show changes that did not happen. With partial scope, each period describes the extracted slice. Periods with fewer than 10 dependencies between squads are shown but marked, and are not used to describe the trend.

Outputs: `system_trend.csv`, `system_trend.png`.

---

## 🌐 System Behavior

By combining FFI and CCI, we can characterize the system:

| Scenario             | Interpretation             |
|----------------------|----------------------------|
| High FFI + High CCI  | Fragile and overloaded     |
| Low FFI + Low CCI    | Resilient and autonomous   |
| High FFI + Low CCI   | Centralized but efficient  |
| Low FFI + High CCI   | Distributed but complex    |

---

## 📊 Example Output

FlowRadar transforms operational data (e.g., Jira) into:

- dependency graphs  
- heatmaps  
- criticality rankings  
- system-level indicators  

These outputs make invisible structures visible.

---

## 🎯 Why This Matters

Traditional metrics answer:

> “How fast are we delivering?”

FlowRadar answers:

> “Why are we slow — structurally?”

---

## 🧭 Positioning

FlowRadar is not:

- a project management tool  
- a dashboard  
- a reporting layer  

It is:

> a model for diagnosing organizational flow as a system.

---

## 📖 Article

For a deeper explanation and narrative context:

👉 [FlowRadar: the hidden architecture of flow](https://medium.com/@brunonovaesbr/flowradar-hidden-architecture-of-flow-461e96d42ddd)

---

## 🧠 Final Thought

Organizations don’t struggle because they lack effort.

They struggle because they cannot see the system they operate in.

---

## ☕ Support FlowRadar

If FlowRadar helps you understand flow, dependencies, and bottlenecks in real-world systems, consider supporting its evolution:

👉 https://buymeacoffee.com/brunonovaes


