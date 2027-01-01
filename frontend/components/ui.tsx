import Link from "next/link";
import type { ReactNode } from "react";
import type { Coverage, CrawlError, NamedCount, Run } from "../lib/backend";
import { count, label, percent, when } from "../lib/format";

export function Page({ title, children }: { title: string; children: ReactNode }) {
  return (
    <main className="mx-auto max-w-6xl px-4 py-8">
      <h1 className="text-2xl font-semibold">{title}</h1>
      {children}
    </main>
  );
}

export function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="mt-8">
      <h2 className="mb-3 text-lg font-medium">{title}</h2>
      {children}
    </section>
  );
}

export const Note = ({ children }: { children: ReactNode }) => (
  <p className="mt-3 text-sm text-slate-600">{children}</p>
);

export const Unavailable = () => (
  <p className="mt-6 text-red-700">This data could not be loaded. Check that the backend is running.</p>
);

export type Tile = { label: string; value: string; note?: string; href?: string };

export function Tiles({ items }: { items: Tile[] }) {
  return (
    <dl className="grid grid-cols-2 gap-3 md:grid-cols-4">
      {items.map((item) => (
        <div key={item.label} className="rounded-lg border border-slate-200 bg-white p-4">
          <dt className="text-sm text-slate-600">
            {item.href ? (
              <Link href={item.href} className="underline underline-offset-2">
                {item.label}
              </Link>
            ) : (
              item.label
            )}
          </dt>
          <dd className="mt-1 text-2xl font-semibold">{item.value}</dd>
          {item.note && <dd className="mt-1 text-xs text-slate-600">{item.note}</dd>}
        </div>
      ))}
    </dl>
  );
}

/** One measure, so one color. Every bar carries its name and value as text. */
export function Bars({ items, filter }: { items: NamedCount[]; filter: string }) {
  const largest = Math.max(1, ...items.map((item) => item.products));
  if (!items.length) return <Note>No products have been imported yet.</Note>;
  return (
    <ul className="space-y-3 rounded-lg border border-slate-200 bg-white p-4">
      {items.map((item) => (
        <li key={item.name} className="text-sm">
          <div className="flex justify-between gap-3">
            <Link
              href={`/products?${new URLSearchParams({ [filter]: item.name })}`}
              className="min-w-0 break-words hover:underline"
            >
              {item.name}
            </Link>
            <span className="tabular-nums">{count(item.products)}</span>
          </div>
          <div
            className="mt-1 h-2 rounded-r bg-[#257de0]"
            style={{ width: `${(item.products / largest) * 100}%` }}
          />
        </li>
      ))}
    </ul>
  );
}

const STATUSES: Record<Run["status"], [string, string]> = {
  succeeded: ["✓ Succeeded", "text-green-700"],
  running: ["● Running", "text-blue-800"],
  interrupted: ["! Interrupted", "text-amber-800"],
  halted: ["! Halted", "text-amber-800"],
  failed: ["✕ Failed", "text-red-700"],
};

export function Status({ value }: { value: Run["status"] }) {
  const [text, color] = STATUSES[value];
  return <span className={`font-medium whitespace-nowrap ${color}`}>{text}</span>;
}

export function Table({ head, children }: { head: string[]; children: ReactNode }) {
  return (
    <div className="overflow-x-auto rounded-lg border border-slate-200 bg-white">
      <table className="w-full text-left text-sm [&_td]:px-4 [&_td]:py-2 [&_td]:align-top [&_th]:px-4 [&_th]:py-2">
        <thead className="border-b border-slate-200 text-slate-600">
          <tr>
            {head.map((name) => (
              <th key={name} scope="col" className="font-medium whitespace-nowrap">
                {name}
              </th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-100">{children}</tbody>
      </table>
    </div>
  );
}

export function CoverageTable({ coverage }: { coverage: Coverage }) {
  return (
    <>
      <Table head={["Part of the catalog", "Collected", "On the site", "Coverage", "Result"]}>
        {coverage.slices.map((slice) => (
          <tr key={slice.name}>
            <td>{label(slice.name)}</td>
            <td className="tabular-nums">{count(slice.collected)}</td>
            <td className="tabular-nums">{slice.reported === null ? "–" : count(slice.reported)}</td>
            <td className="tabular-nums">
              {slice.reported ? percent(slice.collected, slice.reported) : "–"}
            </td>
            <td>{slice.partial ? "Partial by design" : slice.complete ? "Complete" : "Not complete"}</td>
          </tr>
        ))}
      </Table>
      <Note>
        This covers only the parts of the site chosen for this crawl, not the whole TopDawg catalog. A record
        listed in two parts counts once in the total of {count(coverage.collected)}.
      </Note>
    </>
  );
}

export function CrawlErrors({ errors }: { errors: CrawlError[] }) {
  return (
    <Table head={["When", "Run", "Type", "HTTP status", "Message"]}>
      {errors.map((error) => (
        <tr key={error.id}>
          <td className="whitespace-nowrap">{when(error.occurred_at)}</td>
          <td>
            <Link href={`/runs/${error.run_id}`} className="underline">
              {error.run_id}
            </Link>
          </td>
          <td>{error.error_type}</td>
          <td>{error.http_status ?? "–"}</td>
          <td className="break-words">{error.message}</td>
        </tr>
      ))}
    </Table>
  );
}

export function Tabs({ items }: { items: { label: string; href: string; active: boolean }[] }) {
  return (
    <nav className="mt-4 flex flex-wrap gap-2 text-sm" aria-label="Filter">
      {items.map((item) => (
        <Link
          key={item.href}
          href={item.href}
          aria-current={item.active ? "page" : undefined}
          className={`rounded border px-3 py-1.5 ${
            item.active ? "border-slate-900 bg-slate-900 text-white" : "border-slate-300 bg-white hover:bg-slate-100"
          }`}
        >
          {item.label}
        </Link>
      ))}
    </nav>
  );
}

export function Pager({ page, pages, href }: { page: number; pages: number; href: (page: number) => string }) {
  if (pages <= 1) return null;
  return (
    <nav className="mt-6 flex items-center justify-between text-sm" aria-label="Pages">
      {page > 1 ? <Link href={href(page - 1)}>← Previous</Link> : <span />}
      <span>
        Page {count(page)} of {count(pages)}
      </span>
      {page < pages ? <Link href={href(page + 1)}>Next →</Link> : <span />}
    </nav>
  );
}
