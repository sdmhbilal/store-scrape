import "server-only";
import { notFound } from "next/navigation";

const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8001";

/** The public demo: read-only, on a free server that needs about a minute to wake up. */
export const DEMO = process.env.DEMO_MODE === "true";
const TIMEOUT_MS = DEMO ? 150_000 : 8_000;

export type Readiness = { status: "ready" | "not_ready"; database: boolean; typesense: boolean };

async function get(path: string, init?: RequestInit): Promise<Response | null> {
  try {
    return await fetch(`${BACKEND_URL}${path}`, {
      ...init,
      cache: "no-store",
      signal: AbortSignal.timeout(TIMEOUT_MS),
    });
  } catch {
    return null;
  }
}

/** A 503 still carries a body that says which service is down. */
export async function getReadiness(): Promise<Readiness | null> {
  const response = await get("/health/ready");
  return response && (response.ok || response.status === 503) ? response.json() : null;
}

export type Run = {
  id: number;
  kind: string;
  status: "running" | "interrupted" | "succeeded" | "failed" | "halted";
  is_complete: boolean;
  started_at: string;
  finished_at: string | null;
  seconds: number | null;
  counters: Record<string, number>;
  detail: string | null;
};

export type Coverage = {
  run_id: number;
  complete: boolean;
  collected: number;
  slices: {
    name: string;
    partial: boolean;
    reported: number | null;
    collected: number;
    complete: boolean;
  }[];
  requests: Record<string, number>;
};

export type NamedCount = { name: string; products: number };

export type Overview = {
  products: number;
  active_products: number;
  variants: number;
  in_stock_variants: number;
  variants_with_selling_price: number;
  brands: number;
  departments: NamedCount[];
  top_brands: NamedCount[];
  pending_duplicates: number;
  open_failed_records: number;
  last_crawl: Run | null;
  last_import: Run | null;
  last_index: Run | null;
  coverage: Coverage | null;
  queue: { queued: number; active: number; completed: number; failed: number; retried: number };
  job_running: boolean;
  changes: {
    price: number;
    stock: number;
    content: number;
    discontinued: number;
    returned: number;
    new_variants: number;
  };
  publishing: { created: number; synced: number; failed: number; pending: number };
};

export type CrawlError = {
  id: number;
  run_id: number;
  http_status: number | null;
  error_type: string;
  message: string;
  occurred_at: string;
};

export type RunDetail = {
  run: Run;
  coverage: Coverage | null;
  retried_requests: number;
  errors: CrawlError[];
};

export type ChangePage = {
  total: number;
  changes: {
    id: number;
    run_id: number;
    title: string;
    sku: string | null;
    field: string;
    old_value: string | null;
    new_value: string | null;
    changed_at: string;
  }[];
};

export type DuplicateSide = {
  variant_id: number;
  title: string;
  sku: string | null;
  upc: string | null;
  brand: string | null;
  color: string | null;
  wholesale_price: number;
  image_url: string | null;
  source_url: string | null;
};

export type DuplicatePage = {
  total: number;
  counts: Record<string, number>;
  pairs: { id: number; rule: string; score: number | null; a: DuplicateSide; b: DuplicateSide }[];
};

export type Problems = {
  failed_records_total: number;
  failed_records: {
    id: number;
    run_id: number;
    source_record_id: string | null;
    stage: string;
    reasons: unknown[];
    created_at: string;
  }[];
  crawl_errors_total: number;
  crawl_errors: CrawlError[];
};

export type SourceStatus = {
  code: string;
  name: string;
  kind: string;
  permission_status: string;
  live_scraping: boolean;
  records: number;
  last_crawl: Run | null;
  last_import: Run | null;
  last_export_date: string | null;
};

/** Null means the data is unavailable, which is different from zero or empty. Shows "not found" on a 404. */
export async function getDashboard<T>(path: string): Promise<T | null> {
  const response = await get(`/api/v1/dashboard/${path}`);
  if (response?.status === 404) notFound();
  return response?.ok ? response.json() : null;
}

export async function reviewDuplicate(
  id: number,
  review: { decision: string; reviewer: string; note: string | null },
): Promise<boolean> {
  const response = await get(`/api/v1/dashboard/duplicates/${id}/review`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(review),
  });
  return response?.ok ?? false;
}

export type ProductHit = {
  product_id: number;
  variant_id: number;
  matching_variants: number;
  title: string;
  sku: string;
  upc: string | null;
  brand: string | null;
  department: string | null;
  section: string | null;
  category: string | null;
  color: string | null;
  wholesale_price: number;
  msrp: number | null;
  selling_price: number | null;
  in_stock: boolean;
  image_url: string | null;
  source_url: string | null;
};

export type SearchResults = {
  products_found: number;
  variants_found: number;
  page: number;
  per_page: number;
  results: ProductHit[];
  facets: Record<string, { value: string; products: number }[]>;
};

export type SearchOutcome =
  | { status: "ok"; data: SearchResults }
  | { status: "invalid" }
  | { status: "unavailable" };

export async function searchProducts(params: URLSearchParams): Promise<SearchOutcome> {
  const response = await get(`/api/v1/products/search?${params}`);
  if (response?.ok) return { status: "ok", data: await response.json() };
  return { status: response?.status === 422 ? "invalid" : "unavailable" };
}
