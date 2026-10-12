import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./reader.css";

export const metadata: Metadata = {
  title: "RSVP",
  description: "Adaptive RSVP Learning Platform",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="es">
      <body>{children}</body>
    </html>
  );
}
