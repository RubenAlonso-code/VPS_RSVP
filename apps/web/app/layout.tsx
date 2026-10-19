import type { Metadata, Viewport } from "next";
import { Inter, Literata } from "next/font/google";
import type { ReactNode } from "react";

import ServiceWorkerRegistrar from "@/components/ServiceWorkerRegistrar";
import { UiLocaleProvider } from "@/lib/ui-locale";

import "./reader.css";

// Self-hosted reading and UI faces (F8-01, ADR 0041 D10): next/font downloads both at build
// time and serves them from the app's own origin - zero runtime external requests, so the PWA
// offline guarantee (F6-01) keeps holding with the maqueta's typography.
const inter = Inter({
  subsets: ["latin"],
  variable: "--rsvp-font-ui-source",
  display: "swap",
});
const literata = Literata({
  subsets: ["latin"],
  weight: ["400", "500"],
  variable: "--rsvp-font-reading-source",
  display: "swap",
});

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
    <html
      lang="es"
      suppressHydrationWarning
      className={`${inter.variable} ${literata.variable}`}
    >
      <head>
        {/* Theme pre-paint (F8-01, ADR 0041 D7): a stored choice is applied before first paint so
            the page never flashes the wrong scheme. No stored choice: the CSS media query rules. */}
        <script
          dangerouslySetInnerHTML={{
            __html:
              "try{var t=localStorage.getItem('rsvp-theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t}catch(e){}",
          }}
        />
      </head>
      <body>
        <UiLocaleProvider>
          {children}
        </UiLocaleProvider>
        <ServiceWorkerRegistrar />
      </body>
    </html>
  );
}
