"use client";

import React, { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { LogOut, Sparkles } from "lucide-react";
import { useAuth } from "@/contexts/AuthContext";
import { useOptionalCart } from "@/contexts/CartContext";
import { ApiError, isProfileNotFoundError } from "@/lib/api/errors";
import {
  DIET_OPTIONS,
  SUPPORTED_ALLERGENS,
  type DietType,
  type ProfilePayload,
} from "@/lib/api/types";
import { parseRupeesInput } from "@/lib/format";
import { BannerAlert, Button, Card, FormField, Input, Textarea } from "@/components/ui/primitives";

function splitCustomAllergens(raw: string): string[] {
  return raw
    .split(",")
    .map((s) => s.trim().toLowerCase())
    .filter(Boolean);
}

export default function ProfilePage() {
  const router = useRouter();
  const { user, isLoading: authLoading, apiClient, signOut } = useAuth();
  const optionalCart = useOptionalCart();
  const prevUserIdRef = useRef<string | null>(null);

  const [isLoadingProfile, setIsLoadingProfile] = useState(true);
  const [isOnboarding, setIsOnboarding] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);

  const [diet, setDiet] = useState<DietType>("veg");
  const [selectedAllergens, setSelectedAllergens] = useState<string[]>([]);
  const [customAllergens, setCustomAllergens] = useState("");
  const [unsupportedAllergens, setUnsupportedAllergens] = useState<string[]>([]);
  const [city, setCity] = useState("");
  const [deliveryAddress, setDeliveryAddress] = useState("");
  const [lat, setLat] = useState<number | null>(null);
  const [lng, setLng] = useState<number | null>(null);
  const [budgetRupees, setBudgetRupees] = useState("");

  const [budgetError, setBudgetError] = useState<string | undefined>();
  const [saveError, setSaveError] = useState<string | null>(null);
  const [saveSuccess, setSaveSuccess] = useState<string | null>(null);
  const [isSaving, setIsSaving] = useState(false);

  useEffect(() => {
    const nextUserId = user?.id ?? null;
    if (prevUserIdRef.current !== nextUserId) {
      prevUserIdRef.current = nextUserId;
      setIsOnboarding(false);
      setLoadError(null);
      setDiet("veg");
      setSelectedAllergens([]);
      setCustomAllergens("");
      setUnsupportedAllergens([]);
      setCity("");
      setDeliveryAddress("");
      setLat(null);
      setLng(null);
      setBudgetRupees("");
      setBudgetError(undefined);
      setSaveError(null);
      setSaveSuccess(null);
    }
  }, [user?.id]);

  useEffect(() => {
    if (!authLoading && !user) {
      router.replace("/auth");
    }
  }, [authLoading, user, router]);

  useEffect(() => {
    if (authLoading || !user) return;
    const controller = new AbortController();
    setIsLoadingProfile(true);
    setLoadError(null);

    apiClient
      .getProfile(controller.signal)
      .then((profile) => {
        if (controller.signal.aborted) return;
        const supportedSet = new Set(SUPPORTED_ALLERGENS.map((a) => a.value));
        setIsOnboarding(false);
        setDiet(profile.diet);
        setSelectedAllergens(profile.allergens.filter((a) => supportedSet.has(a)));
        setCustomAllergens(profile.allergens.filter((a) => !supportedSet.has(a)).join(", "));
        setUnsupportedAllergens(profile.unsupported_allergens);
        setCity(profile.city ?? "");
        setDeliveryAddress(profile.delivery_address ?? "");
        setLat(profile.lat);
        setLng(profile.lng);
        setBudgetRupees(
          profile.default_budget_paise !== null ? String(profile.default_budget_paise / 100) : ""
        );
      })
      .catch((err) => {
        if (controller.signal.aborted) return;
        if (isProfileNotFoundError(err)) {
          setIsOnboarding(true);
          setLoadError(null);
          return;
        }
        if (err instanceof ApiError && err.code === "REQUEST_ABORTED") return;
        setLoadError(
          err instanceof Error ? err.message : "Unable to load your profile right now."
        );
      })
      .finally(() => {
        if (!controller.signal.aborted) setIsLoadingProfile(false);
      });

    return () => controller.abort();
  }, [authLoading, user, apiClient]);

  function toggleAllergen(value: string) {
    setSelectedAllergens((prev) =>
      prev.includes(value) ? prev.filter((item) => item !== value) : [...prev, value]
    );
  }

  async function handleSave(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setSaveError(null);
    setSaveSuccess(null);

    const parsedBudget = parseRupeesInput(budgetRupees);
    setBudgetError(parsedBudget.error);
    if (parsedBudget.error) return;

    const mergedAllergens = Array.from(
      new Set([...selectedAllergens, ...splitCustomAllergens(customAllergens)])
    );

    const payload: ProfilePayload = {
      diet,
      allergens: mergedAllergens,
      city: city.trim() || null,
      delivery_address: deliveryAddress.trim() || null,
      lat,
      lng,
      default_budget_paise: parsedBudget.value,
    };

    setIsSaving(true);
    try {
      const updated = await apiClient.updateProfile(payload);
      setIsOnboarding(false);
      setDiet(updated.diet);
      setLat(updated.lat);
      setLng(updated.lng);
      setUnsupportedAllergens(updated.unsupported_allergens);
      setBudgetRupees(
        updated.default_budget_paise !== null ? String(updated.default_budget_paise / 100) : ""
      );
      void optionalCart?.refreshCart();
      setSaveSuccess("Preferences saved successfully.");
    } catch (err) {
      setSaveError(err instanceof Error ? err.message : "Failed to save profile.");
    } finally {
      setIsSaving(false);
    }
  }

  if (authLoading || (!user && !loadError)) {
    return (
      <main className="mx-auto flex min-h-screen max-w-2xl items-center justify-center px-4">
        <p className="text-sm text-ink-muted">Checking session…</p>
      </main>
    );
  }

  return (
    <div className="min-h-screen bg-canvas">
      <header className="border-b border-border bg-surface">
        <div className="mx-auto flex h-14 max-w-3xl items-center justify-between px-4 sm:px-6">
          <Link href="/" className="flex items-center gap-2 font-display text-base font-bold text-ink">
            <span className="flex h-7 w-7 items-center justify-center rounded-lg bg-brand text-white">
              <Sparkles className="h-4 w-4" aria-hidden="true" />
            </span>
            Twiggy Genie
          </Link>
          <div className="flex items-center gap-3">
            <span className="hidden text-xs text-ink-muted sm:inline">{user?.email}</span>
            <Button variant="ghost" size="sm" onClick={signOut}>
              <LogOut className="h-3.5 w-3.5" aria-hidden="true" />
              Sign Out
            </Button>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-3xl px-4 py-8 sm:px-6">
        <div className="mb-6">
          <h1 className="font-display text-2xl font-bold tracking-tight text-ink">
            {isOnboarding ? "Complete Your Profile" : "Profile & Dietary Preferences"}
          </h1>
          <p className="mt-1 text-sm text-ink-secondary">
            Persistent account-wide dietary preferences, allergens, and delivery defaults. One-off
            chat filters and temporary meal preferences are managed separately in each chat/cart.
          </p>
        </div>

        {isLoadingProfile ? (
          <Card>
            <p className="text-sm text-ink-muted">Loading profile…</p>
          </Card>
        ) : loadError ? (
          <BannerAlert tone="error" title="Could not load profile">
            {loadError}
          </BannerAlert>
        ) : (
          <Card>
            <form onSubmit={handleSave} className="space-y-6">
              {isOnboarding && (
                <BannerAlert tone="info" title="Welcome to Twiggy Genie">
                  Set your dietary preference, allergens, and delivery address to finish setup.
                </BannerAlert>
              )}
              {unsupportedAllergens.length > 0 && (
                <BannerAlert tone="warning" title="Unsupported allergens declared">
                  The safety engine cannot verify coverage for:{" "}
                  <span className="font-medium">{unsupportedAllergens.join(", ")}</span>. Dishes
                  will fail closed until verified.
                </BannerAlert>
              )}
              {saveError && <BannerAlert tone="error">{saveError}</BannerAlert>}
              {saveSuccess && <BannerAlert tone="success">{saveSuccess}</BannerAlert>}

              <fieldset className="space-y-2.5">
                <legend className="text-sm font-medium text-ink">Dietary preference</legend>
                <div className="grid gap-2 sm:grid-cols-2">
                  {DIET_OPTIONS.map((option) => {
                    const selected = diet === option.value;
                    return (
                      <label
                        key={option.value}
                        className={`flex cursor-pointer items-start gap-2.5 rounded-[var(--radius-control)] border p-3 transition-colors ${
                          selected
                            ? "border-brand bg-brand-soft/60"
                            : "border-border bg-surface hover:bg-surface-muted/60"
                        }`}
                      >
                        <input
                          type="radio"
                          name="diet"
                          value={option.value}
                          checked={selected}
                          onChange={() => setDiet(option.value)}
                          className="mt-1 accent-brand"
                        />
                        <span>
                          <span className="block text-sm font-medium text-ink">{option.label}</span>
                          <span className="block text-xs text-ink-secondary">
                            {option.description}
                          </span>
                        </span>
                      </label>
                    );
                  })}
                </div>
              </fieldset>

              <div className="space-y-2.5">
                <p className="text-sm font-medium text-ink">Allergens</p>
                <div className="flex flex-wrap gap-2">
                  {SUPPORTED_ALLERGENS.map((allergen) => {
                    const active = selectedAllergens.includes(allergen.value);
                    return (
                      <button
                        key={allergen.value}
                        type="button"
                        aria-pressed={active}
                        onClick={() => toggleAllergen(allergen.value)}
                        className={`rounded-full border px-3 py-1 text-xs font-medium transition-colors ${
                          active
                            ? "border-brand bg-brand text-white"
                            : "border-border bg-surface text-ink-secondary hover:bg-surface-muted"
                        }`}
                      >
                        {allergen.label}
                      </button>
                    );
                  })}
                </div>
                <FormField
                  id="custom-allergens"
                  label="Other allergens (optional)"
                  hint="Comma-separated. Unsupported allergens fail closed for safety."
                >
                  <Input
                    id="custom-allergens"
                    placeholder="e.g. sesame, mustard"
                    value={customAllergens}
                    onChange={(e) => setCustomAllergens(e.target.value)}
                    maxLength={200}
                  />
                </FormField>
              </div>

              <div className="grid gap-4 sm:grid-cols-2">
                <FormField id="profile-city" label="City">
                  <Input
                    id="profile-city"
                    placeholder="e.g. Bengaluru"
                    value={city}
                    onChange={(e) => setCity(e.target.value)}
                    maxLength={100}
                  />
                </FormField>
                <FormField
                  id="profile-budget"
                  label="Default budget (₹)"
                  hint="Optional meal budget in rupees."
                  error={budgetError}
                >
                  <Input
                    id="profile-budget"
                    type="number"
                    min="1"
                    step="1"
                    placeholder="e.g. 400"
                    value={budgetRupees}
                    onChange={(e) => setBudgetRupees(e.target.value)}
                  />
                </FormField>
              </div>

              <FormField id="profile-address" label="Delivery address">
                <Textarea
                  id="profile-address"
                  rows={3}
                  maxLength={500}
                  placeholder="House/Flat, Street, Landmark"
                  value={deliveryAddress}
                  onChange={(e) => setDeliveryAddress(e.target.value)}
                />
              </FormField>

              <div className="flex justify-end">
                <Button type="submit" isLoading={isSaving}>
                  Save Preferences
                </Button>
              </div>
            </form>
          </Card>
        )}
      </main>
    </div>
  );
}
