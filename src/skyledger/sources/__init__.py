"""Country connectors. To add a country, write ``sources/<cc>_<agency>.py`` with a
:class:`~skyledger.sources.base.Source` subclass and add it to :data:`REGISTRY`."""

from __future__ import annotations

from skyledger.sources.ar_anac import ArgentinaANAC
from skyledger.sources.base import Source
from skyledger.sources.br_anac import BrazilANAC

REGISTRY: dict[str, type[Source]] = {
    BrazilANAC.country: BrazilANAC,
    ArgentinaANAC.country: ArgentinaANAC,
}

__all__ = ["REGISTRY", "Source"]
