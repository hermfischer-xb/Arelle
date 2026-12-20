"""
See COPYRIGHT.md for copyright information.
"""

from typing import Optional

from .XbrlProperty import XbrlProperty
from .XbrlTypes import XbrlModuleAlias, QNameKeyType, NonemptySet
from .XbrlObject import XbrlReferencableModelObject

class XbrlPeriod(XbrlReferencableModelObject):
    """ Period Object
        A reporting period as an instant, a duration, or both (a duration and the instant at its
        end). A fact's xbrl:period dimension value equal to the instant or the duration corresponds
        to the period object. Period objects are organised in domain networks whose domainClass has
        an allowedDomainItem of xbrl:periodObject, such as xbrl:periodDomain.
        Reference: tavi-01#period-object"""
    module: XbrlModuleAlias
    name: QNameKeyType # (required) The expanded name that identifies the period object.
    instant: Optional[str] # (optional) The instant the period represents, an xs:dateTime.
    duration: Optional[str] # (optional) The duration the period represents, a non-zero length time interval start/end.
    properties: Optional[NonemptySet[XbrlProperty]] # (required, may be empty) model-defined properties identifying characteristics of the period, such as the fiscal period.
