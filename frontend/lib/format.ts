export const count = (value: number) => value.toLocaleString("en-US");

const dateTime = new Intl.DateTimeFormat("en-US", {
  dateStyle: "medium",
  timeStyle: "short",
  timeZone: "UTC",
});
export const when = (value: string | null) =>
  value ? `${dateTime.format(new Date(value))} UTC` : "–";

export function duration(seconds: number | null): string {
  if (seconds === null) return "–";
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`;
  const whole = Math.round(seconds);
  const hours = Math.floor(whole / 3600);
  const minutes = Math.floor((whole % 3600) / 60);
  return hours ? `${hours} h ${minutes} min` : `${minutes} min ${whole % 60} s`;
}

/** Rounded down, so that an incomplete slice never shows as 100%. */
export const percent = (part: number, whole: number) =>
  `${(Math.floor((part / whole) * 1000) / 10).toLocaleString("en-US")}%`;

// A record the site returned more than once, not a pair to review.
const LABELS: Record<string, string> = { duplicates: "Repeated records" };

/** "variants_created" becomes "Variants created". */
export const label = (key: string) =>
  LABELS[key] ?? (key.charAt(0).toUpperCase() + key.slice(1)).replaceAll(/[_-]/g, " ");

const KINDS: Record<string, string> = {
  listing_crawl: "Crawl",
  catalog_import: "Import",
  search_index: "Search index",
  bigcommerce_dry_run: "BigCommerce dry run",
  bigcommerce_sync: "BigCommerce sync",
  daily_update: "Daily update",
};
export const kindName = (kind: string) => KINDS[kind] ?? label(kind);

export const pageNumber = (value: unknown) =>
  typeof value === "string" && /^[1-9]\d{0,4}$/.test(value) ? Number(value) : 1;
