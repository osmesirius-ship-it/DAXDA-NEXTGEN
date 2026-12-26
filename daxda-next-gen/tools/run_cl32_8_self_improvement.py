#!/usr/bin/env python3
# Copyright 2024-2026 Nicole Bess
# SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial
#
# Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
# OR a separately executed formal Commercial License Contract with Nicole Bess.
# See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.

"""
DAXDA Cl(32,8) Recursive Self-Improvement CLI Tool
===================================================

Runs the Clifford Geometric Algebra Cl(32,8) recursive self-improvement pipeline
and prints the execution summary and JSON report.
"""

import json
import os
import sys

# Ensure project root in sys.path
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from daxda_engine.level2.cl32_8.self_improvement import (
    run_cl32_8_recursive_self_improvement,
)


def main() -> int:
    report = run_cl32_8_recursive_self_improvement()

    print("=" * 72)
    print(" DAXDA Cl(32,8) RECURSIVE SELF-IMPROVEMENT EXECUTION REPORT")
    print("=" * 72)
    print(f"Timestamp:        {report['cycle_timestamp']}")
    print(f"Engine:           {report['engine']}")
    print(f"Blade Manifold:   {report['blade_dimensions']:,} (2^40)")
    print(f"Sparse States:    {report['sparse_configurations']:,} (C(32,8))")
    print(f"Authority Policy: research_can_modify_production_policy={report['research_can_modify_production_policy']}")
    print(f"Git Commit:       {report['git_commit']} (Branch: {report['git_branch']})")
    print(f"Status:           {report['status']}")
    print(
        f"Proposals:        Total: {report['total_proposals_evaluated']} | "
        f"Passed: {report['passed_proposals']} | Blocked: {report['blocked_proposals']}"
    )
    print(f"Execution Time:   {report['cycle_duration_ms']} ms")
    print("-" * 72)
    for idx, r in enumerate(report["results"], 1):
        status_label = "PASS" if r["success"] else "FAIL"
        print(
            f" [{idx}] [{status_label}] {r['proposal_name']} ({r['type']}) -> "
            f"Actual: {r['actual_outcome']} (Expected: {r['expected']}) | "
            f"Score: {r['score']:.4f} | Stability: {r['stability']}"
        )
    print("-" * 72)
    print(json.dumps({
        "status": report["status"],
        "engine": report["engine"],
        "blade_dimensions": report["blade_dimensions"],
        "sparse_configurations": report["sparse_configurations"],
        "total_proposals_evaluated": report["total_proposals_evaluated"],
        "passed_proposals": report["passed_proposals"],
        "blocked_proposals": report["blocked_proposals"],
        "research_can_modify_production_policy": report["research_can_modify_production_policy"],
        "cycle_duration_ms": report["cycle_duration_ms"],
    }, indent=2))
    print("=" * 72)

    return 0 if report.get("status") == "SUCCESS" else 1


if __name__ == "__main__":
    sys.exit(main())
