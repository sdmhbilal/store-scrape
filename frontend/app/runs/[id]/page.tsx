import { notFound } from "next/navigation";
import { CoverageTable, CrawlErrors, Note, Page, Section, Status, Tiles, Unavailable } from "../../../components/ui";
import { getDashboard, type RunDetail } from "../../../lib/backend";
import { count, duration, kindName, label, when } from "../../../lib/format";

export const dynamic = "force-dynamic";

export default async function RunPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^\d{1,9}$/.test(id)) notFound();
  const data = await getDashboard<RunDetail>(`runs/${id}`);
  if (!data) {
    return (
      <Page title={`Run ${id}`}>
        <Unavailable />
      </Page>
    );
  }
  const { run, coverage, errors } = data;
  const isCrawl = run.kind === "listing_crawl";
  return (
    <Page title={`${kindName(run.kind)} ${run.id}`}>
      <p className="mt-3 flex flex-wrap gap-x-6 gap-y-1 text-sm">
        <Status value={run.status} />
        <span>Started {when(run.started_at)}</span>
        <span>Took {duration(run.seconds)}</span>
      </p>
      {run.detail && !isCrawl && <Note>{label(run.detail)}</Note>}

      <Section title="Results">
        <Tiles
          items={Object.entries(run.counters).map(([key, value]) => ({ label: label(key), value: count(value) }))}
        />
      </Section>

      {isCrawl && (
        <Section title="Coverage">
          {coverage ? (
            <>
              <CoverageTable coverage={coverage} />
              <Note>
                Requests: {count(coverage.requests.done)} completed, {count(coverage.requests.failed)} failed,{" "}
                {count(data.retried_requests)} retried.
              </Note>
            </>
          ) : (
            <Note>Coverage was not saved for this crawl, and later crawls have since seen the same records.</Note>
          )}
        </Section>
      )}

      {(isCrawl || run.kind === "daily_update") && (
        <Section title="Errors">
          {errors.length ? <CrawlErrors errors={errors} /> : <Note>No errors were recorded.</Note>}
        </Section>
      )}
    </Page>
  );
}
