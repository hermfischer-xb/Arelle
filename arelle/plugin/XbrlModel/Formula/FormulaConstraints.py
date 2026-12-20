"""
FormulaConstraints.py - static expressions.

A static expression may reference model objects and their properties, and may navigate, but
may not reference reported data or anything outside the model (tavi-formula, "Static
Expressions"). nonStaticReasons reports why an expression is not static; _walk is shared with
FormulaParameters.

Relationship type `constraints`, which this module evaluated, are not in the split tavi-01, so
their evaluation was removed.

See COPYRIGHT.md for copyright information.
"""
from __future__ import annotations

from typing import Any, Iterable, List


# Functions whose result depends on state outside the model. model() is the
# model being evaluated and is static; model(url) is another model.
_NON_STATIC_FUNCTIONS = frozenset((
    "taxonomy", "instance",
    "csv-data", "excel-data", "json-data", "xml-data-flat",
    "random",
))

# Properties whose value depends on reported data.
_FACT_DEPENDENT_PROPERTIES = frozenset((
    "facts", "factValues", "footnotes", "entities", "units",
))


def _walk(node: Any) -> Iterable[Any]:
    """Yield every dict-like node of a parsed expression."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _walk(value)
    elif isinstance(node, (list, tuple)):
        for item in node:
            yield from _walk(item)
    else:
        # a ParseResults behaves like a sequence and may carry named children
        asList = getattr(node, "asList", None)
        if callable(asList):
            try:
                for item in node:
                    yield from _walk(item)
            except TypeError:
                pass


def nonStaticReasons(expr: Any) -> List[str]:
    """Why an expression is not static, or an empty list if it is.

    Reported all at once rather than first-only: an author fixing a constraint
    wants to see everything wrong with it.
    """
    reasons: List[str] = []
    for node in _walk(expr):
        if not isinstance(node, dict):
            continue
        if "factQuery" in node:
            reasons.append("a fact query references reported data")
        funcCall = node.get("funcCall")
        if isinstance(funcCall, dict):
            name = funcCall.get("funcName")
            if name in _NON_STATIC_FUNCTIONS:
                reasons.append(f"the function {name}() reaches outside the model")
            elif name == "model" and funcCall.get("args"):
                reasons.append("model(url) reaches another model")
        navigate = node.get("navigateExpr")
        if isinstance(navigate, dict) and navigate.get("modelValue") is not None:
            reasons.append("a navigate `model` clause reaches another model")
        propName = node.get("propName")
        if propName in _FACT_DEPENDENT_PROPERTIES:
            reasons.append(f"the property {propName} depends on reported data")
    # stable, de-duplicated
    seen, unique = set(), []
    for r in reasons:
        if r not in seen:
            seen.add(r)
            unique.append(r)
    return unique


