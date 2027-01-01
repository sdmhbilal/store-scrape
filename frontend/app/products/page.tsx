import Link from "next/link";
import { searchProducts, type ProductHit, type SearchResults } from "../../lib/backend";

export const dynamic = "force-dynamic";

const PER_PAGE = 24;
const FILTERS: [string, string][] = [
  ["department", "Department"],
  ["section", "Section"],
  ["category", "Category"],
  ["brand", "Brand"],
  ["color", "Color"],
];
const SORTS: [string, string][] = [
  ["relevance", "Best match"],
  ["price_asc", "Wholesale price: low to high"],
  ["price_desc", "Wholesale price: high to low"],
  ["newest", "Newest"],
];
const KEYS = ["q", "min_price", "max_price", "in_stock", "sort", "page", ...FILTERS.map(([k]) => k)];

const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const count = (value: number) => value.toLocaleString("en-US");

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

/** Keep known, non-empty parameters only, so that a blank form field is not an error. */
function readParams(raw: Awaited<Props["searchParams"]>): URLSearchParams {
  const params = new URLSearchParams();
  for (const key of KEYS) {
    for (const value of [raw[key] ?? []].flat()) if (value.trim()) params.append(key, value.trim());
  }
  return params;
}

function link(params: URLSearchParams, change: (next: URLSearchParams) => void): string {
  const next = new URLSearchParams(params);
  next.delete("page");
  change(next);
  return `/products?${next}`;
}

function Facets({ params, facets }: { params: URLSearchParams; facets: SearchResults["facets"] }) {
  return FILTERS.map(([key, label]) => {
    const selected = params.getAll(key);
    const others = (facets[key] ?? []).filter((f) => !selected.includes(f.value)).slice(0, 10);
    if (!selected.length && !others.length) return null;
    return (
      <section key={key} className="mb-5">
        <h2 className="mb-1 text-sm font-semibold">{label}</h2>
        <ul className="space-y-1 text-sm">
          {selected.map((value) => (
            <li key={value}>
              <Link
                href={link(params, (next) => next.delete(key, value))}
                className="font-medium text-blue-800 hover:underline"
                aria-label={`Remove filter ${value}`}
              >
                ✕ {value}
              </Link>
            </li>
          ))}
          {others.map((facet) => (
            <li key={facet.value} className="flex justify-between gap-2">
              <Link
                href={link(params, (next) => next.append(key, facet.value))}
                className="min-w-0 break-words hover:underline"
              >
                {facet.value}
              </Link>
              <span className="text-slate-500 tabular-nums">{count(facet.products)}</span>
            </li>
          ))}
        </ul>
      </section>
    );
  });
}

function Card({ hit }: { hit: ProductHit }) {
  return (
    <li className="flex flex-col rounded-lg border border-slate-200 bg-white p-3">
      <div className="mb-3 flex h-40 items-center justify-center">
        {hit.image_url ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={hit.image_url} alt="" loading="lazy" className="max-h-full max-w-full object-contain" />
        ) : (
          <span className="text-sm text-slate-500">No image</span>
        )}
      </div>
      <h3 className="line-clamp-2 text-sm font-medium" title={hit.title}>
        {hit.source_url?.startsWith("https://topdawg.com/") ? (
          <a href={hit.source_url} target="_blank" rel="noreferrer" className="hover:underline">
            {hit.title}
          </a>
        ) : (
          hit.title
        )}
      </h3>
      <p className="mt-1 text-xs break-words text-slate-600">
        {hit.brand ?? "No brand"} · {hit.sku}
      </p>
      <p className="mt-2 text-sm">
        <span className="font-semibold">{money.format(hit.wholesale_price)}</span> wholesale
      </p>
      <p className="text-xs text-slate-600">
        {hit.msrp === null ? "No MSRP" : `${money.format(hit.msrp)} MSRP`}
        {hit.selling_price !== null && ` · sells at ${money.format(hit.selling_price)}`}
      </p>
      <p className="mt-2 flex justify-between text-xs">
        <span className={hit.in_stock ? "text-green-700" : "text-red-700"}>
          {hit.in_stock ? "In stock" : "Out of stock"}
        </span>
        {hit.matching_variants > 1 && <span>{count(hit.matching_variants)} variants</span>}
      </p>
    </li>
  );
}

const input = "rounded border border-slate-300 bg-white px-3 py-2 text-sm";

export default async function Products({ searchParams }: Props) {
  const params = readParams(await searchParams);
  const request = new URLSearchParams(params);
  request.set("per_page", String(PER_PAGE));
  const outcome = await searchProducts(request);
  const data = outcome.status === "ok" ? outcome.data : null;
  const pages = data ? Math.ceil(data.products_found / PER_PAGE) : 0;
  const goTo = (page: number) => link(params, (next) => next.set("page", String(page)));

  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="text-2xl font-semibold">Products</h1>

      <form action="/products" className="mt-4 flex flex-wrap items-center gap-2">
        {FILTERS.flatMap(([key]) =>
          params.getAll(key).map((v) => <input key={key + v} type="hidden" name={key} value={v} />),
        )}
        <input
          name="q"
          type="search"
          defaultValue={params.get("q") ?? ""}
          placeholder="Product name, SKU or UPC"
          aria-label="Search products"
          maxLength={200}
          className={`${input} min-w-56 flex-1`}
        />
        {(["min_price", "max_price"] as const).map((name) => (
          <input
            key={name}
            name={name}
            type="number"
            min="0"
            step="0.01"
            defaultValue={params.get(name) ?? ""}
            placeholder={name === "min_price" ? "Min $" : "Max $"}
            aria-label={name === "min_price" ? "Lowest wholesale price" : "Highest wholesale price"}
            className={`${input} w-24`}
          />
        ))}
        <select name="sort" defaultValue={params.get("sort") ?? "relevance"} aria-label="Sort by" className={input}>
          {SORTS.map(([value, label]) => (
            <option key={value} value={value}>
              {label}
            </option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" name="in_stock" value="true" defaultChecked={params.get("in_stock") === "true"} />
          In stock only
        </label>
        <button className="rounded bg-slate-900 px-4 py-2 text-sm font-medium text-white">Search</button>
        <Link href="/products" className="px-2 text-sm hover:underline">
          Clear all
        </Link>
      </form>

      {!data && (
        <p className="mt-8 text-red-700">
          {outcome.status === "invalid"
            ? "This search is not valid. Check that the lowest price is not above the highest."
            : "Search is unavailable. Check that the services are running and the index is built."}
        </p>
      )}

      {data && (
        <div className="mt-6 gap-8 md:flex">
          <aside className="md:w-56 md:shrink-0">
            <details className="mb-4 md:hidden">
              <summary className="cursor-pointer text-sm font-medium">Filters</summary>
              <div className="mt-3">
                <Facets params={params} facets={data.facets} />
              </div>
            </details>
            <div className="hidden md:block">
              <Facets params={params} facets={data.facets} />
            </div>
          </aside>

          <div className="min-w-0 flex-1">
            <p className="mb-3 text-sm text-slate-600">
              {count(data.products_found)} products, {count(data.variants_found)} variants
            </p>
            {data.results.length === 0 && <p>No products match this search.</p>}
            <ul className="grid grid-cols-2 gap-3 lg:grid-cols-4">
              {data.results.map((hit) => (
                <Card key={hit.product_id} hit={hit} />
              ))}
            </ul>
            {pages > 1 && (
              <nav className="mt-6 flex items-center justify-between text-sm" aria-label="Pages">
                {data.page > 1 ? <Link href={goTo(data.page - 1)}>← Previous</Link> : <span />}
                <span>
                  Page {count(data.page)} of {count(pages)}
                </span>
                {data.page < pages ? <Link href={goTo(data.page + 1)}>Next →</Link> : <span />}
              </nav>
            )}
          </div>
        </div>
      )}
    </main>
  );
}
