"""Typed Pydantic schemas for restaurant discovery, dish search, and menu retrieval.

Security rule:
    ``restaurants.description`` is intentionally OMITTED from every discovery and
    menu DTO so embedded prompt-injection payloads never enter AI tool payloads.
"""

from __future__ import annotations

from typing import Literal, Optional

from pydantic import BaseModel, Field

DietFilter = Literal["veg", "egg", "nonveg", "jain"]
ETABasis = Literal["coordinate_estimate", "city_estimate"]


class PaginationMeta(BaseModel):
    page: int = Field(ge=1)
    page_size: int = Field(ge=1)
    total: int = Field(ge=0)
    total_pages: int = Field(ge=0)


class DishDiscoveryItem(BaseModel):
    dish_id: str
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    name: str
    veg_type: str
    jain_friendly: bool
    spice_level: int
    allergens: list[str]
    allergens_verified_complete: bool
    price_paise: int
    source_price_rupees: int
    prep_minutes: int
    rating: float
    is_available: bool
    safety_status: str
    safety_reason: str
    cross_contamination_warning: bool
    allergen_verification_status: Optional[str] = None


class RestaurantDiscoveryItem(BaseModel):
    id: str
    name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    timezone: str
    is_open_flag: bool
    currently_open: bool
    price_band: int
    eta_minutes: int
    eta_basis: ETABasis
    eta_assumptions: str
    distance_km: Optional[float] = None
    matching_dishes: list[DishDiscoveryItem] = Field(default_factory=list)


class RestaurantDiscoveryResponse(BaseModel):
    items: list[RestaurantDiscoveryItem]
    pagination: PaginationMeta
    applied_diet: str
    applied_allergens: list[str]
    unsupported_allergens: list[str]
    filtered_out_safety_count: int = 0
    filtered_out_closed_count: int = 0
    confirmed_conflict_count: int = 0
    unverified_partial_count: int = 0
    unverified_empty_count: int = 0
    allergen_verification_summary: Optional[str] = None
    cross_contamination_warning: bool = False
    filter_explanations: list[str] = Field(default_factory=list)
    empty_result_suggestions: list[str] = Field(default_factory=list)


class DishSearchResponse(BaseModel):
    items: list[DishDiscoveryItem]
    pagination: PaginationMeta
    applied_diet: str
    applied_allergens: list[str]
    unsupported_allergens: list[str]
    filtered_out_safety_count: int = 0
    cross_contamination_warning: bool = False
    filter_explanations: list[str] = Field(default_factory=list)
    empty_result_suggestions: list[str] = Field(default_factory=list)


class MenuResponse(BaseModel):
    restaurant_id: str
    restaurant_name: str
    city: str
    cuisine: str
    rating: float
    open_hours: str
    timezone: str
    is_open_flag: bool
    currently_open: bool
    price_band: int
    eta_minutes: int
    eta_basis: ETABasis
    eta_assumptions: str
    dishes: list[DishDiscoveryItem]
    pagination: Optional[PaginationMeta] = None
    applied_diet: str
    applied_allergens: list[str]
    unsupported_allergens: list[str]
    hidden_for_safety_count: int = 0
    confirmed_conflict_count: int = 0
    unverified_partial_count: int = 0
    unverified_empty_count: int = 0
    allergen_verification_summary: Optional[str] = None
    cross_contamination_warning: bool = False
    filter_explanations: list[str] = Field(default_factory=list)
