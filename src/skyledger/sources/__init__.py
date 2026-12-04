"""Country connectors. To add a country, write ``sources/<cc>_<agency>.py`` with a
:class:`~skyledger.sources.base.Source` subclass and add it to :data:`REGISTRY`."""

from __future__ import annotations

from skyledger.sources.ar_anac import ArgentinaANAC
from skyledger.sources.base import Source
from skyledger.sources.br_anac import BrazilANAC
from skyledger.sources.cl_jac import ChileJAC
from skyledger.sources.co_aerocivil import ColombiaAerocivil

REGISTRY: dict[str, type[Source]] = {
    BrazilANAC.country: BrazilANAC,
    ArgentinaANAC.country: ArgentinaANAC,
    ChileJAC.country: ChileJAC,
    ColombiaAerocivil.country: ColombiaAerocivil,
}

__all__ = ["REGISTRY", "Source"]
