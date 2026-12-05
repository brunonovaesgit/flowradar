"""
Anonymizes a FlowRadar input folder.

Replaces every name that could identify a company in the three input files:
- team     -> "Squad 01", "Squad 02", ...
- cluster  -> "Cluster A", "Cluster B", ...
- tribe    -> "Tribe A", "Tribe B", ...
- item_id  -> "ITEM-1a2b3c4d" (keys like "PAY-123" reveal the project name)

Dates, dependencies and every other column stay the same, so the analysis
gives exactly the same results. Codes are assigned in a random order, so the
numbering does not reveal team size or alphabetical order.

A key file (anonymization_key.csv) is written next to the output, so you can
map the codes back to the real names. Keep it private: whoever has it can
undo the anonymization. Do not share the key with the anonymized files.

Usage:
    flowradar anonymize --input data/raw/prod --output data/raw/prod-anon
"""

from __future__ import annotations

import argparse
import hashlib
import secrets
import string
from pathlib import Path

import pandas as pd

KEY_FILE_NAME = "anonymization_key.csv"
FILE_NAMES = {
    "work_items": "work_items.csv",
    "relationships": "relationships.csv",
    "team_mapping": "team_mapping.csv",
}


def _letter_code(index: int) -> str:
    """0 -> A, 25 -> Z, 26 -> AA ..."""
    letters = string.ascii_uppercase
    code = ""
    index += 1
    while index:
        index, remainder = divmod(index - 1, 26)
        code = letters[remainder] + code
    return code


def _shuffled(values, rng: secrets.SystemRandom) -> list[str]:
    unique = sorted({str(value) for value in values if pd.notna(value)})
    rng.shuffle(unique)
    return unique


def build_anonymization_map(
    work_items: pd.DataFrame,
    relationships: pd.DataFrame,
    team_mapping: pd.DataFrame,
    salt: str | None = None,
    rng: secrets.SystemRandom | None = None,
) -> dict[str, dict[str, str]]:
    rng = rng or secrets.SystemRandom()
    salt = salt or secrets.token_hex(16)

    teams = _shuffled(
        list(work_items["team"]) + list(team_mapping["team"]),
        rng,
    )
    width = max(2, len(str(len(teams))))
    team_map = {team: f"Squad {i + 1:0{width}d}" for i, team in enumerate(teams)}

    cluster_map = {
        cluster: f"Cluster {_letter_code(i)}"
        for i, cluster in enumerate(_shuffled(team_mapping["cluster"], rng))
    }
    tribe_map = {
        tribe: f"Tribe {_letter_code(i)}"
        for i, tribe in enumerate(_shuffled(team_mapping["tribe"], rng))
    }

    item_ids = set(work_items["item_id"].astype(str))
    item_ids |= set(relationships["source_item"].astype(str))
    item_ids |= set(relationships["target_item"].astype(str))

    item_map: dict[str, str] = {}
    used: set[str] = set()
    for item_id in sorted(item_ids):
        digest = hashlib.sha256(f"{salt}:{item_id}".encode()).hexdigest()
        length = 8
        code = f"ITEM-{digest[:length]}"
        while code in used:
            length += 2
            code = f"ITEM-{digest[:length]}"
        used.add(code)
        item_map[item_id] = code

    return {
        "team": team_map,
        "cluster": cluster_map,
        "tribe": tribe_map,
        "item": item_map,
    }


def apply_anonymization(
    work_items: pd.DataFrame,
    relationships: pd.DataFrame,
    team_mapping: pd.DataFrame,
    mapping: dict[str, dict[str, str]],
) -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    work_items = work_items.copy()
    relationships = relationships.copy()
    team_mapping = team_mapping.copy()

    work_items["item_id"] = work_items["item_id"].astype(str).map(mapping["item"])
    work_items["team"] = work_items["team"].astype(str).map(mapping["team"])

    relationships["source_item"] = relationships["source_item"].astype(str).map(mapping["item"])
    relationships["target_item"] = relationships["target_item"].astype(str).map(mapping["item"])

    team_mapping["team"] = team_mapping["team"].astype(str).map(mapping["team"])
    team_mapping["cluster"] = team_mapping["cluster"].astype(str).map(mapping["cluster"])
    team_mapping["tribe"] = team_mapping["tribe"].astype(str).map(mapping["tribe"])

    return (
        work_items.sort_values("item_id").reset_index(drop=True),
        relationships.sort_values(["source_item", "target_item"]).reset_index(drop=True),
        team_mapping.sort_values("team").reset_index(drop=True),
    )


def mapping_to_key_table(mapping: dict[str, dict[str, str]]) -> pd.DataFrame:
    rows = [
        {"kind": kind, "original": original, "code": code}
        for kind, values in mapping.items()
        for original, code in values.items()
    ]
    return pd.DataFrame(rows, columns=["kind", "original", "code"])


def _resolve_input_file(input_dir: Path, file_name: str) -> Path:
    """Accepts both work_items.csv and example_work_items.csv."""
    for candidate in (input_dir / file_name, input_dir / f"example_{file_name}"):
        if candidate.exists():
            return candidate
    raise FileNotFoundError(f"{file_name} not found in {input_dir}")


def anonymize_folder(input_dir: Path, output_dir: Path) -> Path:
    tables = {
        name: pd.read_csv(_resolve_input_file(input_dir, file_name), encoding="utf-8-sig")
        for name, file_name in FILE_NAMES.items()
    }

    mapping = build_anonymization_map(**tables)
    work_items, relationships, team_mapping = apply_anonymization(**tables, mapping=mapping)

    output_dir.mkdir(parents=True, exist_ok=True)
    work_items.to_csv(output_dir / FILE_NAMES["work_items"], index=False)
    relationships.to_csv(output_dir / FILE_NAMES["relationships"], index=False)
    team_mapping.to_csv(output_dir / FILE_NAMES["team_mapping"], index=False)

    key_file = output_dir / KEY_FILE_NAME
    mapping_to_key_table(mapping).to_csv(key_file, index=False)
    return key_file


def main(argv: list[str] | None = None, prog: str | None = None) -> int:
    parser = argparse.ArgumentParser(prog=prog, description="Anonymize a FlowRadar input folder.")
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.input.resolve() == args.output.resolve():
        parser.error("--output must be a different folder from --input")

    key_file = anonymize_folder(args.input, args.output)
    print(f"[FlowRadar] Anonymized files written to {args.output.resolve()}")
    print(f"[FlowRadar] Key to reverse the codes: {key_file.resolve()}")
    print("[FlowRadar] Keep the key private and never share it with the files.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
