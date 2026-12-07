# -*- coding: utf-8 -*-
"""Startup context shared between bootstrap and UI assembly."""

from dataclasses import dataclass


@dataclass(frozen=True)
class StartupContext:
    """Immutable startup facts prepared before the main window is built."""

    update_checks_enabled: bool
    is_frozen_runtime: bool
