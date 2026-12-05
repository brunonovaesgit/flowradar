"""
Atalho mantido por compatibilidade. Equivale a `flowradar compare`.
"""

from flowradar.compare import main

if __name__ == "__main__":
    raise SystemExit(main())
