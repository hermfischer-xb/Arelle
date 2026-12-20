"""
See COPYRIGHT.md for copyright information.
"""

from typing import Optional

from arelle.ModelValue import AnyURI
from .XbrlProperty import XbrlProperty
from .XbrlTypes import XbrlModuleAlias, QNameKeyType, NonemptySet
from .XbrlObject import XbrlReferencableModelObject

class XbrlGroup(XbrlReferencableModelObject):
    """ Group Object
        Reference: tavi-01#group-object
        Groups are organised, and their contents defined, by the xbrl:groupTree network
        (see XbrlCompiledModel.groupContents / groupTreeRoots).
    """
    module: XbrlModuleAlias
    name: QNameKeyType # (required) The group object QName that identifies the group so it can be referenced by other objects.
    groupURI:Optional[AnyURI] # (optional) The group URI that uniquely identifies the group and id used for backward compatibility with roles.
    properties: Optional[NonemptySet[XbrlProperty]] # (optional) an ordered set of property objects used to specify additional properties associated with the group using the property object. Only immutable properties as defined in the propertyType object can be added to a group.
