import type { Metadata } from "next";
import Link from "next/link";
import type { ReactNode } from "react";
import { DEMO } from "../lib/backend";
import "./globals.css";

export const metadata: Metadata = {
  title: "Catalog dashboard",
  robots: DEMO ? { index: false, follow: false } : undefined,
};
// Vercel's limit in seconds: long enough for a sleeping demo server to wake up.
export const maxDuration = 180;

const PAGES = [
  ["/", "Overview"],
  ["/products", "Products"],
  ["/runs", "Runs"],
  ["/changes", "Changes"],
  ["/duplicates", "Duplicates"],
  ["/errors", "Errors"],
  ["/sources", "Sources"],
];

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900">
        <header className="border-b border-slate-200 bg-white">
          <nav className="mx-auto flex max-w-6xl flex-wrap gap-x-6 gap-y-2 px-4 py-3 text-sm font-medium">
            {PAGES.map(([href, label]) => (
              <Link key={href} href={href} className="hover:underline">
                {label}
              </Link>
            ))}
          </nav>
        </header>
        {DEMO && (
          <p className="border-b border-amber-200 bg-amber-50 px-4 py-2 text-center text-sm">
            Portfolio demo with a sample of real products from a catalog of 200,000 variants. Nothing can be changed here.
          </p>
        )}
        {children}
      </body>
    </html>
  );
}
