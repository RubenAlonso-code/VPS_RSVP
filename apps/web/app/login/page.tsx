/**
 * Sign in / register (package F3-01, minimal by design).
 *
 * Two forms on one page: register (tenant slug + owner credentials) and login. The session cookie
 * is set by the API and stays first-party through the rewrite proxy; on success the reader goes
 * back to the library. This is the only auth UI VS1 needs.
 */

"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { login, register } from "@/lib/api";
import { API_BASE_URL } from "@/lib/config";

export default function LoginPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function onSubmit(form: FormData, action: "login" | "register") {
    setBusy(true);
    setError(null);
    const email = String(form.get("email") ?? "");
    const password = String(form.get("password") ?? "");
    try {
      if (action === "register") {
        await register(API_BASE_URL, {
          email,
          password,
          displayName: String(form.get("displayName") ?? ""),
          tenantSlug: String(form.get("tenantSlug") ?? ""),
        });
        // Register may answer 409 when the tenant exists; fall through and try the login.
      }
      await login(API_BASE_URL, { email, password });
      router.push("/");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "No se pudo iniciar sesión.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="rsvp-page rsvp-page-login">
      <h1>Entrar</h1>
      {error !== null ? (
        <div role="alert">
          <p>{error}</p>
        </div>
      ) : null}
      <form
        aria-label="Iniciar sesión"
        onSubmit={(event) => {
          event.preventDefault();
          void onSubmit(new FormData(event.currentTarget), "login");
        }}
      >
        <label>
          Correo
          <input name="email" type="email" required autoComplete="email" />
        </label>
        <label>
          Contraseña
          <input name="password" type="password" required autoComplete="current-password" />
        </label>
        <button type="submit" disabled={busy}>
          Entrar
        </button>
      </form>
      <h2>Crear cuenta</h2>
      <form
        aria-label="Crear cuenta"
        onSubmit={(event) => {
          event.preventDefault();
          void onSubmit(new FormData(event.currentTarget), "register");
        }}
      >
        <label>
          Correo
          <input name="email" type="email" required autoComplete="email" />
        </label>
        <label>
          Nombre
          <input name="displayName" type="text" required />
        </label>
        <label>
          Contraseña
          <input name="password" type="password" required autoComplete="new-password" />
        </label>
        <label>
          Identificador de organización
          <input name="tenantSlug" type="text" required pattern="[a-z0-9-]+" />
        </label>
        <button type="submit" disabled={busy}>
          Crear cuenta y entrar
        </button>
      </form>
    </main>
  );
}
