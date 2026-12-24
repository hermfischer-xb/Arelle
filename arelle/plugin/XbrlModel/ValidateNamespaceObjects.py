'''
See COPYRIGHT.md for copyright information.
'''
from arelle.ModelValue import QName
from .ErrorCatalog import emit_error
from .XbrlConst import reservedPrefixNamespaces, qnXbrlPropertyObj
from .XbrlModule import XbrlModule, XbrlModuleType, xbrlObjectQNames, isOfObjectClass
from .XbrlTypes import collectionInfo


def validateNamespaceFamily(compMdl, module, oimFile, *, assertObjectType, validateQNameReference, validateProperties):
    """Validate module-level namespace, moduleType and self-properties of the taxonomy module."""
    txmyNamespace = module.name.namespaceURI
    isCompiledModel = module.modelForm == "compiled"

    # Taxonomy object
    assertObjectType(compMdl, module, XbrlModule)

    # moduleType (tavi-01 module type object constraints). An omitted moduleType is xbrl:module, which
    # places no restrictions, so only a declared one is checked. The constraints apply to the module's own
    # objects and to the properties of its own XBRL model object, before any import or extension.
    if module.moduleType:
        modTpObj = validateQNameReference(compMdl, module, "moduleType", XbrlModuleType)
        if modTpObj:
            if modTpObj.allowedObjects:
                disallowedObjs = set()
                for propName, propType in XbrlModule.propertyNameTypes(skipParentProperty=True):
                    cInfo = collectionInfo(propType)
                    if cInfo is not None and len(getattr(module, propName, None) or ()) > 0:
                        eltType = cInfo[1]
                        objTypeQn = xbrlObjectQNames.get(eltType)
                        if objTypeQn is not None and not isOfObjectClass(eltType, modTpObj.allowedObjects):
                            disallowedObjs.add(objTypeQn)
                disallowedObjs -= {qnXbrlPropertyObj}
                if disallowedObjs:
                    emit_error(compMdl, "oimte:objectDisallowedForModuleType",
                               _("The moduleType %(moduleType)s does not allow objects %(objNames)s."),
                               xbrlObject=module, moduleType=module.moduleType,
                               objNames=", ".join(str(p) for p in disallowedObjs))
            modulePropQns = set(p.propertyType for p in module.properties or ())
            reqProps = modTpObj.requiredProperties or set()
            missingReqProps = reqProps - modulePropQns
            if missingReqProps:
                emit_error(compMdl, "oimte:missingRequiredModuleTypeProperty",
                           _("The moduleType %(moduleType)s requires properties %(propNames)s."),
                           xbrlObject=module, moduleType=module.moduleType,
                           propNames=", ".join(str(p) for p in missingReqProps))
            if modTpObj.additionalPropertiesAllowed is False:
                extraProps = modulePropQns - reqProps - (modTpObj.optionalProperties or set())
                if extraProps:
                    emit_error(compMdl, "oimte:propertyDisallowedForModuleType",
                               _("The moduleType %(moduleType)s does not allow properties %(propNames)s."),
                               xbrlObject=module, moduleType=module.moduleType,
                               propNames=", ".join(str(p) for p in extraProps))

    # object-namespace checks across all module collections.
    # Use the resolved documentNamespaceURI when available; fall back to the module name's namespace.
    # When documentNamespacePrefix was absent (documentNamespaceNotDefined already raised),
    # _documentNamespaceURI is None and we skip the per-object mismatch check.
    documentNamespaceURI = getattr(module, "_documentNamespaceURI", None) or txmyNamespace
    hasDefinedDocumentNamespace = getattr(module, "_documentNamespaceURI", None) is not None
    # A resource bundle module is an overlay that annotates objects of ANOTHER
    # model; its labels are nameless and its references are named in the target model's namespace, so the
    # "objects MUST be in the documentNamespacePrefix namespace" rule (stated only for module documentType)
    # does not apply. Skip the per-object namespace-mismatch check for bundle modules.
    isBundleModule = getattr(module, "_isBundle", False)
    for txMdlPropName, propType in XbrlModule.propertyNameTypes(skipParentProperty=True):
        if collectionInfo(propType) is not None:
            for txMdlObj in getattr(module, txMdlPropName, None) or ():
                name = getattr(txMdlObj, "name", None)
                if isinstance(name, QName):
                    ns = name.namespaceURI
                    if ns != documentNamespaceURI and not isCompiledModel and hasDefinedDocumentNamespace and not isBundleModule:
                        if ns in reservedPrefixNamespaces.values():
                            emit_error(compMdl, "oimce:invalidURIForReservedAlias",
                                       _("The taxonomy module object %(name)s cannot have a reserved namespace URI."),
                                       xbrlObject=txMdlObj, name=name)
                        else:
                            # Report the namespace the object was required to be in -- the
                            # module's documentNamespacePrefix -- not the module name's own
                            # prefix, which is frequently a different one and made the
                            # message read as though the object matched what it violated.
                            emit_error(compMdl, "oimte:objectNamespaceMismatch",
                                       _("The taxonomy module object %(name)s is in namespace %(objectNamespace)s, "
                                         "but the module's documentNamespacePrefix namespace is %(documentNamespace)s."),
                                       xbrlObject=txMdlObj, name=name,
                                       objectNamespace=ns, documentNamespace=documentNamespaceURI)

    validateProperties(compMdl, oimFile, module, module)
