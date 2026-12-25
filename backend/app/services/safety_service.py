"""Deterministic dietary and allergen safety engine (DEC-05).

Implements the exact founder-approved 8-condition allergen matrix:
- Explicit user allergen conflict -> REJECT (ALLERGEN_CONFLICT).
- Verified complete, valid non-conflicting data -> PASS represented check
  (still discloses cross-contamination uncertainty).
- Incomplete / unverified populated array (`allergens_verified_complete=False`)
  -> UNKNOWN (UNKNOWN_ALLERGEN_COVERAGE); fails closed for allergic users.
- Empty allergen array (`[]`) -> UNKNOWN; fails closed for allergic users.
- Missing (`None`) allergen field -> UNKNOWN; fails closed.
- Malformed allergen field -> UNKNOWN; fails closed.
- User declares unsupported allergen -> UNKNOWN_ALLERGEN_COVERAGE; fails closed.
- Cross-contamination info unavailable -> NEVER guarantee allergen-free food.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

SUPPORTED_DIETS: frozenset[str] = frozenset({"veg", "egg", "nonveg", "jain"})

SUPPORTED_ALLERGENS: frozenset[str] = frozenset(
    {"dairy", "egg", "gluten", "peanut", "shellfish", "soy", "tree_nut"}
)

ALLERGEN_SYNONYMS: dict[str, str] = {
    "dairy": "dairy",
    "milk": "dairy",
    "lactose": "dairy",
    "egg": "egg",
    "eggs": "egg",
    "gluten": "gluten",
    "wheat": "gluten",
    "peanut": "peanut",
    "peanuts": "peanut",
    "groundnut": "peanut",
    "groundnuts": "peanut",
    "shellfish": "shellfish",
    "prawns": "shellfish",
    "prawn": "shellfish",
    "shrimp": "shellfish",
    "crustacean": "shellfish",
    "crustaceans": "shellfish",
    "soy": "soy",
    "soya": "soy",
    "soybean": "soy",
    "soybeans": "soy",
    "tree_nut": "tree_nut",
    "tree nut": "tree_nut",
    "tree nuts": "tree_nut",
    "tree-nut": "tree_nut",
    "tree-nuts": "tree_nut",
}

AllergenDecision = Literal["ALLOWED", "ALLERGEN_CONFLICT", "UNKNOWN_ALLERGEN_COVERAGE"]


@dataclass(frozen=True)
class AllergenCheckResult:
    eligible: bool
    code: AllergenDecision
    reason: str
    cross_contamination_warning: bool


@dataclass(frozen=True)
class NormalizedAllergens:
    canonical: list[str]
    unsupported: list[str]


def normalize_user_allergens(raw_allergens: list[str]) -> NormalizedAllergens:
    """Normalize declared user allergens using the controlled synonym map only.

    Ambiguous or unmapped allergens (e.g., ``fish``, ``sesame``, ``nut``) are
    preserved in ``unsupported`` so downstream checks fail closed.
    """
    canonical: list[str] = []
    unsupported: list[str] = []
    seen_c: set[str] = set()
    seen_u: set[str] = set()

    for item in raw_allergens:
        cleaned = " ".join(item.strip().lower().split())
        mapped = ALLERGEN_SYNONYMS.get(cleaned)
        if mapped is not None:
            if mapped not in seen_c:
                canonical.append(mapped)
                seen_c.add(mapped)
        elif cleaned and cleaned not in seen_u:
            unsupported.append(cleaned)
            seen_u.add(cleaned)

    return NormalizedAllergens(canonical=canonical, unsupported=unsupported)


def is_diet_compatible(veg_type: str, jain_friendly: bool, user_diet: str) -> bool:
    """Deterministic dietary eligibility (never infers Jain or veg from names)."""
    if user_diet == "nonveg":
        return veg_type in ("veg", "egg", "nonveg")
    if user_diet == "egg":
        return veg_type in ("veg", "egg")
    if user_diet == "veg":
        return veg_type == "veg"
    if user_diet == "jain":
        return jain_friendly is True and veg_type == "veg"
    return False


def check_dish_allergens(
    dish_allergens: Any,
    allergens_verified_complete: bool,
    user_allergens: list[str],
) -> AllergenCheckResult:
    """Apply the approved 8-condition allergen safety matrix deterministically."""
    normalized = normalize_user_allergens(user_allergens)
    has_declared_allergens = bool(normalized.canonical or normalized.unsupported)

    # No allergens declared by user -> allergen check does not block.
    if not has_declared_allergens:
        return AllergenCheckResult(
            eligible=True,
            code="ALLOWED",
            reason="No user allergens declared.",
            cross_contamination_warning=False,
        )

    # Condition: unsupported user-declared allergen always fails closed.
    if normalized.unsupported:
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason=(
                "Unsupported allergen(s) not covered by dataset taxonomy: "
                + ", ".join(normalized.unsupported)
            ),
            cross_contamination_warning=True,
        )

    # Condition: missing or malformed dish allergen data -> fail closed.
    if dish_allergens is None or not isinstance(dish_allergens, list):
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason="Dish allergen data is missing or malformed.",
            cross_contamination_warning=True,
        )

    for entry in dish_allergens:
        if not isinstance(entry, str) or entry not in SUPPORTED_ALLERGENS:
            return AllergenCheckResult(
                eligible=False,
                code="UNKNOWN_ALLERGEN_COVERAGE",
                reason="Dish allergen data contains an invalid or unrecognized token.",
                cross_contamination_warning=True,
            )

    # Condition: explicit user allergen conflict -> reject immediately.
    conflicts = sorted(set(dish_allergens) & set(normalized.canonical))
    if conflicts:
        return AllergenCheckResult(
            eligible=False,
            code="ALLERGEN_CONFLICT",
            reason="Dish contains declared allergen(s): " + ", ".join(conflicts),
            cross_contamination_warning=True,
        )

    # Condition: empty array -> unknown, never claim verified safety.
    if len(dish_allergens) == 0:
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason="Dish has an empty allergen list; absence of allergens is unverified.",
            cross_contamination_warning=True,
        )

    # Condition: populated but unverified/incomplete array -> fail closed (DEC-05).
    if not allergens_verified_complete:
        return AllergenCheckResult(
            eligible=False,
            code="UNKNOWN_ALLERGEN_COVERAGE",
            reason=(
                "Dish allergen list is not verified as complete; cannot confirm absence of: "
                + ", ".join(normalized.canonical)
            ),
            cross_contamination_warning=True,
        )

    # Condition: verified complete, valid non-conflicting data -> may pass.
    return AllergenCheckResult(
        eligible=True,
        code="ALLOWED",
        reason="No conflict in verified complete allergen data (cross-contamination unverified).",
        cross_contamination_warning=True,
    )
