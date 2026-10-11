"""The route boundary: every versioned route resolves its actor through the shared dependencies.

The plan's acceptance criterion — every resource handler requires resolved actor and tenant context —
is enforced here as a test, not left as a promise. The test walks the application's routes and fails
when a `/api/v1` route does not carry the actor dependency, unless it is named in the explicit public
allowlist below. A route added tomorrow without the dependency fails this suite the moment it is
written.

The same test enforces the CSRF half of the boundary: an unsafe method (one that may have side
effects) must take `csrf_protect`, which resolves the actor and then applies the cookie-CSRF policy.
A safe method takes only `require_actor`.

The allowlist is guarded both ways: a public route that disappears from the application also fails,
so the list cannot silently rot.
"""

from __future__ import annotations

import pytest
from app.api.security import csrf_protect, require_actor
from app.main import create_app
from fastapi.routing import APIRoute
from tests.helpers import build_harness

# The only versioned routes allowed to be public. They are the credentials' own endpoints: a caller
# cannot resolve an actor before it has one. Anything else added to /api/v1 must authenticate.
PUBLIC_ROUTES = frozenset(
    {
        ("POST", "/api/v1/auth/register"),
        ("POST", "/api/v1/auth/login"),
    }
)

UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})

# The upload routes (package F1-03) are all actor-scoped and none are public. The generic walk below
# would already fail if any of them dropped the dependency; this set makes the intent explicit and
# fails if a route disappears, the same way the public allowlist is guarded.
UPLOAD_ROUTES = frozenset(
    {
        ("POST", "/api/v1/documents"),
        ("POST", "/api/v1/documents/{document_id}/uploads"),
        ("POST", "/api/v1/uploads/{upload_id}/part-urls"),
        ("POST", "/api/v1/uploads/{upload_id}/complete"),
        ("POST", "/api/v1/uploads/{upload_id}/abort"),
        ("GET", "/api/v1/uploads/{upload_id}"),
    }
)

# The job routes (package F1-04): enqueue and the owner-scoped status read, both actor-resolved, the
# write additionally CSRF-guarded, and neither public.
JOB_ROUTES = frozenset(
    {
        ("POST", "/api/v1/jobs"),
        ("GET", "/api/v1/jobs/{job_id}"),
    }
)

# The progress stream route (package F1-05): a read, actor-resolved like every other job read, and
# never public — subscription authorization happens at connect time, before the first frame.
PROGRESS_ROUTES = frozenset(
    {
        ("GET", "/api/v1/jobs/{job_id}/events"),
    }
)


def _api_routes(app) -> list[APIRoute]:
    """Return every concrete `APIRoute` of the application.

    Handles both router shapes: routes attached directly to the app, and routes reachable only
    through an included router, which newer FastAPI versions keep wrapped.
    """
    routes: list[APIRoute] = []
    for route in app.routes:
        if isinstance(route, APIRoute):
            routes.append(route)
            continue
        router = getattr(route, "original_router", None)
        if router is not None:
            routes.extend(candidate for candidate in router.routes if isinstance(candidate, APIRoute))
    return routes


def _dependency_calls(route: APIRoute) -> set:
    """Return every callable in the route's dependency graph, including the endpoint itself."""
    calls: set = set()

    def walk(dependant) -> None:
        calls.add(dependant.call)
        for sub in dependant.dependencies:
            walk(sub)

    walk(route.dependant)
    return calls


@pytest.fixture(scope="module")
def app():
    return create_app(identity_service=build_harness().service)


def test_every_versioned_route_carries_the_actor_dependency(app) -> None:
    """The acceptance criterion, machine-enforced."""
    seen = set()
    for route in _api_routes(app):
        if not route.path.startswith("/api/v1/"):
            continue
        calls = _dependency_calls(route)
        for method in sorted(route.methods):
            if method == "HEAD":
                continue
            seen.add((method, route.path))
            if (method, route.path) in PUBLIC_ROUTES:
                continue
            assert require_actor in calls, (
                f"{method} {route.path} does not resolve its actor through the shared dependency. "
                "A handler that authenticates by its own rules is exactly the leak the boundary "
                "exists to prevent."
            )
            if method in UNSAFE_METHODS:
                assert csrf_protect in calls, (
                    f"{method} {route.path} may change state but does not carry the CSRF guard. "
                    "Cookie-authenticated writes without CSRF are cross-site forgeries waiting to "
                    "happen."
                )
    assert seen, "no versioned routes were found — the boundary test protected nothing"


def test_the_public_allowlist_matches_the_application(app) -> None:
    """A public route removed from the application must be removed from the allowlist too."""
    for method, path in PUBLIC_ROUTES:
        matches = [route for route in _api_routes(app) if route.path == path and method in route.methods]
        assert matches, f"{method} {path} is in the allowlist but no longer exists in the application"


def test_every_upload_route_exists_authenticated_and_non_public(app) -> None:
    """The upload routes are all present, all actor-resolved, and none are public."""
    seen = {
        (method, route.path)
        for route in _api_routes(app)
        if route.path.startswith(("/api/v1/documents", "/api/v1/uploads"))
        for method in route.methods
        if method != "HEAD"
    }
    assert seen >= UPLOAD_ROUTES, f"an upload route is missing from the application: {UPLOAD_ROUTES - seen}"
    assert not UPLOAD_ROUTES & PUBLIC_ROUTES, "an upload route must never be public"


def test_every_job_route_exists_authenticated_and_non_public(app) -> None:
    """The job routes are all present, all actor-resolved, and none are public."""
    seen = {
        (method, route.path)
        for route in _api_routes(app)
        if route.path.startswith("/api/v1/jobs")
        for method in route.methods
        if method != "HEAD"
    }
    assert seen >= JOB_ROUTES | PROGRESS_ROUTES, (
        f"a job route is missing from the application: {(JOB_ROUTES | PROGRESS_ROUTES) - seen}"
    )
    assert not (JOB_ROUTES | PROGRESS_ROUTES) & PUBLIC_ROUTES, "a job route must never be public"


def test_healthz_is_outside_the_boundary(app) -> None:
    """The liveness probe is operational, not a product resource, and stays unauthenticated."""
    healthz = [route for route in _api_routes(app) if route.path == "/api/healthz"]
    assert healthz, "the health endpoint is missing"
    assert require_actor not in _dependency_calls(healthz[0])


def test_csrf_guard_reaches_the_actor_dependency(app) -> None:
    """`csrf_protect` resolves the actor itself, so a route taking only it is still authenticated."""
    for route in _api_routes(app):
        if route.path == "/api/v1/auth/logout":
            assert require_actor in _dependency_calls(route)
            break
    else:
        pytest.fail("the logout route is missing")
