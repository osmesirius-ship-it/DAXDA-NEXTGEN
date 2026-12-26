#!/usr/bin/env python3
# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

from __future__ import annotations

import argparse
import json
from pathlib import Path

from giza_discovery_engine import analyze_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Giza structural anomaly benchmark.")
    parser.add_argument("dataset", type=Path, help="JSON dataset with measured or labeled simulated observations")
    parser.add_argument("--output", type=Path, help="Optional path for the deterministic JSON receipt")
    args = parser.parse_args()
    result = analyze_file(args.dataset)
    rendered = json.dumps(result, indent=2, sort_keys=True) + "\n"
    if args.output:
        args.output.write_text(rendered, encoding="utf-8")
    else:
        print(rendered, end="")


if __name__ == "__main__":
    main()
