import Link from "next/link";
import { Bars, CoverageTable, Note, Page, Section, Status, Tiles, Unavailable } from "../components/ui";
import { getDashboard, getReadiness, type Overview, type Run } from "../lib/backend";
import { count, duration, kindName, when } from "../lib/format";

export const dynamic = "force-dynamic";

function LastRun({ name, run }: { name: string; run: Run | null }) {
  return (
    <li className="flex flex-wrap justify-between gap-x-4 gap-y-1 py-3">
      <span>{name}</span>
      {run ? (
        <span className="flex flex-wrap gap-x-4">
          <Link href={`/runs/${run.id}`} className="underline">
            Run {run.id}
          </Link>
          <span>{when(run.finished_at ?? run.started_at)}</span>
          <span>{duration(run.seconds)}</span>
          <Status value={run.status} />
        </span>
      ) : (
        <span className="text-slate-600">None yet</span>
      )}
    </li>
  );
}

function Figures({ data }: { data: Overview }) {
  const imported = data.last_import?.counters;
  const { changes, queue, publishing } = data;
  return (
    <>
      <Section title="Catalog">
        <Tiles
          items={[
            {
              label: "Products",
              value: count(data.products),
              note: `${count(data.products - data.active_products)} discontinued`,
              href: "/products",
            },
            { label: "Variants", value: count(data.variants), note: `${count(data.in_stock_variants)} in stock` },
            { label: "Brands", value: count(data.brands) },
            {
              label: "With a selling price",
              value: count(data.variants_with_selling_price),
              note: data.variants_with_selling_price ? "variants" : "No price multipliers are set",
            },
            {
              label: "New in last import",
              value: imported ? count(imported.products_created ?? 0) : "–",
              note: "products",
            },
            {
              label: "Updated in last import",
              value: imported ? count(imported.products_updated ?? 0) : "–",
              note: imported ? `products, and ${count(imported.variants_updated ?? 0)} variants` : undefined,
            },
            {
              label: "Possible duplicates",
              value: count(data.pending_duplicates),
              note: "pairs to review",
              href: "/duplicates",
            },
            { label: "Failed records", value: count(data.open_failed_records), note: "unresolved", href: "/errors" },
          ]}
        />
      </Section>

      <div className="gap-6 md:grid md:grid-cols-2">
        <Section title="Products by department">
          <Bars items={data.departments} filter="department" />
        </Section>
        <Section title="Products by brand, top 10">
          <Bars items={data.top_brands} filter="brand" />
        </Section>
      </div>

      <Section title="Collection">
        <Tiles
          items={[
            { label: "Active jobs", value: data.job_running ? "1" : "0", note: "Only one can run at a time" },
            { label: "Requests waiting", value: count(queue.queued + queue.active) },
            { label: "Requests completed", value: count(queue.completed), note: `${count(queue.retried)} retried` },
            { label: "Requests failed", value: count(queue.failed), href: "/errors" },
          ]}
        />
        {data.last_crawl && <Note>Request counts are for crawl {data.last_crawl.id}, the newest.</Note>}
        <ul className="mt-3 divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white px-4 text-sm">
          <LastRun name="Newest crawl" run={data.last_crawl} />
          <LastRun name="Last successful import" run={data.last_import} />
          <LastRun name={`Last successful ${kindName("search_index").toLowerCase()} update`} run={data.last_index} />
        </ul>
      </Section>

      {data.coverage && (
        <Section title="Coverage of the chosen scope">
          <CoverageTable coverage={data.coverage} />
        </Section>
      )}

      <Section title="Changes">
        <Tiles
          items={[
            { label: "Price changes", value: count(changes.price), href: "/changes?kind=price" },
            { label: "Stock changes", value: count(changes.stock), href: "/changes?kind=stock" },
            {
              label: "Newly found variants",
              value: count(changes.new_variants),
              note: "added since the newest crawl began",
            },
            { label: "Discontinued", value: count(changes.discontinued), href: "/changes?kind=discontinued" },
          ]}
        />
      </Section>

      <Section title="BigCommerce">
        <Tiles
          items={[
            { label: "Products created", value: count(publishing.created) },
            { label: "Up to date", value: count(publishing.synced) },
            { label: "Failed", value: count(publishing.failed) },
            { label: "Pending", value: count(publishing.pending) },
          ]}
        />
        {publishing.created + publishing.synced + publishing.failed + publishing.pending === 0 && (
          <Note>No products have been sent to the store yet.</Note>
        )}
      </Section>
    </>
  );
}

export default async function Home() {
  const [readiness, data] = await Promise.all([getReadiness(), getDashboard<Overview>("overview")]);
  const services: [string, boolean][] = [
    ["Backend", readiness !== null],
    ["Database", readiness?.database ?? false],
    ["Search", readiness?.typesense ?? false],
  ];
  return (
    <Page title="Catalog dashboard">
      <ul className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm" aria-label="Services">
        {services.map(([name, up]) => (
          <li key={name}>
            {name}:{" "}
            <span className={`font-medium ${up ? "text-green-700" : "text-red-700"}`}>
              {up ? "✓ Running" : "✕ Unavailable"}
            </span>
          </li>
        ))}
      </ul>
      {data ? <Figures data={data} /> : <Unavailable />}
    </Page>
  );
}
