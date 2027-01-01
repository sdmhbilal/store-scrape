import { Note } from "../components/ui";
import { DEMO } from "../lib/backend";

export default function Loading() {
  return (
    <main className="mx-auto max-w-6xl px-4 py-8" role="status">
      <Note>Loading…{DEMO && " The demo server sleeps when nobody uses it. Waking it can take a minute or two."}</Note>
    </main>
  );
}
