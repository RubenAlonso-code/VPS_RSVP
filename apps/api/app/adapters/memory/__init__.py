"""In-memory adapters.

Used to exercise the boundary without infrastructure, and to keep the use-case tests honest: a test that
needs a database to prove an authorization rule is a test that will not be run in the situation where the
rule matters most.
"""
