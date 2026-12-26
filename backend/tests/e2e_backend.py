"""Isolated local E2E backend server for Playwright browser tests (WP-4).

Safety guarantees:
  - Enforces strict loopback + *_test database isolation BEFORE connecting.
  - Never touches live Supabase or production PostgreSQL databases.
  - Uses real FastAPI create_app(), real JWT verification (NOT overridden),
    real GenieOrchestrator, real 7-tool allowlist (place_order blocked),
    and real PostgreSQL domain services.
  - Overrides ONLY the external LLM provider with a deterministic local stub.
"""

from __future__ import annotations

import os
import sys
import uuid
from decimal import Decimal
from pathlib import Path

import uvicorn
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.ai.provider import (  # noqa: E402
    AssistantDeltaEvent,
    CanonicalToolCall,
    ProviderCompleteEvent,
    ToolCallCompleteEvent,
)
from app.api.routes_chat import get_genie_provider, get_session_factory_dep  # noqa: E402
from app.config import Settings, get_settings  # noqa: E402
from app.db.models import Dish, Restaurant  # noqa: E402
from app.db.session import get_db  # noqa: E402
from app.main import create_app  # noqa: E402
from tests.test_phase3_pg_integration import (  # noqa: E402
    _assert_isolated_test_database,
    _run_alembic,
)

E2E_DB_URL = os.getenv(
    "E2E_DATABASE_URL",
    "postgresql+psycopg://twiggy_test:twiggy_test_local@127.0.0.1:5439/twiggy_genie_test",
)
E2E_SUPABASE_URL = "http://127.0.0.1:54321"
E2E_JWT_SECRET = "e2e-only-local-hs256-secret-32-chars-minimum"
E2E_PORT = int(os.getenv("E2E_BACKEND_PORT", "8001"))


class _DeterministicE2EProvider:
    """Deterministic LLM stub driving real GenieOrchestrator tools for reproducible E2E."""

    name = "gemini"
    model = "e2e-deterministic"

    def readiness(self):
        return "configured_unverified"

    async def stream_turn(self, messages, tools, *, turn_seq=1, temperature=0.0):
        # Find the latest user message in this turn.
        latest_user = ""
        for msg in reversed(messages):
            if msg.role == "user" and msg.content:
                latest_user = msg.content.lower()
                break

        # Check if we just executed a tool result in this iteration.
        if messages and messages[-1].role == "tool_result" and messages[-1].tool_result:
            tr = messages[-1].tool_result
            if tr.is_error:
                yield AssistantDeltaEvent(
                    "gemini",
                    f"Action blocked by commerce engine ({tr.payload.get('code', 'ERROR')}): "
                    f"{tr.payload.get('message', 'Please use the UI confirmation button.')}",
                )
                yield ProviderCompleteEvent("gemini", "e2e-deterministic")
                return

            if tr.name == "search_restaurants":
                items = tr.payload.get("items") or []
                names = ", ".join(r.get("name", "") for r in items) or "none"
                yield AssistantDeltaEvent(
                    "gemini",
                    f"Found {len(items)} open restaurant(s): {names}. Ask me to view the menu for E2E Spice Kitchen.",
                )
            elif tr.name == "get_menu":
                dishes = tr.payload.get("dishes") or []
                summary = "; ".join(
                    f"{d.get('name')} (₹{d.get('price_paise', 0) // 100})" for d in dishes[:5]
                )
                yield AssistantDeltaEvent(
                    "gemini",
                    f"Menu for {tr.payload.get('restaurant_name', 'restaurant')}: {summary}.",
                )
            elif tr.name == "add_to_cart":
                total_paise = tr.payload.get("total_paise", 0)
                yield AssistantDeltaEvent(
                    "gemini",
                    f"Added to your cart. Authoritative cart total is ₹{total_paise // 100:,}.",
                )
            elif tr.name == "preview_order":
                reqs = tr.payload.get("required_acknowledgements") or []
                if reqs:
                    yield AssistantDeltaEvent(
                        "gemini",
                        "Order preview ready. Open Review & Confirm Order to tick required "
                        f"acknowledgement(s) ({', '.join(reqs)}) and click Confirm & Place Order.",
                    )
                else:
                    yield AssistantDeltaEvent(
                        "gemini",
                        "Order preview ready. Open Review & Confirm Order and click Confirm & Place Order to place it.",
                    )
            else:
                yield AssistantDeltaEvent("gemini", f"Completed {tr.name}.")
            yield ProviderCompleteEvent("gemini", "e2e-deterministic")
            return

        # Decide tool call strictly from user prompt keywords.
        if "place" in latest_user:
            yield ToolCallCompleteEvent(
                "gemini",
                CanonicalToolCall(
                    id=f"tc_e2e_{turn_seq}_0",
                    name="place_order",
                    arguments={"confirmation_id": str(uuid.uuid4())},
                    order=0,
                ),
            )
        elif "preview" in latest_user:
            yield ToolCallCompleteEvent(
                "gemini",
                CanonicalToolCall(
                    id=f"tc_e2e_{turn_seq}_0",
                    name="preview_order",
                    arguments={},
                    order=0,
                ),
            )
        elif "add" in latest_user and ("thali" in latest_user or "feast" in latest_user):
            yield ToolCallCompleteEvent(
                "gemini",
                CanonicalToolCall(
                    id=f"tc_e2e_{turn_seq}_0",
                    name="add_to_cart",
                    arguments={"dish_id": "D_E2E_FEAST", "quantity": 1},
                    order=0,
                ),
            )
        elif "add" in latest_user:
            yield ToolCallCompleteEvent(
                "gemini",
                CanonicalToolCall(
                    id=f"tc_e2e_{turn_seq}_0",
                    name="add_to_cart",
                    arguments={"dish_id": "D_E2E_VEG", "quantity": 1},
                    order=0,
                ),
            )
        elif "menu" in latest_user:
            yield ToolCallCompleteEvent(
                "gemini",
                CanonicalToolCall(
                    id=f"tc_e2e_{turn_seq}_0",
                    name="get_menu",
                    arguments={"restaurant_id": "R_E2E"},
                    order=0,
                ),
            )
        elif "search" in latest_user or "find" in latest_user:
            yield ToolCallCompleteEvent(
                "gemini",
                CanonicalToolCall(
                    id=f"tc_e2e_{turn_seq}_0",
                    name="search_restaurants",
                    arguments={"city": "Bengaluru", "dish_query": "Paneer"},
                    order=0,
                ),
            )
        else:
            yield AssistantDeltaEvent(
                "gemini",
                "Try asking me to search restaurants, view the menu, add Paneer Roll, or preview your order.",
            )
        yield ProviderCompleteEvent("gemini", "e2e-deterministic")


def _seed_isolated_e2e_db(factory) -> None:
    with factory() as db:
        db.execute(
            text(
                "TRUNCATE TABLE conversation_messages, conversations, "
                "order_items, orders, confirmations, order_preview_sessions, "
                "cart_mutations, cart_items, carts, api_tokens, profiles, users, dishes, restaurants CASCADE"
            )
        )
        db.commit()

        db.add(
            Restaurant(
                id="R_E2E",
                name="E2E Spice Kitchen",
                city="Bengaluru",
                cuisine="North Indian",
                description="Authentic North Indian kitchen.",
                lat=12.9716,
                lng=77.5946,
                rating=Decimal("4.8"),
                open_hours="00:00-23:59",
                timezone="Asia/Kolkata",
                opens_at_minute=0,
                closes_at_minute=1439,
                is_open=True,
                price_band=2,
            )
        )
        db.add(
            Restaurant(
                id="R_CLOSED",
                name="Closed Midnight Cafe",
                city="Bengaluru",
                cuisine="Cafe",
                description="Currently closed.",
                lat=12.9716,
                lng=77.5946,
                rating=Decimal("4.1"),
                open_hours="10:00-22:00",
                timezone="Asia/Kolkata",
                opens_at_minute=600,
                closes_at_minute=1320,
                is_open=False,
                price_band=1,
            )
        )
        db.flush()
        db.add_all(
            [
                Dish(
                    id="D_E2E_VEG",
                    restaurant_id="R_E2E",
                    name="Paneer Tikka Roll",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=["dairy"],
                    allergens_verified_complete=True,
                    source_price_rupees=250,
                    price_paise=25000,
                    prep_minutes=15,
                    rating=Decimal("4.7"),
                    is_available=True,
                ),
                Dish(
                    id="D_E2E_FEAST",
                    restaurant_id="R_E2E",
                    name="Royal Family Thali",
                    veg_type="veg",
                    jain_friendly=False,
                    spice_level=2,
                    allergens=["dairy", "gluten"],
                    allergens_verified_complete=True,
                    source_price_rupees=2200,
                    price_paise=220000,
                    prep_minutes=25,
                    rating=Decimal("4.9"),
                    is_available=True,
                ),
                Dish(
                    id="D_E2E_NONVEG",
                    restaurant_id="R_E2E",
                    name="Chicken Biryani",
                    veg_type="nonveg",
                    jain_friendly=False,
                    spice_level=3,
                    allergens=["dairy"],
                    allergens_verified_complete=True,
                    source_price_rupees=320,
                    price_paise=32000,
                    prep_minutes=20,
                    rating=Decimal("4.5"),
                    is_available=True,
                ),
            ]
        )
        db.commit()


def build_e2e_app():
    # Hard safety gate: abort immediately if pointed at any non-local / non-_test DB.
    _assert_isolated_test_database(E2E_DB_URL)
    _run_alembic("0005_phase6_conversations", "upgrade", E2E_DB_URL)

    engine = create_engine(
        E2E_DB_URL,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=5,
        connect_args={"prepare_threshold": None},
    )
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    _seed_isolated_e2e_db(factory)

    settings = Settings(
        _env_file=None,
        app_env="test",
        database_url=E2E_DB_URL,
        supabase_url=E2E_SUPABASE_URL,
        supabase_jwt_secret=E2E_JWT_SECRET,
        token_pepper="e2e-only-pepper-at-least-32-chars-0123456",
        cors_origins="http://127.0.0.1:3001,http://localhost:3001,http://127.0.0.1:3000,http://localhost:3000",
        ai_max_tool_iterations=6,
    )

    def _override_db():
        s = factory()
        try:
            yield s
        finally:
            s.close()

    app = create_app(settings_override=settings, session_factory_provider=lambda: factory)
    app.dependency_overrides[get_settings] = lambda: settings
    app.dependency_overrides[get_session_factory_dep] = lambda: factory
    app.dependency_overrides[get_db] = _override_db
    app.dependency_overrides[get_genie_provider] = lambda: _DeterministicE2EProvider()
    # Crucially: DO NOT override get_current_user or get_current_user_short_lived!
    return app


if __name__ == "__main__":
    uvicorn.run(build_e2e_app(), host="127.0.0.1", port=E2E_PORT, log_level="warning")
