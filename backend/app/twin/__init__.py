"""Digital operations twin and infrastructure simulation lab.

Everything in this package is read-only against production state: simulations run on an
in-memory sandbox copy of the twin and never call execution adapters or write telemetry,
alerts or incidents.
"""
