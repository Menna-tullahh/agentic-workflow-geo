"""State memory subsystem.

This package provides a small, general-purpose *state memory* abstraction used to
persist conversational state ("drafts", wizards, pending confirmations, etc.)
across requests.

Design goals:
- Storage-agnostic (in-memory today; DB-backed later).
- General (supports multiple scenarios, not only workplan).
- Deterministic merge semantics (deep merge for nested dicts).
"""
