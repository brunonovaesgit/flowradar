"""
Command line interface: `flowradar <command> [options]`.

Commands:
    run        analyze a folder (or the bundled example) and build the report
    compare    compare the impact simulations already generated
    jira       extract the input files from Jira (structure and dates only)
    anonymize  replace team, project and issue names with codes
"""

from __future__ import annotations

import sys

from flowradar import __version__

COMMANDS = {
    "run": "Analyze a folder (or the bundled example) and build the report",
    "compare": "Compare the impact simulations already generated",
    "jira": "Extract the input files from Jira (structure and dates only)",
    "anonymize": "Replace team, project and issue names with codes",
}


def _usage() -> str:
    lines = [
        f"FlowRadar {__version__}",
        "",
        "usage: flowradar <command> [options]",
        "",
        "commands:",
    ]
    lines += [f"  {name:<10} {description}" for name, description in COMMANDS.items()]
    lines += [
        "",
        "Run 'flowradar <command> --help' for the options of each command.",
        "Example: flowradar run    (uses the bundled example dataset)",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)

    if not args or args[0] in {"-h", "--help", "help"}:
        print(_usage())
        return 0

    if args[0] in {"-V", "--version", "version"}:
        print(f"flowradar {__version__}")
        return 0

    command, rest = args[0], args[1:]

    # Imports are local so that `flowradar --help` stays fast and a
    # problem in one command does not break the others.
    if command == "run":
        from flowradar.runner import cli as run_cli

        return run_cli(rest, prog="flowradar run")

    if command == "compare":
        from flowradar.compare import main as compare_main

        return compare_main(rest)

    if command == "jira":
        from flowradar.connectors.jira_connector import main as jira_main

        return jira_main(rest, prog="flowradar jira")

    if command == "anonymize":
        from flowradar.pipeline.anonymize import main as anonymize_main

        return anonymize_main(rest, prog="flowradar anonymize")

    print(f"flowradar: unknown command '{command}'\n", file=sys.stderr)
    print(_usage(), file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
