// TypeScript lint configuration (package F0-04).
//
// ESLint 9 flat config. `eslint-config-next` still ships the legacy `extends` shape, so it is bridged
// through `FlatCompat` rather than hand-copied: a hand-written replica would drift from Next's rules
// on the next upgrade, silently and in the direction of weaker checks.
//
// eslint-config-next is pinned to the exact Next version in use, because the two are released together.

import { FlatCompat } from "@eslint/eslintrc";
import { dirname } from "node:path";
import { fileURLToPath } from "node:url";

const compat = new FlatCompat({
  baseDirectory: dirname(fileURLToPath(import.meta.url)),
});

const config = [
  {
    ignores: [".next/**", "node_modules/**", "next-env.d.ts"],
  },
  ...compat.extends("next/core-web-vitals"),
];

export default config;
