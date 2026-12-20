"""
See COPYRIGHT.md for copyright information.
"""

from typing import Optional

from arelle.ModelValue import QName, qname
from arelle.oim.Load import OIMException
from ordered_set import OrderedSet
from .XbrlTypes import XbrlModuleAlias, SQNameKeyType, QNameKeyType, NonemptySet, OptionalList
from .XbrlObject import XbrlModelObject, XbrlReferencableModelObject

class XbrlUnit(XbrlReferencableModelObject):
    """ Unit Object
        Reference: tavi-01#unit-object"""
    module: XbrlModuleAlias
    name: SQNameKeyType # (required) The unitQName that identifies the unit so it can be referenced by other objects.
    quantity: QName # (required) The quantity type object that the unit measures.
    compositeUnitRepresentation: Optional[NonemptySet[str]] # (required, may be empty) Composite units equivalent to this unit. tavi-01 describes allowed units entries; tavi-schema.json and the utr registry module use unit string representations, which is the form read here.

class XbrlAllowedUnitsEntry(XbrlModelObject):
    """ Allowed Units Entry
        A numerator and a denominator multiset of unit components: the expanded name of a unit
        object, or of a domain network whose domainClass is xbrl:unitDomain (offering each unit
        that is the target of one of its relationships).
        Reference: tavi-01#quantity-type-object"""
    numeratorComponents: OptionalList[QName] # (required, may be empty) components whose units are multiplied together
    denominatorComponents: OptionalList[QName] # (required, may be empty) components whose units divide them

class XbrlQuantityType(XbrlReferencableModelObject):
    """ Quantity Type Object
        A base quantity declares none of base, numeratorQuantities and denominatorQuantities; a
        composed quantity declares a composition and no base; a restricted quantity declares a base.
        Reference: tavi-01#quantity-type-object"""
    module: XbrlModuleAlias
    name: QNameKeyType # (required) The expanded name that identifies the quantity type.
    base: Optional[QName] # (optional) The quantity this quantity restricts.
    numeratorQuantities: OptionalList[QName] # (required, may be empty) multiset of quantities whose units are multiplied together
    denominatorQuantities: OptionalList[QName] # (required, may be empty) multiset of quantities whose units divide them
    allowedUnits: OptionalList[XbrlAllowedUnitsEntry] # (required, may be empty) the units that may be reported for this quantity

def parseUnitString(uStr, unitObj, reportObj, txmyMdl):
    _mul, _sep, _div = uStr.partition('/')
    if _mul.startswith('('):
        _mul = _mul[1:-1]
    _muls = [u for u in _mul.split('*') if u]
    if _div.startswith('('):
        _div = _div[1:-1]
    _divs = [u for u in _div.split('*') if u]
    if _muls != sorted(_muls) or _divs != sorted(_divs):
        txmyMdl.error("oimce:invalidUnitStringRepresentation",
              _("Unit string representation measures are not in alphabetical order, %(unit)s, %(objectName)s id %(name)s"),
              xbrlObject=unitObj, name=unitObj.name,  objectName=type(unitObj).__name__, unit=uStr)
    try:
        mulQns = tuple(qname(u, reportObj._prefixNamespaces, prefixException=OIMException("oimce:unboundPrefix",
                                                                  _("Unit prefix is not declared: %(unit)s, %(objectName)s id %(name)s"),
                                                                  unit=u, name=unitObj.name, objectName=type(unitObj).__name__))
                       for u in _muls)
        divQns = tuple(qname(u, reportObj._prefixNamespaces, prefixException=OIMException("oimce:unboundPrefix",
                                                                  _("Unit prefix is not declared: %(unit)s, %(objectName)s id %(name)s"),
                                                                  unit=u, name=unitObj.name, objectName=type(unitObj).__name__))
                       for u in _divs)
        return (mulQns,divQns)
    except OIMException as ex:
        txmyMdl.error(ex.code, ex.message, xbrlObject=unitObj, **ex.msgArgs)
    return ((),())
