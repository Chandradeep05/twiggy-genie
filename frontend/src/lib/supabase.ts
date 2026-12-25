// Supabase browser client using strictly public env vars (frontend/.env.local).
// Never place service-role keys, JWT secrets, or TOKEN_PEPPER in the frontend.
import { createBrowserClient } from "@supabase/ssr";

export function createSupabaseBrowserClient() {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const anonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

  if (!url || !anonKey) {
    throw new Error(
      "Missing NEXT_PUBLIC_SUPABASE_URL or NEXT_PUBLIC_SUPABASE_ANON_KEY in frontend/.env.local"
    );
  }

  return createBrowserClient(url, anonKey);
}
