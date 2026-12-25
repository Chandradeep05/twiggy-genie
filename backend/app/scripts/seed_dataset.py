"""Deterministic, idempotent ingestion and reconciliation for twiggy_genie_v1."""

from __future__ import annotations

import argparse
import json
import re
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.db.models import Dish, Restaurant
from app.services.safety_service import SUPPORTED_ALLERGENS

ALLOWED_VEG_TYPES = frozenset({"veg", "egg", "nonveg"})
_OPEN_HOURS_RE = re.compile(r"^(\d{2}):(\d{2})-(\d{2}):(\d{2})$")


def parse_open_hours(raw: str) -> tuple[int, int]:
    """Parse ``HH:MM-HH:MM`` into ``(opens_at_minute, closes_at_minute)``."""
    match = _OPEN_HOURS_RE.fullmatch(raw.strip())
    if not match:
        raise ValueError(f"Invalid open_hours format: {raw!r}")
    oh, om, ch, cm = (int(g) for g in match.groups())
    if not (0 <= oh <= 23 and 0 <= om <= 59 and 0 <= ch <= 23 and 0 <= cm <= 59):
        raise ValueError(f"Out-of-range open_hours value: {raw!r}")
    return oh * 60 + om, ch * 60 + cm


@dataclass(frozen=True)
class IngestionReport:
    dataset_dir: str
    restaurants_validated: int
    dishes_validated: int
    restaurants_closed: int
    overnight_schedules: int
    dishes_empty_allergens: int
    dishes_jain_friendly: int
    distinct_duplicate_name_pairs: int
    excess_duplicate_name_rows: int
    dry_run: bool
    restaurants_upserted: int = 0
    dishes_upserted: int = 0


def load_and_validate_dataset(
    dataset_dir: Path,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], IngestionReport]:
    """Read and strictly validate ``restaurants.json`` and ``dishes.json``.

    Never silently discards invalid rows or invents missing attributes.
    """
    rest_path = dataset_dir / "restaurants.json"
    dish_path = dataset_dir / "dishes.json"
    if not rest_path.is_file() or not dish_path.is_file():
        raise FileNotFoundError(f"Dataset files missing in {dataset_dir}")

    raw_restaurants = json.loads(rest_path.read_text(encoding="utf-8"))
    raw_dishes = json.loads(dish_path.read_text(encoding="utf-8"))
    if not isinstance(raw_restaurants, list) or not isinstance(raw_dishes, list):
        raise ValueError("restaurants.json and dishes.json must be JSON arrays")

    seen_rids: set[str] = set()
    validated_restaurants: list[dict[str, Any]] = []
    closed_count = 0
    overnight_count = 0

    for idx, r in enumerate(raw_restaurants):
        if not isinstance(r, dict):
            raise ValueError(f"Restaurant row {idx} is not an object")
        rid = r.get("id")
        if not isinstance(rid, str) or not rid.strip():
            raise ValueError(f"Restaurant row {idx} missing valid id")
        if rid in seen_rids:
            raise ValueError(f"Duplicate restaurant id: {rid}")
        seen_rids.add(rid)

        for field in ("name", "city", "cuisine", "description", "open_hours"):
            val = r.get(field)
            if not isinstance(val, str) or not val:
                raise ValueError(f"Restaurant {rid} invalid {field}")

        if not isinstance(r.get("is_open"), bool):
            raise ValueError(f"Restaurant {rid} is_open must be bool")
        if not isinstance(r.get("price_band"), int) or not (1 <= r["price_band"] <= 4):
            raise ValueError(f"Restaurant {rid} invalid price_band")
        if not isinstance(r.get("lat"), (int, float)) or not isinstance(r.get("lng"), (int, float)):
            raise ValueError(f"Restaurant {rid} invalid coordinates")
        if not isinstance(r.get("rating"), (int, float)) or not (0 <= r["rating"] <= 5):
            raise ValueError(f"Restaurant {rid} invalid rating")

        opens_min, closes_min = parse_open_hours(r["open_hours"])
        if not r["is_open"]:
            closed_count += 1
        if closes_min < opens_min:
            overnight_count += 1

        validated_restaurants.append(
            {
                "id": rid,
                "name": r["name"],
                "city": r["city"],
                "cuisine": r["cuisine"],
                "description": r["description"],
                "lat": float(r["lat"]),
                "lng": float(r["lng"]),
                "rating": Decimal(str(r["rating"])),
                "open_hours": r["open_hours"],
                "timezone": "Asia/Kolkata",
                "opens_at_minute": opens_min,
                "closes_at_minute": closes_min,
                "is_open": r["is_open"],
                "price_band": r["price_band"],
            }
        )

    seen_dids: set[str] = set()
    name_counts: dict[tuple[str, str], int] = {}
    validated_dishes: list[dict[str, Any]] = []
    empty_allergens = 0
    jain_count = 0

    for idx, d in enumerate(raw_dishes):
        if not isinstance(d, dict):
            raise ValueError(f"Dish row {idx} is not an object")
        did = d.get("id")
        if not isinstance(did, str) or not did.strip():
            raise ValueError(f"Dish row {idx} missing valid id")
        if did in seen_dids:
            raise ValueError(f"Duplicate dish id: {did}")
        seen_dids.add(did)

        rid = d.get("restaurant_id")
        if rid not in seen_rids:
            raise ValueError(f"Dish {did} references unknown restaurant_id: {rid!r}")

        name = d.get("name")
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"Dish {did} missing valid name")
        key = (rid, name)
        name_counts[key] = name_counts.get(key, 0) + 1

        veg_type = d.get("veg_type")
        if veg_type not in ALLOWED_VEG_TYPES:
            raise ValueError(f"Dish {did} invalid veg_type: {veg_type!r}")
        if not isinstance(d.get("jain_friendly"), bool):
            raise ValueError(f"Dish {did} jain_friendly must be bool")
        if d["jain_friendly"]:
            jain_count += 1
        if not isinstance(d.get("spice_level"), int) or not (0 <= d["spice_level"] <= 5):
            raise ValueError(f"Dish {did} invalid spice_level")

        allergens = d.get("allergens")
        if not isinstance(allergens, list):
            raise ValueError(f"Dish {did} allergens must be a list")
        for a in allergens:
            if not isinstance(a, str) or a not in SUPPORTED_ALLERGENS:
                raise ValueError(f"Dish {did} unsupported allergen token: {a!r}")
        if not allergens:
            empty_allergens += 1

        price = d.get("price")
        if not isinstance(price, int) or isinstance(price, bool) or price <= 0:
            raise ValueError(f"Dish {did} price must be positive integer rupees")
        prep = d.get("prep_minutes")
        if not isinstance(prep, int) or isinstance(prep, bool) or prep <= 0:
            raise ValueError(f"Dish {did} prep_minutes must be positive int")
        rating = d.get("rating")
        if not isinstance(rating, (int, float)) or not (0 <= rating <= 5):
            raise ValueError(f"Dish {did} invalid rating")

        validated_dishes.append(
            {
                "id": did,
                "restaurant_id": rid,
                "name": name,
                "veg_type": veg_type,
                "jain_friendly": d["jain_friendly"],
                "spice_level": d["spice_level"],
                "allergens": list(allergens),
                # Completeness is NOT established in twiggy_genie_v1 (DEC-05).
                "allergens_verified_complete": False,
                "source_price_rupees": price,
                "price_paise": price * 100,
                "prep_minutes": prep,
                "rating": Decimal(str(rating)),
                "is_available": True,
            }
        )

    distinct_dup_pairs = sum(1 for c in name_counts.values() if c > 1)
    excess_dup_rows = sum(c - 1 for c in name_counts.values() if c > 1)

    report = IngestionReport(
        dataset_dir=str(dataset_dir),
        restaurants_validated=len(validated_restaurants),
        dishes_validated=len(validated_dishes),
        restaurants_closed=closed_count,
        overnight_schedules=overnight_count,
        dishes_empty_allergens=empty_allergens,
        dishes_jain_friendly=jain_count,
        distinct_duplicate_name_pairs=distinct_dup_pairs,
        excess_duplicate_name_rows=excess_dup_rows,
        dry_run=True,
    )
    return validated_restaurants, validated_dishes, report


def iter_batches(items: list[dict[str, Any]], batch_size: int) -> list[list[dict[str, Any]]]:
    """Split items into deterministic fixed-size batches."""
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")
    return [items[i : i + batch_size] for i in range(0, len(items), batch_size)]


def ingest_dataset(
    session: Session,
    dataset_dir: Path,
    dry_run: bool = False,
    *,
    restaurant_batch_size: int = 100,
    dish_batch_size: int = 250,
) -> IngestionReport:
    """Validate and idempotently batch-upsert restaurants and dishes in one transaction."""
    restaurants, dishes, base_report = load_and_validate_dataset(dataset_dir)
    if dry_run:
        return base_report

    try:
        rest_cols = [k for k in restaurants[0] if k != "id"] if restaurants else []
        for batch in iter_batches(restaurants, restaurant_batch_size):
            stmt = pg_insert(Restaurant).values(batch)
            stmt = stmt.on_conflict_do_update(
                index_elements=[Restaurant.id],
                set_={k: stmt.excluded[k] for k in rest_cols},
            )
            session.execute(stmt)

        dish_cols = [k for k in dishes[0] if k != "id"] if dishes else []
        for batch in iter_batches(dishes, dish_batch_size):
            stmt = pg_insert(Dish).values(batch)
            stmt = stmt.on_conflict_do_update(
                index_elements=[Dish.id],
                set_={k: stmt.excluded[k] for k in dish_cols},
            )
            session.execute(stmt)

        session.commit()
    except Exception:
        session.rollback()
        raise

    return IngestionReport(
        **{
            **asdict(base_report),
            "dry_run": False,
            "restaurants_upserted": len(restaurants),
            "dishes_upserted": len(dishes),
        }
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Seed Twiggy Genie dataset into PostgreSQL.")
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=Path(__file__).resolve().parents[3] / "dataset" / "twiggy_genie_v1",
    )
    parser.add_argument("--dry-run", action="store_true", help="Validate only; do not connect to DB.")
    args = parser.parse_args()

    if args.dry_run:
        _, _, report = load_and_validate_dataset(args.dataset_dir)
        print(json.dumps(asdict(report), indent=2))
        return

    from app.db.session import get_session_factory

    with get_session_factory()() as session:
        report = ingest_dataset(session, args.dataset_dir, dry_run=False)
    print(json.dumps(asdict(report), indent=2))


if __name__ == "__main__":
    main()
