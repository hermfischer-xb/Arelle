"""
See COPYRIGHT.md for copyright information.
"""

from typing import TYPE_CHECKING, Optional, Union, cast, Any, ClassVar
from collections import OrderedDict, defaultdict # OrderedDict is not same as dict, has additional key order features
import inspect
import sys, traceback
from arelle.ModelValue import QName, AnyURI
from arelle.ModelXbrl import ModelXbrl, create as modelXbrlCreate, XbrlConst
from arelle.oim.Load import EMPTY_DICT
from ordered_set import OrderedSet
from .XbrlCube import XbrlCube
from .XbrlConcept import XbrlConcept, XbrlDataType
from .XbrlDimension import XbrlDomainNetwork
from .XbrlGroup import XbrlGroup
from .XbrlConst import qnXbrlRootSource, qnXbrlGroupTree
from .XbrlNetwork import XbrlNetwork
from .XbrlReference import XbrlReference
from .XbrlFact import XbrlFact, XbrlFootnote
from .XbrlTypes import XbrlModuleAlias, XbrlLayoutAlias, QNameKeyType, XbrlLabelAlias, XbrlPropertyAlias
from .XbrlObject import XbrlObject, XbrlReferencableModelObject, XbrlTaxonomyTagObject, XbrlReportObject

def castToXbrlCompiledModel(modelXbrl, isReport=False):
    if not isinstance(modelXbrl, XbrlCompiledModel) and isinstance(modelXbrl, ModelXbrl):
        modelXbrl.__class__ = XbrlCompiledModel
        modelXbrl.xbrlModels: OrderedDict[QNameKeyType, XbrlModuleAlias] = OrderedDict()
        modelXbrl.dtsObjectIndex = 0
        modelXbrl.xbrlObjects: list[XbrlObject] = []
        modelXbrl.namedObjects: OrderedDict[QNameKeyType, XbrlReferencableModelObject] = OrderedDict() # not visible metadata
        modelXbrl.tagObjects: defaultdict[QName, list[XbrlReferencableModelObject]] = defaultdict(list) # labels and references
        modelXbrl.dateResolutionConceptNames: OrderedSet[QName] = OrderedSet()
        modelXbrl._pendingImportEntries = defaultdict(list)
        modelXbrl._effectiveRelationshipSetCache = {}
        modelXbrl._effectiveReferenceForObjectsCache = {}
        modelXbrl._effectiveCubeExtensionCache = {}
        modelXbrl._referenceObjectsByNameCache = None
        modelXbrl._referenceObjectsByForObjectCache = None
        modelXbrl._impliedObjectNamespaces = None
        modelXbrl._groupTreeCache = None
    return modelXbrl


class XbrlCompiledModel(ModelXbrl): # complete wrapper for ModelXbrl
    """Compiled XBRL model with additional properties and methods for use in XBRL report generation and analysis.
        This class extends the base ModelXbrl class (for Arelle 2.1 XBRL) to include additional properties for
        managing XBRL taxonomies, layouts, and report-specific data such as facts and footnotes.
        It also provides methods for retrieving labels and reference properties, as well as a method for viewing
        taxonomy objects in the user interface. The class is designed to be used in both taxonomy and report contexts,
        with properties that are relevant to each context.
    """
    xbrlModels: OrderedDict[QNameKeyType, XbrlModuleAlias]
    xbrlObjects: list[XbrlObject] # not visible metadata
    # objects only present for XbrlReports
    factspaces: dict[str, XbrlFact] # constant factspaces in taxonomy
    footnotes: dict[str, XbrlFootnote] # constant footnotes in taxonomy

    @classmethod
    def propertyNameTypes(cls):
        for propName, propType in inspect.get_annotations(cls).items():
            if propName in ("taxonomies", "layouts"):
                yield propName, propType

    @classmethod
    def parentNameType(cls):
        return None, None

    def __init__(self, isReport:bool = False, *args: Any, **kwargs: Any) -> None:
        super(XbrlCompiledModel, self).__init__(*args, **kwargs)
        self.dtsObjectIndex = 0
        self.xbrlObjects: list[XbrlObject] = []
        self.namedObjects: OrderedDict[QNameKeyType, XbrlReferencableModelObject] = OrderedDict() # not visible metadata
        self.tagObjects: defaultdict[QName, list[XbrlReferencableModelObject]] = defaultdict(list) # labels and references
        self.dateResolutionConceptNames: OrderedSet[QName] = OrderedSet()
        self._pendingImportEntries: defaultdict[QName, list] = defaultdict(list)
        self._effectiveRelationshipSetCache: dict[int, dict[str, Any]] = {}
        self._effectiveReferenceForObjectsCache: dict[int, OrderedSet[QName]] = {}
        self._effectiveCubeExtensionCache: dict[int, dict[str, OrderedSet[Any]]] = {}
        self._referenceObjectsByNameCache: Optional[defaultdict[QName, list[XbrlReference]]] = None
        self._referenceObjectsByForObjectCache: Optional[defaultdict[QName, list[XbrlReference]]] = None
        self._impliedObjectNamespaces: Optional[dict[str, Any]] = None  # built lazily
        self._groupTreeCache: Optional[dict[str, Any]] = None  # resolved xbrl:groupTree, built lazily


    @property
    def xbrlTaxonomy(self):
        return cast(XbrlTaxonomy, self.modelDocument)

    @property
    def labelTypes(self):
        return set(obj.labelType for l in self.tagObjects.values() for obj in l if hasattr(obj, "labelType"))

    @property
    def referenceTypes(self):
        return set(obj.referenceType for l in self.tagObjects.values() for obj in l if hasattr(obj, "referenceType"))

    def labelValue(self, name: QName, labelType: QName, lang: Optional[str] = None, fallbackToName: bool = True) -> Optional[str]:
        if labelType == XbrlConst.conceptNameLabelRole:
            return str(name)
        if lang is None:
            lang = self.modelXbrl.modelManager.defaultLang
        for tagObj in self.tagObjects.get(name, ()):
            tagLang = getattr(tagObj, "language", lang)
            if (getattr(tagObj, "labelType", None) == labelType and # causes skipping of reference objects
                (not lang or tagLang.startswith(lang) or lang.startswith(tagLang))): # TBD replace with 2.1 language detection
                if hasattr(tagObj, "value"):
                    return tagObj.value
                elif len(getattr(tagObj, "properties", ())) > 0:
                    return tagObj.propertyView
        # give up
        if fallbackToName:
            return str(name)
        return None

    # ── Implied Object Resolution ──────────────────────────────────────
    #
    # An implied object is one whose existence is determined by its namespace
    # URI alone, without an explicit definition in any imported module.
    # For example, LEI entity identifiers (namespace http://standards.iso.org/iso/17442)
    # are valid entity objects identified solely by their namespace.
    #
    # The implied object registry maps namespace URIs to their implied object
    # definitions (domain class, object type). It is built lazily from the
    # domainItemNamespaces property of loaded modules.
    # ──────────────────────────────────────────────────────────────────

    def _buildImpliedObjectRegistry(self):
        if self._impliedObjectNamespaces is not None:
            return
        self._impliedObjectNamespaces = {}
        for module in self.xbrlModels.values():
            for implObj in getattr(module, "domainItemNamespaces", None) or ():
                ns = getattr(implObj, "namespace", None)
                if ns:
                    self._impliedObjectNamespaces[str(ns)] = implObj

    def isImpliedObject(self, qname: QName) -> bool:
        """Return True if the QName's namespace is an implied object namespace."""
        self._buildImpliedObjectRegistry()
        return qname.namespaceURI in self._impliedObjectNamespaces if qname else False

    def impliedObjectDefinition(self, qname: QName):
        """Return the implied object definition for a QName, or None."""
        self._buildImpliedObjectRegistry()
        return self._impliedObjectNamespaces.get(qname.namespaceURI) if qname else None

    def referenceProperties(self, name: QName, referenceType: Optional[QName], lang: Optional[str] = None) -> list[XbrlPropertyAlias]:
        refProperties = defaultdict(list)
        for tagObj in self.effectiveReferenceObjects(name, referenceType=referenceType, lang=lang):
            refProperties[tagObj.referenceType].extend(getattr(tagObj, "properties", []))
        return refProperties

    def _referenceObjectsByName(self):
        if self._referenceObjectsByNameCache is None:
            refsByName = defaultdict(list)
            for obj in self.xbrlObjects:
                if isinstance(obj, XbrlReference) and getattr(obj, "name", None) is not None:
                    refsByName[obj.name].append(obj)
            self._referenceObjectsByNameCache = refsByName
        return self._referenceObjectsByNameCache

    def _effectiveReferenceForObjects(self, refObj, visiting: Optional[set[int]] = None):
        cacheKey = getattr(refObj, "xbrlMdlObjIndex", None)
        if cacheKey is None:
            cacheKey = id(refObj)
        cached = self._effectiveReferenceForObjectsCache.get(cacheKey)
        if cached is not None:
            return cached

        if visiting is None:
            visiting = set()
        if cacheKey in visiting:
            return OrderedSet(getattr(refObj, "forObjects", ()) or ())

        visiting.add(cacheKey)
        forObjects = OrderedSet()
        extends = refObj.extends
        if extends is not None:
            refType = getattr(refObj, "referenceType", None)
            for targetRefObj in self._referenceObjectsByName().get(extends, ()):
                if refType is None or getattr(targetRefObj, "referenceType", None) == refType:
                    forObjects.update(self._effectiveReferenceForObjects(targetRefObj, visiting))

        forObjects.update(getattr(refObj, "forObjects", ()) or ())
        self._effectiveReferenceForObjectsCache[cacheKey] = forObjects
        visiting.discard(cacheKey)
        return forObjects

    def effectiveReferenceForObjects(self, refObj):
        return self._effectiveReferenceForObjects(refObj)

    def _referenceObjectsByForObject(self):
        """Reference objects indexed by each QName in their effective forObjects.

        Built once and cached (cleared by clearEffectiveCaches) so that asking for one object's
        references is a dict lookup. Without it every call scans every object in the model, which
        is quadratic for callers that ask per object -- e.g. a GUI pane of 12,000 concepts, each
        of whose propertyView reports its references.
        """
        if self._referenceObjectsByForObjectCache is None:
            refsByForObject = defaultdict(list)
            for obj in self.xbrlObjects: # in model order, so each entry stays in document order
                if isinstance(obj, XbrlReference) and getattr(obj, "referenceType", None) is not None:
                    for forObject in self._effectiveReferenceForObjects(obj):
                        refsByForObject[forObject].append(obj)
            self._referenceObjectsByForObjectCache = refsByForObject
        return self._referenceObjectsByForObjectCache

    def effectiveReferenceObjects(self, name: QName, referenceType: Optional[QName] = None, lang: Optional[str] = None):
        if lang is None:
            lang = self.modelXbrl.modelManager.defaultLang
        for obj in self._referenceObjectsByForObject().get(name, ()):
            tagLang = getattr(obj, "language", None) or lang
            if ((not referenceType or referenceType == obj.referenceType) and
                (not lang or tagLang.startswith(lang) or lang.startswith(tagLang))):
                yield obj

    def clearEffectiveCaches(self):
        """Clear lazily recomputed caches derived from loaded taxonomy objects.

        GUI sessions may add labels, references, or extension objects to an
        already loaded compiled model. Clearing these caches allows effective
        products to be recomputed on demand against the updated model state.
        """
        self._effectiveRelationshipSetCache.clear()
        self._effectiveReferenceForObjectsCache.clear()
        self._effectiveCubeExtensionCache.clear()
        self._referenceObjectsByNameCache = None
        self._referenceObjectsByForObjectCache = None
        self._groupTreeCache = None
        # the cube-concept candidate index (ValidateCubes) derives from allowedMembers, which
        # depend on effective relationships -- rebuild it if those change
        self._cubeConceptCandidateIndexCache = None
        # exclude cubes added by unnamed extension cubes, and the date resolution / facts-by-concept
        # indexes used by period constraint membership (ValidateCubes)
        self._extensionExcludeCubesCache = None
        self._dateResolutionCache = None
        self._factsByConceptCache = None
        # likewise the unusable-member index (XbrlCube.isUnusableMember) is derived from the
        # xbrl:usable properties on effective domain-network relationships
        self._unusableMembersCache = None
        for obj in self.namedObjects.values():
            if isinstance(obj, (XbrlDomainNetwork, XbrlNetwork)):
                for attrName in ("_relationshipsFrom", "_relationshipsTo", "_roots"):
                    if hasattr(obj, attrName):
                        delattr(obj, attrName)
        for obj in self.xbrlObjects:
            if hasattr(obj, "_allowedMembers"):
                delattr(obj, "_allowedMembers")

    def clearDerivedCaches(self):
        """Alias for future cache invalidation expansion beyond relationships."""
        self.clearEffectiveCaches()

    # ── Extends Mechanism ──────────────────────────────────────────────
    #
    # Several taxonomy object types support an ``extends`` property that
    # allows one object to contribute relationships, properties, or set
    # members to another (the "base" object).  During compilation the
    # extending object's contributions are merged into the base, yielding
    # a single "effective" result that includes everything from both.
    #
    # Object types that support extends:
    #   XbrlNetwork / XbrlDomainNetwork  – merges relationships (roots are xbrl:rootSource relationships)
    #   XbrlCube                         – merges cubeNetworks, excludeCubes,
    #                                      requiredCubes, properties
    #   XbrlReference                    – merges forObjects
    #   XbrlFact                         – merges value, properties
    #   XbrlMember                       – merges properties
    #   XbrlTableTemplate               – merges columns
    #
    # Resolution is recursive (an extending object may itself be extended)
    # with cycle detection via a ``visiting`` set.  Results are cached per
    # object in ``_effectiveRelationshipSetCache`` (networks/domains) and
    # ``_effectiveCubeExtensionCache`` (cubes).  Both caches are cleared by
    # ``clearEffectiveCaches()`` when the model is mutated.
    #
    # Validation code should use the ``effective*`` accessors below rather
    # than reading an object's own properties directly, so that extensions
    # are transparently included.
    # ──────────────────────────────────────────────────────────────────

    def _effectiveRelationshipSet(self, obj, visiting: Optional[set[int]] = None):
        """Build the effective (merged) relationship set for a network or domain,
        resolving the ``extends`` chain recursively.

        All relationships (including xbrl:rootSource relationships that define roots)
        from the base and all extensions are merged into a single set, sorted by the
        ``order`` property.  Roots are the targets of xbrl:rootSource relationships in
        the merged set; if none exist, roots are inferred as sources with no parent.
        Duplicate roots and duplicate relationships are tracked for validation.
        """
        cacheKey = getattr(obj, "xbrlMdlObjIndex", None)
        if cacheKey is None:
            cacheKey = id(obj)
        cached = self._effectiveRelationshipSetCache.get(cacheKey)
        if cached is not None:
            return cached

        if visiting is None:
            visiting = set()
        if cacheKey in visiting:
            return {
                "relationships": OrderedSet(getattr(obj, "relationships", ()) or ()),
                "relationshipsFrom": defaultdict(list),
                "relationshipsTo": defaultdict(list),
                "roots": OrderedSet(),
                "duplicateRoots": OrderedSet(),
                "duplicateRelationships": [],
            }

        visiting.add(cacheKey)

        relList = []    # [relObj]
        extends = getattr(obj, "extends", None)
        if extends is not None:
            targetObj = self.namedObjects.get(extends)
            if isinstance(obj, XbrlDomainNetwork) and isinstance(targetObj, XbrlDomainNetwork) and getattr(targetObj, "isExtensible", True):
                baseSet = self._effectiveRelationshipSet(targetObj, visiting)
                relList.extend(baseSet["relationships"])
            elif isinstance(obj, XbrlNetwork) and isinstance(targetObj, XbrlNetwork):
                baseSet = self._effectiveRelationshipSet(targetObj, visiting)
                relList.extend(baseSet["relationships"])

        # Add this object's own relationships (including any xbrl:rootSource relationships)
        relList.extend(getattr(obj, "relationships", ()) or ())

        # Sort by order (None sorts last)
        def _orderKey(item):
            return (0, item.order) if getattr(item, "order", None) is not None else (1, 0)

        relList.sort(key=_orderKey)

        # Detect duplicate relationships (same source, target, order, properties)
        relationships = OrderedSet()
        duplicateRelationships = []
        relKeys = {}
        for relObj in relList:
            relKey = getattr(relObj, "_relKey", None)
            if relKey is None:
                relKey = (getattr(relObj, "source", None),
                          getattr(relObj, "target", None),
                          getattr(relObj, "order", None))
            if relKey in relKeys:
                duplicateRelationships.append((relKey, relObj))
            else:
                relKeys[relKey] = relObj
            relationships.add(relObj)

        relationshipsFrom = defaultdict(list)
        relationshipsTo = defaultdict(list)
        for relObj in relationships:
            if getattr(relObj, "source", None) is not None:
                relationshipsFrom[relObj.source].append(relObj)
            if getattr(relObj, "target", None) is not None:
                relationshipsTo[relObj.target].append(relObj)

        # Roots are targets of xbrl:rootSource relationships; fall back to inference
        rootSourceRels = relationshipsFrom.get(qnXbrlRootSource, [])
        if rootSourceRels:
            seenRoots = set()
            duplicateRoots = OrderedSet()
            roots = OrderedSet()
            for rel in rootSourceRels:
                if rel.target in seenRoots:
                    duplicateRoots.add(rel.target)
                else:
                    seenRoots.add(rel.target)
                    roots.add(rel.target)
        else:
            duplicateRoots = OrderedSet()
            roots = OrderedSet(
                qnFrom
                for qnFrom, relsFrom in relationshipsFrom.items()
                if qnFrom != qnXbrlRootSource and (
                    qnFrom not in relationshipsTo or
                    (len(relsFrom) == 1 and
                     len(relationshipsTo[qnFrom]) == 1 and
                     relsFrom[0].source == relsFrom[0].target))
            )

        effectiveSet = {
            "relationships": relationships,
            "relationshipsFrom": relationshipsFrom,
            "relationshipsTo": relationshipsTo,
            "roots": roots,
            "duplicateRoots": duplicateRoots,
            "duplicateRelationships": duplicateRelationships,
        }
        self._effectiveRelationshipSetCache[cacheKey] = effectiveSet
        visiting.discard(cacheKey)
        return effectiveSet

    def effectiveRelationships(self, obj):
        return self._effectiveRelationshipSet(obj)["relationships"]

    def effectiveRelationshipsFrom(self, obj):
        return self._effectiveRelationshipSet(obj)["relationshipsFrom"]

    def effectiveRelationshipRoots(self, obj):
        return self._effectiveRelationshipSet(obj)["roots"]

    # ── Group tree (tavi-01 §Group tree) ───────────────────────────────
    #
    # The group tree is the xbrl:groupTree network defined (with no relationships) in the
    # xbrl:base core module. Modules add groups, sub-groups and group contents with networks
    # that extend xbrl:groupTree. An extending object cannot itself be extended, so the resolved
    # tree is the base network plus every network whose extends names xbrl:groupTree. Identical
    # relationships contributed by different networks are merged into one (§Network object
    # constraints), and the merged set is ordered by the relationship order property.
    #
    # Network validation appends an extending network's relationships to its base network, so
    # the base may already hold them; the merge by relationship key makes that harmless.

    def _resolvedGroupTree(self):
        cached = getattr(self, "_groupTreeCache", None)
        if cached is not None:
            return cached
        baseObj = self.namedObjects.get(qnXbrlGroupTree)
        contributors = [baseObj] if isinstance(baseObj, XbrlNetwork) else []
        for module in self.xbrlModels.values():
            for ntwkObj in module.networks or ():
                if ntwkObj is not baseObj and getattr(ntwkObj, "extends", None) == qnXbrlGroupTree:
                    contributors.append(ntwkObj)
        relList = []
        relKeys = set()
        for ntwkObj in contributors:
            for relObj in ntwkObj.relationships or ():
                relKey = (relObj.source, relObj.target, getattr(relObj, "order", None))
                if relKey not in relKeys:
                    relKeys.add(relKey)
                    relList.append(relObj)
        relList.sort(key=lambda relObj: (0, relObj.order) if getattr(relObj, "order", None) is not None else (1, 0))
        relationshipsFrom = defaultdict(list)
        relationshipsTo = defaultdict(list)
        contents = defaultdict(OrderedSet)  # group name -> its contents (targets that are not groups)
        groupOf = {}                        # content or sub-group name -> containing group name
        for relObj in relList:
            relationshipsFrom[relObj.source].append(relObj)
            relationshipsTo[relObj.target].append(relObj)
            if relObj.source != qnXbrlRootSource:
                groupOf.setdefault(relObj.target, relObj.source)
                if not isinstance(self.namedObjects.get(relObj.target), XbrlGroup):
                    contents[relObj.source].add(relObj.target)
        self._groupTreeCache = cached = {
            "networks": contributors,
            "relationships": relList,
            "relationshipsFrom": relationshipsFrom,
            "relationshipsTo": relationshipsTo,
            "roots": OrderedSet(relObj.target for relObj in relationshipsFrom.get(qnXbrlRootSource, ())),
            "contents": contents,
            "groupOf": groupOf,
        }
        return cached

    @property
    def groupTreeNetworks(self):
        """The xbrl:groupTree network and the networks that extend it."""
        return self._resolvedGroupTree()["networks"]

    @property
    def groupTreeRelationships(self):
        """The merged, ordered relationships of the resolved group tree."""
        return self._resolvedGroupTree()["relationships"]

    @property
    def groupTreeRelationshipsFrom(self):
        return self._resolvedGroupTree()["relationshipsFrom"]

    @property
    def groupTreeRoots(self):
        """The top-level groups: targets of xbrl:rootSource relationships in the group tree."""
        return self._resolvedGroupTree()["roots"]

    @property
    def groupContents(self):
        """{group name: OrderedSet of the networks, domain networks, cubes and table templates in
        that group}, in group tree relationship order. Sub-groups are not contents."""
        return self._resolvedGroupTree()["contents"]

    def containingGroup(self, qn: QName) -> Optional[XbrlGroup]:
        """The group object whose group tree relationships include qn as a content or sub-group."""
        grpQn = self._resolvedGroupTree()["groupOf"].get(qn)
        grpObj = self.namedObjects.get(grpQn) if grpQn is not None else None
        return grpObj if isinstance(grpObj, XbrlGroup) else None

    def _effectiveCubeExtensionSet(self, cubeObj, visiting: Optional[set[int]] = None):
        cacheKey = getattr(cubeObj, "xbrlMdlObjIndex", None)
        if cacheKey is None:
            cacheKey = id(cubeObj)
        cached = self._effectiveCubeExtensionCache.get(cacheKey)
        if cached is not None:
            return cached

        if visiting is None:
            visiting = set()
        if cacheKey in visiting:
            return {
                "cubeNetworks": OrderedSet(getattr(cubeObj, "cubeNetworks", ()) or ()),
                "excludeCubes": OrderedSet(getattr(cubeObj, "excludeCubes", ()) or ()),
                "requiredCubes": OrderedSet(getattr(cubeObj, "requiredCubes", ()) or ()),
                "properties": OrderedSet(getattr(cubeObj, "properties", ()) or ()),
            }

        visiting.add(cacheKey)
        effectiveSet = {
            "cubeNetworks": OrderedSet(),
            "excludeCubes": OrderedSet(),
            "requiredCubes": OrderedSet(),
            "properties": OrderedSet(),
        }

        extends = cubeObj.extends
        if extends is not None:
            targetObj = self.namedObjects.get(extends)
            if isinstance(targetObj, XbrlCube):
                baseSet = self._effectiveCubeExtensionSet(targetObj, visiting)
                for propName, propVals in baseSet.items():
                    effectiveSet[propName].update(propVals)

        for propName in effectiveSet:
            effectiveSet[propName].update(getattr(cubeObj, propName, ()) or ())

        self._effectiveCubeExtensionCache[cacheKey] = effectiveSet
        visiting.discard(cacheKey)
        return effectiveSet

    def effectiveCubeNetworks(self, cubeObj):
        return self._effectiveCubeExtensionSet(cubeObj)["cubeNetworks"]

    def effectiveExcludeCubes(self, cubeObj):
        return self._effectiveCubeExtensionSet(cubeObj)["excludeCubes"]

    def effectiveRequiredCubes(self, cubeObj):
        return self._effectiveCubeExtensionSet(cubeObj)["requiredCubes"]

    def effectiveCubeProperties(self, cubeObj):
        return self._effectiveCubeExtensionSet(cubeObj)["properties"]


    # UI thread viewTaxonomyObject
    def viewTaxonomyObject(self, objectId: Union[str, int]) -> None:
        """Finds taxonomy object, if any, and synchronizes any views displaying it to bring the model object into scrollable view region and highlight it
        :param objectId: string which includes _ordinalNumber, produced by ModelObject.objectId(), or integer object index
        """
        xbrlObj: Union[XbrlObject, str, int] = ""
        try:
            if isinstance(objectId, XbrlObject):
                xbrlObj = objectId
            elif isinstance(objectId, str) and objectId.startswith("_"):
                xbrlObj = cast('XbrlObject', self.xbrlObjects[int(objectId.rpartition("_")[2])])
            if xbrlObj is not None:
                for view in self.views:
                    view.viewModelObject(xbrlObj)
        except (IndexError, ValueError, AttributeError)as err:
            self.modelManager.addToLog(_("Exception viewing properties {0} {1} at {2}").format(
                            xbrlObj,
                            err, traceback.format_exc()))

    def viewModelObject(self, objectId):
        # Infrastructure that navigates by viewModelObject (e.g. the Find dialog) reaches the
        # compiled model here; its objects are XbrlObjects addressed by xbrlObjects index, so route
        # through viewTaxonomyObject, which accepts an XbrlObject or an "_..._index" object id.
        self.viewTaxonomyObject(objectId)

    # DTS-wide object enumerators. For network-specific selection by arcrole or
    # role URI, prefer filterNetworks() over the generic filterNamedObjects().
    def filterNamedObjects(self, _class, _type=None, _lang=None):
        # Iterate a snapshot (list(...)) rather than the live dict: this is a lazy generator, and a
        # consumer may hold it open across an operation that mutates namedObjects/tagObjects (e.g.
        # validation materialising facts while the GUI Cube Facts view rebuilds from it), which
        # would otherwise raise "dictionary changed size during iteration" when the generator resumes.
        if (issubclass(_class, XbrlReferencableModelObject) or
            (issubclass(_class, (XbrlFact,XbrlFootnote)) and isinstance(self, XbrlCompiledModel))):  # taxonomy-owned fact
            for obj in list(self.namedObjects.values()):
                if isinstance(obj, _class):
                    yield obj
        elif issubclass(_class, XbrlTaxonomyTagObject):
            for objs in list(self.tagObjects.values()):
                for obj in objs:
                    if (isinstance(obj, _class) and
                        (not _type or _type == obj._type) and
                        (not _lang or not obj.language or _lang.startswith(obj.language) or obj.language.startswith(lang))):
                        yield obj

    def filterNetworks(self, arcrole=None, role=None):
        """Yield XbrlNetwork objects optionally filtered by arcrole and/or role.

        arcrole: may be a QName (matched against relationshipType by exact
            equality, or — for the Xule shorthand convention — by localName),
            a non-empty string equal to a relationship type local-name shorthand
            (e.g. "parent-child"), or a full arcrole URI string matched against
            XbrlRelationshipType.uri.
        role: a string compared to each network's roleUri (XbrlGroup.groupURI).
        """
        arcQn = arcrole if isinstance(arcrole, QName) else None
        arcStr = arcrole if isinstance(arcrole, str) and arcrole else None
        roleStr = role if isinstance(role, str) and role else None
        for n in self.filterNamedObjects(XbrlNetwork):
            if arcQn is not None:
                rtn = getattr(n, "relationshipType", None)
                if rtn != arcQn:
                    # shorthand: also accept by localName alone
                    if getattr(rtn, "localName", None) != arcQn.localName:
                        continue
            elif arcStr is not None:
                rtn = getattr(n, "relationshipType", None)
                if rtn is None:
                    continue
                # match by local-name shorthand or by full arcrole URI
                if arcStr != getattr(rtn, "localName", None):
                    rt = n.relationshipTypeObject
                    if rt is None or getattr(rt, "uri", None) != arcStr:
                        continue
            if roleStr is not None and n.roleUri != roleStr:
                continue
            yield n


    # The levels a validation result records, as xbrl:severityType (tavi-derived.md, validation
    # result object). Information and debugging messages are not results.
    _VALIDATION_RESULT_SEVERITY = {"CRITICAL": "error", "ERROR": "error", "ERROR-SEMANTIC": "error",
                                   "ASSERTION-NOT-SATISFIED": "error", "INCONSISTENCY": "inconsistency",
                                   "WARNING": "warning", "WARNING-SEMANTIC": "warning"}

    def log(self, level, codes, msg, **args):
        """Log as ModelXbrl does, and keep each error, inconsistency or warning as a validation result.

        A tavi-formula run published as derived content must record every result reported under
        the rule sets its derivation names (tavi-derived.md, "Validation result object
        constraints"), and a regulator's rules are carried as much by the model's own constraints
        (a cube, a data type) as by asserts. So what model loading and validation report is kept
        here, with the objects it names, for SaveModel.collectValidationResults to publish beside
        the formula results. Formula results log through the controller, not here, so they are
        not kept twice.
        """
        super(XbrlCompiledModel, self).log(level, codes, msg, **args)
        severity = self._VALIDATION_RESULT_SEVERITY.get(level)
        if severity is None or self.logger is None:
            return
        try:
            messageCode = self.errorManager._effectiveMessageCode(codes)
            if not messageCode or messageCode == "asrtNoLog":
                return
            messageCodeFilter = getattr(self.logger, "messageCodeFilter", None)
            if messageCodeFilter and not messageCodeFilter.match(messageCode):
                return
            text = msg
            try:
                text = msg % {k: (str(v) if not isinstance(v, (int, float)) else v) for k, v in args.items()}
            except (KeyError, TypeError, ValueError):
                pass
            objects = []
            for key in ("xbrlObject", "modelObject"):
                value = args.get(key)
                if isinstance(value, (tuple, list, set, OrderedSet)):
                    objects.extend(v for v in value if isinstance(v, XbrlObject))
                elif isinstance(value, XbrlObject):
                    objects.append(value)
            self.__dict__.setdefault("_validationResultLog", []).append({
                "code": str(messageCode), "severity": severity, "message": text, "objects": objects})
        except Exception:
            pass # recording a result must never disturb the logging it accompanies

    def error(self, *args, **kwargs):
        if "xbrlObject" in kwargs:
            argValue = kwargs["xbrlObject"]
            if isinstance(argValue, (tuple,list,set,OrderedSet)):
                kwargs["sourceFileLines"] = [a.entryLoadingUrl for a in argValue if a is not None]
            elif isinstance(argValue, XbrlObject):
                kwargs["sourceFileLine"] = argValue.entryLoadingUrl
        elif "modelObject" in kwargs:
            modelObject = kwargs["modelObject"]
            if hasattr(modelObject, "entryLoadingUrl"):
                kwargs["sourceFileLine"] = modelObject.entryLoadingUrl
        super(XbrlCompiledModel, self).error(*args, **kwargs)

    def warning(self, *args, **kwargs):
        if "xbrlObject" in kwargs:
            argValue = kwargs["xbrlObject"]
            if isinstance(argValue, (tuple,list)):
                kwargs["sourceFileLines"] = [a.entryLoadingUrl for a in argValue if a is not None]
            else:
                kwargs["sourceFileLine"] = argValue.entryLoadingUrl
        super(XbrlCompiledModel, self).warning(*args, **kwargs)


def create(*args: Any, **kwargs: Any) -> XbrlCompiledModel:
    return cast(XbrlCompiledModel, modelXbrlCreate(*args, **kwargs))
