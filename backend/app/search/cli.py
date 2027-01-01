"""Usage: python -m app.search.cli {rebuild,update}"""

import argparse
import json
import sys

from app.core.config import get_settings
from app.core.db import get_engine
from app.core.logging import configure_logging
from app.search.client import SearchError, TypesenseClient
from app.search.index import CatalogIndex


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.search.cli")
    parser.add_argument("command", choices=["rebuild", "update"])
    args = parser.parse_args(argv)
    configure_logging(get_settings().log_level)
    index = CatalogIndex(get_engine(), TypesenseClient())
    try:
        result = index.rebuild() if args.command == "rebuild" else index.update()
    except SearchError as error:
        print(f"Stopped: {error}", file=sys.stderr)
        return 1
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
