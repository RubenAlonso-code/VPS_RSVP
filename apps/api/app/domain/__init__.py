"""Domain layer.

Entities, value objects, domain errors, and the authorization policy. Nothing here imports a framework,
a database driver, a queue, or a provider SDK: the F0-01 boundary check enforces that, and from this
package onward there is real code for it to protect.

Time is passed in, never read here. Every `datetime` the domain receives must be timezone-aware UTC;
a naive datetime is a bug in the caller, not something to guess about.
"""
