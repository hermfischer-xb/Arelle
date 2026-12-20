'''
See COPYRIGHT.md for copyright information.

Reachability pruning for SaveModel (PRUNE / REPORT save modes).

A serialized compiled model may legitimately be a *partial* model. Two closures are useful
(see oim-taxonomy/documentation/COMPILED_MODEL_SERIALIZATION_SCOPE.md for why -- fact-set
export, licensing of copyrighted base taxonomies such as US-GAAP/IFRS):

  * PRUNE  -- the interpretation-minimal closure: only the taxonomy objects required to
              *interpret* the reported facts (their concepts, dimensions, members, units and
              the datatype closure of those), plus the labels/references attached to them.
              Presentation/structure objects (networks, cubes, groups, the group tree, headings)
              are dropped -- a self-describing fact carries its own dimensions.
  * REPORT -- the semantic/consumable closure: the PRUNE closure PLUS the presentation
              networks and cubes that organise the reported facts, and the reporting-structure
              groups + group tree that section them (with `includeNetworks=True`). Empty abstract
              subgroups -- sections that organise no reported fact -- are dropped like any other
              unused object, and group tree relationships to dropped objects are filtered, so the
              emitted section tree stays connected and dangling-free.

`pruneClosure(model, includeNetworks)` returns the set of retained object QNames (the
reachability closure; `includeNetworks=True` adds the REPORT structure). `pruneSkip(obj,
retained, reportMode)` classifies a single serialized object as keep/drop so SaveModel's
serializer can filter module object collections. When `retained is None` (FULL mode) nothing
is pruned.
'''
from arelle.ModelValue import qname, QName
from .XbrlConst import qnXbrlGroupTree


def _isGroupTreeNetwork(net):
    return getattr(net, "name", None) == qnXbrlGroupTree or getattr(net, "extends", None) == qnXbrlGroupTree

# Object classes filtered by fact-reachability closure membership (kept iff name in closure).
_CLOSURE_CLASSES = frozenset({
    "XbrlConcept", "XbrlMember", "XbrlDimension", "XbrlUnit", "XbrlQuantityType",
    "XbrlDataType", "XbrlTransform", "XbrlDomainClass"})

# Tag objects kept iff their target object (forObject / forObjects) is in the closure.
_FOROBJECT_CLASSES = frozenset({"XbrlLabel", "XbrlReference"})

# Presentation / structure objects dropped in a partial model: they organise or lay out the
# taxonomy but are not needed to interpret a self-describing fact (which carries its full
# dimensions). Networks touching retained concepts are re-added by REPORT mode (decision 4a).
_DROP_CLASSES = frozenset({
    "XbrlDomainNetwork", "XbrlNetwork", "XbrlCube", "XbrlGroup", "XbrlHeading"})

# Type-definition objects: kept iff something retained refers to them. These were formerly
# always kept on the grounds of being small, which holds for a large filing and badly fails for
# a small one -- a two-fact model emitted 67 property types to use 2, and unreferenced type
# definitions were 44% of the serialized bytes. pruneClosure follows the references that reach
# them (a concept's properties, a label's labelType, a network's relationshipTypeName, ...).
_TYPEDEF_CLASSES = frozenset({
    "XbrlPropertyType", "XbrlLabelType", "XbrlReferenceType", "XbrlRelationshipType",
    "XbrlCubeType", "XbrlCollectionType", "XbrlModuleType"})

# Everything else (facts, footnotes, factMaps/factSources/factLocatorTypes -- retained
# deliberately as the chain by which a consumer locates the source document -- entities,
# impliedObjects, ...) is always kept.


# Relationship-bearing collections walked for REPORT-mode network inclusion (decision 4a).
# The group tree (xbrl:groupTree and the networks extending it) is excluded: it is retained by
# content below, not wholesale.
_NETWORK_COLLECTIONS = ("networks", "domainNetworks", "cubes")


def pruneClosure(txmyMdl, includeNetworks=False):
    """ Build the fact-reachability closure: the set of object QNames a consumer needs to
        interpret the reported facts. Seeded from each fact's dimensions / qualifier
        (dimensions + their concept/member/unit values) and transformation, then expanded
        transitively over datatype, domain-class and unit-datatype references to a fixpoint.

        includeNetworks (REPORT mode, decision 4a): additionally retain any presentation /
        definition network (network, domainNetwork) whose relationships touch
        a retained object, pulling in ALL that network's relationship endpoints (concepts, members,
        headings) so the network is complete and self-consistent (no dangling references). Cubes are
        handled separately (cubeTouches / retainCube): a cube carries no flat relationships list, so
        it is retained iff its concept dimension's domain lists a retained (reported) concept -- or,
        for an open concept dimension, any of its explicit dimensions / domain networks / cube
        networks is retained -- and retaining it pulls in its cube dimensions, their domain networks
        and its cube networks (whose endpoints the network loop then follows to a fixpoint).

        The reporting structure (groups + the xbrl:groupTree network) is retained by content, not
        wholesale: a group is kept iff the group tree relates it to retained content (a retained
        network/cube) or it is an ancestor of such a group; an empty abstract subgroup that organizes
        no reported fact is dropped like any other unused object. Group tree relationships to dropped
        objects are filtered in pruneSkip (kept iff the target is retained), so the emitted tree stays
        connected and dangling-free.
    """
    named = txmyMdl.namedObjects
    pfxns = txmyMdl.prefixedNamespaces
    retained = set()
    frontier = []

    def add(qn):
        if isinstance(qn, str):
            qn = qname(qn, pfxns)
        if isinstance(qn, QName) and qn not in retained:
            retained.add(qn)
            frontier.append(qn)

    def drain():
        # transitive expansion over object references to a fixpoint
        while frontier:
            obj = named.get(frontier.pop())
            if obj is None:
                continue
            cls = type(obj).__name__
            if cls == "XbrlConcept":
                add(obj.dataType)
                add(getattr(obj, "quantityType", None))
            elif cls == "XbrlDataType":
                add(getattr(obj, "baseType", None))
            elif cls == "XbrlDimension":
                add(getattr(obj, "domainClass", None))
                for ct in getattr(obj, "cubeTypes", None) or ():
                    add(ct)
            elif cls == "XbrlMember":
                for dc in getattr(obj, "domainClasses", None) or ():
                    add(dc)
            elif cls == "XbrlDomainClass":
                add(getattr(obj, "allowedDomainItem", None))
            elif cls == "XbrlUnit":
                add(getattr(obj, "quantity", None))
            elif cls == "XbrlQuantityType":
                add(getattr(obj, "base", None))
                for qtQn in tuple(obj.numeratorQuantities or ()) + tuple(obj.denominatorQuantities or ()):
                    add(qtQn)
                for entry in obj.allowedUnits or ():
                    for compQn in tuple(entry.numeratorComponents or ()) + tuple(entry.denominatorComponents or ()):
                        add(compQn)
            # -- type definitions the retained object depends on --------------------------
            # Without these the type-definition collections have to be emitted wholesale.
            # On a large filing that is a rounding error; on a small one it dominates -- a
            # two-fact model was emitting 67 property types to use 2, and the unreferenced
            # type definitions were 44% of the file.
            elif cls == "XbrlPropertyType":
                add(getattr(obj, "dataType", None))
                add(getattr(obj, "enumerationDomain", None))
            elif cls == "XbrlLabelType":
                add(getattr(obj, "formatType", None))
            elif cls == "XbrlReferenceType":
                for pt in (getattr(obj, "allowedProperties", None) or ()):
                    add(pt)
                for pt in (getattr(obj, "requiredProperties", None) or ()):
                    add(pt)
            elif cls == "XbrlRelationshipType":
                for pt in (getattr(obj, "allowedLinkProperties", None) or ()):
                    add(pt)
                for pt in (getattr(obj, "requiredLinkProperties", None) or ()):
                    add(pt)
            elif cls == "XbrlCubeType":
                for dimObj in getattr(obj, "cubeDimensions", None) or ():
                    add(getattr(dimObj, "dimension", None))
            if cls != "XbrlPropertyType":
                # any object may carry properties, each naming a propertyType
                for propObj in getattr(obj, "properties", None) or ():
                    add(getattr(propObj, "property", None))

    # ---- seed from the reported facts ----
    for module in txmyMdl.xbrlModels.values():
        for fact in getattr(module, "facts", None) or ():
            for dims in (fact.dimensions, fact.qualifier):
                for dimKey, dimVal in (dims or {}).items():
                    add(dimKey) # the dimension object (core or explicit)
                    if isinstance(dimVal, str):
                        vq = qname(dimVal, pfxns)
                        if isinstance(vq, QName) and vq in named:
                            add(vq) # concept / member / unit value
                    elif isinstance(dimVal, QName) and dimVal in named:
                        add(dimVal)
            if fact.valueSource is not None:
                add(fact.valueSource.transformation)
    drain()

    # ---- types the retained content refers to ------------------------------------------
    # Labels and references are retained by forObject (not by name), and networks and cubes by
    # the report-mode pass below, so the types they name are seeded from those objects rather
    # than reached by the drain above. Called again after the network pass for the same reason.
    def addTypesOfRetainedContent():
        for module in txmyMdl.xbrlModels.values():
            for labelObj in getattr(module, "labels", None) or ():
                if getattr(labelObj, "forObject", None) in retained:
                    add(getattr(labelObj, "labelType", None))
            for refObj in getattr(module, "references", None) or ():
                if any(fo in retained for fo in (getattr(refObj, "forObjects", None) or ())):
                    add(getattr(refObj, "referenceType", None))
                    # a reference carries its content as properties (ref:Status, ref:Name, ...),
                    # each naming a propertyType that must travel with it
                    for propObj in getattr(refObj, "properties", None) or ():
                        add(getattr(propObj, "property", None))
            for coll in ("networks", "domainNetworks"):
                for netObj in getattr(module, coll, None) or ():
                    if getattr(netObj, "name", None) in retained:
                        add(getattr(netObj, "relationshipTypeName", None))
                        for relObj in getattr(netObj, "relationships", None) or ():
                            for propObj in getattr(relObj, "properties", None) or ():
                                add(getattr(propObj, "property", None))
            for cubeObj in getattr(module, "cubes", None) or ():
                if getattr(cubeObj, "name", None) in retained:
                    add(getattr(cubeObj, "cubeType", None))
        drain()
    addTypesOfRetainedContent()

    # ---- REPORT: include networks touching retained objects (+ their full endpoint set) ----
    if includeNetworks:
        networkObjs = [net for module in txmyMdl.xbrlModels.values()
                       for coll in _NETWORK_COLLECTIONS
                       for net in getattr(module, coll, None) or ()
                       if not _isGroupTreeNetwork(net)]
        cubeObjs = [cube for module in txmyMdl.xbrlModels.values()
                    for cube in getattr(module, "cubes", None) or ()]

        def cubeTouches(cube):
            # A cube is relevant to the reported facts iff its concept dimension's domain lists a
            # retained (reported) concept -- or, when its concept dimension is open (no domainNetwork),
            # any of its explicit dimensions / domainNetworks / cubeNetworks is already retained. Cubes
            # carry no flat `relationships` list, so the relationship-based test above cannot see them.
            hasConceptDomain = False
            for cd in getattr(cube, "cubeDimensions", None) or ():
                dn = getattr(cd, "domainNetwork", None)
                if getattr(cd, "dimension", None) == qname("xbrl:concept", pfxns) and dn is not None:
                    hasConceptDomain = True
                    dnObj = named.get(dn)
                    for rel in getattr(dnObj, "relationships", None) or ():
                        if getattr(rel, "source", None) in retained or getattr(rel, "target", None) in retained:
                            return True
                elif dn is not None and dn in retained:
                    return True
            if not hasConceptDomain: # open concept dimension -- fall back to any retained reference
                for cn in getattr(cube, "cubeNetworks", None) or ():
                    if cn in retained:
                        return True
            return False

        def retainCube(cube):
            # Pull the cube and everything a consumer needs to render it: its name, each cube
            # dimension + its domain network, and any directly-related networks. The domain/network
            # endpoints (members, concepts) are pulled by the relationship loop below on the next
            # iteration once the network name is retained.
            add(getattr(cube, "name", None))
            for cd in getattr(cube, "cubeDimensions", None) or ():
                add(getattr(cd, "dimension", None))
                add(getattr(cd, "domainNetwork", None))
            for cn in getattr(cube, "cubeNetworks", None) or ():
                add(cn)
            drain()

        changed = True
        while changed:
            changed = False
            for net in networkObjs:
                netName = getattr(net, "name", None)
                if netName is not None and netName in retained:
                    continue
                endpoints = set()
                touches = False
                for rel in getattr(net, "relationships", None) or ():
                    src = getattr(rel, "source", None)
                    tgt = getattr(rel, "target", None)
                    if src is not None:
                        endpoints.add(src)
                    if tgt is not None:
                        endpoints.add(tgt)
                    if src in retained or tgt in retained:
                        touches = True
                if touches:
                    if netName is not None:
                        add(netName)
                    for endpoint in endpoints:
                        add(endpoint)
                    drain()
                    changed = True
            for cube in cubeObjs:
                cubeName = getattr(cube, "name", None)
                if cubeName is not None and cubeName in retained:
                    continue
                if cubeTouches(cube):
                    retainCube(cube)
                    changed = True

        # Reporting structure (groups + the group tree): retain only a section that organizes
        # reported content -- a group the resolved group tree relates to a retained network/cube --
        # plus its ancestors (so tree paths from xbrl:rootSource stay connected). An empty abstract
        # subgroup that organizes no reported fact is dropped, exactly like any other unused object.
        # Group tree relationships to dropped objects are filtered out in pruneSkip (a relationship
        # is kept iff its target is retained), keeping the emitted tree dangling-free.
        groupTree = txmyMdl._resolvedGroupTree()
        groupOf = groupTree["groupOf"] # content or sub-group -> containing group
        anyGroupRetained = False
        for grpQn, contents in groupTree["contents"].items():
            if not any(qn in retained for qn in contents):
                continue # every content of this group was pruned
            grp = grpQn
            while grp is not None and grp not in retained: # add the group and its ancestors
                add(grp)
                anyGroupRetained = True
                grp = groupOf.get(grp)
        if anyGroupRetained:
            add(qnXbrlGroupTree)
        drain()
        # the network pass retained networks and cubes; seed the types they name
        addTypesOfRetainedContent()
    return retained


def pruneSkip(obj, retained, reportMode=False):
    """ Return True if a serialized module-collection object should be dropped for the current
        prune closure. retained is None for FULL mode (never drops). In REPORT mode the
        presentation/structure classes are retained by closure membership (networks included via
        pruneClosure) rather than dropped outright. Facts/footnotes and the always-keep
        type-definition collections fall through to False.
    """
    if retained is None:
        return False
    cls = type(obj).__name__
    if cls == "XbrlNetwork" and getattr(obj, "name", None) is None:
        # An extending network (e.g. one adding to xbrl:groupTree) has no name of its own; in
        # REPORT mode keep it iff the network it extends is retained. Its relationships are
        # filtered individually below.
        return not reportMode or getattr(obj, "extends", None) not in retained
    if cls == "XbrlRelationship":
        # Relationships are nested in networks / cubes. A retained network or cube has ALL its
        # endpoints in the closure (pruneClosure pulls them), so only group tree relationships to
        # a dropped (empty) subgroup or pruned content fail this test -- dropping them keeps the
        # emitted group tree free of dangling references. The target is always the child endpoint;
        # the source may be xbrl:rootSource, so test the target.
        return reportMode and getattr(obj, "target", None) not in retained
    if cls in _TYPEDEF_CLASSES:
        return getattr(obj, "name", None) not in retained
    if cls in _DROP_CLASSES:
        if reportMode: # networks/groups/headings kept iff in the (network-expanded) closure
            return getattr(obj, "name", None) not in retained
        return True
    if cls in _CLOSURE_CLASSES:
        return getattr(obj, "name", None) not in retained
    if cls in _FOROBJECT_CLASSES:
        forObject = getattr(obj, "forObject", None)
        if forObject is not None:
            return forObject not in retained
        return not any(fo in retained for fo in getattr(obj, "forObjects", None) or ())
    return False
