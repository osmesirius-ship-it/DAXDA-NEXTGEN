/-
Copyright 2024-2026 Nicole Bess
SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial

Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
OR a separately executed formal Commercial License Contract with Nicole Bess.
See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.
-/

import Mathlib
theorem ctrl_true (a b : ℕ) : a + b = b + a := Nat.add_comm a b
#print axioms ctrl_true
