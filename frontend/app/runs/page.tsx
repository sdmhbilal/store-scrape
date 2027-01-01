import Link from "next/link";
import { Note, Page, Status, Table, Unavailable } from "../../components/ui";
import { getDashboard, type Run } from "../../lib/backend";
import { count, duration, kindName, label, when } from "../../lib/format";

export const dynamic = "force-dynamic";

export default async function Runs() {
  const runs = await getDashboard<Run[]>("runs");
  return (
    <Page title="Runs">
      {!runs && <Unavailable />}
      {runs?.length === 0 && <Note>Nothing has run yet.</Note>}
      {!!runs?.length && (
        <div className="mt-4">
          <Table head={["Run", "Type", "Status", "Started", "Took", "Results"]}>
            {runs.map((run) => (
              <tr key={run.id}>
                <td>
                  <Link href={`/runs/${run.id}`} className="underline">
                    {run.id}
                  </Link>
                </td>
                <td className="whitespace-nowrap">{kindName(run.kind)}</td>
                <td>
                  <Status value={run.status} />
                </td>
                <td className="whitespace-nowrap">{when(run.started_at)}</td>
                <td className="whitespace-nowrap">{duration(run.seconds)}</td>
                <td>
                  {Object.entries(run.counters)
                    .filter(([, value]) => value > 0)
                    .map(([key, value]) => `${label(key)}: ${count(value)}`)
                    .join(" · ") || "–"}
                </td>
              </tr>
            ))}
          </Table>
          <Note>The newest 50 runs. Results that are zero are on each run&apos;s own page.</Note>
        </div>
      )}
    </Page>
  );
}
