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

### 1. Clone the repository

```bash
git clone https://github.com/brunonovaesgit/flowradar.git
cd flowradar
```

> Before cloning, pick a local folder where you want to store the project.

---

### 2. Set up a virtual environment

```bash
python3 -m venv venv
source venv/bin/activate  # Linux / Mac

# or
venv\Scripts\activate     # Windows
```

---

### 3. Install dependencies
```bash
pip install -r requirements.txt
pip install -r requirements-dev.txt
```

---

## ▶️ Running

The repository ships with a small example dataset built from public Apache Jira data (Kafka and Cassandra). See [`data/raw/example/README.md`](data/raw/example/README.md) for how it was built.

Run the main analysis on the example data:
```bash
python run_flowradar.py
```

Simulate what happens if one squad stops (repeat for as many squads as you like):
```bash
python run_flowradar.py --simulate-squad "Cassandra Legacy"
```

Compare all simulations you ran:
```bash
python compare_simulations.py
```

Run on your own data:
```bash
python run_flowradar.py --input path/to/your/folder
```

Your folder needs three files: `work_items.csv` (`item_id`, `team`), `relationships.csv` (`source_item`, `target_item`, meaning *source depends on target*) and `team_mapping.csv` (`team`, `cluster`, `tribe`). Everything under `data/raw/` except the example is ignored by git, so your data stays local.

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
├── data/raw/example/   # public example dataset
├── scripts/            # dataset builders
├── src/
│   ├── analysis/
│   ├── graph_builder/
│   ├── metrics/
│   ├── pipeline/
│   ├── reports/
│   ├── simulations/
│   └── visualizations/
│
├── tests/
├── data/
│
├── run_flowradar.py
├── compare_simulations.py
│
├── requirements.txt
├── requirements-dev.txt
├── pytest.ini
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


