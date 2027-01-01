import Link from "next/link";
import { Note, Page, Pager, Table, Tabs, Unavailable } from "../../components/ui";
import { getDashboard, type ChangePage } from "../../lib/backend";
import { count, label, pageNumber, when } from "../../lib/format";

export const dynamic = "force-dynamic";

const PER_PAGE = 50;
const KINDS = ["price", "stock", "content", "discontinued", "returned"];

type Props = { searchParams: Promise<Record<string, string | string[] | undefined>> };

export default async function Changes({ searchParams }: Props) {
  const raw = await searchParams;
  const kind = KINDS.find((name) => name === raw.kind);
  const page = pageNumber(raw.page);
  const query = new URLSearchParams({ limit: String(PER_PAGE), offset: String((page - 1) * PER_PAGE) });
  if (kind) query.set("kind", kind);
  const data = await getDashboard<ChangePage>(`changes?${query}`);
  const href = (next: number) => `/changes?${new URLSearchParams({ ...(kind && { kind }), page: String(next) })}`;

  return (
    <Page title="Changes">
      <Tabs
        items={[
          { label: "All", href: "/changes", active: !kind },
          ...KINDS.map((name) => ({ label: label(name), href: `/changes?kind=${name}`, active: name === kind })),
        ]}
      />
      {!data && <Unavailable />}
      {data?.total === 0 && (
        <Note>
          No changes recorded. Changes appear when a later crawl is imported and differs from what is stored.
        </Note>
      )}
      {!!data?.total && (
        <>
          <p className="my-3 text-sm text-slate-600">{count(data.total)} changes</p>
          <Table head={["When", "Product", "Field", "Before", "After", "Run"]}>
            {data.changes.map((change) => (
              <tr key={change.id}>
                <td className="whitespace-nowrap">{when(change.changed_at)}</td>
                <td>
                  {change.title}
                  {change.sku && <span className="block text-xs text-slate-600">{change.sku}</span>}
                </td>
                <td className="whitespace-nowrap">{label(change.field)}</td>
                <td className="max-w-60 break-words">{change.old_value ?? "–"}</td>
                <td className="max-w-60 break-words">{change.new_value ?? "–"}</td>
                <td>
                  <Link href={`/runs/${change.run_id}`} className="underline">
                    {change.run_id}
                  </Link>
                </td>
              </tr>
            ))}
          </Table>
          <Pager page={page} pages={Math.ceil(data.total / PER_PAGE)} href={href} />
        </>
      )}
    </Page>
  );
}
