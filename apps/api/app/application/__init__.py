"""Application layer.

Use cases and the ports they need. Depends on the domain and on nothing outward: no framework, no
driver, no transport. The adapters that satisfy the ports are passed in, so this layer can be exercised
with in-memory implementations and no infrastructure at all.
"""
