"""Storage primitives (Sol plan 2026-12-21, Neon scripts adapted).

Phase 0-1: SQLite job queue with fenced leases, per-provider gate,
last-good vendor cache. Phase 2: stable security registry, common
envelopes, atomic releases. Stdlib only, matching the engine.
"""
from .db import connect, migrate
from .envelopes import coverage, make_envelope, validate_envelope
from .jobs import JobStore, StaleLease
from .provider_gate import ProviderGate, Cooldown, GateBusy
from .releases import ReleaseStore, ReleaseValidationError
from .securities import AmbiguousIdentity, SecurityRegistry
from .vendor_cache import VendorCache

__all__ = ["connect", "migrate", "JobStore", "StaleLease",
           "ProviderGate", "Cooldown", "GateBusy", "VendorCache",
           "SecurityRegistry", "AmbiguousIdentity",
           "ReleaseStore", "ReleaseValidationError",
           "make_envelope", "validate_envelope", "coverage"]
