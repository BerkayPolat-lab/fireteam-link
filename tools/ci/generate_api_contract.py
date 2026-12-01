"""Package the authoritative OpenAPI YAML for the API runtime, without a YAML dependency."""

import argparse
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    source = ROOT / "protocol/api/openapi.yaml"
    destination = ROOT / "commandpost/src/fireteam_link/api/openapi.json"
    rendered = json.dumps(yaml.safe_load(source.read_text()), indent=2) + "\n"
    if args.check:
        if destination.read_text() != rendered:
            print(
                "Packaged OpenAPI is stale; run uv run python ../tools/ci/generate_api_contract.py"
            )
            return 1
    else:
        destination.write_text(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
