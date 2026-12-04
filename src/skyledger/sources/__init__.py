"""Country connectors. To add a country, write ``sources/<cc>_<agency>.py`` with a
:class:`~skyledger.sources.base.Source` subclass and add it to :data:`REGISTRY`."""

from __future__ import annotations

from skyledger.sources.ar_anac import ArgentinaANAC
from skyledger.sources.base import Source
from skyledger.sources.br_anac import BrazilANAC
from skyledger.sources.cl_jac import ChileJAC
from skyledger.sources.co_aerocivil import ColombiaAerocivil
from skyledger.sources.eu_eurostat import COVERED_ISO as EU_COVERED_ISO
from skyledger.sources.eu_eurostat import EurostatRoutes
from skyledger.sources.us_bts import UnitedStatesBTS

REGISTRY: dict[str, type[Source]] = {
    BrazilANAC.country: BrazilANAC,
    ArgentinaANAC.country: ArgentinaANAC,
    ChileJAC.country: ChileJAC,
    ColombiaAerocivil.country: ColombiaAerocivil,
    EurostatRoutes.country: EurostatRoutes,
    UnitedStatesBTS.country: UnitedStatesBTS,
}


def source_for_country(iso: str | None) -> str | None:
    """The source that reports airports of country ``iso`` (ISO 3166), if one does."""
    if iso in REGISTRY:
        return iso
    if iso in EU_COVERED_ISO:
        return EurostatRoutes.country
    return None


__all__ = ["REGISTRY", "Source", "source_for_country"]
