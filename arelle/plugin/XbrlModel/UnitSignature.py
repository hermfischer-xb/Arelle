"""
See COPYRIGHT.md for copyright information.

Unit signatures, unit restrictions and unit equivalence.

A quantity type object's quantity composition is its numeratorQuantities and
denominatorQuantities, two multisets of quantity QNames.  Expanding a composition
recursively gives the quantity's unit signature, a pair of multisets of base quantities.
A unit's signature is the signature of its quantity.

A fact's unit dimension is valid where the signature of its unit dimension value equals
the signature of the fact's quantity (the concept's quantityType; a numeric fact whose
concept declares none has the empty signature and no unit), and the unit dimension value
is permitted by every unit restriction (allowedUnits) that applies under that quantity.

Reference: tavi-03 "Fact unit validation"; tavi-01 "Quantity type object".
"""
from collections import Counter
from itertools import product

from .XbrlUnit import XbrlUnit, XbrlQuantityType

XSD_NAMESPACE = "http://www.w3.org/2001/XMLSchema"

def emptySignature():
    """((Counter, Counter)) -- the signature of a dimensionless fact."""
    return (Counter(), Counter())

def isEmptySignature(signature):
    """(bool) -- True where neither multiset of the signature has any member."""
    return not signature[0] and not signature[1]

def signaturesEqual(signature1, signature2):
    """(bool) -- True where the numerator multisets are equal and the denominator multisets are equal."""
    return signature1[0] == signature2[0] and signature1[1] == signature2[1]

def signatureString(signature):
    """(str) -- a signature as ( numerators ; denominators ), for error messages."""
    def side(counter):
        return ", ".join(str(qn) for qn in sorted(counter.elements(), key=str))
    return f"( {side(signature[0])} ; {side(signature[1])} )"

def isComposed(qtObj):
    return bool(qtObj.numeratorQuantities or qtObj.denominatorQuantities)

def compositionSignature(qtObj, compMdl, visiting=None):
    """((Counter, Counter)) -- the signature of a quantity's composition: the union of the signatures
    of its numeratorQuantities and of the inverses of those of its denominatorQuantities.  A base
    quantity appearing in both multisets is not cancelled."""
    numerators = Counter()
    denominators = Counter()
    for qtQn in qtObj.numeratorQuantities or ():
        num, den = quantitySignature(qtQn, compMdl, visiting)
        numerators += num
        denominators += den
    for qtQn in qtObj.denominatorQuantities or (): # inverted
        num, den = quantitySignature(qtQn, compMdl, visiting)
        numerators += den
        denominators += num
    return (numerators, denominators)

def quantitySignature(qtQn, compMdl, visiting=None):
    """((Counter, Counter)) -- the unit signature of a quantity, by the first rule that applies.

    1. a restricted quantity (declares base): the signature of its base;
    2. a composed quantity: the signature of its composition;
    3. a base quantity: that quantity alone in the numerator multiset.

    A QName that is not a quantity type object has the empty signature; it is reported where
    it is referenced.  A cycle (oimte:circularQuantityDefinition) also yields the empty signature.
    """
    cache = getattr(compMdl, "_quantitySignatures", None)
    if cache is None:
        cache = compMdl._quantitySignatures = {}
    signature = cache.get(qtQn)
    if signature is not None:
        return signature
    if visiting is None:
        visiting = set()
    if qtQn in visiting:
        return emptySignature()
    visiting.add(qtQn)
    qtObj = compMdl.namedObjects.get(qtQn)
    numerators = Counter()
    denominators = Counter()
    if isinstance(qtObj, XbrlQuantityType):
        if qtObj.base is not None: # rule 1
            numerators, denominators = quantitySignature(qtObj.base, compMdl, visiting)
        elif isComposed(qtObj): # rule 2
            numerators, denominators = compositionSignature(qtObj, compMdl, visiting)
        else: # rule 3
            numerators[qtQn] += 1
    visiting.discard(qtQn)
    signature = (+Counter(numerators), +Counter(denominators)) # unary plus drops any zero counts
    cache[qtQn] = signature
    return signature

def quantityCycle(qtObj, compMdl, visiting=None):
    """(bool) -- True where a quantity names itself, directly or through the base, numeratorQuantities
    or denominatorQuantities of the quantities it names."""
    if visiting is None:
        visiting = []
    if qtObj.name in visiting:
        return True
    visiting.append(qtObj.name)
    for qtQn in ((qtObj.base,) if qtObj.base is not None else ()) + tuple(qtObj.numeratorQuantities or ()) + tuple(qtObj.denominatorQuantities or ()):
        refObj = compMdl.namedObjects.get(qtQn)
        if isinstance(refObj, XbrlQuantityType) and quantityCycle(refObj, compMdl, visiting):
            return True
    visiting.pop()
    return False

def unitSignature(unitQn, compMdl):
    """((Counter, Counter)) -- the signature of a unit object: that of its quantity."""
    unitObj = compMdl.namedObjects.get(unitQn)
    if not isinstance(unitObj, XbrlUnit) or unitObj.quantity is None:
        return emptySignature()
    return quantitySignature(unitObj.quantity, compMdl)

def unitDimensionSignature(unitMeasures, compMdl):
    """((Counter, Counter)) -- the unit signature of a unit dimension value.

    unitMeasures is the (numerators, denominators) tuple of measure QNames that parseUnitString
    returns.  The signature of a denominator measure is inverted.  A measure resolving to no unit
    object is skipped; it is reported where the fact is resolved.
    """
    numerators = Counter()
    denominators = Counter()
    for isDenominator, measures in enumerate(unitMeasures[:2]):
        for measureQn in measures:
            if not isinstance(compMdl.namedObjects.get(measureQn), XbrlUnit):
                continue
            num, den = unitSignature(measureQn, compMdl)
            if isDenominator:
                num, den = den, num
            numerators += num
            denominators += den
    return (+Counter(numerators), +Counter(denominators))

def factQuantitySignature(conceptObj, compMdl):
    """((Counter, Counter)) -- the signature of the fact's quantity, empty where the concept declares none."""
    qtQn = getattr(conceptObj, "quantityType", None)
    if qtQn is None:
        return emptySignature()
    return quantitySignature(qtQn, compMdl)

# ---- unit equivalence ----

def _measuresKey(measures):
    """(tuple) -- an order-independent key for a (numerators, denominators) measure tuple."""
    return (tuple(sorted(str(m) for m in measures[0])), tuple(sorted(str(m) for m in measures[1])))

def unitByCompositeRepresentation(compMdl):
    """(dict) -- measures key -> unit QName, for every compositeUnitRepresentation in the model."""
    try:
        return compMdl._unitByCompositeRepresentation
    except AttributeError:
        index = {}
        for obj in compMdl.namedObjects.values():
            if isinstance(obj, XbrlUnit):
                for measures in getattr(obj, "_unitsMeasures", None) or ():
                    index.setdefault(_measuresKey(measures), obj.name)
        compMdl._unitByCompositeRepresentation = index
        return index

def canonicalUnitValue(unitMeasures, compMdl):
    """((QName,...), (QName,...)) -- the canonical unit dimension value of reported measures.

    Measures that are together the compositeUnitRepresentation of a unit object are replaced by
    that unit's QName, and the measures that remain are ordered.  A fact reporting
    utr:ft*utr:sqft therefore reports the unit utr:ft3, and matches a cube whose unit dimension
    is a domain containing utr:ft3.  Reference: tavi-03 "Unit equivalence".
    """
    numerators = list(unitMeasures[0])
    denominators = list(unitMeasures[1])
    index = unitByCompositeRepresentation(compMdl)
    seen = set()
    while True:
        key = _measuresKey((numerators, denominators))
        unitQn = index.get(key)
        if unitQn is None or key in seen: # a representation of itself would not terminate
            break
        seen.add(key)
        numerators, denominators = [unitQn], []
    return (tuple(sorted(numerators, key=str)), tuple(sorted(denominators, key=str)))

# ---- unit restrictions ----

def componentUnits(componentQn, compMdl):
    """(frozenset) -- the unit objects a unit component offers: the unit itself, or every unit object
    that is the target of a relationship of a domain network (whose domainClass is xbrl:unitDomain)."""
    cache = getattr(compMdl, "_componentUnits", None)
    if cache is None:
        cache = compMdl._componentUnits = {}
    units = cache.get(componentQn)
    if units is None:
        obj = compMdl.namedObjects.get(componentQn)
        if isinstance(obj, XbrlUnit):
            units = frozenset((componentQn,))
        else:
            units = frozenset(rel.target for rel in (getattr(obj, "relationships", None) or ())
                              if isinstance(compMdl.namedObjects.get(rel.target), XbrlUnit))
        cache[componentQn] = units
    return units

def unitRestrictions(qtQn, compMdl):
    """([XbrlQuantityType]) -- the quantities whose allowedUnits apply under a quantity: the quantity
    itself if it declares allowedUnits, and those that apply under its base.  A quantity's
    composition contributes none."""
    result = []
    seen = set()
    while qtQn is not None and qtQn not in seen:
        seen.add(qtQn)
        qtObj = compMdl.namedObjects.get(qtQn)
        if not isinstance(qtObj, XbrlQuantityType):
            break
        if qtObj.allowedUnits:
            result.append(qtObj)
        qtQn = qtObj.base
    return result

def _matches(measures, components, compMdl):
    """(bool) -- True where each measure can be paired with a distinct component offering it."""
    if len(measures) != len(components):
        return False
    offered = [componentUnits(c, compMdl) for c in components]
    used = [False] * len(offered)
    def assign(i):
        if i == len(measures):
            return True
        for j, units in enumerate(offered):
            if not used[j] and measures[i] in units:
                used[j] = True
                if assign(i + 1):
                    return True
                used[j] = False
        return False
    return assign(0)

def _equivalentForms(unitMeasures, compMdl):
    """([(tuple, tuple)]) -- the measure tuples with the same canonical unit dimension value as
    unitMeasures: the canonical value itself and every composite representation that canonicalises
    to it.  Comparing allowed units against each of these is the same as comparing canonical
    values, without enumerating the Cartesian product of a domain of units."""
    canonical = canonicalUnitValue(unitMeasures, compMdl)
    forms = [canonical, (tuple(unitMeasures[0]), tuple(unitMeasures[1]))]
    pending = [canonical]
    while pending:
        nums, dens = pending.pop()
        if len(nums) == 1 and not dens:
            unitObj = compMdl.namedObjects.get(nums[0])
            for measures in getattr(unitObj, "_unitsMeasures", None) or ():
                form = (tuple(measures[0]), tuple(measures[1]))
                if form not in forms:
                    forms.append(form)
                    if len(form[0]) == 1 and not form[1]: # a unit declared equal to another unit
                        pending.append(form)
    return forms

def permittedByRestriction(unitMeasures, qtObj, compMdl):
    """(bool) -- True where the unit dimension value equals, as canonical values, one of the allowed
    units of one of the entries of the quantity's allowedUnits."""
    for form in _equivalentForms(unitMeasures, compMdl):
        for entry in qtObj.allowedUnits:
            if (_matches(form[0], tuple(entry.numeratorComponents or ()), compMdl) and
                    _matches(form[1], tuple(entry.denominatorComponents or ()), compMdl)):
                return True
            # an allowed unit may itself canonicalise (si:m*si:m*si:m -> si:cubic_m), so compare the
            # canonical value of each choice where the entry is small enough to enumerate
            nums = [componentUnits(c, compMdl) for c in entry.numeratorComponents or ()]
            dens = [componentUnits(c, compMdl) for c in entry.denominatorComponents or ()]
            size = 1
            for units in nums + dens:
                size *= max(len(units), 1)
            if size <= 4096:
                target = canonicalUnitValue(unitMeasures, compMdl)
                for choice in product(*(nums + dens)):
                    if canonicalUnitValue((choice[:len(nums)], choice[len(nums):]), compMdl) == target:
                        return True
    return False

def entrySignatureMismatch(entry, qtSignature, compMdl):
    """(bool) -- True where some allowed unit of the entry has a signature other than qtSignature."""
    numerators = Counter()
    denominators = Counter()
    for isDenominator, components in enumerate((entry.numeratorComponents or (), entry.denominatorComponents or ())):
        for componentQn in components:
            signatures = {(_frozen(unitSignature(u, compMdl))) for u in componentUnits(componentQn, compMdl)}
            if len(signatures) != 1:
                return len(signatures) > 1 # units of different quantities; none at all is reported elsewhere
            num, den = next(iter(signatures))
            num, den = Counter(dict(num)), Counter(dict(den))
            if isDenominator:
                num, den = den, num
            numerators += num
            denominators += den
    return not signaturesEqual((+numerators, +denominators), qtSignature)

def _frozen(signature):
    return (frozenset(signature[0].items()), frozenset(signature[1].items()))
