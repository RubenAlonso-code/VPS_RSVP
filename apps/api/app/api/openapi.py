"""Deterministic OpenAPI generation.

Two properties matter for a reviewed contract:

- **Reproducibility.** The same source must produce the same bytes, so the golden comparison means
  something. Paths, methods, and parameters are therefore emitted in a stable order.
- **Every operation documents the error envelope.** A client generator that cannot see the failure
  shape produces a client that cannot handle failures.
"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi

HTTP_METHODS = ("get", "put", "post", "delete", "options", "head", "patch", "trace")


def _sorted_operation(operation: dict[str, Any]) -> dict[str, Any]:
    """Return an operation with its list-valued members in a stable order."""
    parameters = operation.get("parameters")
    if isinstance(parameters, list):
        operation["parameters"] = sorted(
            parameters,
            key=lambda item: (str(item.get("in", "")), str(item.get("name", ""))),
        )

    responses = operation.get("responses")
    if isinstance(responses, dict):
        operation["responses"] = {key: responses[key] for key in sorted(responses, key=str)}

    if isinstance(operation.get("tags"), list):
        operation["tags"] = sorted(operation["tags"])

    return operation


def build_openapi_schema(app: FastAPI) -> dict[str, Any]:
    """Build the canonical OpenAPI document for an application."""
    if app.openapi_schema:
        return app.openapi_schema

    schema = get_openapi(
        title=app.title,
        version=app.version,
        description=app.description,
        routes=app.routes,
    )

    paths = schema.get("paths", {})
    schema["paths"] = {
        path: {method: _sorted_operation(operation) for method, operation in sorted(item.items())}
        for path, item in sorted(paths.items())
    }

    # Raising a model that no route references would leave a dangling $ref, so the envelope is
    # declared on the application itself (see main.create_app) and only normalised here.
    components = schema.setdefault("components", {})
    schemas = components.get("schemas", {})
    components["schemas"] = {name: schemas[name] for name in sorted(schemas)}

    app.openapi_schema = schema
    return schema
