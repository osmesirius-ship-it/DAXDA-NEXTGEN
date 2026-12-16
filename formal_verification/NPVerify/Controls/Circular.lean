/-
Copyright 2024-2026 Nicole Bess
SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial

Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
OR a separately executed formal Commercial License Contract with Nicole Bess.
See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.
-/

import Mathlib
-- Circular: assumes the goal as a hypothesis. Kernel accepts it, but it is vacuous and must be flagged.
theorem ctrl_circ (P : Prop) (h : P) : P := h
-- Cheating with sorry: kernel accepts with warning; axiom audit must catch sorryAx.
theorem ctrl_sorry : ∀ n : ℕ, n = n + 1 := by sorry
#print axioms ctrl_sorry
