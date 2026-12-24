'''
See COPYRIGHT.md for copyright information.
'''
from collections import defaultdict
from decimal import Decimal
from ordered_set import OrderedSet
from arelle.ModelValue import QName, qname
from .ErrorCatalog import emit_error
from .XbrlConcept import XbrlCollectionType, XbrlDataType, XbrlConcept
from .XbrlConst import (objectsWithProperties, qnXbrlDomainMember, qnXbrlRootSource, qnsXbrlSummationConcept, xbrl,
                        xbrla)
from .XbrlCube import XbrlCube, conceptCoreDim
from .XbrlDimension import XbrlDomainNetwork
from .XbrlModule import xbrlObjectQNames, referencableObjectTypes
from .XbrlNetwork import XbrlNetwork, XbrlRelationship, XbrlRelationshipType
from .XbrlProperty import XbrlPropertyType

qnXbrlClassSubclass = qname(xbrl, "xbrl:class-subclass")
qnPreferredLabel = qname(xbrl, "xbrl:preferredLabel")
qnXbrlaBalance = qname(xbrla, "xbrla:balance")
qnXbrlWeight = qname(xbrla, "xbrla:weight")
# The property is defined entirely in terms of xbrla:balance, so moving it to the accounting
# namespace as xbrla:reconciliation has been raised. core.json declares xbrla:reconciliation and
# tavi.md now names it that way throughout, so it is named in one place here and the move stays
# a one-line change should the working group rule on it.
qnReconciliation = qname(xbrla, "xbrla:reconciliation")

# Error codes for the summation-concept definition-time checks, from section 10 of the
# proposal. They are kept in one table so the namespace can be changed in one place.
_CALC_ERROR = {
    "nonNumericConcept": "oimtce:nonNumericConcept",
    "periodTypeMismatch": "oimtce:summationConceptPeriodTypeMismatch",
    "balanceInconsistent": "oimtce:summationConceptBalanceInconsistent",
    "duplicateRelationship": "oimtce:duplicateSummationConceptRelationship",
    "conceptNotInCube": "oimtce:summationConceptNotInCube",
    "greaterLesserPeriodTypeMismatch": "oimtce:greaterLesserPeriodTypeMismatch",
}

# Section 5.1 admits only concepts whose datatype derives from xs:decimal. xs:float and
# xs:double are numeric but are excluded: the interval arithmetic of section 7 is defined
# over decimal values and the decimals property, neither of which applies to binary
# floating point.
_DECIMAL_DERIVED_XSD_TYPES = frozenset((
    "decimal", "integer", "long", "int", "short", "byte",
    "nonPositiveInteger", "negativeInteger", "nonNegativeInteger", "positiveInteger",
    "unsignedLong", "unsignedInt", "unsignedShort", "unsignedByte",
))

# Flow relationship-type constraints from oim-taxonomy.md (§instant-inflow/outflow/accrual/contra).
# Each entry: (required source periodType, required target periodType, balance rule) where the balance
# rule is one of: "sameIfBoth" (equal if both define balance), "diffIfBoth" (differ if both define),
# "bothRequired" (both MUST define balance), "bothRequiredDiff" (both MUST define AND differ).
_FLOW_RULES = {
    qname(xbrla, "xbrla:instant-inflow"):  ("instant", "duration", "sameIfBoth"),
    qname(xbrla, "xbrla:instant-outflow"): ("instant", "duration", "diffIfBoth"),
    qname(xbrla, "xbrla:instant-accrual"): ("instant", "duration", "bothRequired"),
    qname(xbrla, "xbrla:instant-contra"):  ("instant", "instant",  "bothRequiredDiff"),
}

def _conceptBalance(conceptObj):
    """Return the raw xbrla:balance property value of a concept, or None if not defined."""
    for propObj in getattr(conceptObj, "properties", None) or ():
        if propObj.propertyType == qnXbrlaBalance:
            return getattr(propObj, "value", None)
    return None


def _rawPropertyValue(obj, propertyQn):
    """A property's value, whether or not its owning object has been property-validated.

    propertyObjectValue returns only the validated typed value, which is absent on an object
    whose module has not been through validateProperties -- a module compiled on demand, for
    instance. Falling back to the raw value keeps these checks independent of that ordering.
    """
    value = obj.propertyObjectValue(propertyQn)
    if value is not None:
        return value
    for propObj in getattr(obj, "properties", None) or ():
        if propObj.propertyType == propertyQn:
            return getattr(propObj, "value", None)
    return None


def _isDecimalDerived(compMdl, conceptObj):
    """True if the concept's datatype is, or derives from, xs:decimal (proposal 5.1)."""
    dtObj = compMdl.namedObjects.get(conceptObj.dataType)
    if not isinstance(dtObj, XbrlDataType):
        return True  # unresolved datatype is reported by the concept checks, not here
    return dtObj.xsBaseType(compMdl) in _DECIMAL_DERIVED_XSD_TYPES


def _relationshipReconciliation(relObj):
    """Whether a relationship is marked as a reconciliation (proposal 5.4).

    Declared on the individual relationship only. A version of the proposal also allowed it
    on the network; that was withdrawn, because a reconciliation marks the one relationship
    that reverses out something the total should not include, so a flag on the whole network
    says nothing useful about the other relationships in it.
    """
    value = _rawPropertyValue(relObj, qnReconciliation)
    return value is not None and str(value).strip().lower() in ("true", "1")


def _cubeConceptDomains(compMdl, ntwkQn):
    """Concept-domain members of each cube that lists this network in its cubeNetworks.

    Returns a list of (cubeName, frozenset of concept QNames). A cube whose concept
    dimension declares no domainNetwork is unconstrained and is omitted, since every
    concept satisfies it (proposal 5.6).
    """
    domainsByNetwork = getattr(compMdl, "_calcCubeConceptDomains", None)
    if domainsByNetwork is None:
        domainsByNetwork = defaultdict(list)
        for cubeObj in compMdl.namedObjects.values():
            if not isinstance(cubeObj, XbrlCube) or not cubeObj.cubeNetworks:
                continue
            members = None
            for cubeDimObj in cubeObj.cubeDimensions or ():
                if cubeDimObj.dimension == conceptCoreDim and cubeDimObj.domainNetwork:
                    domNwkObj = compMdl.namedObjects.get(cubeDimObj.domainNetwork)
                    if isinstance(domNwkObj, XbrlDomainNetwork):
                        members = frozenset(relObj.target for relObj in compMdl.effectiveRelationships(domNwkObj))
                    break
            if members is not None:
                for networkQn in cubeObj.cubeNetworks:
                    domainsByNetwork[networkQn].append((cubeObj.name, members))
        setattr(compMdl, "_calcCubeConceptDomains", domainsByNetwork)
    return domainsByNetwork.get(ntwkQn, ())


def _validateSummationConceptNetwork(compMdl, ntwkObj):
    """Definition-time checks for a summation-concept (calculation) network.

    Implements sections 5.1 and 5.3 to 5.6 of the calculation relationships proposal
    (oim/specifications/oim-taxonomy/summation-item-relationship-proposal.md). Section 5.2,
    that a weight is 1 or -1, needs no check here: xbrla:weight is typed xbrlr:weightType,
    whose enumeration is ("1", "-1"), so a weight of any other value is already reported as
    oimte:propertyValueDataTypeMismatch by the property value validation.
    """
    conceptsUsed = OrderedSet()
    relsByEndpoints = defaultdict(list)
    for relObj in ntwkObj.relationships or ():
        if relObj.source == qnXbrlRootSource:
            continue  # virtual origin, not a total-to-contributing relationship
        srcObj = compMdl.namedObjects.get(relObj.source)
        tgtObj = compMdl.namedObjects.get(relObj.target)
        if not isinstance(srcObj, XbrlConcept) or not isinstance(tgtObj, XbrlConcept):
            continue  # non-concept endpoints reported by the generic source/target checks
        relName = f"{relObj.source}\u2192{relObj.target}"
        conceptsUsed.add(relObj.source)
        conceptsUsed.add(relObj.target)
        relsByEndpoints[(relObj.source, relObj.target)].append(relObj)

        # 5.1 the total and every contributing concept MUST be decimal-derived
        for conceptQn, conceptObj in ((relObj.source, srcObj), (relObj.target, tgtObj)):
            if not _isDecimalDerived(compMdl, conceptObj):
                emit_error(compMdl, _CALC_ERROR["nonNumericConcept"],
                           _("The summation-concept network %(name)s relationship %(rel)s uses concept %(concept)s whose dataType %(dataType)s does not derive from xs:decimal; calculation consistency is defined only over decimal numeric values."),
                           xbrlObject=relObj, name=ntwkObj.name, rel=relName,
                           concept=conceptQn, dataType=conceptObj.dataType)

        # 5.3 the total and every contributing concept MUST share a periodType
        if srcObj.periodType != tgtObj.periodType:
            emit_error(compMdl, _CALC_ERROR["periodTypeMismatch"],
                       _("The summation-concept network %(name)s relationship %(rel)s relates concepts with different periodTypes, %(sourcePeriodType)s and %(targetPeriodType)s; a summation-concept relationship MUST relate concepts of the same periodType."),
                       xbrlObject=relObj, name=ntwkObj.name, rel=relName,
                       sourcePeriodType=srcObj.periodType, targetPeriodType=tgtObj.periodType)

        # 5.4 balance, weight and reconciliation
        srcBal = _conceptBalance(srcObj)
        tgtBal = _conceptBalance(tgtObj)
        if srcBal is not None and tgtBal is not None:
            weight = relObj.propertyObjectValue(qnXbrlWeight)
            try:
                weightIsPositive = int(str(weight)) > 0
            except (TypeError, ValueError):
                continue  # an unusable weight is reported as a property value error
            reconciliation = _relationshipReconciliation(relObj)
            # Without reconciliation, a weight of 1 keeps the balance side and -1 flips it
            # (XBRL v2.1 5.1.1.2); reconciliation inverts the rule so that a calculation may
            # deliberately cross the debit/credit divide.
            balancesMustMatch = weightIsPositive != reconciliation
            if (srcBal == tgtBal) != balancesMustMatch:
                emit_error(compMdl, _CALC_ERROR["balanceInconsistent"],
                           _("The summation-concept network %(name)s relationship %(rel)s has weight %(weight)s with reconciliation %(reconciliation)s, which requires the total and contributing concept to have %(requirement)s xbrla:balance, but they are %(sourceBalance)s and %(targetBalance)s."),
                           xbrlObject=relObj, name=ntwkObj.name, rel=relName, weight=weight,
                           reconciliation=str(reconciliation).lower(),
                           requirement="the same" if balancesMustMatch else "different",
                           sourceBalance=srcBal, targetBalance=tgtBal)

    # 5.5 a concept contributes to a given total exactly once, whatever the weight or order
    for (sourceQn, targetQn), relObjs in relsByEndpoints.items():
        if len(relObjs) > 1:
            emit_error(compMdl, _CALC_ERROR["duplicateRelationship"],
                       _("The summation-concept network %(name)s defines the relationship %(rel)s %(count)s times; a concept MUST contribute to a given total exactly once."),
                       xbrlObject=relObjs[0], name=ntwkObj.name,
                       rel=f"{sourceQn}\u2192{targetQn}", count=len(relObjs))

    # 5.6 every concept used by a cube-associated calculation MUST be in the cube's domain
    for cubeQn, domainMembers in _cubeConceptDomains(compMdl, ntwkObj.name):
        for conceptQn in conceptsUsed:
            if conceptQn not in domainMembers:
                emit_error(compMdl, _CALC_ERROR["conceptNotInCube"],
                           _("The summation-concept network %(name)s uses concept %(concept)s which is not a member of the concept dimension domain of cube %(cube)s; a calculation cannot constrain facts for a concept the cube does not admit."),
                           xbrlObject=ntwkObj, name=ntwkObj.name, concept=conceptQn, cube=cubeQn)


def _qname_key(value):
    if isinstance(value, QName):
        return (value.namespaceURI, value.localName)
    if isinstance(value, str):
        qn = qname(value, {"xbrl": xbrl})
        if isinstance(qn, QName):
            return (qn.namespaceURI, qn.localName)
    return None


_OBJECTS_WITH_PROPERTIES_KEYS = {
    _qname_key(qn) for qn in objectsWithProperties if _qname_key(qn) is not None
}


def _is_allowed_property_object_qname(value):
    if value in objectsWithProperties:
        return True
    return _qname_key(value) in _OBJECTS_WITH_PROPERTIES_KEYS


def _relMergeKey(relObj):
    """Identity of a relationship for merging the relationships of extending networks into their
    base: source, target, order and the link properties (tavi-01 §Network object constraints)."""
    return (relObj.source, relObj.target, getattr(relObj, "order", None),
            tuple(sorted((str(p.propertyType), str(p.value)) for p in getattr(relObj, "properties", None) or ())))

def validateNetworkFamily(compMdl, module, oimFile, *, assertObjectType, validateQNameReference, validateProperties):
    """Validate networks, propertyTypes and relationshipTypes within a module."""
    # Network Objects
    for ntwkObj in module.networks or ():
        assertObjectType(compMdl, ntwkObj, XbrlNetwork)
        extendTargetObj = None
        relTypeObj = None
        if ntwkObj.extends:
            extendTargetObj = validateQNameReference(compMdl, ntwkObj, "extends", XbrlNetwork,
                                                     invalidTypeMsgCode="oimte:invalidObjectType")
            if extendTargetObj is not None:
                relTypeObj = validateQNameReference(compMdl, extendTargetObj, "relationshipType", XbrlRelationshipType)
                if not getattr(extendTargetObj, "isExtensible", True):
                    emit_error(compMdl, "oimte:illegalExtensionOfNonExtensibleObject",
                               _("The network %(target)s cannot be extended because it is non-extensible."),
                               xbrlObject=ntwkObj, target=extendTargetObj.name)
                    extendTargetObj = None
                elif getattr(ntwkObj, "_extendResolved", False):
                    extendTargetObj = None  # don't extend, already been extended
                else:
                    ntwkObj._extendResolved = True
                    # Check for conflicting property values between extending network and target network
                    if getattr(ntwkObj, "properties", None) and getattr(extendTargetObj, "properties", None):
                        targetPropMap = {p.propertyType: p.value for p in extendTargetObj.properties}
                        for propObj in ntwkObj.properties:
                            if propObj.propertyType in targetPropMap and targetPropMap[propObj.propertyType] != propObj.value:
                                emit_error(compMdl, "oimte:conflictingPropertyValues",
                                           _("The network %(name)s extending %(target)s defines property %(prop)s with value %(value)s conflicting with target value %(targetValue)s."),
                                           xbrlObject=ntwkObj, name=ntwkObj.extends, target=extendTargetObj.name,
                                           prop=propObj.propertyType, value=propObj.value, targetValue=targetPropMap[propObj.propertyType])
        elif ntwkObj.name:
            relTypeObj = validateQNameReference(compMdl, ntwkObj, "relationshipType", XbrlRelationshipType)
            # tavi-01: only a domain network (whose relationshipType is implicit) is xbrl:domain-member
            if ntwkObj.relationshipType == qnXbrlDomainMember:
                emit_error(compMdl, "oimte:invalidDomainMemberRelationshipType",
                           _("The network %(name)s is not a domain network and must not have relationshipType xbrl:domain-member."),
                           xbrlObject=ntwkObj, name=ntwkObj.name)
        if not relTypeObj:
            continue
        flowRule = _FLOW_RULES.get(getattr(relTypeObj, "name", None))
        if flowRule is not None:
            reqSrcPeriod, reqTgtPeriod, balanceRule = flowRule
            for relObj in ntwkObj.relationships or ():
                if relObj.source == qnXbrlRootSource:
                    continue  # virtual origin, not a concept-to-concept flow relationship
                srcObj = compMdl.namedObjects.get(relObj.source)
                tgtObj = compMdl.namedObjects.get(relObj.target)
                if not isinstance(srcObj, XbrlConcept) or not isinstance(tgtObj, XbrlConcept):
                    continue  # non-concept endpoints reported by generic source/target checks
                relName = f"{relObj.source}→{relObj.target}"
                if getattr(srcObj, "periodType", None) != reqSrcPeriod:
                    emit_error(compMdl, "oimte:conceptPropertiesInconsistentWithRelationship",
                               _("The %(relType)s network %(name)s relationship %(rel)s source concept %(concept)s MUST have periodType '%(req)s'."),
                               xbrlObject=ntwkObj, relType=relTypeObj.name, name=ntwkObj.name, rel=relName, concept=relObj.source, req=reqSrcPeriod)
                if getattr(tgtObj, "periodType", None) != reqTgtPeriod:
                    emit_error(compMdl, "oimte:conceptPropertiesInconsistentWithRelationship",
                               _("The %(relType)s network %(name)s relationship %(rel)s target concept %(concept)s MUST have periodType '%(req)s'."),
                               xbrlObject=ntwkObj, relType=relTypeObj.name, name=ntwkObj.name, rel=relName, concept=relObj.target, req=reqTgtPeriod)
                srcBal = _conceptBalance(srcObj)
                tgtBal = _conceptBalance(tgtObj)
                if balanceRule in ("bothRequired", "bothRequiredDiff") and (srcBal is None or tgtBal is None):
                    emit_error(compMdl, "oimte:conceptPropertiesInconsistentWithRelationship",
                               _("The %(relType)s network %(name)s relationship %(rel)s source and target concepts MUST both define an xbrla:balance property."),
                               xbrlObject=ntwkObj, relType=relTypeObj.name, name=ntwkObj.name, rel=relName)
                if srcBal is not None and tgtBal is not None:
                    if balanceRule == "sameIfBoth" and srcBal != tgtBal:
                        emit_error(compMdl, "oimte:conceptPropertiesInconsistentWithRelationship",
                                   _("The %(relType)s network %(name)s relationship %(rel)s source and target xbrla:balance MUST be the same value."),
                                   xbrlObject=ntwkObj, relType=relTypeObj.name, name=ntwkObj.name, rel=relName)
                    elif balanceRule in ("diffIfBoth", "bothRequiredDiff") and srcBal == tgtBal:
                        emit_error(compMdl, "oimte:conceptPropertiesInconsistentWithRelationship",
                                   _("The %(relType)s network %(name)s relationship %(rel)s source and target xbrla:balance MUST have different values."),
                                   xbrlObject=ntwkObj, relType=relTypeObj.name, name=ntwkObj.name, rel=relName)

        # Snapshot base relationships before mutation so extends-duplicate check can compare cleanly
        if extendTargetObj is not None:
            _baseRelKeys = frozenset(_relMergeKey(r) for r in getattr(extendTargetObj, "relationships", None) or ())
            # The extended relationships are appended to extendTargetObj.relationships
            # below; a base network that declared no relationships carries None, so
            # initialise it to an empty set before extension.
            if extendTargetObj.relationships is None:
                extendTargetObj.relationships = OrderedSet()
        else:
            _baseRelKeys = frozenset()

        ntwkCt = {}
        sources = OrderedSet()
        targets = OrderedSet()
        hasRootSourceRel = False
        for i, relObj in enumerate(ntwkObj.relationships or ()):
            assertObjectType(compMdl, relObj, XbrlRelationship)
            isRootSourceRel = relObj.source == qnXbrlRootSource
            if isRootSourceRel:
                hasRootSourceRel = True
                # tavi-01 §Relationship object constraints: xbrl:rootSource may be a source only
                # where the relationship type has requiresRootSource true
                if relTypeObj is not None and not getattr(relTypeObj, "requiresRootSource", False):
                    emit_error(compMdl, "oimte:invalidRelationshipSourceObject",
                               _("The network %(name)s relationship[%(nbr)s] has xbrl:rootSource as its source, but relationship type %(relType)s does not have requiresRootSource true."),
                               xbrlObject=relObj, name=ntwkObj.name, nbr=i, relType=relTypeObj.name)
                # xbrl:rootSource is a virtual origin; validate only the target.
                # A rootSource→rootSource self-reference is reported by the cycle check below.
                if relObj.target == qnXbrlRootSource:
                    pass
                elif relObj.target not in compMdl.namedObjects:
                    validateQNameReference(compMdl, relObj, "target", qnRef=relObj.target,
                                           undefinedMessage=_("The network %(name)s rootSource relationship[%(nbr)s] target %(qname)s must be defined in the taxonomy model."),
                                           errorArgs={"name": ntwkObj.name, "nbr": i, "qname": relObj.target})
                else:
                    # a network root is the top of a hierarchy, so it MUST be of a sourceObjects type
                    rootTypeQn = xbrlObjectQNames.get(type(compMdl.namedObjects[relObj.target]))
                    if getattr(relTypeObj, "sourceObjects", None) and rootTypeQn not in relTypeObj.sourceObjects:
                        emit_error(compMdl, "oimte:invalidRelationshipTargetObject",
                                   _("The network %(name)s root %(target)s (relationship[%(nbr)s] from xbrl:rootSource) is %(targetType)s, which is not allowed by the relationship type sourceObjects."),
                                   xbrlObject=relObj, name=ntwkObj.name, nbr=i, target=relObj.target, targetType=rootTypeQn)
                    if extendTargetObj is not None and _relMergeKey(relObj) not in _baseRelKeys:
                        extendTargetObj.relationships.add(relObj)
            elif relObj.target == qnXbrlRootSource:
                # tavi-01 §Network object constraints: there is no code of its own for xbrl:rootSource
                # as a target; it is reported by the rule for the reference (targetObjects), and a
                # path back to it by the cycle check below.
                if relObj.source not in compMdl.namedObjects:
                    validateQNameReference(compMdl, relObj, "source", qnRef=relObj.source,
                                           undefinedMessage=_("The network %(name)s relationship[%(nbr)s] source %(qname)s must be defined in the taxonomy model."),
                                           errorArgs={"name": ntwkObj.name, "nbr": i, "qname": relObj.source})
                # xbrl:rootSource is not an object, so no targetObjects value (empty or not) admits it
                emit_error(compMdl, "oimte:invalidRelationshipTargetObject",
                           _("The network %(name)s relationship[%(nbr)s] target is xbrl:rootSource, which is not an object and is not a valid relationship target."),
                           xbrlObject=relObj, name=ntwkObj.name, nbr=i)
            elif relObj.source not in compMdl.namedObjects or relObj.target not in compMdl.namedObjects:
                validateQNameReference(compMdl, relObj, "source", qnRef=relObj.source,
                                       undefinedMessage=_("The network %(name)s relationship[%(nbr)s] source %(qname)s must be defined in the taxonomy model."),
                                       errorArgs={"name": ntwkObj.name, "nbr": i, "qname": relObj.source})
                validateQNameReference(compMdl, relObj, "target", qnRef=relObj.target,
                                       undefinedMessage=_("The network %(name)s relationship[%(nbr)s] target %(qname)s must be defined in the taxonomy model."),
                                       errorArgs={"name": ntwkObj.name, "nbr": i, "qname": relObj.target})
            else:
                sources.add(relObj.source)
                targets.add(relObj.target)
                if extendTargetObj is not None and _relMergeKey(relObj) not in _baseRelKeys:
                    extendTargetObj.relationships.add(relObj)
                srcObj = compMdl.namedObjects[relObj.source]
                tgtObj = compMdl.namedObjects[relObj.target]
                srcObjTypeQn = xbrlObjectQNames.get(type(srcObj))
                tgtObjTypeQn = xbrlObjectQNames.get(type(tgtObj))
                if getattr(relTypeObj, "sourceObjects", None) and srcObjTypeQn not in relTypeObj.sourceObjects:
                    emit_error(compMdl, "oimte:invalidRelationshipSourceObject",
                               _("The network %(name)s relationship[%(nbr)s] source %(source)s is %(sourceType)s which is not allowed by the relationship type sourceObjects."),
                               xbrlObject=relObj, name=ntwkObj.name, nbr=i, source=relObj.source, sourceType=srcObjTypeQn)
                if getattr(relTypeObj, "targetObjects", None) and tgtObjTypeQn not in relTypeObj.targetObjects:
                    emit_error(compMdl, "oimte:invalidRelationshipTargetObject",
                               _("The network %(name)s relationship[%(nbr)s] target %(target)s is %(targetType)s which is not allowed by the relationship type targetObjects."),
                               xbrlObject=relObj, name=ntwkObj.name, nbr=i, target=relObj.target, targetType=tgtObjTypeQn)
            validateProperties(compMdl, oimFile, module, relObj)
            if not isRootSourceRel:
                reqLinkProps = getattr(relTypeObj, "requiredLinkProperties", None)
                if reqLinkProps:
                    relPropQNs = set(p.propertyType for p in getattr(relObj, "properties", None) or ())
                    missingProps = reqLinkProps - relPropQNs
                    if missingProps:
                        emit_error(compMdl, "oimte:missingRequiredRelationshipProperty",
                                   _("The network %(name)s relationship[%(nbr)s] is missing required properties %(properties)s defined by relationship type %(relType)s."),
                                   xbrlObject=relObj, name=ntwkObj.name, nbr=i,
                                   properties=", ".join(str(p) for p in missingProps), relType=ntwkObj.relationshipType)
                # tavi-01 §Relationship object constraints: with additionalLinkPropertiesAllowed false,
                # only the required and optional link property types may be used
                if getattr(relTypeObj, "additionalLinkPropertiesAllowed", True) is False:
                    permitted = set(reqLinkProps or ()) | set(getattr(relTypeObj, "optionalLinkProperties", None) or ())
                    for propObj in getattr(relObj, "properties", None) or ():
                        if propObj.propertyType not in permitted:
                            emit_error(compMdl, "oimte:disallowedObjectProperty",
                                       _("The network %(name)s relationship[%(nbr)s] property %(property)s is not a required or optional link property of relationship type %(relType)s."),
                                       xbrlObject=relObj, name=ntwkObj.name, nbr=i,
                                       property=propObj.propertyType, relType=relTypeObj.name)
            relObjPrefLbl = relObj.propertyObjectValue(qnPreferredLabel)
            # its value naming a label type is checked by allowedValueObjects (validateProperties)
            relKey = (relObj.source, relObj.target, relObjPrefLbl, relObj.order)
            ntwkCt[relKey] = ntwkCt.get(relKey, 0) + 1
        if any(ct > 1 for relKey, ct in ntwkCt.items()):
            emit_error(compMdl, "oimte:duplicateItemsInSet",
                       _("The network %(name)s has duplicated relationships %(names)s"),
                       xbrlObject=ntwkObj, name=ntwkObj.name,
                       names=", ".join(f"{relFrom}\u2192{relTo}{f' [{str(prefLbl)}]' if prefLbl else ''} ord {str(ordr)}"
                                       for (relFrom, relTo, prefLbl, ordr), ct in ntwkCt.items() if ct > 1))

        # Summation-concept checks run after the loop above, because they read link property
        # values through propertyObjectValue, which returns the validated typed value that
        # validateProperties sets on each relationship inside that loop.
        if getattr(relTypeObj, "name", None) in qnsXbrlSummationConcept:
            _validateSummationConceptNetwork(compMdl, ntwkObj)
        ntwkObj._rootsFound = sources - targets

        # A non-extending network of a type with requiresRootSource true, with relationships, must have
        # at least one xbrl:rootSource relationship (reachability of the resolved network is checked
        # in validateResolvedNetworks). Extending networks inherit the base's.
        if (ntwkObj.extends is None and ntwkObj.relationships and not hasRootSourceRel and
                getattr(relTypeObj, "requiresRootSource", False)):
            emit_error(compMdl, "oimte:missingRootSource",
                       _("The network %(name)s has relationships but no xbrl:rootSource relationship; every network with relationships MUST define at least one xbrl:rootSource relationship."),
                       xbrlObject=ntwkObj, name=ntwkObj.name)

        # tavi-01 §Network object constraints: a relationship that duplicates one already in the
        # base network, contributed by a different network, is merged (not appended above) and
        # raises no error. Duplicates within this one network are reported above.

        # Cycle detection: self-loops are always invalid; directed cycles are
        # checked based on the relationship type's cycles property.
        _cyclesVal = getattr(relTypeObj, "cycles", None)
        cyclesProp = _cyclesVal.localName if isinstance(_cyclesVal, QName) else str(_cyclesVal) if _cyclesVal else "none"

        # Whether a network root may also be the target of another relationship is not stated
        # (spec-feedback entry 36); NETWORK-RootIsChild expects oimte:networkCyclic for it, which is
        # kept here. Only relationships reached from xbrl:rootSource count: one that is not reached
        # is reported as oimte:missingRootSource (validateResolvedNetworks).
        if cyclesProp != "any":
            children = defaultdict(set)
            for relObj in ntwkObj.relationships or ():
                children[relObj.source].add(relObj.target)
            rootSourceTargets = OrderedSet(children.get(qnXbrlRootSource, ()))
            reached, stack = set(rootSourceTargets), list(rootSourceTargets)
            while stack:
                for tgt in children.get(stack.pop(), ()):
                    if tgt not in reached:
                        reached.add(tgt); stack.append(tgt)
            reachedTargets = {t for src in reached for t in children.get(src, ())}
            rootsAsTargets = rootSourceTargets & reachedTargets
            if rootsAsTargets:
                emit_error(compMdl, "oimte:networkCyclic",
                           _("The network %(name)s has root(s) %(roots)s appearing as relationship targets."),
                           xbrlObject=ntwkObj, name=ntwkObj.name,
                           roots=", ".join(sorted(str(r) for r in rootsAsTargets)))

        # xbrl:rootSource takes part in cycle detection like any node: it is normally only a source,
        # so it starts the search, and a relationship back to it closes a cycle.
        hasSelfLoop = False
        for relObj in ntwkObj.relationships or ():
            if relObj.source == relObj.target:
                emit_error(compMdl, "oimte:networkCyclic",
                           _("The network %(name)s has a self-loop: %(node)s → %(node)s."),
                           xbrlObject=ntwkObj, name=ntwkObj.name, node=relObj.source)
                hasSelfLoop = True
        if not hasSelfLoop and cyclesProp != "any" and ntwkObj.relationships:
            graph = defaultdict(set)
            for relObj in ntwkObj.relationships or ():
                graph[relObj.source].add(relObj.target)
            sources = OrderedSet(graph)
            targets = OrderedSet(t for tgts in graph.values() for t in tgts)
            visited = set()
            inStack = set()
            def _hasCycle(node):
                if node in inStack:
                    return True
                if node in visited:
                    return False
                visited.add(node)
                inStack.add(node)
                for child in graph.get(node, ()):
                    if _hasCycle(child):
                        return True
                inStack.discard(node)
                return False
            for root in (sources - targets) or sources:
                if _hasCycle(root):
                    emit_error(compMdl, "oimte:networkCyclic",
                               _("The network %(name)s contains a directed cycle."),
                               xbrlObject=ntwkObj, name=ntwkObj.name)
                    break

        validateProperties(compMdl, oimFile, module, ntwkObj)

    # PropertyType Objects
    for i, propTpObj in enumerate(module.propertyTypes or ()):
        assertObjectType(compMdl, propTpObj, XbrlPropertyType)
        dataTypeObj = validateQNameReference(compMdl, propTpObj, "dataType", (XbrlDataType, XbrlCollectionType))
        if not dataTypeObj:
            continue
        if dataTypeObj and propTpObj.enumerationDomain:
            if dataTypeObj.xsBaseType(compMdl) != "QName":
                emit_error(compMdl, "oimte:invalidQNameReference",
                           _("The propertyType %(name)s dataType %(qname)s MUST be a valid dataType object in the taxonomy model"),
                           xbrlObject=propTpObj, name=propTpObj.name, qname=propTpObj.dataType)
            validateQNameReference(compMdl, propTpObj, "enumerationDomain", XbrlDomainNetwork)
        for allowedObjQn in (propTpObj.allowedObjects or ()):
            if not _is_allowed_property_object_qname(allowedObjQn):
                emit_error(compMdl, "oimte:invalidAllowedObject",
                           _("The property %(name)s has an invalid allowed object %(allowedObj)s"),
                           xbrlObject=propTpObj, name=propTpObj.name, allowedObj=allowedObjQn)
        # tavi-01 §Property type object constraints: allowedValueObjects names referenceable object
        # types, and needs a QName-valued datatype (or a collection of QNames)
        if propTpObj.allowedValueObjects:
            for allowedObjQn in propTpObj.allowedValueObjects:
                if allowedObjQn not in referencableObjectTypes:
                    emit_error(compMdl, "oimte:invalidAllowedObject",
                               _("The propertyType %(name)s allowedValueObjects %(allowedObj)s MUST be a referenceable object type."),
                               xbrlObject=propTpObj, name=propTpObj.name, allowedObj=allowedObjQn)
            itemTypeObj = dataTypeObj
            if isinstance(dataTypeObj, XbrlCollectionType):
                itemTypeObj = compMdl.namedObjects.get(dataTypeObj.valueType)
            if not isinstance(itemTypeObj, XbrlDataType) or itemTypeObj.xsBaseType(compMdl) != "QName":
                emit_error(compMdl, "oimte:invalidAllowedValueObjects",
                           _("The propertyType %(name)s has allowedValueObjects, so its dataType %(dataType)s MUST be xs:QName, derived from it, or a collection of such values."),
                           xbrlObject=propTpObj, name=propTpObj.name, dataType=propTpObj.dataType)

    # RelationshipType Objects
    for relTpObj in module.relationshipTypes or ():
        assertObjectType(compMdl, relTpObj, XbrlRelationshipType)
        cyclesVal = getattr(relTpObj, "cycles", None)
        if cyclesVal is not None and (getattr(cyclesVal, "namespaceURI", None) is not None or
                                      getattr(cyclesVal, "localName", str(cyclesVal)) not in ("none", "undirected", "any")):
            emit_error(compMdl, "oimte:invalidCyclesValue",
                       _("The relationship type %(name)s cycles value %(cycles)s MUST be one of none, undirected or any."),
                       xbrlObject=relTpObj, name=relTpObj.name, cycles=cyclesVal)
        for prop in ("requiredLinkProperties", "optionalLinkProperties"):
            for propTpQn in (getattr(relTpObj, prop, None) or ()):
                validateQNameReference(compMdl, relTpObj, prop, XbrlPropertyType, qnRef=propTpQn)

    _validateClassSubclassConsistency(compMdl, module)


# Scalar concept properties that participate in class-subclass inheritance consistency checks
_CLASS_SUBCLASS_SCALAR_PROPS = ("dataType", "periodType", "nillable")


def _dataTypesRelated(compMdl, qn1, qn2):
    """Return True if qn1 and qn2 are in the same dataType inheritance chain
    (one is the other's baseType ancestor)."""
    if qn1 == qn2:
        return True

    def _ancestors(start):
        visited = set()
        cur = start
        while True:
            obj = compMdl.namedObjects.get(cur)
            base = getattr(obj, "baseType", None) if obj is not None else None
            if base is None:
                return
            if base in visited:
                return
            visited.add(base)
            yield base
            cur = base

    if qn2 in _ancestors(qn1):
        return True
    if qn1 in _ancestors(qn2):
        return True
    return False


def _conceptOwnPropertyMap(concept):
    """Return a dict {propertyQName: value} for the concept's properties list."""
    result = {}
    for prop in (getattr(concept, "properties", None) or ()):
        pq = getattr(prop, "propertyType", None)
        if pq is not None and pq not in result:
            result[pq] = getattr(prop, "value", None)
    return result


def _validateClassSubclassConsistency(compMdl, module):
    """For each class-subclass relationship (source=subclass, target=class), ensure that scalar
    concept properties (dataType, periodType, nillable) and named properties defined on both the
    subclass and on any ancestor class in the inheritance chain agree. Emit
    oimte:conflictingPropertyValues otherwise."""
    # Collect class-subclass edges across all networks in this module
    edges = {}  # subclass concept QName -> list of class concept QNames
    for ntwkObj in module.networks or ():
        if ntwkObj.relationshipType != qnXbrlClassSubclass:
            continue
        for rel in ntwkObj.relationships or ():
            src = getattr(rel, "source", None)
            tgt = getattr(rel, "target", None)
            if src is None or tgt is None:
                continue
            edges.setdefault(src, []).append(tgt)
    if not edges:
        return

    def _walkAncestors(start):
        """Yield ancestor concepts (class side) of `start` in BFS order, skipping cycles."""
        seen = {start}
        queue = list(edges.get(start, ()))
        while queue:
            nextQn = queue.pop(0)
            if nextQn in seen:
                continue
            seen.add(nextQn)
            ancObj = compMdl.namedObjects.get(nextQn)
            if ancObj is not None:
                yield ancObj
            queue.extend(edges.get(nextQn, ()))

    for subQn in edges.keys():
        subObj = compMdl.namedObjects.get(subQn)
        if not isinstance(subObj, XbrlConcept):
            continue
        subPropMap = _conceptOwnPropertyMap(subObj)
        # For each scalar property, find first ancestor that defines it
        ancestorScalarDefs = {p: None for p in _CLASS_SUBCLASS_SCALAR_PROPS}
        ancestorPropDefs = {}  # propertyQName -> (ancestorObj, value)
        for ancObj in _walkAncestors(subQn):
            if not isinstance(ancObj, XbrlConcept):
                continue
            for scalarProp in _CLASS_SUBCLASS_SCALAR_PROPS:
                if ancestorScalarDefs[scalarProp] is None:
                    av = getattr(ancObj, scalarProp, None)
                    if av is not None:
                        ancestorScalarDefs[scalarProp] = (ancObj, av)
            for pq, pv in _conceptOwnPropertyMap(ancObj).items():
                if pq not in ancestorPropDefs:
                    ancestorPropDefs[pq] = (ancObj, pv)
        # Compare scalars
        for scalarProp in _CLASS_SUBCLASS_SCALAR_PROPS:
            subVal = getattr(subObj, scalarProp, None)
            anc = ancestorScalarDefs[scalarProp]
            if subVal is not None and anc is not None and subVal != anc[1]:
                if scalarProp == "dataType" and _dataTypesRelated(compMdl, subVal, anc[1]):
                    continue  # subtype/supertype relationship is consistent
                emit_error(compMdl, "oimte:conflictingPropertyValues",
                           _("Concept %(name)s %(prop)s value %(subVal)s conflicts with inherited value %(ancVal)s from class %(ancName)s."),
                           xbrlObject=subObj, name=subObj.name, prop=scalarProp,
                           subVal=subVal, ancVal=anc[1], ancName=anc[0].name)
        # Compare named properties. Only *definitional* properties are inherited by a subclass and
        # therefore subject to the conflict rule (oim-taxonomy §property-inheritance / §4113-4122); a
        # non-definitional property may be overridden with a different value on the subclass.
        for pq, subVal in subPropMap.items():
            propTpObj = compMdl.namedObjects.get(pq)
            if not (isinstance(propTpObj, XbrlPropertyType) and getattr(propTpObj, "definitional", False)):
                continue
            anc = ancestorPropDefs.get(pq)
            if anc is not None and subVal != anc[1]:
                emit_error(compMdl, "oimte:conflictingPropertyValues",
                           _("Concept %(name)s property %(prop)s value %(subVal)r conflicts with inherited value %(ancVal)r from class %(ancName)s."),
                           xbrlObject=subObj, name=subObj.name, prop=pq,
                           subVal=subVal, ancVal=anc[1], ancName=anc[0].name)


def validateResolvedNetworks(compMdl):
    """tavi-01 §Network object constraints, on each resolved network (its extensions merged):
    where its relationship type has requiresRootSource true, each relationship MUST be reachable
    from the root source (oimte:missingRootSource). A network with no relationship from
    xbrl:rootSource at all is reported when it is validated (validateNetworkFamily)."""
    for ntwkObj in compMdl.filterNamedObjects(XbrlNetwork):
        if ntwkObj.extends is not None or not ntwkObj.relationships:
            continue
        relTypeObj = ntwkObj.relationshipTypeObject
        if relTypeObj is None or not getattr(relTypeObj, "requiresRootSource", False):
            continue
        children = defaultdict(set)
        for relObj in ntwkObj.relationships:
            children[relObj.source].add(relObj.target)
        if qnXbrlRootSource not in children:
            continue
        reached = {qnXbrlRootSource}
        stack = [qnXbrlRootSource]
        while stack:
            for tgt in children.get(stack.pop(), ()):
                if tgt not in reached:
                    reached.add(tgt)
                    stack.append(tgt)
        unreached = sorted({str(r.source) for r in ntwkObj.relationships if r.source not in reached})
        if unreached:
            emit_error(compMdl, "oimte:missingRootSource",
                       _("The network %(name)s has relationships not reachable from xbrl:rootSource, from %(sources)s; relationship type %(relType)s requires every relationship to be reachable from the root source."),
                       xbrlObject=ntwkObj, name=ntwkObj.name, sources=", ".join(unreached), relType=relTypeObj.name)
