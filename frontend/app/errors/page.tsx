import Link from "next/link";
import { CrawlErrors, Note, Page, Section, Table, Unavailable } from "../../components/ui";
import { getDashboard, type Problems } from "../../lib/backend";
import { count, label, when } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function Errors() {
  const data = await getDashboard<Problems>("problems");
  if (!data) {
    return (
      <Page title="Errors">
        <Unavailable />
      </Page>
    );
  }
  return (
    <Page title="Errors">
      <Section title={`Failed records (${count(data.failed_records_total)})`}>
        {data.failed_records.length ? (
          <Table head={["When", "Run", "TopDawg ID", "Stage", "Reasons"]}>
            {data.failed_records.map((record) => (
              <tr key={record.id}>
                <td className="whitespace-nowrap">{when(record.created_at)}</td>
                <td>
                  <Link href={`/runs/${record.run_id}`} className="underline">
                    {record.run_id}
                  </Link>
                </td>
                <td>{record.source_record_id ?? "–"}</td>
                <td>{label(record.stage)}</td>
                <td className="break-words">
                  {record.reasons.map((r) => (typeof r === "string" ? r : JSON.stringify(r))).join("; ")}
                </td>
              </tr>
            ))}
          </Table>
        ) : (
          <Note>No records are waiting to be fixed.</Note>
        )}
        {data.failed_records_total > data.failed_records.length && <Note>Showing the newest 50.</Note>}
      </Section>
      <Section title={`Crawl errors (${count(data.crawl_errors_total)})`}>
        {data.crawl_errors.length ? (
          <CrawlErrors errors={data.crawl_errors} />
        ) : (
          <Note>No request has failed in any crawl.</Note>
        )}
        {data.crawl_errors_total > data.crawl_errors.length && <Note>Showing the newest 50.</Note>}
      </Section>
    </Page>
  );
}
