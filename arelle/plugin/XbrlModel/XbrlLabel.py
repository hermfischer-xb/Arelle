"""
See COPYRIGHT.md for copyright information.
"""

from typing import Optional

from arelle.ModelValue import qname, QName, AnyURI
from ordered_set import OrderedSet
from .XbrlConst import xbrl
from .ModelValueMore import SQName
from .XbrlProperty import XbrlProperty
from .XbrlTypes import XbrlModuleAlias, QNameKeyType
from .XbrlObject import XbrlModelObject, XbrlReferencableModelObject, XbrlTaxonomyTagObject

class XbrlLabel(XbrlTaxonomyTagObject):
    """ Label Object
        Reference: tavi-01#label-object
    """
    module: XbrlModuleAlias
    forObject: QName # (required) Defines a QName that the label is associated with.
    labelType: QName # (required) A QName representing the label type of the label. This can be a taxonomy defined label type or a standard XBRL label type defined in specification.
    language: str # (required) Defines the language of the label using a valid BCP 47 [BCP47] language code.
    value: str # (required) The text of the label.
    formatType: Optional[str] # (required, default text) How the value is interpreted: text or markdown (tavi-01 §Label format types). Absent means text.

    @property
    def _type(self):
        return self.labelType

class XbrlLabelType(XbrlReferencableModelObject):
    """ Label Type Object
        Reference: tavi-01#labeltype-object
    """
    module: XbrlModuleAlias
    name: QNameKeyType # (required) The name is a QName that uniquely identifies the label type object.
    uri: Optional[AnyURI] # (optional) A uri used to identify the label type of label objects for backward compatability with XBRL 2.1 taxonomies.
    contentConstraints: Optional[dict] # (optional) The content constraints object: maxLength, minLength (xs:integer), pattern (xs:string regex) and allowedFormatTypes (non-empty set of text/markdown; absent means both). Modeled as a plain object (no OIM object-type QName), so kept as a dict.
    allowedObjects: Optional[OrderedSet[QName]] # (required) The object class names whose objects labels of this type can be applied to; xbrl:objectClass allows labels on object class names. Absent or empty allows any referenceable object type.

preferredLabel = qname(xbrl, "xbrl:preferredLabel")
