"""Server-side integration with the online asset library.

The browser never talks to the upstream library directly: the key stays in the
backend, content is proxied, and imports are copied into the project so the
editing document can be rendered offline and reproduced later.
"""

from app.asset_library.catalog import AssetCatalog
from app.asset_library.client import AssetLibraryClient
from app.asset_library.importer import AssetImporter

__all__ = ["AssetCatalog", "AssetLibraryClient", "AssetImporter"]