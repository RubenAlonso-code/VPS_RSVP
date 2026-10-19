import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";

import ServiceWorkerRegistrar from "@/components/ServiceWorkerRegistrar";
import { UiLocaleProvider } from "@/lib/ui-locale";

import "./reader.css";

export const metadata: Metadata = {
  title: "RSVP",
  description: "Adaptive RSVP Learning Platform",
  // Installable PWA (F6-01, ADR 0034 D1): the manifest makes the shell installable; the service
  // worker itself is registered client-side by ServiceWorkerRegistrar.
  manifest: "/manifest.webmanifest",
  appleWebApp: { capable: true, title: "RSVP", statusBarStyle: "black-translucent" },
  icons: {
    icon: [
      { url: "/icons/icon-192.png", sizes: "192x192", type: "image/png" },
      { url: "/icons/icon-512.png", sizes: "512x512", type: "image/png" },
    ],
  },
};

export const viewport: Viewport = {
  themeColor: "#312e81",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="es">
      <body>
        <UiLocaleProvider>
          {children}
        </UiLocaleProvider>
        <ServiceWorkerRegistrar />
      </body>
    </html>
  );
}
