/**
 * Sign in / register (package F3-01, minimal by design).
 *
 * Two forms on one page: register (tenant slug + owner credentials) and login. The session cookie
 * is set by the API and stays first-party through the rewrite proxy; on success the reader goes
 * back to the library. This is the only auth UI VS1 needs. Strings come from the i18n catalog
 * (F6-04, ADR 0037); the UI locale never touches document metadata (S2).
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { ApiError, login, register } from "@/lib/api";
import { t } from "@/lib/i18n-core";
import { API_BASE_URL } from "@/lib/config";
import { useUiLocale } from "@/lib/ui-locale";

export default function LoginPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const { locale } = useUiLocale();

  async function onSubmit(form: FormData, action: "login" | "register") {
    setBusy(true);
    setError(null);
    const email = String(form.get("email") ?? "");
    const password = String(form.get("password") ?? "");
    try {
      if (action === "register") {
        if (password.length < 10) {
          setError(t(locale, "login.passwordMinLength"));
          setBusy(false);
          return;
        }
        await register(API_BASE_URL, {
          email,
          password,
          displayName: String(form.get("displayName") ?? ""),
          tenantSlug: String(form.get("tenantSlug") ?? ""),
        });
      }
      await login(API_BASE_URL, { email, password });
      router.push("/");
    } catch (cause) {
      if (cause instanceof ApiError && cause.code === "register_conflict") {
        setError(t(locale, "login.registerConflict"));
      } else {
        setError(cause instanceof Error ? cause.message : t(locale, "login.submitError"));
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="rsvp-page rsvp-page-login">
      <h1>{t(locale, "login.heading")}</h1>
      {error !== null ? (
        <div role="alert">
          <p>{error}</p>
        </div>
      ) : null}
      <form
        className="rsvp-auth-form"
        aria-label={t(locale, "login.formAria")}
        onSubmit={(event) => {
          event.preventDefault();
          void onSubmit(new FormData(event.currentTarget), "login");
        }}
      >
        <label>
          {t(locale, "login.email")}
          <input name="email" type="email" required autoComplete="email" />
        </label>
        <label>
          {t(locale, "login.password")}
          <input name="password" type="password" required autoComplete="current-password" />
        </label>
        <button type="submit" disabled={busy}>
          {t(locale, "login.heading")}
        </button>
      </form>
      <h2>{t(locale, "login.signUp")}</h2>
      <form
        className="rsvp-auth-form"
        aria-label={t(locale, "login.signUpAria")}
        onSubmit={(event) => {
          event.preventDefault();
          void onSubmit(new FormData(event.currentTarget), "register");
        }}
      >
        <label>
          {t(locale, "login.email")}
          <input name="email" type="email" required autoComplete="email" />
        </label>
        <label>
          {t(locale, "login.name")}
          <input name="displayName" type="text" required />
        </label>
        <label>
          {t(locale, "login.password")}
          <input
            name="password"
            type="password"
            required
            minLength={10}
            autoComplete="new-password"
          />
        </label>
        <label>
          {t(locale, "login.tenantSlug")}
          <input name="tenantSlug" type="text" required pattern="[a-z0-9-]+" />
        </label>
        <button type="submit" disabled={busy}>
          {t(locale, "login.signUpSubmit")}
        </button>
      </form>
    </main>
  );
}
