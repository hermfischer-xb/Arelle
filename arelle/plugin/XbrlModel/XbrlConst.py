"""
See COPYRIGHT.md for copyright information.
"""
import regex as re
from arelle.ModelValue import qname
from arelle.XbrlConst import xsd

# MERGE TO arelle.XbrlConst when promoting plugin to infrastructure

# Sniffs a candidate OIM taxonomy document. Accepts any status date -- including
# the specification's own template -- so that recognition and acceptance are
# separate decisions: a document with an unknown date is recognised here and then
# reported against the namespace policy, rather than as an unknown document type.
oimTaxonomyDocTypePattern = re.compile(r"\s*\{.*\"documentType\"\s*:\s*\"https://xbrl.org/[^\"]+?/(?:module|compiled|archive|resourceBundle)\"", flags=re.DOTALL)
# The resource bundle doctype (tavi-01 "resource bundle module") replaced labelBundle and referenceBundle:
# one bundle holds label objects, reference objects or both. "compiled" is not a specification document
# type: it is this processor's serialisation of a resolved model (SaveModel, the ixbrl-viewer), kept until
# a specification defines one (see "derived content").
# ---------------------------------------------------------------------------
# Dated specification namespaces
#
# A specification namespace carries a status date that moves as the spec goes
# PWD -> CR -> REC, and the specification source itself carries a template in
# place of a date until one is settled -- which may be a year of review away.
# A document under development may legitimately use any of these; strictly, only
# a REC date is legitimate in production, and a specification revised after
# publication will have more than one REC date.
#
# The legacy arelle.XbrlConst idiom for this is a constant per date unioned into
# acceptance sets (see qnEnumerationItemType2014 / 2020 / YYYY). It works, but
# every new date touches every set *and* every comparison site, because a site
# must then test set membership rather than equality.
#
# Here a recognised date is instead folded onto one canonical namespace as a
# document is read, so the ~111 `qname(xbrl, ...)` sites downstream keep
# comparing a single constant, and adding a date is a table entry.
#
# The fold is only sound where the dates mean the same thing, which is true of
# every pre-REC date: they are all "the specification we implement now". A
# future REC that changes meaning would NOT be an alias, and would need the
# model to record which era it was loaded as so that behaviour can branch. That
# seam is deliberately left until there is a second REC to be concrete about.
# ---------------------------------------------------------------------------

STATUS_TEMPLATE = "template"
STATUS_PWD = "pwd"
STATUS_CR = "cr"
STATUS_REC = "rec"

# The date this build emits, and that date's standing.
statusDate = "2026"
statusDateStatus = STATUS_PWD

# Date token -> standing. The template is a syntactically legal URI path segment
# (its characters are RFC 3986 sub-delims and unreserved), so it needs no
# handling beyond appearing here.
#
# A published specification substitutes the template with its status and date,
# "PWD/2026-09-01", which is two path segments rather than one -- so a date
# token here may itself contain a slash (see datedNamespaceParts).
#
# Only Tavi-era dates belong in this table. XBRL 2.1-era namespaces that happen
# to carry a year -- xbrl.org/2003/instance, /2020/extensible-enumerations-2.0,
# /2021/oim-common/error -- are fixed by their own specifications and MUST NOT
# be folded.
recognisedStatusDates = {
    "((~status_date_uri~))": STATUS_TEMPLATE,
    "2025": STATUS_PWD,
    "2026": STATUS_PWD,
    "PWD/2026-09-01": STATUS_PWD,   # Project Tavi 1.0 PWD, as published
}

# Paths hanging off a dated https://xbrl.org/<date> stem, listed explicitly so
# that an unrelated xbrl.org URI is never rewritten by accident.
datedNamespacePaths = frozenset((
    "",                                     # the xbrl namespace itself
    "/report", "/quantity", "/accounting", "/ref", "/utr", "/transform-types", "/factSource",
    "/oimtaxonomy/error", "/oimtaxonomy/calculation/error",
    # documentType values share the stem and fold by the same rule
    "/module", "/compiled", "/archive", "/resourceBundle",
))

# Which standings a policy accepts as input.
namespacePolicies = {
    "production": (STATUS_REC,),
    "draft": (STATUS_REC, STATUS_CR, STATUS_PWD),
    "development": (STATUS_REC, STATUS_CR, STATUS_PWD, STATUS_TEMPLATE),
}
# No REC exists yet, so a production default would accept nothing. Change this
# to "production" once the specification is published.
defaultNamespacePolicy = "development"

# Irregular aliases: a namespace whose canonical form does not follow the dated
# stem, so the fold cannot derive it. None at present (the accounting namespace,
# once undated, is dated in the split specification's xbrla:accounting module).
irregularNamespaceAliases = {}

_datedNamespaceStem = "https://xbrl.org/"
# Longest path first, so that "/oimtaxonomy/calculation/error" is preferred over
# "/error" would be, and the empty path (the xbrl namespace itself) is tried last.
_datedNamespacePathsLongestFirst = tuple(
    sorted(datedNamespacePaths, key=len, reverse=True))


def datedNamespaceParts(uri):
    """Split a dated specification namespace into (date, path), or None.

    None for anything that is not https://xbrl.org/<date><knownPath>, which
    leaves XBRL 2.1-era and undated namespaces untouched.

    The date token is whatever stands between the xbrl.org stem and a known
    path. It is one segment while the specification is in development ("2026"),
    but a published specification dates itself by status and date, so the token
    may itself contain a slash: https://xbrl.org/PWD/2026-09-01/compiled. A
    multi-segment split is therefore only taken when it yields a date this build
    recognises -- which is what keeps XBRL 2.1-era URIs such as
    https://xbrl.org/2021/oim-common/error from being split at all. A
    single-segment date that is not recognised still splits, so that an unknown
    date reaches the caller's error reporting as an unknown date rather than as
    an unrecognised URI.
    """
    if not isinstance(uri, str) or not uri.startswith(_datedNamespaceStem):
        return None
    rest = uri[len(_datedNamespaceStem):]
    unrecognisedDate = None
    for path in _datedNamespacePathsLongestFirst:
        if path and not rest.endswith(path):
            continue
        date = rest[:len(rest) - len(path)] if path else rest
        if not date:
            continue
        if date in recognisedStatusDates:
            return date, path
        if unrecognisedDate is None and "/" not in date:
            unrecognisedDate = (date, path)
    return unrecognisedDate


def namespaceStatus(uri):
    """The standing of a dated namespace's date, or None if it is not one."""
    parts = datedNamespaceParts(uri)
    return None if parts is None else recognisedStatusDates.get(parts[0])


def normalizeNamespace(uri, policy=None):
    """Fold a recognised dated namespace onto the canonical date.

    Returns (uri, status). `status` is None where the URI is not a dated
    specification namespace, in which case it is returned unchanged. An
    unrecognised date is also returned unchanged, so that it reaches the
    caller's own error reporting rather than being quietly accepted.
    """
    parts = datedNamespaceParts(uri)
    if parts is None:
        return uri, None
    date, path = parts
    status = recognisedStatusDates.get(date)
    if status is None:
        return uri, None
    if not isAcceptedNamespaceStatus(status, policy):
        return uri, status
    irregular = irregularNamespaceAliases.get(path)
    if irregular is not None:
        return irregular, status
    return f"https://xbrl.org/{statusDate}{path}", status


def isAcceptedNamespaceStatus(status, policy=None):
    if status is None:
        return True
    accepted = namespacePolicies.get(policy or defaultNamespacePolicy,
                                     namespacePolicies[defaultNamespacePolicy])
    return status in accepted


def isOimTaxonomyDocType(documentType, policy=None):
    """Whether a documentType names an OIM taxonomy document, at any known date."""
    normalized, _status = normalizeNamespace(documentType, policy)
    return normalized in oimTaxonomyDocTypes


oimResourceBundleDocType = f"https://xbrl.org/{statusDate}/resourceBundle"
oimBundleDocTypes = (oimResourceBundleDocType,)
oimCompiledDocType = f"https://xbrl.org/{statusDate}/compiled" # processor extension, see above
oimTaxonomyDocTypes = (
        f"https://xbrl.org/{statusDate}/module",
        oimCompiledDocType,
        f"https://xbrl.org/{statusDate}/archive",
        oimResourceBundleDocType,
    )

xbrl = f"https://xbrl.org/{statusDate}"
xbrla = f"https://xbrl.org/{statusDate}/accounting"
xbrlr = f"https://xbrl.org/{statusDate}/report"
xbrlq = f"https://xbrl.org/{statusDate}/quantity"
xbrlfs = f"https://xbrl.org/{statusDate}/factSource"
# Provisional terms implemented ahead of the specification (see resources/xbrlx.json).
# Deliberately not an xbrl.org URI: these are not sanctioned by the standards body,
# and naming them under one would misrepresent their status.
xbrlx = "https://arelle.org/2026/oim-taxonomy/experimental"

# The reserved prefixes (tavi-01 "Namespaces and namespace prefixes"), plus xbrlx.
reservedPrefixNamespaces = {
    "xbrl": xbrl,
    "xbrlr": xbrlr,
    "xbrlq": xbrlq,
    "xbrla": xbrla,
    "xbrli-2003": "http://www.xbrl.org/2003/instance",
    "xs": xsd,
    "enum2": "http://xbrl.org/2020/extensible-enumerations-2.0",
    "oimce": "https://xbrl.org/2021/oim-common/error",
    "oime": "http://www.xbrl.org/2021/oim/error",
    "oimte": f"https://xbrl.org/{statusDate}/oimtaxonomy/error",
    "oimtce": f"https://xbrl.org/{statusDate}/oimtaxonomy/calculation/error",
    "iso4217": "http://www.xbrl.org/2003/iso4217",
    "lei": "http://standards.iso.org/iso/17442",
    "utr": f"https://xbrl.org/{statusDate}/utr",
    "ref": f"https://xbrl.org/{statusDate}/ref",
    "xbrltt": f"https://xbrl.org/{statusDate}/transform-types",
    "xbrlfs": xbrlfs,
    "xbrlx": xbrlx
    }

# Modules this processor provides, by expanded module name -> file under resources/.
#
# Core modules (tavi-01 "Core modules") are imported by expanded name and MUST NOT appear in an
# import mapping. xs:XMLSchemaTypes is imported by xbrlr:dataTypes; it is listed so that the core
# modules' own imports resolve.
coreModuleFiles = {
    qname(xbrl, "xbrl:base"): "core-modules/base.json",
    qname(xbrlr, "xbrlr:dataTypes"): "core-modules/types.json",
    qname(xbrlq, "xbrlq:quantityTypes"): "core-modules/quantity.json",
    qname(f"https://xbrl.org/{statusDate}/ref", "ref:referenceProperties"): "core-modules/ref.json",
    qname(xbrla, "xbrla:accounting"): "core-modules/xbrla.json",
    qname(xsd, "xs:XMLSchemaTypes"): "core-modules/xs-types.json",
}
# This processor's own modules, also imported by name (not specification modules): the error
# taxonomies ErrorCatalog reads, the provisional xbrlx terms, and the SEC transformation registry,
# which a legacy US report names its transforms in -- a processor that cannot resolve them reports
# every such fact twice, once for the unresolvable transformation and once for the untransformed text.
processorModuleFiles = {
    qname("https://xbrl.org/2021/oim-common/error", "oimce:ErrorsTaxonomy"): "oimce.json",
    qname("http://www.xbrl.org/2021/oim/error", "oime:ErrorsTaxonomy"): "oime.json",
    qname(f"https://xbrl.org/{statusDate}/oimtaxonomy/error", "oimte:ErrorsTaxonomy"): "oimte.json",
    qname(f"https://xbrl.org/{statusDate}/oimtaxonomy/calculation/error", "oimtce:ErrorsTaxonomy"): "oimtce.json",
    qname("https://xbrl.org/CR/2022-10-12/error", "calc11e:ErrorsTaxonomy"): "calc11e.json",
    qname("http://www.sec.gov/inlineXBRL/transformation/2015-08-31", "ixt-sec:TransformsTaxonomyModule"): "sec-transform-types.json",
    qname(xbrlx, "xbrlx:experimentalModule"): "xbrlx.json",
    # core objects tavi-01 defines but no core module at the spec pin does (xbrl:group-content);
    # loaded with xbrl:base, and to be removed when the spec's base module defines them
    qname(xbrl, "xbrl:baseSupplement"): "base-supplement.json",
}
builtInModuleFiles = {**coreModuleFiles, **processorModuleFiles}

# Registry modules (tavi-01 "Registry modules") are imported through an import mapping to the
# location of the version used; importing one without a mapping is oimte:taxonomyNotFound. No
# location is published yet, so a mapped URL whose file name is that of a bundled registry module
# resolves to the bundled copy (registryModuleFileFor). Modules this processor generates (the
# inline and legacy loaders) map to the bundled files directly.
registryModuleFiles = {
    qname(f"https://xbrl.org/{statusDate}/utr", "utr:units"): "registry-modules/utr.json",
    qname("http://www.xbrl.org/2003/iso4217", "iso4217:currencyUnits"): "registry-modules/iso4217.json",
    qname(f"https://xbrl.org/{statusDate}/transform-types", "xbrltt:transforms"): "registry-modules/transform-types.json",
    qname(xbrlfs, "xbrlfs:factSource"): "registry-modules/factSource.json",
}
_registryModuleByFileName = {f.rpartition("/")[2]: f for f in registryModuleFiles.values()}

def registryModuleFileFor(moduleQn, url):
    """The bundled file (relative to resources/) for an import-mapped registry module, or None.

    Used when the mapped URL is for a registry module this processor bundles: the module named
    must be a registry module and the URL's file name must be that module's file name, so that a
    mapping to some other document is never silently replaced.
    """
    bundled = registryModuleFiles.get(moduleQn)
    if bundled is None or not url:
        return None
    fileName = url.replace("\\", "/").rpartition("/")[2]
    return bundled if _registryModuleByFileName.get(fileName) == bundled else None

# Every module file shipped, core and registry, for code that reads declarations straight from
# them (the legacy loader's relationship and label types).
specModuleFiles = tuple(coreModuleFiles.values()) + tuple(registryModuleFiles.values())

qnStdLabel = qname(xbrl, "xbrl:label")

# The calculation relationship type, defined in the xbrla:accounting core module. (The PWD's
# xbrl:summation-item is not accepted on this branch; the PWD demo branches still read it.)
qnXbrlSummationConcept = qname(xbrla, "xbrla:summation-concept")
qnsXbrlSummationConcept = frozenset((qnXbrlSummationConcept,))
qnXsDate = qname(xsd, "xs:date")
qnXsDateTime = qname(xsd, "xs:dateTime")
qnXsDuration = qname(xsd, "xs:duration")
qnXsQName = qname(xsd, "xs:QName")

qnXbrlHeadingObj = qname(xbrl, "xbrl:headingObject")
qnXbrlConceptObj = qname(xbrl, "xbrl:conceptObject")
qnXbrlDimensionObj = qname(xbrl, "xbrl:dimensionObject")
qnXbrlEntityObj = qname(xbrl, "xbrl:entityObject")
qnXbrlMemberObj = qname(xbrl, "xbrl:memberObject")
qnXbrlImportTaxonomyObj = qname(xbrl, "xbrl:importTaxonomyObject")
qnXbrlUnitObj = qname(xbrl, "xbrl:unitObject")
qnXbrlPeriodObj = qname(xbrl, "xbrl:periodObject")
qnXbrlLabelObj = qname(xbrl, "xbrl:labelObject")
qnXbrlPropertyObj = qname(xbrl, "xbrl:propertyObject")
qnXbrlReferenceObj = qname(xbrl, "xbrl:referenceObject")

qnBuiltInCoreObjectsTaxonomy = qname(xbrl, "xbrl:BuiltInCoreObjectsTaxonomy")

qnErrorQname = qname(None, "InvalidQName")

objectsWithProperties = {
    qname(xbrl, "xbrl:XBRLModelObject"),
    qnXbrlConceptObj,   
    qnXbrlHeadingObj,
    qname(xbrl, "xbrl:cubeObject"),
    qname(xbrl, "xbrl:dimensionObject"),
    qname(xbrl, "xbrl:domainObject"),
    qname(xbrl, "xbrl:domainClassObject"),
    qnXbrlEntityObj,
    qname(xbrl, "xbrl:periodObject"),
    qname(xbrl, "xbrl:factObject"),
    qname(xbrl, "xbrl:valueSourceObject"),
    qname(xbrl, "xbrl:sourceLocatorObject"),
    # the xbrlfs:factSource registry module's names for the two above (see XbrlModule.xbrlObjectTypes)
    qname(xbrl, "xbrl:factValueSourceObject"),
    qname(xbrl, "xbrl:factValueAnchorObject"),
    qname(xbrl, "xbrl:groupObject"),
    qname(xbrl, "xbrl:networkObject"),
    qnXbrlLabelObj,
    qnXbrlMemberObj,
    qnXbrlReferenceObj,
    qname(xbrl, "xbrl:relationshipObject"),
    }

qnXbrlRootSource = qname(xbrl, "xbrl:rootSource")
# tavi-01 group tree: the xbrl:base network that organises groups, and its relationship type
qnXbrlGroupTree = qname(xbrl, "xbrl:groupTree")
qnXbrlGroupContent = qname(xbrl, "xbrl:group-content")

unsupportedTypedDimensionDataTypes = set(
    qname(xsd, n) for n in ("ENTITY", "ENTITIES", "ID", "IDREF", "IDREFS", "NMTOKEN", "NMTOKENS", "NOTATION"))

xbrlTaxonomyObjects = {
    "documentInfo": {
        "documentType": oimTaxonomyDocTypes[0],
        "namespaces": {
            "xbrl": xbrl,
            "xbrli": "https://xbrl.org/2025/instance",
            "xs": xsd
        }
    },
    "taxonomy": {
        "name": "xbrl:BuiltInCoreObjectsTaxonomy",
        "frameworkName": "types",
        "version": "2025",
        "dataTypes": [
            {
                "name": "xs:string",
                "baseType": "xs:string"
            },
            {
                "name": "xs:boolean",
                "baseType": "xs:boolean"
            },
            {
                "name": "xs:decimal",
                "baseType": "xs:decimal"
            },
            {
                "name": "xs:float",
                "baseType": "xs:float"
            },
            {
                "name": "xs:double",
                "baseType": "xs:double"
            },
            {
                "name": "xs:duration",
                "baseType": "xs:duration"
            },
            {
                "name": "xs:dateTime",
                "baseType": "xs:dateTime"
            },
            {
                "name": "xs:time",
                "baseType": "xs:time"
            },
            {
                "name": "xs:date",
                "baseType": "xs:date"
            },
            {
                "name": "xs:gYearMonth",
                "baseType": "xs:gYearMonth"
            },
            {
                "name": "xs:gYear",
                "baseType": "xs:gYear"
            },
            {
                "name": "xs:gMonthDay",
                "baseType": "xs:gMonthDay"
            },
            {
                "name": "xs:gDay",
                "baseType": "xs:gDay"
            },
            {
                "name": "xs:gMonth",
                "baseType": "xs:gMonth"
            },
            {
                "name": "xs:hexBinary",
                "baseType": "xs:hexBinary"
            },
            {
                "name": "xs:base64Binary",
                "baseType": "xs:base64Binary"
            },
            {
                "name": "xs:anyURI",
                "baseType": "xs:anyURI"
            },
            {
                "name": "xs:QName",
                "baseType": "xs:QName"
            },
            {
                "name": "xs:NOTATION",
                "baseType": "xs:NOTATION"
            },
            {
                "name": "xs:normalizedString",
                "baseType": "xs:string"
            },
            {
                "name": "xs:token",
                "baseType": "xs:normalizedString"
            },
            {
                "name": "xs:language",
                "baseType": "xs:token"
            },
            {
                "name": "xs:NMTOKEN",
                "baseType": "xs:token"
            },
            {
                "name": "xs:NMTOKENS",
                "baseType": "xs:NMTOKEN"
            },
            {
                "name": "xs:Name",
                "baseType": "xs:token"
            },
            {
                "name": "xs:NCName",
                "baseType": "xs:Name"
            },
            {
                "name": "xs:ID",
                "baseType": "xs:NCName"
            },
            {
                "name": "xs:IDREF",
                "baseType": "xs:NCName"
            },
            {
                "name": "xs:IDREFS",
                "baseType": "xs:IDREF"
            },
            {
                "name": "xs:ENTITY",
                "baseType": "xs:IDREF"
            },
            {
                "name": "xs:ENTITIES",
                "baseType": "xs:ENTITY"
            },
            {
                "name": "xs:integer",
                "baseType": "xs:decimal"
            },
            {
                "name": "xs:nonPositiveInteger",
                "baseType": "xs:integer",
                "maxInclusive": 0

            },
            {
                "name": "xs:negativeInteger",
                "baseType": "xs:nonPositiveInteger",
                "maxInclusive": -1
            },
            {
                "name": "xs:long",
                "baseType": "xs:integer"
            },
            {
                "name": "xs:int",
                "baseType": "xs:long",
                "maxInclusive": 2147483647,
                "minInclusive":  -2147483648
            },
            {
                "name": "xs:short",
                "baseType": "xs:int",
                "maxInclusive": 32767,
                "minInclusive":  -32768
            },
            {
                "name": "xs:byte",
                "baseType": "xs:short",
                "maxInclusive": 127,
                "minInclusive":  -128
            },
            {
                "name": "xs:nonNegativeInteger",
                "baseType": "xs:integer",
                "minInclusive":  0
            },
            {
                "name": "xs:unsignedLong",
                "baseType": "xs:nonNegativeInteger",
                "maxInclusive": 18446744073709551615
            },
            {
                "name": "xs:unsignedInt",
                "baseType": "xs:unsignedInt",
                "maxInclusive": 4294967295
            },
            {
                "name": "xs:unsignedShort",
                "baseType": "xs:unsignedInt",
                "maxInclusive": 65535
            },
            {
                "name": "xs:unsignedByte",
                "baseType": "xs:unsignedShort",
                "maxInclusive": 255
            },
            {
                "name": "xs:positiveInteger",
                "baseType": "xs:nonNegativeInteger",
                "minInclusive":  1
            },
            {
                "name": "xs:yearMonthDuration",
                "baseType": "xs:duration"
            },
            {
                "name": "xs:dayTimeDuration",
                "baseType": "xs:duration"
            },
            {
                "name": "xs:dateTimeStamp",
                "baseType": "xs:dateTime"
            }
        ]
    }
}

EMPTY_FROZENSET = frozenset()

def cbor2Module():
    """The cbor2 module, imported on first use.

    CBOR is one of the OIM's serializations but a rarely used one, so the
    dependency is not paid for by the far more common .json path: it is imported
    only when a .cbor document is actually read or written. An installation
    without cbor2 gets an actionable message here rather than an ImportError on
    plugin load.
    """
    try:
        import cbor2
    except ImportError:
        raise RuntimeError(
            "Reading or writing an OIM .cbor document requires the cbor2 package: "
            "pip install cbor2")
    return cbor2


def bundledModuleImports(*moduleQns):
    """(namespaces, importedTaxonomies, importMapping) for a module this processor generates.

    Core and processor modules are imported by name; registry modules get an import mapping to the
    bundled file (an absolute path, which the loader reads directly). Each QName's prefix is bound
    in the returned namespaces so the entries resolve in the generated document.
    """
    import os
    resourcesDir = os.path.join(os.path.dirname(__file__), "resources")
    namespaces, imports, mapping = {}, [], {}
    for qn in moduleQns:
        namespaces[qn.prefix] = qn.namespaceURI
        name = f"{qn.prefix}:{qn.localName}"
        imports.append({"xbrlModelName": name})
        if qn in registryModuleFiles:
            mapping[name] = os.path.join(resourcesDir, registryModuleFiles[qn])
    return namespaces, imports, mapping

qnBaseModule = qname(xbrl, "xbrl:base")
qnXsTypesModule = qname(xsd, "xs:XMLSchemaTypes")
qnBaseSupplementModule = qname(xbrl, "xbrl:baseSupplement")
qnDataTypesModule = qname(xbrlr, "xbrlr:dataTypes")
qnQuantityTypesModule = qname(xbrlq, "xbrlq:quantityTypes")
qnAccountingModule = qname(xbrla, "xbrla:accounting")
qnReferencePropertiesModule = qname(f"https://xbrl.org/{statusDate}/ref", "ref:referenceProperties")
qnUnitsModule = qname(f"https://xbrl.org/{statusDate}/utr", "utr:units")
qnCurrencyUnitsModule = qname("http://www.xbrl.org/2003/iso4217", "iso4217:currencyUnits")
qnTransformsModule = qname(f"https://xbrl.org/{statusDate}/transform-types", "xbrltt:transforms")
qnFactSourceModule = qname(xbrlfs, "xbrlfs:factSource")
qnSecTransformsModule = qname("http://www.sec.gov/inlineXBRL/transformation/2015-08-31", "ixt-sec:TransformsTaxonomyModule")
# What a generated report module imports: the core modules a report's concepts and facts use,
# and the registry modules for its units, transforms and fact maps. ref:referenceProperties is
# listed because xbrla:accounting uses ref:Requirement without importing it.
reportModuleImports = (qnBaseModule, qnDataTypesModule, qnQuantityTypesModule, qnReferencePropertiesModule,
                       qnAccountingModule, qnUnitsModule, qnCurrencyUnitsModule, qnTransformsModule, qnFactSourceModule)
