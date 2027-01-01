export const STATUSES = ["pending", "confirmed", "rejected"];
export const RULES: [string, string][] = [
  ["gtin", "Same barcode"],
  ["brand_mpn", "Same brand and part number"],
  ["sku", "Same SKU"],
  ["title", "Similar title"],
];
export const REVIEWER_COOKIE = "reviewer";

/** Rebuild the address from known values only, because these also arrive from a form. */
export function listUrl(status: unknown, rule: unknown, page?: unknown, failed = false): string {
  const params = new URLSearchParams();
  if (STATUSES.includes(String(status))) params.set("status", String(status));
  if (RULES.some(([name]) => name === rule)) params.set("rule", String(rule));
  if (/^[1-9]\d{0,4}$/.test(String(page))) params.set("page", String(page));
  if (failed) params.set("failed", "1");
  return `/duplicates?${params}`;
}
