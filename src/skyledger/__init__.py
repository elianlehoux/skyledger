"""skyledger: official civil aviation open data, unified (starting with Latin America)."""

__version__ = "0.1.0"

# ``__version__`` must be defined before these imports: skyledger.config reads it.
from skyledger.api import (
    airport_traffic,
    configure,
    connect,
    connections,
    new_routes,
    query,
    routes,
    update,
)
from skyledger.query import Database, QueryError

__all__ = [
    "Database",
    "QueryError",
    "__version__",
    "airport_traffic",
    "configure",
    "connect",
    "connections",
    "new_routes",
    "query",
    "routes",
    "update",
]
