"""
See COPYRIGHT.md for copyright information.

Legacy (XML schema + linkbase) taxonomy loader.

Dynamically transforms a legacy XBRL 2.1 DTS -- already discovered and resolved by
Arelle's ModelXbrl / relationship engine -- into an in-memory OIM Taxonomy *module
dict* of the same shape a xBRL-JSON taxonomy would have, then hands that dict to the
existing ``loadXbrlModule`` hydrator (``createModelObjects``). Construction, QName
binding, the initDefaults present/absent contract, ``namedObjects`` registration and
all downstream validation are therefore reused unchanged -- this module only performs
the *inference* (groups / cubes / domains) that a legacy taxonomy leaves implicit.

This is the same transform the abandoned ``converted-taxonomies`` pre-compilation would
have performed, but done transiently at load time and never persisted -- so it does not
publish a derivative of a licensed source taxonomy (e.g. US-GAAP / IFRS).

Two inference sources, in preference order per linkrole:
  * the definition linkbase (xbrldt dimensional arcs) when present;
  * otherwise the presentation linkbase (parent-child), classifying nodes by their
    *schema-level* nature (concept.isDimensionItem / isDomainMember). This is the common
    SEC case, where dimension / member concepts exist in the schema but are wired into no
    dimensional relationships -- only the presentation tree gives their containment.

The output is fed to ``loadXbrlModule(cntlr, error, warning, None, moduleDict, url)``.
"""
from __future__ import annotations

import io, os
from collections import OrderedDict
from typing import TYPE_CHECKING, Optional

from arelle import XbrlConst

from .GroupTreeInference import inferGroupTree, roleLabel
from .XbrlConst import specModuleFiles

if TYPE_CHECKING:
    from arelle.ModelXbrl import ModelXbrl
    from arelle.ModelValue import QName
    from arelle.ModelDtsObject import ModelConcept

# OIM namespaces that every emitted module needs bound (documentInfo.namespaces).
_OIM_NAMESPACES = {
    "xbrl":  "https://xbrl.org/2026",
    "xbrlr": "https://xbrl.org/2026/report",
    "xbrlq": "https://xbrl.org/2026/quantity",
    "xbrla": "https://xbrl.org/2026/accounting",
    "xbrlx": "https://arelle.org/2026/oim-taxonomy/experimental",
    "xs":    "http://www.w3.org/2001/XMLSchema",
}
# A fully-resolved legacy DTS is the import *closure*, so it is emitted as a compiled
# model (not a single-namespace module): documentType compiled is permitted to own
# objects across multiple namespaces (dei:, us-gaap:, the company namespace, ...), which
# is exactly what a legacy DTS is. The loader auto-sets modelForm="compiled".
_MODULE_DOCTYPE = "https://xbrl.org/2026/compiled"

# Reserved OIM aliases -- never re-bind these to a legacy URI when seeding prefixes from
# the DTS (would trip oimce:invalidURIForReservedAlias / multipleURIsForAlias).
_RESERVED_ALIASES = {"xbrl", "xbrli", "xbrlr", "xbrlq", "xbrla", "xbrlfs", "xbrlx", "xs", "ref", "utr", "iso4217",
                     "oimce", "oime", "oimte", "dtr-type", "xbrltt", "link", "xlink"}

# XBRL 2.1 item types -> OIM datatype, per the oim-taxonomy-conversion.md mapping table.
# Keyed by the item-type local name (ModelConcept/ModelType.baseXbrliType returns these).
_ITEM_TYPE_MAP = {
    "anyURIItemType": "xs:anyURI", "base64BinaryItemType": "xs:base64Binary",
    "booleanItemType": "xs:boolean", "byteItemType": "xs:byte",
    "dateItemType": "xs:date", "dateTimeItemType": "xs:dateTime",
    "decimalItemType": "xs:decimal", "doubleItemType": "xs:double",
    "durationItemType": "xs:duration", "floatItemType": "xs:float",
    "gDayItemType": "xs:gDay", "gMonthDayItemType": "xs:gMonthDay",
    "gMonthItemType": "xs:gMonth", "gYearItemType": "xs:gYear",
    "gYearMonthItemType": "xs:gYearMonth", "hexBinaryItemType": "xs:hexBinary",
    "intItemType": "xs:int", "integerItemType": "xs:integer",
    "languageItemType": "xs:language", "longItemType": "xs:long",
    "monetaryItemType": "xs:decimal", "NameItemType": "xs:Name",
    "NCNameItemType": "xs:NCName", "negativeIntegerItemType": "xs:negativeInteger",
    "nonNegativeIntegerItemType": "xs:nonNegativeInteger",
    "nonPositiveIntegerItemType": "xs:nonPositiveInteger",
    "normalizedStringItemType": "xs:normalizedString",
    "positiveIntegerItemType": "xs:positiveInteger", "pureItemType": "xs:decimal",
    "QNameItemType": "xs:QName", "sharesItemType": "xs:decimal",
    "perShareItemType": "xs:decimal",
    "shortItemType": "xs:short", "stringItemType": "xs:string",
    "timeItemType": "xs:time", "tokenItemType": "xs:token",
    "unsignedByteItemType": "xs:unsignedByte", "unsignedIntItemType": "xs:unsignedInt",
    "unsignedLongItemType": "xs:unsignedLong", "unsignedShortItemType": "xs:unsignedShort",
}

# XBRL 2.1 and Data Type Registry item types -> OIM quantity type (tavi-01 quantity type object).
# Units are no longer tied to datatypes: a numeric concept's units follow from its quantityType,
# and a numeric concept with none is dimensionless (pure and percent have no quantity). The DTR
# item types named after a quantity (volumeItemType, energyItemType, ...) map to the core
# quantity of the same name, listed from the xbrlq:quantityTypes core module.
def _loadItemTypeQuantities():
    import json as _json, os as _os
    quantities = {"monetaryItemType": "xbrlq:monetary", "sharesItemType": "xbrla:sharesType",
                  "perShareItemType": "xbrla:MonetaryPerShare"}
    try:
        with open(_os.path.join(_os.path.dirname(__file__), "resources", "core-modules", "quantity.json"),
                  encoding="utf-8") as fh:
            for qt in _json.load(fh)["xbrlModel"].get("quantityTypes", ()):
                localName = qt["name"].partition(":")[2]
                quantities.setdefault(f"{localName}ItemType", qt["name"])
    except (OSError, ValueError, KeyError):
        pass
    return quantities
_ITEM_TYPE_QUANTITY = _loadItemTypeQuantities()

def _conceptQuantityType(concept):
    """The quantityType for a legacy concept, from the first item type in its type derivation
    chain that names a quantity, or None (dimensionless or non-numeric)."""
    seen = set()
    modelType = getattr(concept, "type", None)
    candidates = [getattr(getattr(concept, "typeQname", None), "localName", None),
                  getattr(concept, "baseXbrliType", None)]
    while modelType is not None and modelType not in seen:
        seen.add(modelType)
        candidates.append(getattr(getattr(modelType, "qname", None), "localName", None))
        derivedFrom = getattr(modelType, "typeDerivedFrom", None)
        modelType = derivedFrom if not isinstance(derivedFrom, list) else None
    for localName in candidates:
        if localName in _ITEM_TYPE_QUANTITY:
            return _ITEM_TYPE_QUANTITY[localName]
    return None

# Namespaces whose types are standard (folded to a base type, never emitted as objects).
_STD_TYPE_NS = {"http://www.xbrl.org/2003/instance", "http://www.w3.org/2001/XMLSchema"}


class _NsPrefixer:
    """Serialise QNames as ``prefix:local`` strings whose prefixes are all bound in the
    emitted module's documentInfo.namespaces, minting synthetic prefixes as needed."""
    def __init__(self, modelXbrl):
        self.nsToPrefix = {}
        self.namespaces = dict(_OIM_NAMESPACES)
        for p, ns in _OIM_NAMESPACES.items():
            self.nsToPrefix.setdefault(ns, p)
        # seed from the DTS's own prefix bindings, skipping reserved OIM aliases so a
        # legacy URI never collides with a reserved one (oimce:invalidURIForReservedAlias).
        for p, ns in (getattr(modelXbrl, "prefixedNamespaces", None) or {}).items():
            if ns and p and p not in _RESERVED_ALIASES and ns not in self.nsToPrefix:
                self.nsToPrefix[ns] = p
                self.namespaces.setdefault(p, ns)
        self._synth = 0

    def prefixFor(self, ns: str) -> str:
        p = self.nsToPrefix.get(ns)
        if p is None:
            while f"ns{self._synth}" in self.namespaces:
                self._synth += 1
            p = f"ns{self._synth}"
            self.nsToPrefix[ns] = p
            self.namespaces[p] = ns
        return p

    def pn(self, qn) -> str:
        return f"{self.prefixFor(qn.namespaceURI)}:{qn.localName}"


def _baseTypeFor(obj) -> str:
    """The OIM base datatype for a concept or ModelType: its XBRL 2.1 item-type mapped via
    the canonical table, else its xsd base (xs:...), else xs:string."""
    base = getattr(obj, "baseXbrliType", None)
    if base in _ITEM_TYPE_MAP:
        return _ITEM_TYPE_MAP[base]
    bx = getattr(obj, "baseXsdType", None)
    if bx:
        return f"xs:{bx}"
    return "xs:string"


def _conceptDataType(concept, pfx: _NsPrefixer, emit) -> str:
    """OIM datatype QName for a concept. Standard (xsd/xbrli) types fold to a base type;
    a custom (taxonomy-defined) type is referenced by its own QName and emitted as an
    XbrlDataType object (baseType + enumeration), so facts keep their real type."""
    tq = getattr(concept, "typeQname", None)
    if tq is None:
        return "xs:string"
    if tq.namespaceURI in _STD_TYPE_NS or tq.namespaceURI in _OIM_NAMESPACES.values():
        return _baseTypeFor(concept)
    # Data Type Registry (dtr-types) types whose localName is a canonical XBRL item type fold
    # to their OIM datatype (e.g. dtr-types:perShareItemType -> xs:decimal; its quantity,
    # xbrla:MonetaryPerShare, comes from _conceptQuantityType). baseXbrliType is often None for
    # these registry types, so the fold keys on the type's own localName.
    if tq.localName in _ITEM_TYPE_MAP:
        return _ITEM_TYPE_MAP[tq.localName]
    modelType = getattr(concept, "type", None)
    if modelType is None:
        return _baseTypeFor(concept)
    name = pfx.pn(tq)
    emit.dataType(name, lambda: _dataTypeObject(name, modelType))
    return name


def _dataTypeObject(name: str, modelType) -> dict:
    """An XbrlDataType object for a custom type: name, baseType (flattened to a standard
    base), and an enumeration facet when the type restricts one."""
    obj = {"name": name, "baseType": _baseTypeFor(modelType)}
    facets = getattr(modelType, "facets", None) or {}
    enum = facets.get("enumeration")
    if enum:
        obj["enumeration"] = list(enum.keys()) if isinstance(enum, dict) else list(enum)
    return obj


def _typedDataType(axis, pfx: _NsPrefixer, emit) -> str:
    """The OIM datatype of a typed dimension: the mapped data type of its typed-domain
    element (xbrldt:typedDomainRef target), defaulting to xs:string."""
    tde = getattr(axis, "typedDomainElement", None)
    if tde is not None:
        return _conceptDataType(tde, pfx, emit)
    return "xs:string"


def _classify(concept) -> str:
    """'dimension' | 'member' | 'hypercube' | 'concept' from schema-level nature."""
    if getattr(concept, "isDimensionItem", False):
        return "dimension"
    if getattr(concept, "isHypercubeItem", False):
        return "hypercube"
    # A concept whose TYPE is domainItemType is a member whether or not it is abstract. The
    # abstractness test below cannot carry that distinction on its own: Arelle's isDomainMember
    # is an alias for isPrimaryItem, true of every ordinary line item, so abstract was doing all
    # the work. SEC's ECD (pay-versus-performance) taxonomy declares its members NON-abstract --
    # e.g. ecd:AggtPnsnAdjsSvcCstMember, dtr-types:domainItemType, abstract=false -- so every
    # such member was emitted as a concept and then failed its domain network's allowedDomainItem.
    if getattr(getattr(concept, "type", None), "isDomainItemType", False):
        return "member"
    if getattr(concept, "isDomainMember", False) and getattr(concept, "isAbstract", False):
        # an abstract primary item is a member/domain root, not a line item
        return "member"
    return "concept"


class _Emit:
    """Shared view over the object collections, so inference helpers can (re)classify a
    concept as member vs. domainClass and link a dimension to its discovered domain root
    without every collection being threaded through every call."""
    def __init__(self, concepts, dimensions, members, domainClasses, dataTypes, headings):
        self.concepts, self.dimensions = concepts, dimensions
        self.members, self.domainClasses, self.dataTypes = members, domainClasses, dataTypes
        self.headings = headings

    def dataType(self, name, factory):
        if name not in self.dataTypes:
            self.dataTypes[name] = factory()

    def member(self, name):
        # An abstract concept first taken for a heading is a member once a dimension's domain
        # reaches it: the domain is what gives it that role.
        if name not in self.domainClasses:
            self.headings.pop(name, None)
            self.members.setdefault(name, {"name": name})

    def domainClass(self, name):
        self.headings.pop(name, None)
        self.members.pop(name, None)
        self.concepts.pop(name, None)
        self.domainClasses.setdefault(name, {"name": name, "allowedDomainItem": "xbrl:memberObject"})

    def domainClassTyped(self, name, allowedDataType):
        # a typed dimension's domain class allows a data type rather than members; its
        # allowedDomainItem MUST equal (or be a supertype of) the cube's domainDataType.
        self.headings.pop(name, None)
        self.members.pop(name, None)
        self.concepts.pop(name, None)
        self.domainClasses[name] = {"name": name, "allowedDomainItem": allowedDataType}

    def setDimensionDomain(self, dimName, domName):
        dim = self.dimensions.get(dimName)
        if dim is not None and domName:
            dim["domainClass"] = domName

    def emitted(self):
        return (set(self.concepts) | set(self.dimensions) | set(self.members) |
                set(self.domainClasses) | set(self.headings))


def _memberDomainClasses(domainNetworks: list[dict], members: dict[str, dict]) -> None:
    """Give each member the domain classes of the domain networks it appears in.

    tavi-01 requires every member in a domain network to list that network's domainClass
    in its domainClasses (oimte:invalidDomainClassReference). A legacy DTS has no such
    declaration: a domain member belongs to whichever domains reach it, so the classes are
    collected from the networks once they are all built. Sources and targets that are not
    members (xbrl:rootSource, concepts in a concept domain) are skipped."""
    for dn in domainNetworks:
        domCls = dn.get("domainClass")
        if not domCls:
            continue
        for rel in dn.get("relationships", ()):
            for end in (rel.get("source"), rel.get("target")):
                mem = members.get(end)
                if mem is not None:
                    classes = mem.setdefault("domainClasses", [])
                    if domCls not in classes:
                        classes.append(domCls)


_builtInRelTypeCache = None


def _builtInRelationshipTypesByUri():
    """{arcrole URI: relationshipType QName string} for every type the built-in models declare.

    Read from the shipped resources rather than restated here, so a relationshipType added to a
    spec taxonomy is picked up without touching this module. core.json already declares the LRR
    deprecation arcroles as xbrl:dep-*, which is why a translated taxonomy using them refers to
    the canonical objects instead of minting its own.
    """
    global _builtInRelTypeCache
    if _builtInRelTypeCache is None:
        import json as _json
        _builtInRelTypeCache = {}
        resourcesDir = os.path.join(os.path.dirname(__file__), "resources")
        for resource in specModuleFiles:
            try:
                with io.open(os.path.join(resourcesDir, resource), "rt", encoding="utf-8") as fh:
                    doc = _json.load(fh)
            except (IOError, OSError, ValueError):
                continue
            for relType in (doc.get("xbrlModel") or {}).get("relationshipTypes") or ():
                uri, typeName = relType.get("uri"), relType.get("name")
                # tavi-01: xbrl:domain-member is the relationship type of domain networks only, so
                # an XDT domain-member arc carried as an ordinary network keeps a name of its own
                if uri and typeName and typeName != "xbrl:domain-member":
                    _builtInRelTypeCache.setdefault(uri, typeName)
    return _builtInRelTypeCache


_builtInRequiresRootCache = None


def _requiresRootSource(typeName, relationshipTypes=()):
    """Whether the relationship type named typeName has requiresRootSource true: one declared in
    this translation (relationshipTypes), else a built-in one."""
    for rt in relationshipTypes:
        if rt.get("name") == typeName:
            return bool(rt.get("requiresRootSource", False))
    global _builtInRequiresRootCache
    if _builtInRequiresRootCache is None:
        import json as _json
        _builtInRequiresRootCache = set()
        resourcesDir = os.path.join(os.path.dirname(__file__), "resources")
        for resource in specModuleFiles:
            try:
                with io.open(os.path.join(resourcesDir, resource), "rt", encoding="utf-8") as fh:
                    doc = _json.load(fh)
            except (IOError, OSError, ValueError):
                continue
            for relType in (doc.get("xbrlModel") or {}).get("relationshipTypes") or ():
                if relType.get("requiresRootSource"):
                    _builtInRequiresRootCache.add(relType.get("name"))
    return typeName in _builtInRequiresRootCache


_builtInLabelTypeCache = None


def _builtInLabelTypesByUri():
    """{label role URI: labelType QName string} for every label type the built-in models declare
    with a uri (core.json declares the XBRL 2.1 and LRR label roles, xbrl:label, xbrl:totalLabel,
    xbrl:periodStartLabel and so on). Read from the shipped resources, as for relationship types."""
    global _builtInLabelTypeCache
    if _builtInLabelTypeCache is None:
        import json as _json
        _builtInLabelTypeCache = {}
        resourcesDir = os.path.join(os.path.dirname(__file__), "resources")
        for resource in specModuleFiles:
            try:
                with io.open(os.path.join(resourcesDir, resource), "rt", encoding="utf-8") as fh:
                    doc = _json.load(fh)
            except (IOError, OSError, ValueError):
                continue
            for labelType in (doc.get("xbrlModel") or {}).get("labelTypes") or ():
                uri, typeName = labelType.get("uri"), labelType.get("name")
                if uri and typeName:
                    _builtInLabelTypeCache.setdefault(uri, typeName)
    return _builtInLabelTypeCache


class _LabelTypes:
    """Label role URI -> labelType QName string, declaring a labelType object for a role no
    built-in model knows (an issuer's or a regulator's custom label role), named in a namespace
    derived from the role URI as custom arcroles are."""
    def __init__(self, pfx):
        self.pfx = pfx
        self.byUri = dict(_builtInLabelTypesByUri())
        self.declared: dict[str, dict] = {}

    def name(self, roleUri):
        known = self.byUri.get(roleUri)
        if known:
            return known
        base, _, local = roleUri.rpartition("/")
        typeName = "{}:{}".format(self.pfx.prefixFor(base or roleUri), _safeLocal(local or roleUri))
        self.declared[typeName] = {"name": typeName, "uri": roleUri}
        self.byUri[roleUri] = typeName
        return typeName


def _conceptLabels(modelXbrl, emitted, labelTypes, pfx) -> list:
    """Every label of every translated object, with its own role and language.

    A legacy DTS gives an object one label per role and language in each label linkbase that
    labels it; all of them are carried, so a regulator's rules can check the labels themselves
    (ESEF: labels in the report's language, no custom roles, standard labels of core elements
    not replaced). An extension that adds a second label of the same role and language to a
    concept is carried as it is and meets oimte:duplicateLabelObject, the Tavi counterpart of the
    legacy duplicate-label checks.
    """
    out = []
    for rel in modelXbrl.relationshipSet(XbrlConst.conceptLabel).modelRelationships:
        concept, lbl = rel.fromModelObject, rel.toModelObject
        if concept is None or lbl is None or getattr(concept, "qname", None) is None:
            continue
        name = pfx.pn(concept.qname)
        if name not in emitted:
            continue  # hypercubes and built-ins are not translated objects
        value = lbl.textValue
        if not value:
            continue
        out.append({"forObject": name, "labelType": labelTypes.name(lbl.role or XbrlConst.standardLabel),
                    "language": lbl.xmlLang, "value": value})
    return out


#: Arcroles the translation handles elsewhere (presentation, calculation, and the XDT arcroles
#: consumed by cube inference), so the generic custom-arcrole pass must not re-emit them.
_TRANSLATED_ARCROLES = frozenset((
    XbrlConst.parentChild, XbrlConst.domainMember, XbrlConst.dimensionDomain,
    XbrlConst.hypercubeDimension, XbrlConst.all, XbrlConst.notAll,
    XbrlConst.dimensionDefault,
)) | frozenset(XbrlConst.summationItems)


def _arcroleRelationshipTypeName(arcroleUri, pfx, knownByUri):
    """The relationshipType QName string for an arcrole URI.

    An arcrole already declared by a built-in model keeps that canonical name -- core.json
    declares the LRR deprecation arcroles as xbrl:dep-*, for instance -- so a translated
    taxonomy refers to the same object every other model does. Anything else is named in a
    namespace derived from the arcrole URI itself (everything before its last "/"), which is
    stable for a given arcrole but carries a synthetic prefix, since nothing registers one.

    Registering more arcroles in a spec taxonomy is what turns a synthetic name into a
    canonical one; the ESMA wider-narrower anchoring arcrole is the obvious candidate.
    """
    known = knownByUri.get(arcroleUri)
    if known:
        return known
    base, _, local = arcroleUri.rpartition("/")
    if not local:
        return None
    return "{}:{}".format(pfx.prefixFor(base or arcroleUri), _safeLocal(local))


def _customArcroleNetworks(modelXbrl, pfx, emit, relationshipTypes, networks, labels):
    """Translate relationships whose arcrole nothing else handles into networks, declaring a
    relationshipType object for each arcrole.

    Without this the conversion is lossy in a way nothing reports: an ESEF filing's anchoring
    (the ESMA wider-narrower arcrole, which the RTS requires for every extension concept) has
    no presentation or calculation meaning, so every anchoring relationship was dropped and the
    compiled model simply did not say the report was anchored. Measured on L'Oreal's 2025 ESEF
    package: 23 anchoring relationships, none of them surviving the translation.

    The arcrole's own declaration (an arcroleType, wherever in the DTS it was discovered --
    for wider-narrower that is the XBRL.org link role registry, fetched over the web) supplies
    the relationship type's documentation.
    """
    knownByUri = dict(_builtInRelationshipTypesByUri())
    for arcroleUri, arcroleTypes in (getattr(modelXbrl, "arcroleTypes", None) or {}).items():
        if arcroleUri in _TRANSLATED_ARCROLES or not arcroleUri.startswith("http"):
            continue
        relSet = modelXbrl.relationshipSet(arcroleUri)
        if not relSet.modelRelationships:
            continue  # declared (an arcroleRef) but never used -- nothing to carry
        typeName = _arcroleRelationshipTypeName(arcroleUri, pfx, knownByUri)
        if typeName is None:
            continue
        if typeName not in knownByUri.values():
            rtDict = OrderedDict((("name", typeName), ("uri", arcroleUri)))
            cycles = next((c for c in (getattr(at, "cyclesAllowed", None) for at in arcroleTypes)
                           if c), None)
            if cycles:
                rtDict["cycles"] = cycles
            rtDict["requiresRootSource"] = True # its networks are anchored (tavi-01 requiresRootSource)
            relationshipTypes.append(rtDict)
            # The arcrole's <definition> is prose about the relationship, and a relationshipType
            # object has no documentation property -- it goes on a documentation label, as every
            # other translated object's human-readable text does.
            definition = next((d for d in (getattr(at, "definition", None) for at in arcroleTypes)
                               if d), None)
            if definition:
                labels.append({"forObject": typeName, "language": "en", "value": definition,
                               "labelType": "xbrl:documentation"})
            knownByUri[arcroleUri] = typeName
        emitted = emit.emitted()
        for roleUri in sorted(relSet.linkRoleUris):
            rels, srcs, tgts = [], set(), set()
            for r in modelXbrl.relationshipSet(arcroleUri, roleUri).modelRelationships:
                if r.fromModelObject is None or r.toModelObject is None:
                    continue
                src, tgt = pfx.pn(r.fromModelObject.qname), pfx.pn(r.toModelObject.qname)
                if src in emitted and tgt in emitted:
                    rels.append({"source": src, "target": tgt, "order": r.orderDecimal})
                    srcs.add(src); tgts.add(tgt)
            if rels:
                # roots (sources that are never targets) are declared from the virtual
                # xbrl:rootSource origin, as for the presentation networks, where the relationship
                # type requires it (a built-in type may not: tavi-01 requiresRootSource)
                if _requiresRootSource(typeName, relationshipTypes):
                    rels = [{"source": "xbrl:rootSource", "target": n}
                            for n in sorted(srcs - tgts)] + rels
                netName = "{}:group_{}_{}Net".format(
                    pfx.prefixFor(_documentNs(modelXbrl)), _safeLocal(roleUri),
                    _safeLocal(arcroleUri.rpartition("/")[2]))
                networks.append({"name": netName, "relationshipType": typeName,
                                 "relationships": rels})


def _groupForRole(modelXbrl, pfx, roleUri, groups, groupForRole, labels) -> str:
    """The group of a link role, created (without a cube, outside the inferred group tree) when the role has none:
    a role that carries only calculation or definition arcs. ``groupForRole`` maps role URI to group name and is
    updated. A rule finds a network's link role as ``$network.group.groupURI``."""
    grpName = groupForRole.get(roleUri)
    if grpName is None:
        grpName = pfx.prefixFor(_documentNs(modelXbrl)) + ":group_" + _safeLocal(roleUri)
        if grpName in groupForRole.values():
            # two role URIs ending alike (us-gaap's and srt's .../ExtensibleEnumerationLists)
            import hashlib
            grpName += "_" + hashlib.sha1(roleUri.encode("utf-8")).hexdigest()[:6]
        groupForRole[roleUri] = grpName
        groups.append({"name": grpName, "groupURI": roleUri})
        roleDefn = roleLabel(_roleDefinition(modelXbrl, roleUri))
        if roleDefn:
            labels.append({"forObject": grpName, "language": "en", "value": roleDefn,
                           "labelType": "xbrl:label"})
    return grpName


#: The XDT arcroles carried as networks as well as read by cube inference. hypercube-dimension,
#: all and notAll are not carried: a hypercube is not an object in the model (cubes replace it).
_DIMENSIONAL_NETWORK_ARCROLES = (XbrlConst.dimensionDomain, XbrlConst.domainMember,
                                 XbrlConst.dimensionDefault)


def _dimensionalNetworks(modelXbrl, pfx, emit, relationshipTypes, networks, groups,
                         groupContents, labels):
    """Carry the definition linkbase's dimension-domain, domain-member and dimension-default
    relationships as networks, one per link role and arcrole, each in its link role's group.

    Cube inference reads these arcs but keeps only what a hypercube reaches, inside the cube's
    own domain networks. A link role with no hasHypercube arc and no presentation arcs was not
    emitted at all: the SEC taxonomies' "...Only" roles (cef/role/RiskOnly, rxp/role/ProjectsOnly)
    list the members a filer may add under a domain, and EDGAR's namespace-specific rules (EXG
    10.8) are about exactly those arcs. A rule finds a network's link role as
    ``$network.group.groupURI``; a role that has no group yet gets one, without a cube and outside
    the inferred group tree.

    Not carried: an arc's xbrldt:targetRole (no property type holds it). Prohibited and overridden
    arcs are already resolved: relationshipSet() returns the effective relationship set.
    """
    knownByUri = dict(_builtInRelationshipTypesByUri())
    declared = {rt["name"] for rt in relationshipTypes}
    groupForRole = {g["groupURI"]: g["name"] for g in groups if g.get("groupURI")}
    emitted = emit.emitted()
    for arcroleUri in _DIMENSIONAL_NETWORK_ARCROLES:
        relSet = modelXbrl.relationshipSet(arcroleUri)
        if not relSet.modelRelationships:
            continue
        typeName = _arcroleRelationshipTypeName(arcroleUri, pfx, knownByUri)
        arcroleLocal = _safeLocal(arcroleUri.rpartition("/")[2])
        for roleUri in sorted(relSet.linkRoleUris):
            rels, srcs, tgts = [], set(), set()
            for r in modelXbrl.relationshipSet(arcroleUri, roleUri).modelRelationships:
                if r.fromModelObject is None or r.toModelObject is None:
                    continue
                src, tgt = pfx.pn(r.fromModelObject.qname), pfx.pn(r.toModelObject.qname)
                if src in emitted and tgt in emitted:
                    rels.append({"source": src, "target": tgt, "order": r.orderDecimal})
                    srcs.add(src); tgts.add(tgt)
            if not rels:
                continue
            if typeName not in knownByUri.values() and typeName not in declared:
                arcroleTypes = (getattr(modelXbrl, "arcroleTypes", None) or {}).get(arcroleUri, ())
                rtDict = OrderedDict((("name", typeName), ("uri", arcroleUri)))
                cycles = next((c for c in (getattr(at, "cyclesAllowed", None) for at in arcroleTypes)
                               if c), None)
                if cycles:
                    rtDict["cycles"] = cycles
                rtDict["requiresRootSource"] = True # its networks are anchored (tavi-01 requiresRootSource)
                relationshipTypes.append(rtDict)
                declared.add(typeName)
            grpName = _groupForRole(modelXbrl, pfx, roleUri, groups, groupForRole, labels)
            # roots (sources that are never targets) from the virtual xbrl:rootSource origin, as
            # for the presentation networks; sorted, since set order is hash-randomised per run
            if _requiresRootSource(typeName, relationshipTypes):
                rels = [{"source": "xbrl:rootSource", "target": n} for n in sorted(srcs - tgts)] + rels
            netName = "{}_{}Net".format(grpName, arcroleLocal)
            networks.append({"name": netName, "relationshipType": typeName,
                             "relationships": rels})
            groupContents.append({"groupName": grpName, "forObject": netName})


def _groupTreeNetwork(groupTreeRels: Optional[list[dict]], groupContents: list[dict]) -> Optional[dict]:
    """The network extending xbrl:groupTree (tavi-01 §Group tree): the inferred group-to-group
    relationships followed by each group's contents. A group with contents that the inferred
    tree does not place becomes a top-level group (from xbrl:rootSource), as every group tree
    relationship needs a path from the root source."""
    rels = list(groupTreeRels or ())
    placed = {rel["target"] for rel in rels}
    order = sum(1 for rel in rels if rel["source"] == "xbrl:rootSource")
    for gc in groupContents:
        if gc["groupName"] not in placed:
            placed.add(gc["groupName"])
            order += 1
            rels.append({"source": "xbrl:rootSource", "target": gc["groupName"], "order": order})
    seen = set()
    for gc in groupContents:
        key = (gc["groupName"], gc["forObject"])
        if key not in seen:
            seen.add(key)
            rels.append({"source": gc["groupName"], "target": gc["forObject"]})
    return {"extends": "xbrl:groupTree", "relationships": rels} if rels else None


def legacyTaxonomyToOimModule(modelXbrl, moduleName: Optional[str] = None,
                              inlineBase: bool = True, calcError=None) -> OrderedDict:
    """Transform a loaded legacy DTS ``modelXbrl`` into an OIM Taxonomy module dict.

    ``inlineBase`` folds the base spec closure (xs:/xbrl:/xbrlr: objects and their
    labels) into the compiled model so it is standalone-valid. Set False when the
    model will be *imported* into a host that already provides those base objects
    (by importing xbrl:base and the other core modules) -- inlining them there duplicates
    the base labels."""
    pfx = _NsPrefixer(modelXbrl)

    concepts: dict[str, dict] = {}
    dimensions: dict[str, dict] = {}
    domainClasses: dict[str, dict] = {}
    members: dict[str, dict] = {}
    dataTypes: dict[str, dict] = {}
    domainNetworks: list[dict] = []
    cubes: list[dict] = []
    groups: list[dict] = []
    groupContents: list[dict] = []
    roleGroups: list[tuple[str, str]] = []  # (roleUri, groupName) for group tree inference
    networks: list[dict] = []
    cubeTypes: list[dict] = []
    relationshipTypes: list[dict] = []
    labels: list[dict] = []
    headings: dict[str, dict] = {}
    emit = _Emit(concepts, dimensions, members, domainClasses, dataTypes, headings)
    labelTypes = _LabelTypes(pfx)

    # domain roots = dimension-domain targets: these MUST be emitted as domainClass
    # objects (a dimension's domainClass and its domain network's root reference them),
    # not as plain members.
    domainRootQNs = {r.toModelObject.qname
                     for r in modelXbrl.relationshipSet(XbrlConst.dimensionDomain).modelRelationships
                     if r.toModelObject is not None}

    # ---- 1. concepts / dimensions / members from the SCHEMA ----
    # A dimension's domainClass is deferred: it is set to the actual domain root discovered
    # in the definition/presentation linkbase (below), with a synthetic fallback afterward.
    for qn, concept in modelXbrl.qnameConcepts.items():
        if qn is None or not getattr(concept, "isItem", False):
            continue
        if concept.qname.namespaceURI in _OIM_NAMESPACES.values():
            continue  # don't re-declare xbrli/xbrl built-ins
        name = pfx.pn(concept.qname)
        kind = _classify(concept)
        if concept.qname in domainRootQNs:
            domainClasses[name] = {"name": name, "allowedDomainItem": "xbrl:memberObject"}
        elif kind == "dimension":
            dimensions[name] = {"name": name}  # domainClass filled in below
        elif kind == "member" and getattr(concept, "isAbstract", False) and not getattr(
                getattr(concept, "type", None), "isDomainItemType", False):
            # An abstract line item (IFRS "...Abstract", SEC "...[Abstract]") only organises a
            # presentation tree: in Tavi it is a heading, not a member. emit.member() and
            # emit.domainClass() reclaim it if a dimension's domain turns out to use it.
            headings[name] = {"name": name}
        elif kind == "member":
            members[name] = {"name": name}
        elif kind == "hypercube":
            continue  # hypercubes become cubes via linkroles, not standalone objects
        else:
            concepts[name] = {"name": name,
                              "dataType": _conceptDataType(concept, pfx, emit),
                              "periodType": getattr(concept, "periodType", None) or "duration"}
            if getattr(concept, "isNumeric", False):
                quantityType = _conceptQuantityType(concept)
                if quantityType is not None:
                    concepts[name]["quantityType"] = quantityType

    # A hypercube ([Table]) in a presentation tree is a node of that tree, though not an object
    # otherwise (its link role's cube stands for it). Dropping it from the presentation network cut
    # the tree under it loose: its axes and line items became separate roots, so a single-rooted
    # statement compiled as a forest (EDGAR counts roots: EXG 10.4 "Multiple Root Nodes"). It is
    # carried as a heading, as abstract line items are.
    for rel in modelXbrl.relationshipSet(XbrlConst.parentChild).modelRelationships:
        for node in (rel.fromModelObject, rel.toModelObject):
            if (getattr(node, "isHypercubeItem", False)
                    and node.qname.namespaceURI not in _OIM_NAMESPACES.values()):
                headings.setdefault(pfx.pn(node.qname), {"name": pfx.pn(node.qname)})

    # ---- 2. one group + cube + network per linkrole ----
    # A linkrole is inferred from its DEFINITION (xbrldt) arcs when it declares a
    # hasHypercube; otherwise it falls back to the PRESENTATION tree (the common SEC case
    # with no definition linkbase). dimension-default is typically defined once, globally.
    presAll = modelXbrl.relationshipSet(XbrlConst.parentChild)
    hasHcRoles = set(modelXbrl.relationshipSet(XbrlConst.all).linkRoleUris) | \
                 set(modelXbrl.relationshipSet(XbrlConst.notAll).linkRoleUris)
    dimDefault: dict[str, str] = {}
    for r in modelXbrl.relationshipSet(XbrlConst.dimensionDefault).modelRelationships:
        if r.fromModelObject is not None and r.toModelObject is not None:
            dimDefault[pfx.pn(r.fromModelObject.qname)] = pfx.pn(r.toModelObject.qname)

    for roleUri in sorted(set(presAll.linkRoleUris) | hasHcRoles):
        grpLocal = _safeLocal(roleUri)
        grpName = pfx.prefixFor(_documentNs(modelXbrl)) + ":group_" + grpLocal
        groups.append({"name": grpName, "groupURI": roleUri})
        roleGroups.append((roleUri, grpName))
        # The role's <definition> is the human-readable section name; emit it as the label for the
        # group AND its cube so consumers/viewers show real section names instead of the mangled
        # role-URI suffix the group name is built from. roleLabel() strips the SEC "NNNN - Type -"
        # prefix (redundant with the group tree) and keeps the IFRS/ESEF "[NNNNNN]" -- see roleLabel.
        roleDefn = roleLabel(_roleDefinition(modelXbrl, roleUri))
        if roleDefn:
            labels.append({"forObject": grpName, "language": "en", "value": roleDefn,
                           "labelType": "xbrl:label"})

        cubeName = grpName + "_Cube"
        primaryItems: list[str] = []
        axisDims: list[dict] = []
        if roleUri in hasHcRoles:  # definition-linkbase (dimensional) inference
            _inferCubeFromDefinition(modelXbrl, roleUri, pfx, domainNetworks, emit,
                                     cubeName, dimDefault, primaryItems, axisDims)
        else:                      # presentation-linkbase fallback
            presRel = modelXbrl.relationshipSet(XbrlConst.parentChild, roleUri)
            for root in presRel.rootConcepts:
                _walk(root, presRel, None, pfx, primaryItems, axisDims, domainNetworks,
                      emit, cubeName, seen=set())

        # concept core dimension: the line items become its domain
        cubeDims: list[dict] = []
        if primaryItems:
            conceptDomName = cubeName + "_ConceptDom"
            domainNetworks.append({"name": conceptDomName, "domainClass": "xbrl:conceptDomain",
                                   "relationships": [{"source": "xbrl:rootSource", "target": c}
                                                     for c in primaryItems]})
            cubeDims.append({"dimension": "xbrl:concept", "domainNetwork": conceptDomName})
        else:
            cubeDims.append({"dimension": "xbrl:concept"})
        cubeDims.extend(axisDims)
        for coreDim in ("xbrl:period", "xbrl:entity", "xbrl:unit"):
            cubeDims.append({"dimension": coreDim, "optional": True})
        cubes.append({"name": cubeName, "cubeType": "xbrl:reportCube", "cubeDimensions": cubeDims})
        if roleDefn:
            labels.append({"forObject": cubeName, "language": "en", "value": roleDefn,
                           "labelType": "xbrl:label"})

        # capture the presentation network (if any): filter to modeled objects (drops arcs
        # to/from hypercubes, which are not emitted as objects), then mark the filtered
        # graph's roots (sources that are never targets) via the xbrl:rootSource origin.
        presRel = modelXbrl.relationshipSet(XbrlConst.parentChild, roleUri)
        emitted = emit.emitted()
        frels, srcs, tgts = [], set(), set()
        for r in presRel.modelRelationships:
            if r.fromModelObject is None or r.toModelObject is None:
                continue
            s, t = pfx.pn(r.fromModelObject.qname), pfx.pn(r.toModelObject.qname)
            if s in emitted and t in emitted:
                # XbrlRelationship.order is Decimal (spec), so take the 2.1 arc's orderDecimal
                # (default 1.0) rather than .order, which is a float. It serializes as a JSON
                # number -- a whole order as an int (1, not "1.0") -- via saveableValue.
                rel = {"source": s, "target": t, "order": r.orderDecimal}
                # the arc's preferredLabel role becomes xbrl:preferredLabel, naming the label type
                # (which _conceptLabels carries for the target: tavi.md requires the target to
                # have a label of that type)
                if r.preferredLabel:
                    rel["properties"] = [{"propertyType": "xbrl:preferredLabel",
                                          "value": labelTypes.name(r.preferredLabel)}]
                frels.append(rel)
                srcs.add(s); tgts.add(t)
        if frels:
            netName = grpName + "_PreNet"
            # sorted: srcs is a set, and iterating one puts these relationships in
            # hash-randomised order, so the same input produced a different document each run
            rels = [{"source": "xbrl:rootSource", "target": n} for n in sorted(srcs - tgts)]
            rels += frels
            networks.append({"name": netName, "relationshipType": "xbrl:parent-child",
                             "relationships": rels})
            groupContents.append({"groupName": grpName, "forObject": netName})
        groupContents.append({"groupName": grpName, "forObject": cubeName})

    # ---- 2b. calculation linkbases -> summation-concept networks + the all-facts cube ----
    # A legacy calculation linkbase binds against the whole report, whereas a translated
    # network binds only against the facts of a cube it is listed in. The per-linkrole cubes
    # above constrain their concept domain to that role's line items, so associating the
    # calculations with them would both lose bindings and raise
    # oimtce:summationConceptNotInCube. Appendix B.1 of the calculation proposal instead
    # requires a cube admitting every fact of the report, which the calculations are
    # associated with; see _legacyAccommodationCube.
    calcNetNames = _calculationNetworks(modelXbrl, pfx, emit, networks, groupContents,
                                        roleGroups, calcError, groups, labels)
    # The cube is built whether or not the taxonomy defines any calculations. An XBRL 2.1
    # instance has no notion of cube membership as a condition of fact validity, and the
    # per-linkrole cubes above do not claim every fact of most reports, so without it a
    # report whose taxonomy has no calculation linkbase -- which is most inline filings --
    # has every one of its facts raise oimte:noFactSpaceForFact.
    if concepts:
        cubes.append(_legacyAccommodationCube(modelXbrl, pfx, dimensions, concepts,
                                   domainNetworks, calcNetNames, networks, cubeTypes))

    # dimensions with no domain discovered in any linkbase get a synthetic domainClass.
    for name, dim in dimensions.items():
        if "domainClass" not in dim:
            synth = name + "DomainClass"
            dim["domainClass"] = synth
            domainClasses.setdefault(synth, {"name": synth, "allowedDomainItem": "xbrl:memberObject"})

    # ---- 3. infer the group tree (section hierarchy) from role-naming conventions ----
    # A legacy DTS has no cross-role organisation; reconstruct the SEC/IFRS accordion in the
    # group tree so consumers and viewers can drill down. Category tree nodes are synthesised
    # as extra abstract groups (with labels). With neither dei nor IFRS present every group
    # is top-level (viewer falls back to a flat listing).
    modelName = moduleName or (pfx.prefixFor(_documentNs(modelXbrl)) + ":legacyModule")
    groupTreeRels, catGroups, catLabels = inferGroupTree(modelXbrl, modelName, roleGroups)
    if catGroups:
        groups.extend(catGroups)
    if catLabels:
        labels.extend(catLabels)

    # ---- 4. assemble the module ----
    # A compiled model owns the full closure across namespaces: it MUST NOT declare a
    # documentNamespacePrefix or importedTaxonomies (the base spec objects are assembled
    # into the same model, not imported).
    oim = OrderedDict()
    oim["documentInfo"] = {"documentType": _MODULE_DOCTYPE,
                           "namespaces": pfx.namespaces}
    # ---- 2d. custom arcroles -> relationshipType objects + their networks ----
    _customArcroleNetworks(modelXbrl, pfx, emit, relationshipTypes, networks, labels)
    # ---- 2e. XDT dimension-domain / domain-member / dimension-default arcs -> networks ----
    _dimensionalNetworks(modelXbrl, pfx, emit, relationshipTypes, networks, groups,
                         groupContents, labels)
    # ---- 2f. labels, once every object's kind is settled ----
    labels.extend(_conceptLabels(modelXbrl, emit.emitted(), labelTypes, pfx))
    _memberDomainClasses(domainNetworks, members)

    m = oim["xbrlModel"] = OrderedDict()
    m["name"] = modelName
    if concepts:      m["concepts"] = list(concepts.values())
    if dataTypes:     m["dataTypes"] = list(dataTypes.values())
    if dimensions:    m["dimensions"] = list(dimensions.values())
    if domainClasses: m["domainClasses"] = list(domainClasses.values())
    if members:       m["members"] = list(members.values())
    if headings:      m["headings"] = list(headings.values())
    if domainNetworks: m["domainNetworks"] = domainNetworks
    if cubes:         m["cubes"] = cubes
    if cubeTypes:     m["cubeTypes"] = cubeTypes
    if groups:        m["groups"] = groups
    groupTreeNetwork = _groupTreeNetwork(groupTreeRels, groupContents)
    if groupTreeNetwork: networks.append(groupTreeNetwork)
    if networks:      m["networks"] = networks
    if relationshipTypes: m["relationshipTypes"] = relationshipTypes
    if labelTypes.declared: m["labelTypes"] = list(labelTypes.declared.values())
    if labels:        m["labels"] = labels
    # A translated domain with xbrldt:usable="false" arcs uses the provisional xbrlx:usable, which
    # the core modules do not define, so the model carries its definition (resources/xbrlx.json).
    if any(p.get("propertyType") == "xbrlx:usable"
           for dn in domainNetworks for r in dn.get("relationships", ()) for p in r.get("properties", ())):
        m.setdefault("propertyTypes", []).append(
            {"name": "xbrlx:usable", "dataType": "xs:boolean", "definitional": False,
             "allowedObjects": ["xbrl:relationshipObject"]})
    if inlineBase:
        _inlineBaseSpecObjects(oim)
    return oim


# Spec modules whose objects a compiled model must contain (rather than import): the core
# modules, and the registry modules a translated legacy report uses (units, currencies, fact
# maps). Order is not significant; objects are merged by their key (name / forObject) so
# re-declares are idempotent.
_BASE_SPEC_RESOURCES = ("core-modules/xs-types.json", "core-modules/base.json",
                        "core-modules/quantity.json", "core-modules/types.json",
                        "core-modules/xbrla.json", "core-modules/ref.json",
                        "registry-modules/utr.json", "registry-modules/iso4217.json",
                        "registry-modules/factSource.json",
                        # their resource bundles, so a compiled model keeps the core labels
                        "core-modules/xs-labels.json", "core-modules/base-labels.json",
                        "core-modules/types-labels.json", "core-modules/ref-labels.json",
                        "registry-modules/utr-labels.json", "registry-modules/iso4217-labels.json",
                        "registry-modules/factSource-labels.json")

# Module-assembly keys that must not be folded from a base resource module into the
# compiled model (a compiled model MUST NOT carry importedTaxonomies / importMapping).
_MERGE_SKIP_KEYS = frozenset({"importedTaxonomies", "importMapping"})


# The all-facts cube's name is derived from the document namespace so it cannot collide
# with a per-linkrole cube, whose name always ends in _Cube.
#: Local name of the cube, and of the cube type marking it, that a translated legacy report
#: is given. Named for WHY it exists rather than what it contains: a legacy XBRL 2.1 instance
#: has no notion of cube membership, so a model that requires one has to accommodate it.
#:
#: Not "allFactsCube": that reads as a feature to adopt, when nobody should author one and
#: nothing should produce one but this translation. It would also invite confusion with ESEF's
#: [999999] "Line items not dimensionally qualified", which is the opposite kind of object --
#: authored by the filer to satisfy the RTS, and belonging in a cube navigator where this does
#: not.
_LEGACY_ACCOMMODATION_LOCAL = "legacyAccommodationCube"
_LEGACY_ACCOMMODATION_SUFFIX = ":" + _LEGACY_ACCOMMODATION_LOCAL


def _calculationNetworks(modelXbrl, pfx, emit, networks, groupContents, roleGroups,
                         calcError=None, groups=None, labels=None) -> list:
    """Translate the DTS's calculation linkbases into summation-concept networks.

    Appendix B of the calculation proposal: a calculation extended link role becomes one
    network object, and a calculationArc becomes a summation-concept relationship carrying the
    arc's weight as the xbrla:weight link property. Both the XBRL 2.1 and the Calculations
    1.1 arcroles translate to xbrla:summation-concept.

    Prohibited and overridden arcs are already resolved: relationshipSet() returns the
    effective relationship set, so use=prohibited arcs never reach here.

    Returns the names of the networks emitted.
    """
    groupForRole = dict((roleUri, grpName) for roleUri, grpName in roleGroups)
    emitted = emit.emitted()
    netNames = []
    calcRoles = set()
    for arcrole in XbrlConst.summationItems:
        calcRoles |= set(modelXbrl.relationshipSet(arcrole).linkRoleUris)
    for roleUri in sorted(calcRoles):
        frels, srcs, tgts = [], set(), set()
        for arcrole in XbrlConst.summationItems:
            for r in modelXbrl.relationshipSet(arcrole, roleUri).modelRelationships:
                if r.fromModelObject is None or r.toModelObject is None:
                    continue
                s, t = pfx.pn(r.fromModelObject.qname), pfx.pn(r.toModelObject.qname)
                if s not in emitted or t not in emitted:
                    continue
                # A weight that is not 1 or -1 cannot be represented: section 5.2 restricts
                # xbrla:weight to those two values. Report it rather than rounding, dropping
                # or approximating the weight, which would silently change the calculation.
                weight = r.weight
                if weight not in (1, -1):
                    if calcError is not None:
                        calcError("oimtce:invalidWeight",
                                  _("The calculation arc %(source)s to %(target)s in link role %(role)s "
                                    "has a weight of %(weight)s, which cannot be represented: "
                                    "xbrla:weight must be 1 or -1."),
                                  source=s, target=t, role=roleUri, weight=weight)
                    continue
                frels.append({"source": s, "target": t,
                              "order": r.orderDecimal,
                              "properties": [{"propertyType": "xbrla:weight",
                                              "value": "1" if weight > 0 else "-1"}]})
                srcs.add(s); tgts.add(t)
        if not frels:
            continue
        grpName = groupForRole.get(roleUri)
        if grpName is None and groups is not None:
            # a role with calculation arcs only: a group of its own, so the network's role is known
            grpName = _groupForRole(modelXbrl, pfx, roleUri, groups, groupForRole, labels)
        netName = (grpName or (pfx.prefixFor(_documentNs(modelXbrl)) + ":group_" + _safeLocal(roleUri))) + "_CalcNet"
        # xbrla:summation-concept does not have requiresRootSource, so a calculation network is
        # not anchored at xbrl:rootSource (tavi-01): its roots are its sources that are not targets
        networks.append({"name": netName, "relationshipType": "xbrla:summation-concept",
                         "relationships": frels})
        if grpName:
            groupContents.append({"groupName": grpName, "forObject": netName})
        netNames.append(netName)
    return netNames


def _legacyAccommodationCubeConcepts(modelXbrl, pfx, concepts, calcNetNames, networks) -> set:
    """The concept domain of the all-facts cube: what it must admit, not the whole taxonomy.

    The cube exists to admit every fact OF THE REPORT (appendix B.1), so where the report is
    present its concepts are known and the domain is the union of

      * the concepts of the reported facts, so every fact is admitted; and
      * the concepts named by the calculation networks associated with the cube, whether or not
        they were reported -- section 5.6 requires every concept of an associated calculation to
        be in the cube's concept domain, so a calculation naming a concept this period did not
        report would otherwise raise oimtce:summationConceptNotInCube.

    The union matters even where the two coincide, as they do on a typical SEC filing: pruning
    to reported concepts alone would fail the first filing whose calculation names an unreported
    concept.

    Where the model has NO facts -- a .xsd taxonomy entry point -- there is nothing to restrict
    to, and every concept is admitted as before so that section 5.6 holds for any calculation.
    """
    reported = set()
    for fact in getattr(modelXbrl, "facts", None) or ():
        qn = getattr(fact, "qname", None)
        if qn is None:
            continue
        name = pfx.pn(qn)
        if name in concepts:
            reported.add(name)
    if not reported:
        return set(concepts)
    calcNames = set(calcNetNames)
    for netDict in networks:
        if netDict.get("name") in calcNames:
            for relDict in netDict.get("relationships") or ():
                for endpoint in ("source", "target"):
                    endpointName = relDict.get(endpoint)
                    if endpointName in concepts:
                        reported.add(endpointName)
    return reported


def _legacyAccommodationCube(modelXbrl, pfx, dimensions, concepts, domainNetworks, calcNetNames,
                  networks, cubeTypes) -> dict:
    """Build the cube that admits every fact of the report (proposal appendix B.1).

    A legacy instance has no notion of cube membership as a condition of fact validity, and
    the per-linkrole cubes inferred from the definition and presentation linkbases will not
    claim every fact of most real filings. The translated calculations are associated with
    this cube instead, so that they bind against the whole report as they did under
    Calculations 1.1.

    The concept dimension names a domain network holding what the cube must admit -- the
    reported concepts together with those the associated calculations name (see
    _legacyAccommodationCubeConcepts), or every concept of the taxonomy where the model carries no facts.
    It cannot simply omit the domainNetwork: xbrl:reportCube declares xbrl:conceptDomain in its
    coreDomainClasses, and a cube of that type whose concept dimension names no domain
    raises oimte:missingCoreDomainNameFromCubeDimension.

    Every other dimension is optional, so a fact that omits it -- a string fact with no
    unit, a fact with no entity -- is still admitted. Every taxonomy-defined dimension MUST
    be listed: a fact cannot appear in a cube that does not define a dimension the fact
    carries, so omitting one silently drops every fact that uses it.
    """
    modelPrefix = pfx.prefixFor(_documentNs(modelXbrl))
    cubeName = modelPrefix + _LEGACY_ACCOMMODATION_SUFFIX
    cubeTypeName = cubeName + "Type"
    # A model-defined cube type, so the model says what this cube is instead of leaving a
    # consumer to infer it. It derives from xbrl:reportCube and adds nothing but identity --
    # the marker IS the point. A reserved type would let consumers match one QName across
    # models rather than a local name; that is a specification question and this does not
    # block on it, since such a type would simply become this one's baseCubeType.
    cubeTypes.append({"name": cubeTypeName, "baseCubeType": "xbrl:reportCube"})
    allConceptsDom = cubeName + "_ConceptDom"
    domainConcepts = _legacyAccommodationCubeConcepts(modelXbrl, pfx, concepts, calcNetNames, networks)
    domainNetworks.append({"name": allConceptsDom, "domainClass": "xbrl:conceptDomain",
                           "relationships": [{"source": "xbrl:rootSource", "target": c}
                                             for c in sorted(domainConcepts)]})
    cubeDims = [{"dimension": "xbrl:concept", "domainNetwork": allConceptsDom}]
    for coreDim in ("xbrl:period", "xbrl:entity", "xbrl:unit", "xbrl:language"):
        cubeDims.append({"dimension": coreDim, "optional": True})
    for dimName in sorted(dimensions):
        cubeDims.append({"dimension": dimName, "optional": True})
    cube = {"name": cubeName,
            "cubeType": cubeTypeName,
            "cubeDimensions": cubeDims}
    # cubeNetworks is a non-empty set: a taxonomy with no calculations lists none, and the
    # property must then be absent rather than an empty array (oimte:invalidEmptySet).
    if calcNetNames:
        cube["cubeNetworks"] = list(calcNetNames)
    return cube


def _inlineBaseSpecObjects(oim: OrderedDict) -> None:
    """Fold the base spec resource modules' objects and namespaces into the compiled
    model, so xs:/xbrlr:/xbrl: datatypes and base objects (xbrl:conceptDomain,
    xbrl:parent-child, xbrl:reportCube, ...) resolve without an import."""
    import os, json
    m = oim["xbrlModel"]
    namespaces = oim["documentInfo"]["namespaces"]
    resourcesDir = os.path.join(os.path.dirname(__file__), "resources")
    seenKeys: dict[str, set] = {}
    for fname in _BASE_SPEC_RESOURCES:
        path = os.path.join(resourcesDir, fname)
        try:
            with open(path) as fh:
                base = json.load(fh)
        except (OSError, ValueError):
            continue
        for p, ns in (base.get("documentInfo", {}).get("namespaces", {}) or {}).items():
            namespaces.setdefault(p, ns)
        for key, val in (base.get("xbrlModel", {}) or {}).items():
            if not isinstance(val, list) or key in _MERGE_SKIP_KEYS:
                continue
            target = m.setdefault(key, [])
            if not isinstance(target, list):
                continue
            keyset = seenKeys.setdefault(key, {_objKey(o) for o in target})
            for obj in val:
                k = _objKey(obj)
                if k is None or k not in keyset:
                    target.append(obj)
                    if k is not None:
                        keyset.add(k)
    # A compiled model is resolved and holds no extending objects, so the group tree
    # relationships go into the inlined xbrl:groupTree network itself.
    networks = m.get("networks") or []
    groupTree = next((n for n in networks if n.get("name") == "xbrl:groupTree"), None)
    if groupTree is not None:
        for ntwk in [n for n in networks if n.get("extends") == "xbrl:groupTree"]:
            groupTree.setdefault("relationships", []).extend(ntwk.get("relationships", ()))
            networks.remove(ntwk)


def _objKey(obj):
    """Dedup key for a merged object: its name (referencable) or forObject (tag)."""
    if not isinstance(obj, dict):
        return None
    return obj.get("name") or obj.get("forObject")


def _walk(concept, presRel, parentAxis, pfx, primaryItems, axisDims, domainNetworks,
          emit, cubeName, seen) -> None:
    """Preorder walk of a presentation subtree, classifying nodes into the cube."""
    if concept in seen:
        return
    seen.add(concept)
    isAxis = getattr(concept, "isDimensionItem", False)
    if isAxis:
        axisName = pfx.pn(concept.qname)
        if getattr(concept, "isTypedDimension", False):
            typedDT = _typedDataType(concept, pfx, emit)
            domCls = axisName + "DomainClass"
            emit.setDimensionDomain(axisName, domCls)
            emit.domainClassTyped(domCls, typedDT)
            axisDims.append({"dimension": axisName, "domainDataType": typedDT, "optional": True})
            return
        memberQNs: list[str] = []
        domRoot = None
        for rel in presRel.fromModelObject(concept):
            child = rel.toModelObject
            if child is None:
                continue
            childName = pfx.pn(child.qname)
            if domRoot is None:
                domRoot = childName  # first child under the axis is the domain root
                emit.domainClass(domRoot)
            else:
                memberQNs.append(childName)
                emit.member(childName)
        if domRoot is None:  # axis with no children: open dimension, no domain network
            axisDims.append({"dimension": axisName, "optional": True})
            return
        emit.setDimensionDomain(axisName, domRoot)
        domNetName = f"{cubeName}_{concept.qname.localName}_Dom"
        # tavi-01: the domain class is not part of the hierarchy; the top-level members are
        # network roots, the targets of relationships from xbrl:rootSource
        dn = {"name": domNetName, "domainClass": domRoot}
        if memberQNs:
            dn["relationships"] = [{"source": "xbrl:rootSource", "target": mQn} for mQn in memberQNs]
        domainNetworks.append(dn)
        axisDims.append({"dimension": axisName, "domainNetwork": domNetName, "optional": True})
        return  # members already consumed; don't descend further as line items
    # primary line item (non-abstract concept under no axis)
    if not getattr(concept, "isAbstract", False) and parentAxis is None:
        nm = pfx.pn(concept.qname)
        if nm not in primaryItems:
            primaryItems.append(nm)
    for rel in presRel.fromModelObject(concept):
        if rel.toModelObject is not None:
            _walk(rel.toModelObject, presRel, parentAxis, pfx, primaryItems, axisDims,
                  domainNetworks, emit, cubeName, seen)


def _inferCubeFromDefinition(modelXbrl, roleUri, pfx, domainNetworks, emit, cubeName,
                             dimDefault, primaryItems, axisDims) -> None:
    """Infer a cube from a linkrole's DEFINITION (xbrldt) arcs:

      primaryItem --all/notAll--> hypercube --hypercube-dimension--> axis
      axis --dimension-domain--> domain --domain-member*--> members

    Primary line items are the hasHypercube source and its domain-member descendants; each
    explicit axis contributes a cubeDimension backed by a domainNetwork of its members. A
    dimension carrying a dimension-default is emitted optional (undimensioned facts are
    included in the cube as the default member).

    The traversal follows ``xbrldt:targetRole``: each hop is looked up in the PREVIOUS
    relationship's ``consecutiveLinkrole`` (its targetRole, else its own linkrole) rather
    than being pinned to ``roleUri``. A dimensional network legitimately spans linkroles --
    SEC's `oef` taxonomy targetRoles ``dei:LegalEntityAxis`` into a series-only role, so a
    role-scoped lookup found no dimension-domain and emitted that axis as an open dimension
    with no members. This mirrors the XDT traversal in validate/ESEF/Dimensions.py."""
    hasHc = modelXbrl.relationshipSet(XbrlConst.all, roleUri)
    notAll = modelXbrl.relationshipSet(XbrlConst.notAll, roleUri)
    # domain-member is queried unrestricted for the first primary-item hop and then per
    # consecutiveLinkrole; hypercube-dimension / dimension-domain are queried per the
    # consecutiveLinkrole of the arc that reached them.
    allDomMemSet = modelXbrl.relationshipSet(XbrlConst.domainMember)
    seenAxis = set()
    for hasRel in list(hasHc.modelRelationships) + list(notAll.modelRelationships):
        prim, hc = hasRel.fromModelObject, hasRel.toModelObject
        if prim is None or hc is None:
            continue
        primNodes = [prim]
        for dmRel in allDomMemSet.fromModelObject(prim):
            # A domain-member arc extends the primary items when it is CONSECUTIVE to the
            # hasHypercube arc, i.e. the arc's own linkrole is the hasHypercube arc's
            # consecutiveLinkrole -- not the reverse. The distinction only shows up when
            # targetRole is in play, and SEC's `oef` relies on it: HoldingsAbstract's
            # domain-member arc sits in the hypercube's role but targetRoles into
            # HoldingMeasureOnly, where the oef:Pct* line items actually hang off
            # HoldingsLineItems.
            if dmRel.linkrole == hasRel.consecutiveLinkrole and dmRel.toModelObject is not None:
                primNodes.append(dmRel.toModelObject)
                primNodes.extend(_descendConsecutive(modelXbrl, XbrlConst.domainMember,
                                                     dmRel.toModelObject, dmRel.consecutiveLinkrole))
        for node in primNodes:
            if not getattr(node, "isAbstract", False):
                nm = pfx.pn(node.qname)
                if nm not in primaryItems:
                    primaryItems.append(nm)
        _unionPresentedLineItems(modelXbrl, hasRel.linkrole, primNodes, pfx, emit, primaryItems)
        for hd in modelXbrl.relationshipSet(XbrlConst.hypercubeDimension,
                                            hasRel.consecutiveLinkrole).fromModelObject(hc):
            axis = hd.toModelObject
            if axis is None or axis in seenAxis:
                continue
            seenAxis.add(axis)
            axisName = pfx.pn(axis.qname)
            optional = axisName in dimDefault
            if getattr(axis, "isTypedDimension", False):
                typedDT = _typedDataType(axis, pfx, emit)
                domCls = axisName + "DomainClass"
                emit.setDimensionDomain(axisName, domCls)
                emit.domainClassTyped(domCls, typedDT)
                axisDims.append({"dimension": axisName, "domainDataType": typedDT, "optional": optional})
                continue
            domRoot = None
            edges: list[tuple] = []
            seenDom: set = set()
            for dd in modelXbrl.relationshipSet(XbrlConst.dimensionDomain,
                                                hd.consecutiveLinkrole).fromModelObject(axis):
                dom = dd.toModelObject
                if dom is None:
                    continue
                domName = pfx.pn(dom.qname)
                emit.domainClass(domName)
                if domRoot is None:
                    domRoot = domName
                _walkDomain(modelXbrl, dom, dd.consecutiveLinkrole, pfx, emit, edges, seenDom)
            if domRoot is None:  # no dimension-domain: open dimension, no domain network
                axisDims.append({"dimension": axisName, "optional": optional})
                continue
            emit.setDimensionDomain(axisName, domRoot)
            domNetName = f"{cubeName}_{axis.qname.localName}_Dom"
            dn = {"name": domNetName, "domainClass": domRoot}
            if edges:
                # relationships from the domain (now the domain class) become network roots
                dn["relationships"] = [
                    {"source": "xbrl:rootSource" if s == domRoot else s, "target": t} if usable else
                    {"source": "xbrl:rootSource" if s == domRoot else s, "target": t,
                     "properties": [{"propertyType": "xbrlx:usable", "value": False}]}
                    for s, t, usable in edges]
            domainNetworks.append(dn)
            axisDims.append({"dimension": axisName, "domainNetwork": domNetName, "optional": optional})


def _unionPresentedLineItems(modelXbrl, roleUri, primNodes, pfx, emit, primaryItems) -> None:
    """Add the presentation descendants of the hypercube's primary items to ``primaryItems``.

    A definition linkbase need not enumerate every reportable concept: XBRL 2.1 does not
    require a fact's concept to be a primary item of any hypercube (and SEC's XBRL guide does
    not require dimensions at all), so the presentation linkbase is the available fallback for
    what a table actually contains. Only EDGAR and ESEF require a reported concept to appear
    in the presentation linkbase, so this can only ADD to what the definition linkbase already
    established -- never replace it.

    Anchoring the descent to nodes ALREADY in the hypercube's primary-item closure is what
    keeps the fallback honest: a concept presented UNDER the table's LineItems is a line item
    of that cube, while a concept presented as a SIBLING of the table is deliberately outside
    it. FERC's Form 6 depends on that distinction -- ferc:StatisticsOfOperationsLineItems
    carries the enumerated line items, while ferc:NumberOfBarrelMilesOnTrunkLinesOf* sit
    beside the table under ferc:ScheduleStatisticsOfOperationsAbstract (which has no
    definition arcs at all) and legitimately have no fact space. SEC's oef presents
    oef:PerformancePastDoesNotIndicateFuture under oef:ShareholderReportLineItems, which IS in
    the closure, so it belongs to the ShareholderReport cube.
    """
    presRel = modelXbrl.relationshipSet(XbrlConst.parentChild, roleUri)
    if not presRel.modelRelationships:
        return

    def walk(concept, seen) -> None:
        if concept in seen:
            return
        seen.add(concept)
        kind = _classify(concept)
        if kind == "dimension":
            return  # an axis subtree is that axis's domain and members, not line items
        # a hypercube (Table) node is not a line item but IS descended through: an SEC
        # presentation tree nests the axes and the LineItems under the Table
        if kind == "concept" and not getattr(concept, "isAbstract", False):
            nm = pfx.pn(concept.qname)
            if nm not in primaryItems and nm not in emit.members and nm not in emit.domainClasses:
                primaryItems.append(nm)
        for rel in presRel.fromModelObject(concept):
            if rel.toModelObject is not None:
                walk(rel.toModelObject, seen)

    seen: set = set()
    for node in primNodes:
        walk(node, seen)


def _descendConsecutive(modelXbrl, arcrole, node, elr, seen=None) -> list:
    """All descendants of ``node`` reachable by ``arcrole``, starting in linkrole ``elr`` and
    following ``xbrldt:targetRole``: each hop is looked up in the previous relationship's
    ``consecutiveLinkrole`` (preorder, cycle-guarded)."""
    seen = seen if seen is not None else set()
    out = []
    for rel in sorted(modelXbrl.relationshipSet(arcrole, elr).fromModelObject(node),
                      key=lambda r: r.order or 0):
        c = rel.toModelObject
        if c is not None and c not in seen:
            seen.add(c)
            out.append(c)
            out.extend(_descendConsecutive(modelXbrl, arcrole, c, rel.consecutiveLinkrole, seen))
    return out


def _walkDomain(modelXbrl, node, elr, pfx, emit, edges, seen) -> None:
    """Collect parent->child domain-member edges (and register members) under ``node``,
    starting in linkrole ``elr`` and following ``xbrldt:targetRole`` on each hop.

    Each edge carries the arc's ``xbrldt:usable``. An unusable arc reaches a structural
    heading -- it shapes the domain subtree but its target is not assignable as a fact's
    dimension member -- so the edge is emitted with the spec's ``xbrl:usable`` relationship
    property (see isUsableRelationship in XbrlCube). Usability rides on the RELATIONSHIP, not
    the member, so a heading that is unusable on one branch stays usable on another.

    A member reached a second time keeps its edge but is not descended again: the domain
    network then shows the member under both parents, as the directed relationship set has it.
    Dropping the edge made a tangled domain (an undirected cycle, which XDT permits and EDGAR
    rejects) look like a tree."""
    for rel in sorted(modelXbrl.relationshipSet(XbrlConst.domainMember, elr).fromModelObject(node),
                      key=lambda r: r.order or 0):
        c = rel.toModelObject
        if c is None:
            continue
        if c in seen:
            edges.append((pfx.pn(node.qname), pfx.pn(c.qname), rel.isUsable))
            continue
        seen.add(c)
        cn = pfx.pn(c.qname)
        emit.member(cn)
        edges.append((pfx.pn(node.qname), cn, rel.isUsable))
        _walkDomain(modelXbrl, c, rel.consecutiveLinkrole, pfx, emit, edges, seen)


def _documentNs(modelXbrl) -> str:
    """The target namespace of the entry schema, used for synthesised group/module names."""
    for doc in getattr(modelXbrl, "urlDocs", {}).values() if hasattr(modelXbrl, "urlDocs") else []:
        tns = getattr(doc, "targetNamespace", None)
        if tns:
            return tns
    md = getattr(modelXbrl, "modelDocument", None)
    return getattr(md, "targetNamespace", None) or "http://example.com/legacy"


#: Longest synthesised local name before it is abbreviated. Names derive from extended-link role
#: URIs, which SEC filers make long and highly similar.
_MAX_SYNTHESISED_LOCAL = 60


def _safeLocal(uri: str) -> str:
    """An NCName-safe local name for a synthesised object, derived from an extended-link role URI.

    Truncation alone is not injective, and SEC role names differ late: "...ByComponentDetail" and
    "...ByComponentParentheticalDetail" share their first 60 characters, so both collapsed onto one
    name and the loader then emitted two groups, two cubes, two domain networks and two labels all
    called the same thing -- reported as oimte:duplicateItemsInSet and oimte:duplicateLabelObject,
    with the two distinct presentation groups silently merged in the views.

    A name short enough to keep is returned unchanged, so nothing that already fitted moves. One
    that must be abbreviated carries a digest of the full name, which restores uniqueness.
    """
    import re, hashlib
    local = re.sub(r"\W+", "_", uri.rpartition("/")[2] or uri)
    if len(local) <= _MAX_SYNTHESISED_LOCAL:
        return local
    digest = hashlib.sha1(local.encode("utf-8")).hexdigest()[:6]
    return "{}_{}".format(local[:_MAX_SYNTHESISED_LOCAL - len(digest) - 1], digest)


def _roleDefinition(modelXbrl, roleUri: str) -> Optional[str]:
    """The human-readable <definition> of an extended-link role (roleType) -- e.g. the
    "[110000] Statement of financial position" title -- used to label the group and cube derived
    from that role. Returns None when the role declares no definition."""
    for roleType in modelXbrl.roleTypes.get(roleUri, ()) or ():
        defn = getattr(roleType, "definition", None)
        if defn and defn.strip():
            return defn.strip()
    return None


# ============================================================================
# ==== PROOF OF CONCEPT: legacy XBRL 2.1 DTS wiring  (grep: POC-LEGACY-DTS) ===
# ============================================================================
# Everything below, plus the two call sites tagged "POC-LEGACY-DTS" in
# __init__.py (importMapping sniff) and FactPipeline.py (factSource DTS
# discovery), is throwaway scaffolding to demonstrate loading a legacy DTS as a
# compiled model alongside OIM objects. To remove: delete this block and the two
# tagged call sites. No other code depends on it.
#
#   Scenario A: a factSource/factMap references an XBRL 2.1 report (xBRL-XML or
#               inline); its schemaRef/linkbaseRef discovery point is compiled to
#               a compiled model presented alongside the loaded facts.
#   Scenario B: an importMapping entry resolves to an .xsd/.xml; it is sniffed as
#               a legacy XBRL 2.1 DTS discovery point and compiled in place of an
#               OIM import.
# ============================================================================

_POC_LEGACY_EXTS = ("xsd", "xml", "xhtml", "htm", "html")

# Reentrancy guard: True while the compiler is re-loading a DTS through the normal 2.1
# infrastructure, so the plugin's pull-loader does NOT re-claim those documents (which
# would recurse). Set only around the internal ModelXbrl.load in the entry-point path.
_pocInLegacyDiscovery = False


def pocIsLegacyEntryPoint(filepath) -> bool:
    """POC: should the plugin claim ``filepath`` as a legacy XBRL 2.1 taxonomy entry
    point to load directly into the XbrlModel model? Only a schema (.xsd), and never
    while the compiler is itself discovering a DTS (the reentrancy guard)."""
    if _pocInLegacyDiscovery or not filepath:
        return False
    return str(filepath).split("?", 1)[0].lower().endswith(".xsd")


def pocLoadLegacyAsEntry(cntlr, modelXbrl, filepath, mappedUri):
    """POC: load a legacy XBRL 2.1 entry point directly into ``modelXbrl`` as an OIM
    compiled model (standalone, base inlined), so it appears in the XbrlModel views with
    no shim JSON. Returns the ModelDocument (or None). Discovery of the DTS runs through
    the normal infrastructure under the reentrancy guard."""
    global _pocInLegacyDiscovery
    from arelle import ModelXbrl as _ModelXbrl
    legacyMx = None
    _pocInLegacyDiscovery = True
    try:
        legacyMx = _ModelXbrl.load(cntlr.modelManager, filepath,
                                   _("POC legacy XBRL 2.1 entry-point discovery"))
    finally:
        _pocInLegacyDiscovery = False
    if legacyMx is None or not getattr(legacyMx, "qnameConcepts", None):
        if legacyMx is not None:
            legacyMx.close()
        return None
    try:
        moduleDict = legacyTaxonomyToOimModule(legacyMx, inlineBase=True,
                                               calcError=modelXbrl.error)
        from . import loadXbrlModule  # lazy: avoid import cycle with the package
        return loadXbrlModule(cntlr, modelXbrl.error, modelXbrl.warning, modelXbrl,
                              moduleDict, mappedUri or filepath)
    finally:
        legacyMx.close()


def pocIsLegacyDtsRef(url) -> bool:
    """POC: crude sniff -- treat an .xsd/.xml/.xhtml/.htm(l) reference as a legacy
    XBRL 2.1 DTS discovery point. OIM taxonomy documents (.json/.cbor) never match,
    so they take the normal path."""
    if not url:
        return False
    stem = str(url).split("?", 1)[0].split("#", 1)[0]
    return stem.rsplit(".", 1)[-1].lower() in _POC_LEGACY_EXTS


def _legacyDtsAlreadyPresent(legacyMx, targetModelXbrl) -> bool:
    """True when every item and tuple concept the legacy DTS defines (outside the XBRL
    2.1 / XDT namespaces) already resolves in the target model, as it does when the
    report's taxonomy was imported as a compiled model. Nothing is then missing."""
    present = getattr(targetModelXbrl, "namedObjects", None) or {}
    ownConcepts = [qn for qn, concept in legacyMx.qnameConcepts.items()
                   if not XbrlConst.isStandardNamespace(qn.namespaceURI)
                   and (concept.isItem or concept.isTuple)]
    return bool(ownConcepts) and all(qn in present for qn in ownConcepts)


def _dropPresentObjects(targetModelXbrl, moduleDict) -> int:
    """Remove from a compiled ``moduleDict`` every named object whose name already
    resolves in the target model, and every label whose (forObject, labelType,
    language) the target model already has. Unnamed objects other than labels, such
    as extending objects, are kept. Returns the number of objects left."""
    from arelle.ModelValue import qname
    nsMap = moduleDict.get("documentInfo", {}).get("namespaces", {})
    def toQn(prefixed):
        if not isinstance(prefixed, str) or ":" not in prefixed:
            return None
        ns = nsMap.get(prefixed.partition(":")[0])
        return qname(ns, prefixed) if ns else None
    present = getattr(targetModelXbrl, "namedObjects", None) or {}
    labelKeys = {(lbl.forObject, lbl.labelType, lbl.language)
                 for module in (getattr(targetModelXbrl, "xbrlModels", None) or {}).values()
                 for lbl in (getattr(module, "labels", None) or ())}
    left = 0
    xbrlModel = moduleDict.get("xbrlModel", {})
    for prop, objs in list(xbrlModel.items()):
        if not isinstance(objs, list):
            continue
        kept = []
        for obj in objs:
            if isinstance(obj, dict):
                if "name" in obj:
                    if toQn(obj["name"]) in present:
                        continue
                elif prop == "labels":
                    if (toQn(obj.get("forObject")), toQn(obj.get("labelType")),
                            obj.get("language")) in labelKeys:
                        continue
            kept.append(obj)
        if kept:
            xbrlModel[prop] = kept
            left += len(kept)
        else:
            del xbrlModel[prop]
    return left


def pocCompileLegacyDts(cntlr, targetModelXbrl, error, warning, url,
                        moduleName=None, onlyMissing=False):
    """POC: discover the legacy XBRL 2.1 DTS reachable from ``url`` (a schema,
    linkbase, or instance entry point), compile it to a compiled model via
    ``legacyTaxonomyToOimModule``, and load that compiled model into
    ``targetModelXbrl`` as though it had been imported. Returns the ModelDocument
    (or None on failure). The transient DTS ModelXbrl is discarded afterwards.

    ``onlyMissing`` (a fact source's own DTS, tavi-03 HF note on legacy DTS discovery):
    only the portion of the DTS not already present in the model from prior imports is
    added. When every concept of the DTS already resolves, nothing is compiled; otherwise
    objects already present are dropped from the compiled module before it is loaded."""
    from arelle import ModelXbrl as _ModelXbrl
    global _pocInLegacyDiscovery
    legacyMx = None
    try:
        _pocInLegacyDiscovery = True  # suppress the pull-loader re-claiming this DTS
        try:
            legacyMx = _ModelXbrl.load(cntlr.modelManager, url,
                                       _("POC legacy XBRL 2.1 DTS discovery"))
        finally:
            _pocInLegacyDiscovery = False
        if legacyMx is None or not getattr(legacyMx, "qnameConcepts", None):
            error("arelle:pocLegacyDtsNotDiscovered",
                  _("POC: no XBRL 2.1 DTS could be discovered at %(url)s"), url=url)
            return None
        if onlyMissing and _legacyDtsAlreadyPresent(legacyMx, targetModelXbrl):
            return None  # the report's taxonomy is already in the model: nothing to add
        # inlineBase=False: the host importing model already provides the base spec
        # objects (xbrl:base and the other core modules), so inlining them here would
        # duplicate the base labels.
        moduleDict = legacyTaxonomyToOimModule(legacyMx, inlineBase=False, calcError=error)
        if onlyMissing and not _dropPresentObjects(targetModelXbrl, moduleDict):
            return None  # every object compiled from the DTS is already present
        if moduleName is not None:
            # the importer named this taxonomy (importMapping key): the compiled
            # module MUST carry that exact name, and its prefix MUST be bound so the
            # name QName resolves and matches the resolver's name check.
            moduleDict["xbrlModel"]["name"] = str(moduleName)
            pfx, ns = getattr(moduleName, "prefix", None), getattr(moduleName, "namespaceURI", None)
            if pfx and ns:
                moduleDict["documentInfo"]["namespaces"].setdefault(pfx, ns)
        from . import loadXbrlModule  # lazy: avoid import cycle with the package
        return loadXbrlModule(cntlr, error, warning, targetModelXbrl, moduleDict, url)
    except Exception as ex:  # POC: never let discovery break the host load
        error("arelle:pocLegacyDtsError",
              _("POC: error compiling legacy DTS at %(url)s: %(error)s"),
              url=url, error=str(ex))
        return None
    finally:
        if legacyMx is not None:
            try:
                legacyMx.close()
            except Exception:
                pass
# ==== END POC-LEGACY-DTS ====================================================
