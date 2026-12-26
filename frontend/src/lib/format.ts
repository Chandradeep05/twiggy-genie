/** Authoritative display helpers for integer-paise monetary values. */

export function formatPaise(paise: number): string {
  const rupees = paise / 100;
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: rupees % 1 === 0 ? 0 : 2,
    maximumFractionDigits: 2,
  }).format(rupees);
}

/** Parse a user-entered rupee string into integer paise (> 0), or null if empty. */
export function parseRupeesInput(raw: string): { value: number | null; error?: string } {
  const trimmed = raw.trim();
  if (!trimmed) {
    return { value: null };
  }
  const num = Number(trimmed);
  if (!Number.isFinite(num) || num <= 0) {
    return { value: null, error: "Budget must be a positive amount in rupees." };
  }
  const paise = Math.round(num * 100);
  if (paise <= 0) {
    return { value: null, error: "Budget must be at least ₹1." };
  }
  return { value: paise };
}
