"""Источники снимков товаров (офлайн demo, файлы JSON/XLSX, WB, Ozon)."""

from .base import SnapshotSource
from .composite import CompositeSource
from .demo import DemoSource
from .errors import PermanentSourceError, SourceError, TransientSourceError
from .file_source import FileSnapshotSource, load_snapshots_json, load_snapshots_xlsx
from .ozon_client import OzonSource
from .wb_client import WildberriesSource

__all__ = [
    "CompositeSource",
    "DemoSource",
    "FileSnapshotSource",
    "OzonSource",
    "PermanentSourceError",
    "SnapshotSource",
    "SourceError",
    "TransientSourceError",
    "WildberriesSource",
    "load_snapshots_json",
    "load_snapshots_xlsx",
]
