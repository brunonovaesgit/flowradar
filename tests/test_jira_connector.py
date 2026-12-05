from __future__ import annotations

import io
import json
import urllib.error

import pandas as pd
import pytest

from flowradar.connectors.jira_connector import (
    ConnectorSettings,
    JiraClient,
    build_canonical_tables,
    extract_dependencies,
    extract_from_jira,
    extract_team,
    find_started_at,
    parse_issue,
)


# ==========================================================
# TESTES DO CONECTOR JIRA (sem rede)
# ==========================================================

BLOCKS = {"name": "Blocks", "outward": "blocks", "inward": "is blocked by"}
DEPENDS = {"name": "Dependency", "outward": "depends on", "inward": "is depended on by"}
RELATES = {"name": "Relates", "outward": "relates to", "inward": "relates to"}

STATUS_CATEGORIES = {
    "To Do": "new",
    "In Progress": "indeterminate",
    "In Review": "indeterminate",
    "Done": "done",
}


def issue(
    key: str,
    team: str | None = "Payments",
    links: list | None = None,
    resolution: str | None = "Done",
    issue_type: str = "Story",
    histories: list | None = None,
    project: str = "ABC",
) -> dict:
    return {
        "key": key,
        "fields": {
            "project": {"key": project},
            "issuetype": {"name": issue_type, "subtask": issue_type == "Sub-task"},
            "status": {"name": "Done", "statusCategory": {"key": "done"}},
            "created": "2026-01-01T10:00:00.000+0000",
            "resolutiondate": "2026-01-11T10:00:00.000+0000" if resolution else None,
            "resolution": {"name": resolution} if resolution else None,
            "components": [{"name": team}] if team else [],
            "issuelinks": links or [],
        },
        "changelog": {"histories": histories or []},
    }


def status_change(when: str, to_status: str) -> dict:
    return {"created": when, "items": [{"field": "status", "toString": to_status}]}


# ----------------------------------------------------------
# Regras de transformação
# ----------------------------------------------------------


def test_blocks_link_direction() -> None:
    # ABC-1 blocks ABC-2  ->  ABC-2 depends on ABC-1
    outward = issue("ABC-1", links=[{"type": BLOCKS, "outwardIssue": {"key": "ABC-2"}}])
    # ABC-3 is blocked by ABC-4  ->  ABC-3 depends on ABC-4
    inward = issue("ABC-3", links=[{"type": BLOCKS, "inwardIssue": {"key": "ABC-4"}}])

    assert extract_dependencies(outward)[0] == [("ABC-2", "ABC-1")]
    assert extract_dependencies(inward)[0] == [("ABC-3", "ABC-4")]


def test_depends_on_link_direction() -> None:
    outward = issue("ABC-1", links=[{"type": DEPENDS, "outwardIssue": {"key": "ABC-2"}}])
    inward = issue("ABC-3", links=[{"type": DEPENDS, "inwardIssue": {"key": "ABC-4"}}])

    assert extract_dependencies(outward)[0] == [("ABC-1", "ABC-2")]
    assert extract_dependencies(inward)[0] == [("ABC-4", "ABC-3")]


def test_non_dependency_links_are_ignored_and_counted() -> None:
    item = issue("ABC-1", links=[{"type": RELATES, "outwardIssue": {"key": "ABC-2"}}])

    pairs, ignored = extract_dependencies(item)

    assert pairs == []
    assert ignored == 1


def test_extract_team_from_different_field_shapes() -> None:
    base = issue("ABC-1")
    base["fields"]["customfield_1"] = {"value": "Checkout"}
    base["fields"]["customfield_2"] = "Mobile"
    base["fields"]["labels"] = ["squad-data", "backend"]

    assert extract_team(base, "components") == "Payments"
    assert extract_team(base, "customfield_1") == "Checkout"
    assert extract_team(base, "customfield_2") == "Mobile"
    assert extract_team(base, "labels") == "squad-data"
    assert extract_team(base, "project") == "ABC"
    assert extract_team(base, "customfield_missing") is None


def test_started_at_is_first_move_into_progress() -> None:
    histories = [
        status_change("2026-01-05T09:00:00.000+0000", "In Review"),
        status_change("2026-01-03T09:00:00.000+0000", "In Progress"),
        status_change("2026-01-02T09:00:00.000+0000", "To Do"),
    ]

    assert find_started_at(histories, STATUS_CATEGORIES) == "2026-01-03T09:00:00Z"
    assert find_started_at([], STATUS_CATEGORIES) is None


def test_resolved_at_only_for_real_deliveries() -> None:
    settings = ConnectorSettings()

    delivered = parse_issue(issue("ABC-1"), settings, STATUS_CATEGORIES)
    duplicate = parse_issue(issue("ABC-2", resolution="Duplicate"), settings, STATUS_CATEGORIES)
    epic = parse_issue(issue("ABC-3", issue_type="Epic"), settings, STATUS_CATEGORIES)
    subtask = parse_issue(issue("ABC-4", issue_type="Sub-task"), settings, STATUS_CATEGORIES)
    open_item = parse_issue(issue("ABC-5", resolution=None), settings, STATUS_CATEGORIES)

    assert delivered["resolved_at"] == "2026-01-11T10:00:00Z"
    assert duplicate["resolved_at"] is None
    assert epic["resolved_at"] is None
    assert subtask["resolved_at"] is None
    assert open_item["resolved_at"] is None
    assert duplicate["created_at"] == "2026-01-01T10:00:00Z"


def test_canonical_tables_use_linked_issues_only_for_team() -> None:
    in_scope = [
        issue("ABC-1", team="Payments", links=[{"type": BLOCKS, "inwardIssue": {"key": "XYZ-9"}}]),
        issue("ABC-2", team=None),
    ]
    linked = [issue("XYZ-9", team="Platform", project="XYZ")]

    work_items, relationships, team_mapping, report = build_canonical_tables(
        in_scope, linked, ConnectorSettings(tribe="Acme"), STATUS_CATEGORIES
    )

    assert set(work_items["item_id"]) == {"ABC-1", "XYZ-9"}
    platform = work_items.set_index("item_id").loc["XYZ-9"]
    assert platform["team"] == "Platform"
    assert pd.isna(platform["resolved_at"])  # fora do escopo: não entra no tempo de fluxo

    assert relationships.values.tolist() == [["ABC-1", "XYZ-9"]]
    assert set(team_mapping["team"]) == {"Payments", "Platform"}
    assert set(team_mapping["tribe"]) == {"Acme"}
    assert team_mapping.set_index("team").loc["Platform", "cluster"] == "XYZ"

    assert report.items_without_team == 1
    assert report.linked_issues_outside_scope == 1
    assert report.dependencies == 1


def test_output_has_no_titles_or_people() -> None:
    raw = issue("ABC-1")
    raw["fields"]["summary"] = "Secret project name"
    raw["fields"]["assignee"] = {"displayName": "Maria Silva"}

    work_items, _, _, _ = build_canonical_tables([raw], [], ConnectorSettings(), {})
    text = work_items.to_csv(index=False)

    assert "Secret" not in text
    assert "Maria" not in text


# ----------------------------------------------------------
# Cliente HTTP (respostas simuladas)
# ----------------------------------------------------------


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False


class FakeJira:
    """Simula um Jira. `cloud=False` responde como Data Center."""

    def __init__(self, issues: list[dict], cloud: bool = True, page_size: int = 2):
        self.issues = issues
        self.cloud = cloud
        self.page_size = page_size
        self.calls: list[str] = []

    def _error(self, url: str, code: int):
        return urllib.error.HTTPError(url, code, "error", {}, io.BytesIO(b"{}"))

    def __call__(self, request, timeout=60):
        path = request.full_url.split("example.test", 1)[1]
        self.calls.append(path)
        body = json.loads(request.data.decode()) if request.data else {}

        if path == "/rest/api/2/status":
            payload = [
                {"name": name, "statusCategory": {"key": key}}
                for name, key in STATUS_CATEGORIES.items()
            ]
        elif path == "/rest/api/2/search/jql":
            if not self.cloud:
                raise self._error(request.full_url, 404)
            payload = self._page_cloud(body)
        elif path == "/rest/api/2/search":
            payload = self._page_classic(body)
        else:
            raise self._error(request.full_url, 404)

        return FakeResponse(json.dumps(payload).encode())

    def _matching(self, jql: str) -> list[dict]:
        if jql.startswith("key in") or jql.startswith("key ="):
            wanted = {part.strip(' "()') for part in jql.split("(", 1)[-1].split(",")}
            wanted |= {jql.split('"')[1]} if jql.startswith("key =") else set()
            return [i for i in self.linked if i["key"] in wanted]
        return self.issues

    linked: list[dict] = []

    def _page_cloud(self, body: dict) -> dict:
        matching = self._matching(body["jql"])
        start = int(body.get("nextPageToken") or 0)
        page = matching[start : start + self.page_size]
        next_start = start + self.page_size
        result = {"issues": page, "isLast": next_start >= len(matching)}
        if next_start < len(matching):
            result["nextPageToken"] = str(next_start)
        return result

    def _page_classic(self, body: dict) -> dict:
        matching = self._matching(body["jql"])
        start = body.get("startAt", 0)
        return {"issues": matching[start : start + self.page_size], "total": len(matching)}


@pytest.mark.parametrize("cloud", [True, False])
def test_extract_from_jira_paginates_and_falls_back(cloud: bool) -> None:
    issues = [
        issue(
            f"ABC-{n}",
            links=[{"type": BLOCKS, "inwardIssue": {"key": "XYZ-1"}}] if n == 1 else [],
            histories=[status_change("2026-01-02T00:00:00.000+0000", "In Progress")],
        )
        for n in range(1, 6)
    ]
    fake = FakeJira(issues, cloud=cloud)
    fake.linked = [issue("XYZ-1", team="Platform", project="XYZ")]
    client = JiraClient("https://example.test", opener=fake, sleep=lambda _: None)

    work_items, relationships, team_mapping, report = extract_from_jira(
        client, "project = ABC", ConnectorSettings(), progress=lambda _: None
    )

    assert report.issues_in_scope == 5
    assert len(work_items) == 6
    assert relationships.values.tolist() == [["ABC-1", "XYZ-1"]]
    assert work_items.set_index("item_id").loc["ABC-2", "started_at"] == "2026-01-02T00:00:00Z"
    assert client.uses_classic_search is (not cloud)


def test_client_retries_on_rate_limit() -> None:
    attempts = {"count": 0}
    waits: list[float] = []

    def opener(request, timeout=60):
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise urllib.error.HTTPError(
                request.full_url, 429, "slow down", {"Retry-After": "3"}, io.BytesIO(b"")
            )
        return FakeResponse(b"[]")

    client = JiraClient("https://example.test", opener=opener, sleep=waits.append)

    assert client.request("GET", "/rest/api/2/status") == []
    assert waits == [3.0]


def test_client_never_sends_credentials_without_them() -> None:
    assert "Authorization" not in JiraClient("https://example.test").headers
    assert JiraClient("https://x", email="a@b.c", token="t").headers["Authorization"].startswith("Basic ")
    assert JiraClient("https://x", personal_access_token="p").headers["Authorization"] == "Bearer p"


# ----------------------------------------------------------
# Proteções: login, contagem e confirmação
# ----------------------------------------------------------


def test_build_tables_with_no_issues_does_not_crash() -> None:
    work_items, relationships, team_mapping, report = build_canonical_tables(
        [], [], ConnectorSettings(), {}
    )

    assert work_items.empty
    assert relationships.empty
    assert report.issues_in_scope == 0


def _opener_with(responses: dict[str, tuple[int, object]]):
    def opener(request, timeout=60):
        path = request.full_url.split("example.test", 1)[1]
        code, payload = responses.get(path, (404, {}))
        if code != 200:
            raise urllib.error.HTTPError(request.full_url, code, "x", {}, io.BytesIO(b"{}"))
        return FakeResponse(json.dumps(payload).encode())

    return opener


def test_check_login_reports_expired_token() -> None:
    from flowradar.connectors.jira_connector import AuthenticationFailed

    client = JiraClient(
        "https://example.test",
        email="a@b.c",
        token="expired",
        opener=_opener_with({"/rest/api/2/myself": (401, {})}),
    )

    with pytest.raises(AuthenticationFailed):
        client.check_login()


def test_check_login_without_credentials_is_anonymous() -> None:
    assert JiraClient("https://example.test").check_login() is None


def test_count_issues_cloud_and_data_center() -> None:
    cloud = JiraClient(
        "https://example.test",
        opener=_opener_with({"/rest/api/3/search/approximate-count": (200, {"count": 1234})}),
    )
    data_center = JiraClient(
        "https://example.test",
        opener=_opener_with({"/rest/api/2/search": (200, {"total": 56, "issues": []})}),
    )

    assert cloud.count_issues("project = ABC") == 1234
    assert data_center.count_issues("project = ABC") == 56


def test_main_stops_on_expired_token_before_reading(monkeypatch, capsys, tmp_path) -> None:
    from flowradar.connectors import jira_connector

    calls: list[str] = []

    def opener(request, timeout=60):
        calls.append(request.full_url)
        raise urllib.error.HTTPError(request.full_url, 401, "x", {}, io.BytesIO(b"{}"))

    monkeypatch.setenv("JIRA_EMAIL", "a@b.c")
    monkeypatch.setenv("JIRA_TOKEN", "expired")
    monkeypatch.setattr(jira_connector.urllib.request, "urlopen", opener)

    code = jira_connector.main(
        ["--url", "https://example.test", "--jql", "project = ABC", "--output", str(tmp_path / "out")]
    )

    assert code == 2
    assert "refused the login" in capsys.readouterr().out
    assert len(calls) == 1  # só o teste de login, nenhuma busca
    assert not (tmp_path / "out").exists()


def test_main_asks_before_reading_and_respects_no(monkeypatch, capsys, tmp_path) -> None:
    from flowradar.connectors import jira_connector

    searched: list[str] = []

    def opener(request, timeout=60):
        path = request.full_url.split("example.test", 1)[1]
        if path == "/rest/api/3/search/approximate-count":
            return FakeResponse(b'{"count": 9999}')
        searched.append(path)
        return FakeResponse(b'{"issues": [], "isLast": true}')

    monkeypatch.delenv("JIRA_EMAIL", raising=False)
    monkeypatch.delenv("JIRA_TOKEN", raising=False)
    monkeypatch.delenv("JIRA_PAT", raising=False)
    monkeypatch.setattr(jira_connector.urllib.request, "urlopen", opener)
    monkeypatch.setattr(jira_connector.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: "n")

    code = jira_connector.main(
        ["--url", "https://example.test", "--jql", "updated >= -365d", "--output", str(tmp_path / "out")]
    )

    output = capsys.readouterr().out
    assert code == 1
    assert "about 9999 issues" in output
    assert "Cancelled. Nothing was read." in output
    assert searched == []


def test_work_items_mark_linked_issues_as_out_of_scope() -> None:
    in_scope = [issue("ABC-1", links=[{"type": BLOCKS, "inwardIssue": {"key": "XYZ-9"}}])]
    linked = [issue("XYZ-9", team="Platform", project="XYZ")]

    work_items, _, _, _ = build_canonical_tables(in_scope, linked, ConnectorSettings(), {})
    flags = work_items.set_index("item_id")["in_scope"]

    assert bool(flags["ABC-1"]) is True
    assert bool(flags["XYZ-9"]) is False


def test_main_explains_invalid_jql(monkeypatch, capsys, tmp_path) -> None:
    from flowradar.connectors import jira_connector

    body = b'{"errorMessages":["Error in the JQL Query: Expecting operator."],"errors":{}}'

    def opener(request, timeout=60):
        raise urllib.error.HTTPError(request.full_url, 400, "bad", {}, io.BytesIO(body))

    for name in ("JIRA_EMAIL", "JIRA_TOKEN", "JIRA_PAT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(jira_connector.urllib.request, "urlopen", opener)

    code = jira_connector.main(
        ["--url", "https://example.test", "--jql", "...", "--output", str(tmp_path / "out")]
    )

    output = capsys.readouterr().out
    assert code == 2
    assert "did not accept the JQL" in output
    assert "Expecting operator." in output
    assert "Traceback" not in output
    assert not (tmp_path / "out").exists()


def test_linked_issue_batch_rejected_by_jira_falls_back_to_single_keys() -> None:
    from flowradar.connectors.jira_connector import InvalidQuery

    assert issubclass(InvalidQuery, RuntimeError)

    class BatchRejectingJira(FakeJira):
        """Recusa 'key in (...)' quando um item não existe, como o Jira real."""

        def _page_cloud(self, body: dict) -> dict:
            if body["jql"].startswith("key in"):
                raise urllib.error.HTTPError(
                    "x", 400, "bad", {}, io.BytesIO(b'{"errorMessages":["Issue does not exist"]}')
                )
            return super()._page_cloud(body)

        def __call__(self, request, timeout=60):
            try:
                return super().__call__(request, timeout)
            except urllib.error.HTTPError as error:
                error.url = request.full_url
                raise

    issues = [
        issue(
            "ABC-1",
            links=[
                {"type": BLOCKS, "inwardIssue": {"key": "XYZ-1"}},
                {"type": BLOCKS, "inwardIssue": {"key": "GONE-9"}},
            ],
        )
    ]
    fake = BatchRejectingJira(issues)
    fake.linked = [issue("XYZ-1", team="Platform", project="XYZ")]
    client = JiraClient("https://example.test", opener=fake, sleep=lambda _: None)

    work_items, relationships, _, report = extract_from_jira(
        client, "project = ABC", ConnectorSettings(), progress=lambda _: None
    )

    assert "XYZ-1" in set(work_items["item_id"])
    assert relationships.values.tolist() == [["ABC-1", "XYZ-1"]]
    assert report.dependencies_dropped_unknown_item == 1


def test_main_explains_unreachable_jira(monkeypatch, capsys, tmp_path) -> None:
    from flowradar.connectors import jira_connector

    def opener(request, timeout=60):
        raise urllib.error.URLError("nodename nor servname provided")

    for name in ("JIRA_EMAIL", "JIRA_TOKEN", "JIRA_PAT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(jira_connector.urllib.request, "urlopen", opener)
    monkeypatch.setattr(jira_connector.time, "sleep", lambda _: None)

    code = jira_connector.main(
        ["--url", "https://wrong-site.example", "--jql", "project = ABC", "--output", str(tmp_path / "out")]
    )

    output = capsys.readouterr().out
    assert code == 2
    assert "Could not reach Jira" in output
    assert "Traceback" not in output
    assert not (tmp_path / "out").exists()


def test_main_ctrl_c_writes_nothing(monkeypatch, capsys, tmp_path) -> None:
    from flowradar.connectors import jira_connector

    def opener(request, timeout=60):
        path = request.full_url.split("example.test", 1)[1]
        if path == "/rest/api/3/search/approximate-count":
            return FakeResponse(b'{"count": 10}')
        raise KeyboardInterrupt

    for name in ("JIRA_EMAIL", "JIRA_TOKEN", "JIRA_PAT"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(jira_connector.urllib.request, "urlopen", opener)

    code = jira_connector.main(
        ["--url", "https://example.test", "--jql", "project = ABC", "--yes", "--output", str(tmp_path / "out")]
    )

    assert code == 130
    assert "Cancelled. Nothing was written." in capsys.readouterr().out
    assert not (tmp_path / "out").exists()
