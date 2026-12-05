"""
Atalho mantido por compatibilidade. Equivale a `flowradar run`.

    python run_flowradar.py --input data/raw/prod
"""

from flowradar.runner import cli

if __name__ == "__main__":
    raise SystemExit(cli(prog="run_flowradar.py"))
