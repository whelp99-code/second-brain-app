"""Run the #120 pilot against explicitly supplied local files."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .importer import (
    ImportError_,
    _unique_fields,
    _validate_prior,
    import_package,
    query_view,
    withdraw,
)


def _read_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_bytes(), object_pairs_hook=_unique_fields)
    if not isinstance(value, dict):
        raise ImportError_("JSON_OBJECT_REQUIRED")
    return value


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    ingest = commands.add_parser("import", help="Project a retained UTF-8 JSON snapshot")
    ingest.add_argument("manifest", type=Path)
    ingest.add_argument("source", type=Path)
    ingest.add_argument("--prior", type=Path)
    revoke = commands.add_parser("withdraw", help="Record a SourceObject withdrawal")
    revoke.add_argument("prior", type=Path)
    revoke.add_argument("source_id")
    query = commands.add_parser("query", help="Show the dataset for explicitly allowed sources")
    query.add_argument("prior", type=Path)
    query.add_argument("--allow-source", action="append", default=[], metavar="SOURCE_OBJECT_ID")
    args = parser.parse_args()

    try:
        prior = _read_object(args.prior) if args.prior is not None else None
        if args.command == "import":
            manifest = _read_object(args.manifest)
            if "bytes" in manifest:
                raise ImportError_("SOURCE_BYTES_MUST_BE_SEPARATE")
            manifest["bytes"] = args.source.read_bytes().decode("utf-8")
            result = import_package(manifest, prior)
        else:
            assert prior is not None
            if args.command == "withdraw":
                _validate_prior(prior)
                result = withdraw(prior, args.source_id)
            else:
                result = query_view(prior, set(args.allow_source))
    except (OSError, ValueError, ImportError_) as exc:
        print(exc.code if isinstance(exc, ImportError_) else type(exc).__name__, file=sys.stderr)
        return 1

    print(json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
