"""Core package for the strictly typed aiogram 3.x Telegram bot template.

Responsibility:
    Exposes package version metadata and acts as the root namespace for all
    architectural layers (config, domain, lexicon, infrastructure, application,
    presentation).

Invariants:
    - Zero runtime side effects on import (no I/O, no config loading, no logging setup).

Dependencies:
    Standard library only.

Extension Point:
    Keep package root minimal; add domain-specific modules inside dedicated
    subpackages without importing heavy runtime state here.
"""

from typing import Final

__version__: Final[str] = "1.0.0"
