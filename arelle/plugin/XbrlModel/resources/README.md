# XbrlModel plugin resources

`core-modules/`, `registry-modules/` and `tavi-schema.json` are unmodified copies from the Tavi
specification repository (tavi/tavi-spec, branch `phase-split`, commit 6964073, 2026-12-24:
`core-modules/`, `registry-modules/`, `schemas/tavi-schema.json`), except `registry-modules/factSource*.json`,
which add the xbrlfs:pdfImageLocatorType of Part 03 (unchanged in tavi-spec since 4cf7970). Replace them wholesale when the
specification pin moves; do not edit them here. Anything this plugin needs beyond the specification
goes in a module of its own (`xbrlx.json`), or in code (`XbrlConst.py`, the schema overlay in
`__init__.py`).

- Core modules (`xbrl:base`, `xbrlr:dataTypes`, `xbrlq:quantityTypes`, `ref:referenceProperties`,
  `xbrla:accounting`, `xs:XMLSchemaTypes`) are imported by name; `XbrlConst.builtInPrefixTaxonomies`
  maps each reserved prefix to its file.
- Registry modules (`utr:units`, `iso4217:currencyUnits`, `xbrltt:transforms`, `xbrlfs:factSource`) are
  imported through an import mapping, as the specification requires. No published location exists yet,
  so a mapped URL whose file name is one of `registry-modules/` resolves to the copy here
  (`XbrlConst.registryModuleFiles`).
- `*-labels.json` and `*-references.json` are resource bundle modules for the module of the same stem.

The other files are this plugin's own: the error taxonomies (`oimce`, `oime`, `oimte`, `oimtce`,
`calc11e`), loaded by `ErrorCatalog`; `xbrlx.json`, provisional terms implemented ahead of the
specification; and `sec-transform-types.json`, the SEC transformation registry.
