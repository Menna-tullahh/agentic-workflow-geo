from __future__ import annotations

from typing import Any, Mapping


def deep_merge(base: Any, incoming: Any) -> Any:
    """Recursively merge *incoming* into *base*.

    Rules:
    - If both values are dict-like: merge keys recursively.
    - Otherwise: incoming overwrites base.

    This is intentionally conservative: lists are overwritten (not concatenated)
    because concatenation tends to create hard-to-debug duplication.
    """
    if isinstance(base, Mapping) and isinstance(incoming, Mapping):
        out = dict(base)
        for k, v in incoming.items():
            if k in out:
                out[k] = deep_merge(out[k], v)
            else:
                out[k] = v
        return out
    return incoming
