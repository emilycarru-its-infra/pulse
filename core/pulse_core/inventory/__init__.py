"""Inventory providers: where the list of devices, rooms and groups comes from."""

from .base import Device, InventoryProvider
from .ledgine import LedgineProvider
from .snipeit import SnipeItProvider

PROVIDERS = {"snipeit": SnipeItProvider, "ledgine": LedgineProvider}

__all__ = ["Device", "InventoryProvider", "LedgineProvider", "PROVIDERS", "SnipeItProvider"]
