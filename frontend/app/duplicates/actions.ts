"use server";

import { cookies } from "next/headers";
import { redirect } from "next/navigation";
import { DEMO, reviewDuplicate } from "../../lib/backend";
import { listUrl, REVIEWER_COOKIE } from "./options";

export async function review(form: FormData): Promise<void> {
  const text = (name: string) => String(form.get(name) ?? "").trim();
  const id = Number(text("id"));
  const reviewer = text("reviewer");
  const saved =
    !DEMO &&
    Number.isSafeInteger(id) &&
    id > 0 &&
    (await reviewDuplicate(id, { decision: text("decision"), reviewer, note: text("note") || null }));
  if (saved) {
    (await cookies()).set(REVIEWER_COOKIE, reviewer, {
      httpOnly: true,
      sameSite: "lax",
      path: "/duplicates",
      maxAge: 60 * 60 * 24 * 90,
    });
  }
  redirect(listUrl(text("status"), text("rule"), text("page"), !saved));
}
