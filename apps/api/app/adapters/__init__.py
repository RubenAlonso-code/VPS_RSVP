"""Adapters.

Implementations of the ports. They depend inward on the domain and application layers; nothing inward
depends on them. The domain boundary check forbids these imports inside `app/domain/`, and these modules
are where such dependencies are allowed to live.
"""
