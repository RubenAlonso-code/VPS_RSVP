"""Fail-closed production configuration (F9-03 S4, ADR 0049 D4).

A production environment that is configured insecurely must refuse to start — loudly, at settings
construction, not at the first request. The default stays `session_cookie_secure=False` so local
plain-HTTP development and the test suite keep working; only `app_env="production"` triggers the
invariant.
"""

from __future__ import annotations

import unittest
from unittest import TestCase

from app.settings.config import Settings
from pydantic import ValidationError


class ProductionSettingsInvariant(TestCase):
    def test_production_refuses_insecure_session_cookie(self) -> None:
        with self.assertRaises(ValidationError) as ctx:
            Settings(app_env="production", session_cookie_secure=False)
        self.assertIn("session_cookie_secure", str(ctx.exception))

    def test_production_accepts_secure_session_cookie(self) -> None:
        settings = Settings(app_env="production", session_cookie_secure=True)
        self.assertIs(settings.session_cookie_secure, True)

    def test_development_keeps_plain_http_default(self) -> None:
        settings = Settings(app_env="development")
        self.assertIs(settings.session_cookie_secure, False)


if __name__ == "__main__":
    unittest.main()
