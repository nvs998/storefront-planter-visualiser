import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "Planter visualiser",
  description: "Prototype: real London shopfronts dressed with a client's real planters.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en-GB">
      <body>{children}</body>
    </html>
  );
}
