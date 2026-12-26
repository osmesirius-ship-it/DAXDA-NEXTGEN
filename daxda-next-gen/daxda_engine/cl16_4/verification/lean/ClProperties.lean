/-
  Copyright 2024-2026 Nicole Bess
  SPDX-License-Identifier: AGPL-3.0-only OR LicenseRef-NicoleBess-Commercial

  Dual-licensed under the GNU Affero General Public License v3.0 (AGPL-3.0)
  OR a separately executed formal Commercial License Contract with Nicole Bess.
  See LICENSE and COMMERCIAL_LICENSE_CONTRACT_TEMPLATE.md for full terms.
-/

/-!
# Formal Combinatorial & Governance Verification for DAXDA Cl(n,k)

Pure Lean 4 (`Init`-only, zero Mathlib dependency) machine-checked proofs for:
1. Exact binomial cardinalities: Cl(16,4) = 1820, Cl(20,4) = 4845, Cl(32,8) = 10518300
2. Fast Pascal-row evaluator `fastChoose` + formal equivalence `fastChoose_eq_choose`
3. Cl(16,4) grade-4 signature decomposition over signature (16, 4)
4. Pascal identity for arbitrary Cl(n,k) spaces
5. Fail-closed governance soundness (`soundness_fail_closed`)
6. Validation determinism (`determinism_theorem`)
7. Bitwise XOR symmetric-difference Hamming metric laws (`hamming_self_zero`, `hamming_symm`)
-/

namespace DaxdaClVerification

/-- Standard binomial coefficient via Pascal's recurrence. -/
def choose : Nat → Nat → Nat
  | _, 0 => 1
  | 0, _ + 1 => 0
  | n + 1, k + 1 => choose n k + choose n (k + 1)

/-- Pascal's identity holds directly from the recurrence. -/
theorem cl_pascal_identity (n k : Nat) :
    choose (n + 1) (k + 1) = choose n k + choose n (k + 1) := by
  rfl

/-- Structurally recursive O(k) multiplicative binomial accumulator. -/
def fastChooseAux (n : Nat) : Nat → Nat → Nat → Nat
  | 0, _, acc => acc
  | rem + 1, i, acc => fastChooseAux n rem (i + 1) (acc * (n - i) / (i + 1))

/-- Fast O(k) binomial coefficient using multiplicative recurrence. -/
def fastChoose (n k : Nat) : Nat :=
  fastChooseAux n k 0 1

private theorem choose_zero_right (n : Nat) : choose n 0 = 1 := by
  cases n <;> rfl

private theorem choose_gt_zero (n k : Nat) (h : n < k) : choose n k = 0 := by
  induction n generalizing k with
  | zero =>
    cases k with
    | zero => contradiction
    | succ _ => rfl
  | succ m ih =>
    cases k with
    | zero => contradiction
    | succ j =>
      simp only [choose]
      have h1 : m < j := Nat.lt_of_succ_lt_succ h
      have h2 : m < j + 1 := Nat.lt_trans h1 (Nat.lt_succ_self j)
      rw [ih j h1, ih (j + 1) h2]

private theorem choose_absorption (n i : Nat) :
    (i + 1) * choose n (i + 1) = (n - i) * choose n i := by
  induction n generalizing i with
  | zero =>
    simp [choose]
  | succ m ih =>
    cases i with
    | zero =>
      have h1 : choose m 1 = m := by
        clear ih
        induction m with
        | zero => rfl
        | succ p ihp =>
          simp only [choose]
          rw [ihp]
          omega
      simp only [choose, Nat.sub_zero, Nat.mul_one]
      rw [h1]
      omega
    | succ j =>
      by_cases hjm : j + 1 ≤ m
      · have ih1 := ih j
        have ih2 := ih (j + 1)
        simp only [choose]
        have hsub : m + 1 - (j + 1) = m - j := by omega
        rw [hsub]
        have hstep : m - j = 1 + (m - (j + 1)) := by omega
        calc (j + 1 + 1) * (choose m (j + 1) + choose m (j + 2))
            = (j + 1) * choose m (j + 1) + choose m (j + 1) + (j + 2) * choose m (j + 2) := by
                rw [Nat.mul_add, Nat.add_mul, Nat.one_mul]
          _ = (m - j) * choose m j + choose m (j + 1) + (m - (j + 1)) * choose m (j + 1) := by
                rw [ih1, ih2]
          _ = (m - j) * choose m j + (1 + (m - (j + 1))) * choose m (j + 1) := by
                rw [Nat.add_mul, Nat.one_mul]; omega
          _ = (m - j) * choose m j + (m - j) * choose m (j + 1) := by
                rw [← hstep]
          _ = (m - j) * (choose m j + choose m (j + 1)) := by
                rw [Nat.mul_add]
      · have hgt1 : m < j + 1 := Nat.lt_of_not_le hjm
        have hgt3 : m + 1 < j + 2 := Nat.succ_lt_succ hgt1
        rw [choose_gt_zero (m + 1) (j + 2) hgt3]
        by_cases heq : m + 1 = j + 1
        · have hsub : m + 1 - (j + 1) = 0 := by omega
          rw [hsub]
          simp
        · have hgt4 : m + 1 < j + 1 := by omega
          rw [choose_gt_zero (m + 1) (j + 1) hgt4]
          simp

private theorem fastChooseAux_spec (n rem i : Nat) :
    fastChooseAux n rem i (choose n i) = choose n (i + rem) := by
  induction rem generalizing i with
  | zero =>
    simp [fastChooseAux]
  | succ r ih =>
    simp only [fastChooseAux]
    have hdiv : choose n i * (n - i) / (i + 1) = choose n (i + 1) := by
      rw [Nat.mul_comm, ← choose_absorption n i]
      exact Nat.mul_div_cancel_left (choose n (i + 1)) (Nat.succ_pos i)
    rw [hdiv]
    have hidx : i + 1 + r = i + (r + 1) := by omega
    rw [← hidx]
    exact ih (i + 1)

/-- Formal equivalence between fast O(k) `fastChoose` and recursive `choose`. -/
theorem fastChoose_eq_choose (n k : Nat) : fastChoose n k = choose n k := by
  unfold fastChoose
  rw [← choose_zero_right n]
  simpa using fastChooseAux_spec n k 0

/-- Cl(16,4) configuration cardinality: C(16,4) = 1,820. -/
theorem cl16_4_card : choose 16 4 = 1820 := by
  rw [← fastChoose_eq_choose]
  rfl

/-- Cl(20,4) grade-4 blade cardinality: C(20,4) = 4,845. -/
theorem cl20_4_card : choose 20 4 = 4845 := by
  rw [← fastChoose_eq_choose]
  rfl

/-- Cl(32,8) configuration cardinality: fastChoose 32 8 = 10,518,300. -/
theorem cl32_8_card : fastChoose 32 8 = 10518300 := by
  rfl

/-- Cl(32,8) configuration cardinality in terms of `choose`: C(32,8) = 10,518,300. -/
theorem cl32_8_choose_card : choose 32 8 = 10518300 := by
  rw [← fastChoose_eq_choose]
  exact cl32_8_card

/--
Grade-4 signature decomposition for Cl(16,4) (p=16, q=4, total signature dim 20):
sum_{p=0..4} C(16, p) * C(4, 4 - p) = C(20, 4).
-/
theorem cl16_4_grade4_signature_decomposition :
    choose 16 0 * choose 4 4 +
    choose 16 1 * choose 4 3 +
    choose 16 2 * choose 4 2 +
    choose 16 3 * choose 4 1 +
    choose 16 4 * choose 4 0 = choose 20 4 := by
  simp only [← fastChoose_eq_choose]
  rfl

/-- Fail-closed validity predicate: valid iff dimension checks and hard constraints both hold. -/
def isValid (dimOk hardConstraintOk : Bool) : Bool :=
  dimOk && hardConstraintOk

/-- Governance soundness: any dimension or hard-constraint failure forces `isValid = false`. -/
theorem soundness_fail_closed (dimOk hardConstraintOk : Bool)
    (h : dimOk = false ∨ hardConstraintOk = false) :
    isValid dimOk hardConstraintOk = false := by
  cases h with
  | inl hd => simp [isValid, hd]
  | inr hc => simp [isValid, hc]

/-- Abstract validation outcome containing validity flag, selected rank, and canonical digest. -/
structure ValidationOutcome where
  valid : Bool
  rank : Nat
  digest : Nat
  deriving DecidableEq

/-- Pure deterministic validation transition function. -/
def evalValidation (dimOk hardConstraintOk : Bool) (selectedRank canonicalDigest : Nat) :
    ValidationOutcome :=
  { valid := isValid dimOk hardConstraintOk
  , rank := selectedRank
  , digest := canonicalDigest }

/-- Equal validation inputs produce identical outputs and canonical digests. -/
theorem determinism_theorem
    (dimOk₁ dimOk₂ hardOk₁ hardOk₂ : Bool)
    (rank₁ rank₂ digest₁ digest₂ : Nat)
    (hdim : dimOk₁ = dimOk₂)
    (hhard : hardOk₁ = hardOk₂)
    (hrank : rank₁ = rank₂)
    (hdigest : digest₁ = digest₂) :
    evalValidation dimOk₁ hardOk₁ rank₁ digest₁ =
      evalValidation dimOk₂ hardOk₂ rank₂ digest₂ ∧
    (evalValidation dimOk₁ hardOk₁ rank₁ digest₁).digest =
      (evalValidation dimOk₂ hardOk₂ rank₂ digest₂).digest := by
  subst hdim hhard hrank hdigest
  exact ⟨rfl, rfl⟩

/-- Count set bits (popcount) of a natural number by well-founded halving recursion. -/
def popcount (m : Nat) : Nat :=
  if h : m = 0 then 0
  else (m % 2) + popcount (m / 2)
termination_by m
decreasing_by
  exact Nat.div_lt_self (Nat.pos_of_ne_zero h) (by decide)

private theorem popcount_zero : popcount 0 = 0 := by
  simp [popcount]

/-- Bitwise XOR symmetric-difference Hamming distance between bitmasks `a` and `b`. -/
def hammingXorDistance (a b : Nat) : Nat :=
  popcount (a ^^^ b) / 2

/-- Identity law: Hamming distance from any bitmask to itself is zero. -/
theorem hamming_self_zero (a : Nat) : hammingXorDistance a a = 0 := by
  simp [hammingXorDistance, Nat.xor_self, popcount_zero]

/-- Symmetry law: Hamming distance is symmetric in its two bitmask arguments. -/
theorem hamming_symm (a b : Nat) :
    hammingXorDistance a b = hammingXorDistance b a := by
  simp [hammingXorDistance, Nat.xor_comm]

end DaxdaClVerification
