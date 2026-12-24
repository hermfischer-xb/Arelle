"""
See COPYRIGHT.md for copyright information.
"""

from typing import TYPE_CHECKING, Optional, Union
from collections import OrderedDict

from arelle.ModelValue import qname, QName, AnyURI
from ordered_set import OrderedSet
from .ModelValueMore import SQName
from .XbrlImportTaxonomy import XbrlImportTaxonomy, XbrlFinalTaxonomy
from .XbrlProperty import XbrlProperty
from .XbrlHeading import XbrlHeading
from .XbrlConcept import XbrlCollectionType, XbrlConcept, XbrlDataType
from .XbrlConst import xbrl
from .XbrlCube import XbrlCube, XbrlCubeType, XbrlCubeDimension, XbrlPeriodConstraint, XbrlDateResolution
from .XbrlDimension import XbrlDimension, XbrlDomainNetwork, XbrlDomainClass, XbrlMember
from .XbrlEntity import XbrlEntity
from .XbrlGroup import XbrlGroup
from .XbrlLabel import XbrlLabel, XbrlLabelType
from .XbrlNetwork import XbrlNetwork, XbrlRelationship, XbrlRelationshipType
from .XbrlProperty import XbrlProperty, XbrlPropertyType
from .XbrlReference import XbrlReference, XbrlReferenceType
from .XbrlFact import XbrlFact, XbrlFactLocatorType, XbrlValueSource, XbrlSourceLocator, XbrlFootnote, XbrlJSONTemplateMap, XbrlTableTemplate, XbrlFactSource, XbrlFactMap, XbrlXMLTemplateMap
from .XbrlModel import XbrlCompiledModel
from .XbrlTransform import XbrlTransform
from .XbrlUnit import XbrlUnit, XbrlQuantityType
from .XbrlPeriod import XbrlPeriod
from .XbrlTypes import XbrlModuleAlias, QNameKeyType, NonemptySet
from .XbrlObject import XbrlModelObject, XbrlReferencableModelObject
from .XbrlLayout import XbrlLayout, XbrlDataTable, XbrlAxis, XbrlAxisHeader

class XbrlModuleType(XbrlReferencableModelObject):
    """ Module Type Object
        Reference: tavi-01#moduletype-object
    """
    module: XbrlModuleAlias
    name: QNameKeyType # (required) The name is a QName that uniquely identifies the module type object.
    allowedObjects: set[QName] # (required, may be empty) Object class names a module of this type may define; descendants of an allowed class are allowed too. Empty means any object type.
    requiredProperties: set[QName] # (required, may be empty) Property types that MUST be model-defined properties of the XBRL model object of a module of this type.
    optionalProperties: set[QName] # (required, may be empty) Property types that MAY be model-defined properties of the XBRL model object, in addition to requiredProperties.
    additionalPropertiesAllowed: Optional[bool] # (optional, default true) If false, the XBRL model object may have only properties in requiredProperties or optionalProperties.

class XbrlNamespacePrefix(XbrlReferencableModelObject):
    """ Namespace Prefix Object
        Reference: oim-taxonomy#namespaceprefix-object
    """
    module: XbrlModuleAlias
    namespace: AnyURI # (required) The namespace URI for which preferred prefixes are being declared.
    preferredPrefixes: OrderedSet[str] # (required) An ordered set of preferred prefix strings for the namespace. Each value MUST be a valid xs:NCName. The first item is the most preferred prefix. Values MUST be unique within the set.

class XbrlDomainItemNamespace(XbrlReferencableModelObject):
    """ Domain item namespace object (tavi-01): every name in its namespace resolves to an
        implied domain item of its objectType and domainClass.
    """
    module: XbrlModuleAlias
    name: QNameKeyType # (required) The name of the implied object definition. This is a QName that identifies the implied object namespace. The local name of the QName is not used for resolution; only the namespace URI is relevant.
    namespace: AnyURI # (required) This is the namespace URI that defines the implied object namespace. Any QName with this namespace is considered to resolve to an implied object of the type defined by this implied object definition.
    domainClass: QName # (required) The domain class that the implied object belongs to. This is a QName that identifies the domain class within the XBRL model.
    objectType: QName # (required) The object type that the implied object represents. This is a QName that identifies the object type within the XBRL model.
    localNameConstraint: Optional[QName] # (optional) A reference to a datatype object that defines constraints on the local-name of the implied object.

class XbrlModule(XbrlModelObject):
    """ XBRL Module Object
        Reference: oim-taxonomy#taxonomy-object
    """
    compiledModel: XbrlCompiledModel
    name: QNameKeyType # (required) The name is a QName that uniquely identifies the taxonomy object.
    frameworkName: Optional[str] # (optional) The framework name of the taxonomy such as "US-GAAP" that indicates the taxonomy broad taxonomy family. The framework name stays consistent between regular taxonomy releases of the same taxonomy domain.
    version: Optional[str] # (optional) Used to identify the version of the taxonomy such as the year of release.
    modelForm: Optional[str] # (optional) Indicates if the model is a compiled or is modularized. If no value is provided the model defaults to module. Possible values are compiled, module
    moduleType: Optional[QName] # (required in the model; an omitted moduleType is xbrl:module) The module type object this module meets.
    duplicateFactsInModel: Optional[str] # (optional) The duplicate facts permitted: none, complete, consistent or all (default all). The default for duplicateFactsInCube (tavi-01 XBRL model object).
    roundingMode: Optional[str] # (optional) How the facts of this model were obtained from the values they represent, `roundToNearest` or `truncation`. A fact value's own roundingMode takes precedence; where neither is present `roundToNearest` applies.
    concepts: Optional[NonemptySet[XbrlConcept]] # ordered set of concept objects.
    collectionTypes: Optional[NonemptySet[XbrlCollectionType]] # ordered set of collectionType objects.
    cubes: Optional[NonemptySet[XbrlCube]] # ordered set of cube objects.
    cubeTypes: Optional[NonemptySet[XbrlCubeType]] # ordered set of cubeType objects.
    dataTypes: Optional[NonemptySet[XbrlDataType]] # ordered set of dataType objects.
    dimensions: Optional[NonemptySet[XbrlDimension]] # ordered set of dimension objects.
    domainNetworks: Optional[NonemptySet[XbrlDomainNetwork]] # (optional) ordered set of domain network objects.
    domainClasses: Optional[NonemptySet[XbrlDomainClass]] # (optional) ordered set of domain root objects.
    entities: Optional[NonemptySet[XbrlEntity]] # (optional) ordered set of entity objects.
    facts: Optional[NonemptySet[XbrlFact]] #  (optional) ordered set of fact objects.
    factMaps: Optional[NonemptySet[XbrlFactMap]] # (optional) ordered set of factMap objects.
    factSources: Optional[NonemptySet[XbrlFactSource]] # (optional) ordered set of factSource objects.
    factLocatorTypes: Optional[NonemptySet[XbrlFactLocatorType]] # (optional) ordered set of factLocatorType objects.
    footnotes: Optional[NonemptySet[XbrlFootnote]] #  (optional) ordered set of footnote objects.
    tableTemplates: Optional[NonemptySet[XbrlTableTemplate]] # (optional) ordered set of tableTemplate objects.
    groups: Optional[NonemptySet[XbrlGroup]] #  (optional) ordered set of group objects.
    headings: Optional[NonemptySet[XbrlHeading]] # ordered set of heading objects.
    jsonTemplateMaps: Optional[NonemptySet[XbrlJSONTemplateMap]] # (optional) ordered set of JSON template map objects that define mappings from taxonomy objects to JSON templates for rendering in user interfaces or forms.
    labels: Optional[NonemptySet[XbrlLabel]] # (optional) ordered set of label objects.
    layouts: Optional[NonemptySet[XbrlLayout]] # (optional) A layout object that defines the layout of a data structure that conforms with a XBRL model. The layout object is used to define how facts in a model or are rendered in a form or user interface.
    members: Optional[NonemptySet[XbrlMember]] #  (optional) ordered set of member objects.
    moduleTypes: Optional[NonemptySet[XbrlModuleType]] # (optional) ordered set of module type objects.
    networks: Optional[NonemptySet[XbrlNetwork]] # (optional) ordered set of network objects.
    periods: Optional[NonemptySet[XbrlPeriod]] # (optional) ordered set of period objects.
    propertyTypes: Optional[NonemptySet[XbrlPropertyType]] # (optional) ordered set of propertyType objects.
    quantityTypes: Optional[NonemptySet[XbrlQuantityType]] # (optional) ordered set of quantity type objects.
    references: Optional[NonemptySet[XbrlReference]] # (optional) ordered set of reference objects.
    labelTypes: Optional[NonemptySet[XbrlLabelType]] # (optional)  ordered set of labelType objects.
    referenceTypes: Optional[NonemptySet[XbrlReferenceType]] # (optional) ordered set of referenceType objects.
    relationshipTypes: Optional[NonemptySet[XbrlRelationshipType]] # (optional) ordered set of relationshipType objects.
    transforms: Optional[NonemptySet[XbrlTransform]] # (optional) an ordered set of transform objects.
    units: Optional[NonemptySet[XbrlUnit]] # ordered set of unit objects.
    xmlTemplateMaps: Optional[NonemptySet[XbrlXMLTemplateMap]] # (optional) ordered set of XML template map objects that define mappings from taxonomy objects to XML templates for rendering in user interfaces or forms.
    importedTaxonomies: Optional[NonemptySet[XbrlImportTaxonomy]] # ordered set of importTaxonomy objects that can comprise QName of the taxonomy to be imported, an object type or a taxonomy object referenced by its QName.
    referenceModel: Optional[QName] # (optional) A QName that references a XBRL model object. The referenceModel property is only used with a resource bundle module (documentType https://xbrl.org/2026/resourceBundle).
    finalTaxonomy: Optional[XbrlFinalTaxonomy] # (optional) A final taxonomy object that indicates those components of the taxonomy that are final and cannot be amended or added by an importing taxonomy.
    namespacePrefixes: Optional[NonemptySet[XbrlNamespacePrefix]] # (optional) ordered set of namespace prefix objects that define preferred prefixes for namespaces used within the taxonomy.
    domainItemNamespaces: Optional[NonemptySet[XbrlDomainItemNamespace]] # (optional) A set of implied Objects that defines objects that are implied by the model but not explicitly defined.
    JSONTemplateMaps: Optional[NonemptySet[XbrlJSONTemplateMap]]
    XMLTemplateMaps: Optional[NonemptySet[XbrlXMLTemplateMap]]
    properties: Optional[NonemptySet[XbrlProperty]] # ordered set of property objects used to specify additional properties associated with the taxonomy. Only immutable properties as defined in the propertyType object can be added to a taxonom

""" Referencable Object Types
    These are the object types that can be referenced by other objects in the taxonomy or report."""
referencableObjectTypes = {
        qname(xbrl, "xbrl:XBRLModelObject"): XbrlModule,
        qname(xbrl, "xbrl:conceptObject"): XbrlConcept,
        qname(xbrl, "xbrl:collectionTypeObject"): XbrlCollectionType,
        qname(xbrl, "xbrl:headingObject"): XbrlHeading,
        qname(xbrl, "xbrl:cubeObject"): XbrlCube,
        qname(xbrl, "xbrl:dimensionObject"): XbrlDimension,
        qname(xbrl, "xbrl:domainNetworkObject"): XbrlDomainNetwork,
        qname(xbrl, "xbrl:domainClassObject"): XbrlDomainClass,
        qname(xbrl, "xbrl:entityObject"): XbrlEntity,
        qname(xbrl, "xbrl:factObject"): XbrlFact,
        qname(xbrl, "xbrl:factMapObject"): XbrlFactMap,
        qname(xbrl, "xbrl:factLocatorTypeObject"): XbrlFactLocatorType,
        qname(xbrl, "xbrl:factSourceObject"): XbrlFactSource,
        qname(xbrl, "xbrl:finalTaxonomyObject"): XbrlFinalTaxonomy,
        qname(xbrl, "xbrl:footnoteObject"): XbrlFootnote,
        qname(xbrl, "xbrl:groupObject"): XbrlGroup,
        qname(xbrl, "xbrl:jsonTemplateMapObject"): XbrlJSONTemplateMap,
        qname(xbrl, "xbrl:networkObject"): XbrlNetwork,
        qname(xbrl, "xbrl:relationshipTypeObject"): XbrlRelationshipType,
        qname(xbrl, "xbrl:memberObject"): XbrlMember,
        qname(xbrl, "xbrl:referenceObject"): XbrlReference,
        qname(xbrl, "xbrl:unitObject"): XbrlUnit,
        qname(xbrl, "xbrl:quantityTypeObject"): XbrlQuantityType,
        qname(xbrl, "xbrl:periodObject"): XbrlPeriod,
        qname(xbrl, "xbrl:dataTypeObject"): XbrlDataType,
        qname(xbrl, "xbrl:propertyTypeObject"): XbrlPropertyType,
        qname(xbrl, "xbrl:labelTypeObject"): XbrlLabelType,
        qname(xbrl, "xbrl:referenceTypeObject"): XbrlReferenceType,
        qname(xbrl, "xbrl:cubeTypeObject"): XbrlCubeType,
        qname(xbrl, "xbrl:moduleTypeObject"): XbrlModuleType,
        qname(xbrl, "xbrl:transformObject"): XbrlTransform,
        qname(xbrl, "xbrl:layoutObject"): XbrlLayout,
        qname(xbrl, "xbrl:tableTemplateObject"): XbrlTableTemplate,
        qname(xbrl, "xbrl:dataTableObject"): XbrlDataTable,
        qname(xbrl, "xbrl:XMLTemplateMapObject"): XbrlXMLTemplateMap,
    }
nonReferencableObjectTypes = {
        qname(xbrl, "xbrl:importTaxonomyObject"): XbrlImportTaxonomy,
        qname(xbrl, "xbrl:cubeDimensionObject"): XbrlCubeDimension,
        qname(xbrl, "xbrl:valueSourceObject"): XbrlValueSource,
        qname(xbrl, "xbrl:sourceLocatorObject"): XbrlSourceLocator,
        qname(xbrl, "xbrl:domainItemNamespaceObject"): XbrlDomainItemNamespace,
        qname(xbrl, "xbrl:namespacePrefixObject"): XbrlNamespacePrefix,
        qname(xbrl, "xbrl:periodConstraintObject"): XbrlPeriodConstraint,
        qname(xbrl, "xbrl:dateResolutionObject"): XbrlDateResolution,
        qname(xbrl, "xbrl:relationshipObject"): XbrlRelationship,
        qname(xbrl, "xbrl:labelObject"): XbrlLabel,
        qname(xbrl, "xbrl:propertyObject"): XbrlProperty,
        qname(xbrl, "xbrl:axisObject"): XbrlAxis,
        qname(xbrl, "xbrl:axisHeaderObject"): XbrlAxisHeader,
    }
xbrlObjectTypes = referencableObjectTypes | nonReferencableObjectTypes
xbrlObjectQNames = dict((v,k) for k,v in xbrlObjectTypes.items())

# tavi-01: a domain network object is a specialisation of the network object, so it is included
# wherever xbrl:networkObject is named (importObjectTypes, finalObjectTypes, allowedObjects);
# xbrl:domainNetworkObject identifies domain networks only.
_specialisedObjectClasses = {XbrlDomainNetwork: (qname(xbrl, "xbrl:networkObject"),)}

def objectClassQNamesOf(objType) -> tuple:
    """The object class names identifying objects of this Python type: its own and those it specialises."""
    own = xbrlObjectQNames.get(objType)
    if own is None:
        return ()
    return (own,) + _specialisedObjectClasses.get(objType, ())

def isOfObjectClass(objType, objectClassQNames) -> bool:
    """Whether objects of this Python type are identified by any of the object class names given."""
    return any(qn in objectClassQNames for qn in objectClassQNamesOf(objType))
# The xbrlfs:factSource registry module at the tavi-spec pin names the Part 03 value source and source
# locator objects xbrl:factValueSourceObject and xbrl:factValueAnchorObject (in allowedObjects of its
# locator property types), where Part 03 names them xbrl:valueSourceObject and xbrl:sourceLocatorObject.
# Accept the registry's names as aliases until the two agree; xbrlObjectQNames keeps the Part 03 names.
xbrlObjectTypes[qname(xbrl, "xbrl:factValueSourceObject")] = XbrlValueSource
xbrlObjectTypes[qname(xbrl, "xbrl:factValueAnchorObject")] = XbrlSourceLocator