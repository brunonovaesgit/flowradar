"""
FlowRadar Jira connector.

Reads issues from a Jira site (Cloud or Data Center/Server) and writes the
FlowRadar input contract:

- work_items.csv     item_id, team, created_at, started_at, resolved_at,
                     issue_type, status_category, in_scope
                     (in_scope = False for linked issues read only to
                     find their team)
- relationships.csv  source_item, target_item  (source depends on target)
- team_mapping.csv   team, cluster, tribe

Only structural data leaves Jira: issue keys, team, dates, issue type and
dependency links. Titles, descriptions, comments and people are never read.

The output goes to data/raw/prod by default, a folder ignored by git, so
company data does not end up in the repository by accident.

Authentication (environment variables, never command-line arguments):
- Jira Cloud:          JIRA_EMAIL and JIRA_TOKEN (API token)
- Jira Data Center:    JIRA_PAT (personal access token)
- Public Jira sites:   nothing

Usage:
    flowradar jira \\
        --url https://your-site.atlassian.net \\
        --jql "project in (ABC, DEF) AND updated >= -365d"

    # team from a custom field instead of components
    flowradar jira --url ... --jql ... \\
        --team-field customfield_10001
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Iterator

import pandas as pd

from flowradar.pipeline.anonymize import (
    KEY_FILE_NAME,
    apply_anonymization,
    build_anonymization_map,
    mapping_to_key_table,
)

PAGE_SIZE = 100
LINKED_ISSUES_BATCH = 50
MAX_RETRIES = 5

DEFAULT_EXCLUDED_RESOLUTIONS = {
    "Duplicate",
    "Won't Fix",
    "Won't Do",
    "Invalid",
    "Cannot Reproduce",
    "Not A Problem",
    "Abandoned",
    "Incomplete",
    "Declined",
}
DEFAULT_EXCLUDED_TYPES_FROM_FLOW_TIME = {"Epic"}


class EndpointNotAvailable(Exception):
    """The Jira site does not offer this endpoint (Cloud vs Data Center)."""


class AuthenticationFailed(Exception):
    """Jira refused the credentials (expired or revoked token, wrong e-mail)."""


class JiraUnreachable(RuntimeError):
    """The Jira site could not be reached (wrong URL, no connection, proxy)."""


class InvalidQuery(RuntimeError):
    """Jira rejected the JQL. The message holds Jira's own explanation."""


# ==========================================================
# HTTP CLIENT
# ==========================================================


def _jira_error_message(body: str) -> str:
    """Extracts the readable part of a Jira error response."""
    try:
        payload = json.loads(body)
    except (ValueError, TypeError):
        return body.strip()
    messages = list(payload.get("errorMessages") or [])
    messages += [f"{field}: {text}" for field, text in (payload.get("errors") or {}).items()]
    return " ".join(messages) or body.strip()


class JiraClient:
    def __init__(
        self,
        base_url: str,
        email: str | None = None,
        token: str | None = None,
        personal_access_token: str | None = None,
        opener: Callable[..., object] | None = None,
        sleep: Callable[[float], None] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
            "User-Agent": "flowradar-jira-connector",
        }
        if email and token:
            credentials = base64.b64encode(f"{email}:{token}".encode()).decode()
            self.headers["Authorization"] = f"Basic {credentials}"
        elif personal_access_token:
            self.headers["Authorization"] = f"Bearer {personal_access_token}"

        self._open = opener or urllib.request.urlopen
        self._sleep = sleep or (lambda seconds: time.sleep(seconds))
        self.uses_classic_search = False

    def request(self, method: str, path: str, body: dict | None = None) -> dict:
        url = f"{self.base_url}{path}"
        data = json.dumps(body).encode() if body is not None else None

        for attempt in range(MAX_RETRIES):
            request = urllib.request.Request(
                url, data=data, headers=self.headers, method=method
            )
            try:
                with self._open(request, timeout=60) as response:
                    return json.loads(response.read().decode() or "{}")
            except urllib.error.HTTPError as error:
                if error.code == 429 or error.code >= 500:
                    retry_after = error.headers.get("Retry-After") if error.headers else None
                    self._sleep(float(retry_after) if retry_after else 2.0 * (attempt + 1))
                    continue
                if error.code in (404, 405, 410):
                    raise EndpointNotAvailable(path) from error
                if error.code == 401:
                    raise AuthenticationFailed(path) from error
                detail = error.read().decode(errors="ignore")[:500]
                if error.code == 400 and "search" in path:
                    raise InvalidQuery(_jira_error_message(detail)) from error
                raise RuntimeError(f"Jira returned {error.code} for {path}: {detail}") from error
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                # Endereço errado ou sem conexão: tentar 5 vezes só atrasa.
                if attempt >= 1:
                    reason = getattr(error, "reason", error)
                    raise JiraUnreachable(f"{self.base_url} ({reason})") from error
                self._sleep(2.0)

        raise RuntimeError(f"Jira kept failing for {path} after {MAX_RETRIES} attempts")

    def search(
        self,
        jql: str,
        fields: list[str],
        expand_changelog: bool = True,
    ) -> Iterator[dict]:
        """
        Paginated search. Jira Cloud uses /search/jql with nextPageToken;
        Data Center/Server uses the classic /search with startAt. The
        classic API is used automatically when the new one is missing.
        """
        if not self.uses_classic_search:
            try:
                yield from self._search_cloud(jql, fields, expand_changelog)
                return
            except EndpointNotAvailable:
                self.uses_classic_search = True

        yield from self._search_classic(jql, fields, expand_changelog)

    def _search_cloud(self, jql, fields, expand_changelog) -> Iterator[dict]:
        next_page_token = None
        while True:
            body = {"jql": jql, "fields": fields, "maxResults": PAGE_SIZE}
            if expand_changelog:
                body["expand"] = "changelog"
            if next_page_token:
                body["nextPageToken"] = next_page_token
            page = self.request("POST", "/rest/api/2/search/jql", body)
            yield from page.get("issues", [])
            next_page_token = page.get("nextPageToken")
            if not next_page_token or page.get("isLast", False):
                return

    def _search_classic(self, jql, fields, expand_changelog) -> Iterator[dict]:
        start_at = 0
        while True:
            body = {
                "jql": jql,
                "fields": fields,
                "startAt": start_at,
                "maxResults": PAGE_SIZE,
            }
            if expand_changelog:
                body["expand"] = ["changelog"]
            page = self.request("POST", "/rest/api/2/search", body)
            issues = page.get("issues", [])
            yield from issues
            start_at += len(issues)
            if not issues or start_at >= page.get("total", 0):
                return

    @property
    def has_credentials(self) -> bool:
        return "Authorization" in self.headers

    def check_login(self) -> str | None:
        """
        Confirms the credentials before reading anything. Returns the
        account name, or None when running without credentials.

        Jira Cloud does not reject an anonymous search: it returns an empty
        list. Checking first avoids a silent run with zero issues.
        """
        if not self.has_credentials:
            return None
        account = self.request("GET", "/rest/api/2/myself")
        return account.get("displayName") or account.get("name") or "ok"

    def count_issues(self, jql: str) -> int | None:
        """How many issues the JQL matches, without downloading them."""
        try:
            result = self.request(
                "POST", "/rest/api/3/search/approximate-count", {"jql": jql}
            )
            return int(result.get("count", 0))
        except EndpointNotAvailable:
            pass
        try:
            result = self.request(
                "POST",
                "/rest/api/2/search",
                {"jql": jql, "maxResults": 0, "fields": ["key"]},
            )
            return int(result.get("total", 0))
        except EndpointNotAvailable:
            return None

    def status_categories(self) -> dict[str, str]:
        """Status name -> category key (new, indeterminate, done)."""
        try:
            statuses = self.request("GET", "/rest/api/2/status")
        except EndpointNotAvailable:
            return {}
        return {
            status["name"]: status.get("statusCategory", {}).get("key", "")
            for status in statuses
            if isinstance(status, dict) and "name" in status
        }

    def full_changelog(self, issue_key: str) -> list[dict]:
        """
        Search results may cut long changelogs. Jira Cloud offers a
        paginated endpoint for the full history; Data Center returns it
        with the issue.
        """
        histories: list[dict] = []
        try:
            start_at = 0
            while True:
                page = self.request(
                    "GET",
                    f"/rest/api/2/issue/{urllib.parse.quote(issue_key)}/changelog"
                    f"?startAt={start_at}&maxResults={PAGE_SIZE}",
                )
                values = page.get("values", [])
                histories.extend(values)
                start_at += len(values)
                if not values or page.get("isLast", True):
                    return histories
        except EndpointNotAvailable:
            issue = self.request(
                "GET",
                f"/rest/api/2/issue/{urllib.parse.quote(issue_key)}?fields=status&expand=changelog",
            )
            return issue.get("changelog", {}).get("histories", [])


# ==========================================================
# TRANSFORMATION (pure functions, no network)
# ==========================================================


@dataclass
class ConnectorSettings:
    team_field: str = "components"
    excluded_resolutions: set[str] = field(
        default_factory=lambda: set(DEFAULT_EXCLUDED_RESOLUTIONS)
    )
    excluded_types_from_flow_time: set[str] = field(
        default_factory=lambda: set(DEFAULT_EXCLUDED_TYPES_FROM_FLOW_TIME)
    )
    tribe: str = "Organization"


def required_fields(settings: ConnectorSettings) -> list[str]:
    fields = [
        "project",
        "issuetype",
        "status",
        "created",
        "resolutiondate",
        "resolution",
        "issuelinks",
    ]
    if settings.team_field not in fields:
        fields.append(settings.team_field)
    return fields


def _name_of(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        return value.strip() or None
    if isinstance(value, (int, float)):
        return str(value)
    if isinstance(value, dict):
        for key in ("name", "value", "title", "displayName", "key"):
            if value.get(key):
                return str(value[key]).strip()
        return None
    if isinstance(value, list):
        for element in value:
            name = _name_of(element)
            if name:
                return name
    return None


def extract_team(issue: dict, team_field: str) -> str | None:
    """
    Team of an issue, from the configured field. Lists (components,
    labels, multi-select) use the first value.
    """
    fields = issue.get("fields", {})
    if team_field == "project":
        return _name_of(fields.get("project", {}).get("key"))
    return _name_of(fields.get(team_field))


def _to_iso(value: str | None) -> str | None:
    if not value:
        return None
    parsed = pd.to_datetime(value, utc=True, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed.strftime("%Y-%m-%dT%H:%M:%SZ")


def find_started_at(histories: Iterable[dict], status_categories: dict[str, str]) -> str | None:
    """
    First moment the issue entered a status of the "in progress"
    category. Without the category map, any move out of the first
    status counts as a start.
    """
    changes = []
    for history in histories or []:
        for item in history.get("items", []):
            if item.get("field") == "status":
                changes.append((history.get("created"), item.get("toString")))

    changes = [(when, to) for when, to in changes if when]
    changes.sort(key=lambda change: pd.to_datetime(change[0], utc=True))

    for when, to_status in changes:
        category = status_categories.get(to_status or "")
        if category == "indeterminate" or (not status_categories and to_status):
            return _to_iso(when)
    return None


def extract_dependencies(issue: dict) -> tuple[list[tuple[str, str]], int]:
    """
    Dependency pairs (source depends on target) from the issue links.

    The meaning comes from the link's outward description:
    - "... blocks ..."      : outward issue is blocked by this one
    - "... depends on ..."  : this issue depends on the outward one
    Links of other kinds (relates, duplicates, clones) are ignored and
    counted, so the user can see what was left out.
    """
    key = issue.get("key")
    pairs: list[tuple[str, str]] = []
    ignored = 0

    for link in issue.get("fields", {}).get("issuelinks", []) or []:
        outward_text = (link.get("type", {}).get("outward") or "").lower()
        is_blocks = "block" in outward_text
        is_depends = "depend" in outward_text and "depended" not in outward_text

        if not (is_blocks or is_depends):
            ignored += 1
            continue

        if "outwardIssue" in link:
            other = link["outwardIssue"].get("key")
            # this <outward> other
            pair = (other, key) if is_blocks else (key, other)
        elif "inwardIssue" in link:
            other = link["inwardIssue"].get("key")
            # other <outward> this
            pair = (key, other) if is_blocks else (other, key)
        else:
            continue

        if other and pair[0] != pair[1]:
            pairs.append(pair)

    return pairs, ignored


def parse_issue(
    issue: dict,
    settings: ConnectorSettings,
    status_categories: dict[str, str],
    in_scope: bool = True,
) -> dict:
    fields = issue.get("fields", {})
    issue_type = _name_of(fields.get("issuetype")) or ""
    is_subtask = bool((fields.get("issuetype") or {}).get("subtask"))
    resolution = _name_of(fields.get("resolution"))

    counts_for_flow_time = (
        in_scope
        and resolution is not None
        and resolution not in settings.excluded_resolutions
        and issue_type not in settings.excluded_types_from_flow_time
        and not is_subtask
    )

    status = fields.get("status") or {}
    status_category = (status.get("statusCategory") or {}).get("key") or status_categories.get(
        _name_of(status) or "", ""
    )

    return {
        "item_id": issue.get("key"),
        "team": extract_team(issue, settings.team_field),
        "created_at": _to_iso(fields.get("created")) if in_scope else None,
        "started_at": (
            find_started_at(issue.get("changelog", {}).get("histories", []), status_categories)
            if in_scope
            else None
        ),
        "resolved_at": _to_iso(fields.get("resolutiondate")) if counts_for_flow_time else None,
        "issue_type": issue_type,
        "status_category": status_category,
        "project": (fields.get("project") or {}).get("key"),
        "in_scope": in_scope,
    }


@dataclass
class ExtractionReport:
    issues_in_scope: int = 0
    linked_issues_outside_scope: int = 0
    items_without_team: int = 0
    dependencies: int = 0
    dependencies_dropped_unknown_item: int = 0
    links_ignored_not_dependency: int = 0

    def lines(self) -> list[str]:
        return [
            f"issues in the JQL scope        : {self.issues_in_scope}",
            f"linked issues outside the scope: {self.linked_issues_outside_scope} (used only for their team)",
            f"items without team (dropped)   : {self.items_without_team}",
            f"dependencies kept              : {self.dependencies}",
            f"dependencies dropped (other item without team or unreadable): {self.dependencies_dropped_unknown_item}",
            f"links ignored (not dependency) : {self.links_ignored_not_dependency}",
        ]


def build_canonical_tables(
    issues: list[dict],
    linked_issues: list[dict],
    settings: ConnectorSettings,
    status_categories: dict[str, str],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, ExtractionReport]:
    report = ExtractionReport(issues_in_scope=len(issues))

    rows = [parse_issue(issue, settings, status_categories, True) for issue in issues]
    in_scope_keys = {row["item_id"] for row in rows}
    rows += [
        parse_issue(issue, settings, status_categories, False)
        for issue in linked_issues
        if issue.get("key") not in in_scope_keys
    ]
    report.linked_issues_outside_scope = len(rows) - len(in_scope_keys)

    item_columns = [
        "item_id", "team", "created_at", "started_at", "resolved_at",
        "issue_type", "status_category", "project", "in_scope",
    ]
    items = pd.DataFrame(rows, columns=item_columns).drop_duplicates(subset=["item_id"])
    report.items_without_team = int(items["team"].isna().sum())
    items = items.dropna(subset=["team"])

    pairs: list[tuple[str, str]] = []
    for issue in issues:
        issue_pairs, ignored = extract_dependencies(issue)
        pairs.extend(issue_pairs)
        report.links_ignored_not_dependency += ignored

    relationships = pd.DataFrame(pairs, columns=["source_item", "target_item"]).drop_duplicates()
    known = set(items["item_id"])
    readable = relationships["source_item"].isin(known) & relationships["target_item"].isin(known)
    report.dependencies_dropped_unknown_item = int((~readable).sum())
    relationships = relationships[readable].sort_values(["source_item", "target_item"])
    report.dependencies = len(relationships)

    team_mapping = (
        items.groupby("team")["project"]
        .agg(lambda projects: Counter(projects.dropna()).most_common(1)[0][0] if projects.notna().any() else "")
        .reset_index()
        .rename(columns={"project": "cluster"})
        .assign(tribe=settings.tribe)
        .sort_values(["cluster", "team"])
    )

    work_items = items[
        [
            "item_id",
            "team",
            "created_at",
            "started_at",
            "resolved_at",
            "issue_type",
            "status_category",
            "in_scope",
        ]
    ].sort_values("item_id")

    return work_items, relationships, team_mapping, report


# ==========================================================
# ORCHESTRATION
# ==========================================================


def _linked_keys_outside_scope(issues: list[dict]) -> list[str]:
    in_scope = {issue.get("key") for issue in issues}
    linked: set[str] = set()
    for issue in issues:
        for source, target in extract_dependencies(issue)[0]:
            linked.update({source, target})
    return sorted(linked - in_scope)


def extract_from_jira(
    client: JiraClient,
    jql: str,
    settings: ConnectorSettings,
    progress: Callable[[str], None] = print,
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame, ExtractionReport]:
    status_categories = client.status_categories()
    fields = required_fields(settings)

    issues: list[dict] = []
    for issue in client.search(jql, fields, expand_changelog=True):
        changelog = issue.get("changelog") or {}
        histories = changelog.get("histories", [])
        if changelog.get("total", len(histories)) > len(histories):
            issue["changelog"] = {"histories": client.full_changelog(issue["key"])}
        issues.append(issue)
        if len(issues) % 500 == 0:
            progress(f"  {len(issues)} issues read")

    progress(f"  {len(issues)} issues read in the JQL scope")

    linked_keys = _linked_keys_outside_scope(issues)
    linked_issues: list[dict] = []
    team_only_fields = ["project", "issuetype", settings.team_field]
    for start in range(0, len(linked_keys), LINKED_ISSUES_BATCH):
        batch = linked_keys[start : start + LINKED_ISSUES_BATCH]
        quoted = ", ".join(f'"{key}"' for key in batch)
        try:
            linked_issues.extend(
                client.search(f"key in ({quoted})", team_only_fields, expand_changelog=False)
            )
        except RuntimeError:
            # Jira rejects the whole batch if one key is missing or
            # unreadable (deleted issue, project without permission).
            # Retry one by one and keep what can be read.
            for key in batch:
                try:
                    linked_issues.extend(
                        client.search(f'key = "{key}"', team_only_fields, expand_changelog=False)
                    )
                except RuntimeError:
                    continue

    if linked_keys:
        progress(f"  {len(linked_issues)} of {len(linked_keys)} linked issues outside the scope read")

    return build_canonical_tables(issues, linked_issues, settings, status_categories)


def write_outputs(
    work_items: pd.DataFrame,
    relationships: pd.DataFrame,
    team_mapping: pd.DataFrame,
    output_dir: Path,
) -> None:
    output_dir.mkdir(parents=True, exist_ok=True)
    work_items.to_csv(output_dir / "work_items.csv", index=False)
    relationships.to_csv(output_dir / "relationships.csv", index=False)
    team_mapping.to_csv(output_dir / "team_mapping.csv", index=False)


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog=prog,
        description="Extract FlowRadar input files from Jira (structure and dates only).",
    )
    parser.add_argument("--url", required=True, help="Jira base URL")
    parser.add_argument("--jql", required=True, help="Which issues to analyze")
    parser.add_argument(
        "--team-field",
        default="components",
        help="Field that holds the team: components (default), project, labels or a custom field id such as customfield_10001",
    )
    parser.add_argument("--output", type=Path, default=Path("data/raw/prod"))
    parser.add_argument("--tribe", default="Organization", help="Value for the tribe column")
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the confirmation that shows how many issues will be read",
    )
    parser.add_argument(
        "--anonymize",
        action="store_true",
        help="Replace team, project, tribe and issue keys with codes. A private key file is written to map them back.",
    )
    args = parser.parse_args(argv)

    client = JiraClient(
        args.url,
        email=os.environ.get("JIRA_EMAIL"),
        token=os.environ.get("JIRA_TOKEN"),
        personal_access_token=os.environ.get("JIRA_PAT"),
    )
    settings = ConnectorSettings(team_field=args.team_field, tribe=args.tribe)

    print(f"[FlowRadar] Jira: {args.url}")

    try:
        if not client.has_credentials:
            print(
                "[FlowRadar] ⚠ No credentials found (JIRA_EMAIL + JIRA_TOKEN, or JIRA_PAT). "
                "Reading as anonymous: only public data is visible."
            )
        else:
            try:
                account = client.check_login()
            except AuthenticationFailed:
                print(
                    "[FlowRadar] ❌ Jira refused the login (401). Nothing was read.\n"
                    "  Check that JIRA_EMAIL is your Atlassian e-mail and that the token\n"
                    "  is still valid at https://id.atlassian.com/manage-profile/security/api-tokens\n"
                    "  (tokens expire on the date chosen when they were created)."
                )
                return 2
            print(f"[FlowRadar] ✔ Logged in as {account}")

        try:
            total = client.count_issues(args.jql)
        except InvalidQuery as error:
            print(
                "[FlowRadar] ❌ Jira did not accept the JQL. Nothing was read.\n"
                f"  JQL: {args.jql}\n"
                f"  Jira says: {error}\n"
                "  Example of a valid JQL: project in (ABC, DEF) AND updated >= -180d"
            )
            return 2
        print(f"[FlowRadar] JQL: {args.jql}")

        if total == 0:
            hint = " Without credentials, private projects are invisible." if not client.has_credentials else ""
            print(f"[FlowRadar] The JQL matches no issues. Nothing was read.{hint}")
            return 1

        if total is not None:
            print(
                f"[FlowRadar] This will read about {total} issues "
                "(key, team, dates, type, status and dependency links only)."
            )

        if not args.yes:
            if not sys.stdin.isatty():
                print("[FlowRadar] Not confirmed. Run again with --yes to proceed without asking.")
                return 1
            answer = input("[FlowRadar] Continue? [y/N] ").strip().lower()
            if answer not in {"y", "yes", "s", "sim"}:
                print("[FlowRadar] Cancelled. Nothing was read.")
                return 1

        print("[FlowRadar] Reading...")
        work_items, relationships, team_mapping, report = extract_from_jira(client, args.jql, settings)
        key_file = None
        if args.anonymize:
            mapping = build_anonymization_map(work_items, relationships, team_mapping)
            work_items, relationships, team_mapping = apply_anonymization(
                work_items, relationships, team_mapping, mapping
            )
            key_file = args.output / KEY_FILE_NAME
            args.output.mkdir(parents=True, exist_ok=True)
            mapping_to_key_table(mapping).to_csv(key_file, index=False)

        write_outputs(work_items, relationships, team_mapping, args.output)
    except JiraUnreachable as error:
        print(
            f"[FlowRadar] ❌ Could not reach Jira: {error}. Nothing was written.\n"
            "  Check the --url (for example https://your-site.atlassian.net) and your connection."
        )
        return 2
    except RuntimeError as error:
        print(f"[FlowRadar] ❌ {error}\n  Nothing was written.")
        return 2
    except KeyboardInterrupt:
        print("\n[FlowRadar] Cancelled. Nothing was written.")
        return 130

    print("[FlowRadar] Extraction finished")
    for line in report.lines():
        print(f"  {line}")
    print(f"[FlowRadar] Files written to {args.output.resolve()}")
    if key_file is not None:
        print(f"[FlowRadar] Anonymized. Key to reverse the codes: {key_file.resolve()}")
        print("[FlowRadar] Keep the key private and never share it with the files.")
    print(f"[FlowRadar] Next: flowradar run --input {args.output}")

    if report.items_without_team and report.items_without_team > report.issues_in_scope / 2:
        print(
            f"[FlowRadar] ⚠ Most items have no value in '{args.team_field}'. "
            "Try another --team-field."
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
