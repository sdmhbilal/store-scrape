import Link from "next/link";
import { Note, Page, Section, Unavailable } from "../../components/ui";
import { getDashboard, type Run, type SourceStatus } from "../../lib/backend";
import { count, label, when } from "../../lib/format";

export const dynamic = "force-dynamic";

const PERMISSION: Record<string, string> = {
  reported: "Reported by the owner. The written approval has not been seen.",
};

const last = (run: Run | null) =>
  run ? (
    <>
      {when(run.finished_at)},{" "}
      <Link href={`/runs/${run.id}`} className="underline">
        run {run.id}
      </Link>
    </>
  ) : (
    "None yet"
  );

export default async function Sources() {
  const sources = await getDashboard<SourceStatus[]>("sources");
  return (
    <Page title="Sources">
      {!sources && <Unavailable />}
      {sources?.length === 0 && <Note>No source has been set up yet.</Note>}
      {sources?.map((source) => (
        <Section key={source.code} title={source.name}>
          <dl className="divide-y divide-slate-200 rounded-lg border border-slate-200 bg-white px-4 text-sm">
            {[
              ["Type", label(source.kind)],
              ["Live collection", source.live_scraping ? "On" : "Off"],
              ["Permission", PERMISSION[source.permission_status] ?? label(source.permission_status)],
              ["Records stored", count(source.records)],
              ["Last successful crawl", last(source.last_crawl)],
              ["Last successful import", last(source.last_import)],
              ["Last CSV export", source.last_export_date ? when(source.last_export_date) : "No CSV has been imported"],
            ].map(([name, value], index) => (
              <div key={index} className="py-3 sm:flex">
                <dt className="text-slate-600 sm:w-56">{name}</dt>
                <dd>{value}</dd>
              </div>
            ))}
          </dl>
          <Note>
            Every crawl and import is listed under{" "}
            <Link href="/runs" className="underline">
              Runs
            </Link>
            .
          </Note>
        </Section>
      ))}
    </Page>
  );
}
