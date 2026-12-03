"""aerolatam: unified Latin American civil aviation open data."""

__version__ = "0.1.0.dev0"

# ``__version__`` must be defined before these imports: aerolatam.config reads it.
from aerolatam.api import (
    airport_traffic,
    configure,
    connect,
    new_routes,
    query,
    routes,
    update,
)
from aerolatam.query import Database, QueryError

__all__ = [
    "Database",
    "QueryError",
    "__version__",
    "airport_traffic",
    "configure",
    "connect",
    "new_routes",
    "query",
    "routes",
    "update",
]
