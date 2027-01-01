import { cookies } from "next/headers";
import { Note, Page, Pager, Tabs, Unavailable } from "../../components/ui";
import { DEMO, getDashboard, type DuplicatePage, type DuplicateSide } from "../../lib/backend";
import { count, label, pageNumber } from "../../lib/format";
import { review } from "./actions";
import { listUrl, REVIEWER_COOKIE, RULES, STATUSES } from "./options";

export const dynamic = "force-dynamic";

const PER_PAGE = 20;
const money = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

function Side({ side, other }: { side: DuplicateSide; other: DuplicateSide }) {
  const facts: [string, string | null, string | null][] = [
    ["SKU", side.sku, other.sku],
    ["Barcode", side.upc, other.upc],
    ["Brand", side.brand, other.brand],
    ["Color", side.color, other.color],
    ["Wholesale", money.format(side.wholesale_price), money.format(other.wholesale_price)],
  ];
  return (
    <div className="flex min-w-0 gap-3">
      <div className="flex h-24 w-24 shrink-0 items-center justify-center text-xs text-slate-500">
        {side.image_url ? (
          // eslint-disable-next-line @next/next/no-img-element
          <img src={side.image_url} alt="" loading="lazy" className="max-h-full max-w-full object-contain" />
        ) : (
          "No image"
        )}
      </div>
      <div className="min-w-0 text-sm">
        <h3 className="font-medium break-words">
          {side.source_url?.startsWith("https://topdawg.com/") ? (
            <a href={side.source_url} target="_blank" rel="noreferrer" className="hover:underline">
              {side.title}
            </a>
          ) : (
            side.title
          )}
        </h3>
        <dl className="mt-1">
          {facts.map(([name, value, otherValue]) => (
            <div key={name} className="flex gap-2">
              <dt className="text-slate-600">{name}</dt>
              <dd className={`min-w-0 break-words ${value === otherValue ? "" : "font-semibold"}`}>{value ?? "–"}</dd>
            </div>
          ))}
        </dl>
      </div>
    </div>
  );
}

const input = "rounded border border-slate-300 bg-white px-3 py-1.5 text-sm";

export default async function Duplicates({ searchParams }: Props) {
  const raw = await searchParams;
  const status = STATUSES.find((name) => name === raw.status) ?? "pending";
  const rule = RULES.find(([name]) => name === raw.rule)?.[0];
  const page = pageNumber(raw.page);
  const query = new URLSearchParams({ status, limit: String(PER_PAGE), offset: String((page - 1) * PER_PAGE) });
  if (rule) query.set("rule", rule);
  const [data, jar] = await Promise.all([getDashboard<DuplicatePage>(`duplicates?${query}`), cookies()]);
  const reviewer = jar.get(REVIEWER_COOKIE)?.value ?? "";
  const pages = data ? Math.ceil(data.total / PER_PAGE) : 0;
  const all = data ? Object.values(data.counts).reduce((sum, value) => sum + value, 0) : 0;

  return (
    <Page title="Possible duplicates">
      <Note>
        {!DEMO && "Your decision is saved with your name. "}Products are never merged or removed. Values that differ are in bold.
      </Note>
      <Tabs items={STATUSES.map((name) => ({ label: label(name), href: listUrl(name, rule), active: name === status }))} />
      {data && (
        <Tabs
          items={[
            { label: `All (${count(all)})`, href: listUrl(status, null), active: !rule },
            ...RULES.filter(([name]) => data.counts[name] || name === rule).map(([name, text]) => ({
              label: `${text} (${count(data.counts[name] ?? 0)})`,
              href: listUrl(status, name),
              active: name === rule,
            })),
          ]}
        />
      )}
      {raw.failed === "1" && (
        <p role="alert" className="mt-4 text-red-700">
          The decision was not saved. Enter your name and try again.
        </p>
      )}
      {!data && <Unavailable />}
      {data?.pairs.length === 0 && <Note>There are no pairs here.</Note>}
      <ul className="mt-4 space-y-4">
        {data?.pairs.map((pair) => (
          <li key={pair.id} className="rounded-lg border border-slate-200 bg-white p-4">
            <p className="mb-3 text-sm text-slate-600">
              {RULES.find(([name]) => name === pair.rule)?.[1] ?? pair.rule}
              {pair.score !== null && pair.score < 1 && `, ${Math.floor(pair.score * 100)}% alike`}
            </p>
            <div className="grid gap-4 md:grid-cols-2">
              <Side side={pair.a} other={pair.b} />
              <Side side={pair.b} other={pair.a} />
            </div>
            {!DEMO && <form action={review} className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3">
              <input type="hidden" name="id" value={pair.id} />
              <input type="hidden" name="status" value={status} />
              <input type="hidden" name="rule" value={rule ?? ""} />
              <input type="hidden" name="page" value={page} />
              <input
                name="reviewer"
                required
                maxLength={100}
                defaultValue={reviewer}
                placeholder="Your name"
                aria-label="Your name"
                className={input}
              />
              <input
                name="note"
                maxLength={1000}
                placeholder="Note (optional)"
                aria-label="Note"
                className={`${input} min-w-40 flex-1`}
              />
              {status !== "confirmed" && (
                <button name="decision" value="confirmed" className="rounded bg-slate-900 px-3 py-1.5 text-sm text-white">
                  Same product
                </button>
              )}
              {status !== "rejected" && (
                <button name="decision" value="rejected" className="rounded border border-slate-400 px-3 py-1.5 text-sm">
                  Different products
                </button>
              )}
            </form>}
          </li>
        ))}
      </ul>
      <Pager page={page} pages={pages} href={(next) => listUrl(status, rule, next)} />
    </Page>
  );
}
