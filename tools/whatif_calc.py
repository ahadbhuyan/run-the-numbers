#!/usr/bin/env python3
"""whatif_calc: turn an episode.yaml into checked numbers, rendered scripts,
a fact-check report and math cards.

Usage:
    .venv/bin/python tools/whatif_calc.py episodes/<slug>/episode.yaml [--out DIR] [--no-cards]

Inputs (episodes/<slug>/):
    episode.yaml   assumptions (value, unit, source URL), results (formulas),
                   literal: (years, counts), terms: (names like "Apollo 11")
    *.md           scripts with {{key}} placeholders (script.md, short1.md, ...)

Outputs (.tmp/episodes/<slug>/ unless --out):
    numbers.json   one record per number: SI value, display, spoken, metric
    <name>.md      each script with placeholders filled in
    factcheck.md   table for the human fact-check gate, incl. cross-checks
    sources.md     source list to paste into the video description
    cards/         <key>_9x16.png (1080x1920) and <key>_16x9.png (1920x1080)

Exit codes: 0 ok (warnings may be printed), 1 an episode error, 2 bad usage.
"""
from __future__ import annotations

import argparse
import ast
import hashlib
import json
import math
import operator
import re
import sys
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

import pint
import yaml
from num2words import num2words

ROOT = Path(__file__).resolve().parents[1]

ureg = pint.UnitRegistry()
ureg.autoconvert_offset_to_baseunit = True  # lets degC/degF take part in arithmetic
Q_ = ureg.Quantity

MAX_EXPONENT = 100          # |exponent| cap so a typo like 2**10**10 fails fast
DEFAULT_SIG_FIGS = 3
DEFAULT_TOLERANCE = 0.25    # cross-check warning threshold (D15)
FUNCS = ("sqrt", "exp", "log", "sin", "cos", "min", "max")
CONSTANTS = {"pi": math.pi}


class EpisodeError(Exception):
    """A problem in episode.yaml, reported with the yaml key it came from."""

    def __init__(self, where: str, msg: str):
        super().__init__(f"{where}: {msg}")
        self.where = where


# ---------------------------------------------------------------- units

# canonical pint unit -> (display singular, display plural, spoken singular, spoken plural)
_RAW_LABELS = {
    "mph": ("mph", "mph", "mile per hour", "miles per hour"),
    "mile": ("mile", "miles", "mile", "miles"),
    "foot": ("foot", "feet", "foot", "feet"),
    "inch": ("inch", "inches", "inch", "inches"),
    "pound": ("pound", "pounds", "pound", "pounds"),
    "short_ton": ("ton", "tons", "ton", "tons"),
    "degF": ("°F", "°F", "degree Fahrenheit", "degrees Fahrenheit"),
    "degC": ("°C", "°C", "degree Celsius", "degrees Celsius"),
    "kelvin": ("K", "K", "kelvin", "kelvin"),
    "millisecond": ("ms", "ms", "millisecond", "milliseconds"),
    "second": ("second", "seconds", "second", "seconds"),
    "minute": ("minute", "minutes", "minute", "minutes"),
    "hour": ("hour", "hours", "hour", "hours"),
    "day": ("day", "days", "day", "days"),
    "year": ("year", "years", "year", "years"),
    "gallon": ("gallon", "gallons", "gallon", "gallons"),
    "mile ** 3": ("cubic mile", "cubic miles", "cubic mile", "cubic miles"),
    "mile ** 2": ("square mile", "square miles", "square mile", "square miles"),
    "foot ** 2": ("square foot", "square feet", "square foot", "square feet"),
    "psi": ("psi", "psi", "pound per square inch", "pounds per square inch"),
    "foot / second ** 2": ("ft/s²", "ft/s²", "foot per second squared", "feet per second squared"),
    "pound_force": ("lbf", "lbf", "pound of force", "pounds of force"),
    "pound / foot ** 3": ("lb/ft³", "lb/ft³", "pound per cubic foot", "pounds per cubic foot"),
    "joule": ("joule", "joules", "joule", "joules"),
    "watt": ("watt", "watts", "watt", "watts"),
    "light_year": ("light-year", "light-years", "light-year", "light-years"),
    "percent": ("%", "%", "percent", "percent"),
    "megaton_TNT": ("megaton", "megatons", "megaton", "megatons"),
    "kiloton_TNT": ("kiloton", "kilotons", "kiloton", "kilotons"),
    "ton_TNT": ("ton of TNT", "tons of TNT", "ton of TNT", "tons of TNT"),
    "degree": ("°", "°", "degree", "degrees"),
    # metric (card brackets, or explicit display_unit)
    "kilometer": ("km", "km", "kilometer", "kilometers"),
    "meter": ("m", "m", "meter", "meters"),
    "centimeter": ("cm", "cm", "centimeter", "centimeters"),
    "millimeter": ("mm", "mm", "millimeter", "millimeters"),
    "gram": ("g", "g", "gram", "grams"),
    "kilogram": ("kg", "kg", "kilogram", "kilograms"),
    "metric_ton": ("tonne", "tonnes", "metric ton", "metric tons"),
    "kilometer / hour": ("km/h", "km/h", "kilometer per hour", "kilometers per hour"),
    "meter / second": ("m/s", "m/s", "meter per second", "meters per second"),
    "liter": ("L", "L", "liter", "liters"),
    "kilometer ** 3": ("km³", "km³", "cubic kilometer", "cubic kilometers"),
    "kilometer ** 2": ("km²", "km²", "square kilometer", "square kilometers"),
    "meter ** 2": ("m²", "m²", "square meter", "square meters"),
    "kilopascal": ("kPa", "kPa", "kilopascal", "kilopascals"),
    "meter / second ** 2": ("m/s²", "m/s²", "meter per second squared", "meters per second squared"),
    "newton": ("N", "N", "newton", "newtons"),
    "kilogram / meter ** 3": ("kg/m³", "kg/m³", "kilogram per cubic meter", "kilograms per cubic meter"),
}
LABELS = {str(ureg.Unit(k)): v for k, v in _RAW_LABELS.items()}

# US display unit -> metric unit shown in brackets on cards (D12)
_RAW_METRIC = {
    "mph": "kilometer / hour", "mile": "kilometer", "foot": "meter", "inch": "centimeter",
    "pound": "kilogram", "short_ton": "metric_ton", "degF": "degC", "gallon": "liter",
    "mile ** 3": "kilometer ** 3", "mile ** 2": "kilometer ** 2", "foot ** 2": "meter ** 2",
    "psi": "kilopascal", "foot / second ** 2": "meter / second ** 2", "pound_force": "newton",
    "pound / foot ** 3": "kilogram / meter ** 3",
}
METRIC_FOR = {str(ureg.Unit(k)): str(ureg.Unit(v)) for k, v in _RAW_METRIC.items()}


def default_display_unit(q) -> str:
    """US-first display unit for a quantity, chosen by dimension and size (D12)."""
    dim = q.dimensionality
    if str(q.units) in ("degree", "radian", "arcminute", "arcsecond", "turn"):
        return "degree"
    if q.dimensionless:
        return ""
    if dim == ureg.mile.dimensionality:
        return "foot" if abs(q.m_as("foot")) < 5280 else "mile"
    if dim == ureg.mph.dimensionality:
        return "mph"
    if dim == ureg.pound.dimensionality:
        return "pound" if abs(q.m_as("pound")) < 2000 else "short_ton"
    if dim == ureg.kelvin.dimensionality:
        return "degF"
    if dim == ureg.second.dimensionality:
        s = abs(q.m_as("second"))
        if s < 120:
            return "second"
        if s < 120 * 60:
            return "minute"
        if s < 48 * 3600:
            return "hour"
        if s < 730 * 86400:
            return "day"
        return "year"
    if dim == (ureg.mile ** 2).dimensionality:
        return "mile ** 2" if abs(q.m_as("mile ** 2")) >= 1 else "foot ** 2"
    if dim == ureg.gallon.dimensionality:
        return "gallon" if abs(q.m_as("gallon")) < 1e9 else "mile ** 3"
    if dim == (ureg.foot / ureg.second ** 2).dimensionality:
        return "foot / second ** 2"
    if dim == ureg.psi.dimensionality:
        return "psi"
    if dim == ureg.joule.dimensionality:
        return "joule"
    if dim == ureg.watt.dimensionality:
        return "watt"
    if dim == ureg.pound_force.dimensionality:
        return "pound_force"
    if dim == (ureg.pound / ureg.foot ** 3).dimensionality:
        return "pound / foot ** 3"
    return str(q.to_base_units().units)


def unit_labels(unit: str) -> tuple[str, str, str, str]:
    canon = str(ureg.Unit(unit)) if unit else ""
    if canon in LABELS:
        return LABELS[canon]
    if not canon or canon == "dimensionless":
        return ("", "", "", "")
    u = ureg.Unit(canon)
    short, full = f"{u:~P}", f"{u:P}".replace("_", " ")
    return (short, short, full, full)


# ---------------------------------------------------------------- numbers

_SCALES = [(Decimal(10) ** e, w) for e, w in ((24, "septillion"), (21, "sextillion"), (18, "quintillion"),
                                             (15, "quadrillion"), (12, "trillion"), (9, "billion"), (6, "million"))]
_SUPERSCRIPT = str.maketrans("-0123456789", "⁻⁰¹²³⁴⁵⁶⁷⁸⁹")


def round_sig(x: float, sig: int) -> Decimal:
    if x == 0:
        return Decimal(0)
    d = Decimal(repr(float(x)))
    return d.quantize(Decimal(1).scaleb(d.adjusted() - sig + 1), rounding=ROUND_HALF_UP)


def _plain(d: Decimal) -> str:
    """Decimal -> '1,040' / '9.81' / '0.0034' (no trailing zeros)."""
    s = format(d, "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    neg = s.startswith("-")
    s = s.lstrip("-")
    whole, _, frac = s.partition(".")
    whole = f"{int(whole):,}"
    out = whole + ("." + frac if frac else "")
    return ("-" if neg else "") + out


def _spoken_plain(s: str) -> str:
    """'1,040' -> 'one thousand forty' (US style: no 'and', no commas)."""
    words = num2words(Decimal(s.replace(",", "")), lang="en")
    words = words.replace(",", "").replace(" and ", " ")
    return re.sub(r"\s+", " ", words).strip()


def format_value(x: float, sig: int = DEFAULT_SIG_FIGS) -> tuple[str, str]:
    """Number -> (display text, spoken text). Rounds to `sig` significant figures."""
    r = round_sig(x, sig)
    if r == 0:
        return "0", "zero"
    a = abs(r)
    sign = "-" if r < 0 else ""
    if a >= Decimal(10) ** 27 or a < Decimal("0.0001"):
        mant = r.scaleb(-r.adjusted()).normalize()
        e = r.adjusted()
        disp = f"{_plain(mant)} × 10{str(e).translate(_SUPERSCRIPT)}"
        if e < 0:
            power = "to the minus " + num2words(-e, lang="en", to="ordinal")
        else:
            power = "to the " + num2words(e, lang="en", to="ordinal")
        return disp, f"{_spoken_plain(_plain(mant))} times ten {power}"
    for scale, word in _SCALES:
        if a >= scale:
            m = _plain((a / scale).normalize())
            return f"{sign}{m} {word}", f"{_spoken_plain(sign + m)} {word}"
    disp = _plain(r)
    return disp, _spoken_plain(disp)


def last_place(display_number: str) -> Decimal:
    """Size of the last shown digit: '1,670' -> 10, '9.81' -> 0.01, '1.67 million' -> 10000."""
    s = display_number.replace(",", "").replace("-", "").strip()
    scale = Decimal(1)
    for mult, word in _SCALES:
        if s.endswith(" " + word):
            s, scale = s[: -len(word) - 1], mult
    if "." in s:
        return Decimal(1).scaleb(-len(s.split(".")[1])) * scale
    stripped = s.rstrip("0")
    return Decimal(10) ** (len(s) - len(stripped)) * scale if stripped else scale


def join_unit(number: str, label: str) -> str:
    if not label:
        return number
    if label.startswith("°") or label == "%":
        return number + label
    return f"{number} {label}"


def make_record(key: str, q, display_unit: str | None, sig: int, kind: str) -> dict:
    unit = display_unit if display_unit is not None else default_display_unit(q)
    try:
        shown = q.to(unit) if unit else q.to("dimensionless")
    except pint.DimensionalityError as e:
        raise EpisodeError(key, f"display_unit '{unit}' doesn't fit this number: {e}") from None
    canon = str(ureg.Unit(unit)) if unit else ""
    number, spoken_number = format_value(shown.magnitude, sig)
    single = number == "1"
    d1, dn, s1, sn = unit_labels(canon)
    label, spoken_label = (d1, s1) if single else (dn, sn)
    metric = None
    if canon in METRIC_FOR:
        munit = METRIC_FOR[canon]
        mq = q.to(munit)
        if canon in ("mile", "foot") and abs(mq.m_as("meter")) < 1000:
            munit, mq = "meter", q.to("meter")
        elif canon == "short_ton" and abs(mq.m_as("kilogram")) < 1000:
            munit, mq = "kilogram", q.to("kilogram")
        mnum, _ = format_value(mq.magnitude, sig)
        md1, mdn, _, _ = unit_labels(munit)
        metric = join_unit(mnum, md1 if mnum == "1" else mdn)
    si = q.to_base_units()
    return {
        "key": key,
        "kind": kind,
        "display": join_unit(number, label),
        "number": number,
        "unit_label": label,
        "spoken": f"{spoken_number} {spoken_label}".strip(),
        "metric": metric,
        "unit": canon,
        "last_place": float(last_place(number)),
        "si_value": float(si.magnitude),
        "si_unit": str(si.units),
        "sig_figs": sig,
    }


def literal_record(key: str, spec: dict) -> dict:
    value = spec["value"]
    kind = spec.get("kind", "plain")
    if kind == "year":
        number = str(int(value))
        # US style: 2005 -> "two thousand five", not "two thousand and five" (batch 10, 2026-11-05)
        spoken = num2words(int(value), lang="en", to="year").replace(" and ", " ")
    else:
        number = _plain(Decimal(str(value)))
        spoken = _spoken_plain(number)
    spoken = spec.get("spoken", spoken)
    return {"key": key, "kind": f"literal:{kind}", "display": number, "number": number,
            "unit_label": "", "spoken": spoken, "metric": None, "unit": "",
            "last_place": float(last_place(number)) if kind != "year" else 1.0,
            "si_value": float(value), "si_unit": "dimensionless", "sig_figs": None}


# ---------------------------------------------------------------- evaluator (D3)

_BINOPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
           ast.Div: operator.truediv, ast.Pow: operator.pow}


def safe_eval(expr, names: dict, where: str):
    """Evaluate a formula with an allow-list: numbers, declared names, + - * / **,
    unary minus and sqrt/exp/log/sin/cos/min/max. Everything else is rejected."""
    try:
        tree = ast.parse(str(expr).strip(), mode="eval")
    except SyntaxError:
        raise EpisodeError(where, f"formula isn't valid: {expr!r}") from None

    def bad(node):
        return EpisodeError(
            where, f"'{ast.unparse(node)}' isn't allowed in a formula. Allowed: numbers, "
                   f"declared names, + - * / **, and {', '.join(FUNCS)}")

    def num(q, what):
        try:
            return q.m_as(what)
        except pint.DimensionalityError:
            raise EpisodeError(where, f"needs a dimensionless value here, got {q.units}") from None

    def ev(node):
        if isinstance(node, ast.Expression):
            return ev(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            return Q_(float(node.value), "")
        if isinstance(node, ast.Name):
            if node.id in names:
                return names[node.id]
            if node.id in CONSTANTS:
                return Q_(CONSTANTS[node.id], "")
            raise EpisodeError(where, f"unknown name '{node.id}' (declare it under assumptions: or results:)")
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            v = ev(node.operand)
            return -v if isinstance(node.op, ast.USub) else v
        if isinstance(node, ast.BinOp) and type(node.op) in _BINOPS:
            left, right = ev(node.left), ev(node.right)
            if isinstance(node.op, ast.Pow):
                e = num(right, "dimensionless")
                if abs(e) > MAX_EXPONENT:
                    raise EpisodeError(where, f"exponent {e:g} is above the cap of {MAX_EXPONENT}")
                return left ** e
            return _BINOPS[type(node.op)](left, right)
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
                and node.func.id in FUNCS and not node.keywords):
            args = [ev(a) for a in node.args]
            f = node.func.id
            if f in ("min", "max"):
                if not args:
                    raise bad(node)
                return (min if f == "min" else max)(args)
            if len(args) != 1:
                raise EpisodeError(where, f"{f}() takes exactly one value")
            (a,) = args
            if f == "sqrt":
                return a ** 0.5
            if f in ("sin", "cos"):
                return Q_(getattr(math, f)(num(a, "radian")), "")
            return Q_(getattr(math, f)(num(a, "dimensionless")), "")
        raise bad(node)

    try:
        return ev(tree)
    except EpisodeError:
        raise
    except pint.DimensionalityError as e:
        raise EpisodeError(where, f"unit mismatch: {e}") from None
    except pint.errors.OffsetUnitCalculusError as e:
        raise EpisodeError(where, f"temperature arithmetic problem: {e}") from None
    except (ZeroDivisionError, OverflowError, ValueError) as e:
        raise EpisodeError(where, f"math error: {e}") from None


def formula_names(expr) -> set[str]:
    try:
        tree = ast.parse(str(expr).strip(), mode="eval")
    except SyntaxError:
        return set()
    return {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} - set(FUNCS) - set(CONSTANTS)


# ---------------------------------------------------------------- episode loading

def _is_url(s) -> bool:
    return isinstance(s, str) and re.match(r"https?://\S+\.\S+", s.strip()) is not None


def load_episode(path: Path) -> dict:
    try:
        ep = yaml.safe_load(path.read_text())
    except FileNotFoundError:
        raise EpisodeError(str(path), "file not found") from None
    except yaml.YAMLError as e:
        raise EpisodeError(str(path), f"isn't valid YAML: {e}") from None
    if not isinstance(ep, dict):
        raise EpisodeError(str(path), "should be a mapping with assumptions: and results:")
    for section in ("assumptions", "results"):
        if not isinstance(ep.get(section), dict) or not ep[section]:
            raise EpisodeError(section, "missing or empty")
    ep.setdefault("title", path.parent.name)
    ep["literal"] = ep.get("literal") or {}
    ep["terms"] = [str(t) for t in (ep.get("terms") or [])]

    seen = set()
    for section in ("assumptions", "results", "literal"):
        for key in ep[section]:
            where = f"{section}.{key}"
            if not str(key).isidentifier() or key in FUNCS or key in CONSTANTS:
                raise EpisodeError(where, "key must be a plain name (letters, digits, _) and not a function name")
            if key in seen:
                raise EpisodeError(where, "key is declared twice")
            seen.add(key)

    for key, a in ep["assumptions"].items():
        where = f"assumptions.{key}"
        if not isinstance(a, dict) or "value" not in a:
            raise EpisodeError(where, "needs value:, unit: and source:")
        if not isinstance(a["value"], (int, float)) or isinstance(a["value"], bool):
            raise EpisodeError(where, f"value must be a number, got {a['value']!r}")
        if not _is_url(a.get("source")):
            raise EpisodeError(where, "needs a source URL (source: https://...)")
        try:
            ureg.Unit(a.get("unit") or "")
        except Exception:
            raise EpisodeError(where, f"unknown unit {a.get('unit')!r}") from None

    for key, r in ep["results"].items():
        where = f"results.{key}"
        if not isinstance(r, dict) or "formula" not in r:
            raise EpisodeError(where, "needs formula:")
        if r.get("headline"):
            if not r.get("title"):
                raise EpisodeError(where, "headline results need title: (shown on the card)")
            if not r.get("assumptions"):
                raise EpisodeError(where, "headline results need assumptions: (a list, shown on the card)")
            cc = r.get("crosscheck")
            if not isinstance(cc, dict):
                raise EpisodeError(where, "headline results need crosscheck: {value, unit, source} "
                                          "or crosscheck: {none: <why no published figure exists>}")
            if "none" not in cc:
                if not isinstance(cc.get("value"), (int, float)) or not _is_url(cc.get("source")):
                    raise EpisodeError(f"{where}.crosscheck", "needs value:, unit: and a source URL")

    for key, lit in list(ep["literal"].items()):
        if isinstance(lit, (int, float)) and not isinstance(lit, bool):
            ep["literal"][key] = lit = {"value": lit}
        if not isinstance(lit, dict) or not isinstance(lit.get("value"), (int, float)):
            raise EpisodeError(f"literal.{key}", "needs value: (a number), optional kind: year|count|plain")
        if lit.get("kind", "plain") not in ("year", "count", "plain"):
            raise EpisodeError(f"literal.{key}", "kind must be year, count or plain")
    return ep


def evaluate(ep: dict) -> dict:
    """Return key -> pint Quantity for every assumption and result."""
    values = {}
    for key, a in ep["assumptions"].items():
        values[key] = Q_(float(a["value"]), a.get("unit") or "")

    results = ep["results"]
    state: dict[str, str] = {}

    def resolve(key, chain):
        if key in values:
            return
        if state.get(key) == "busy":
            raise EpisodeError(f"results.{key}", "formula refers back to itself: " + " -> ".join(chain + [key]))
        state[key] = "busy"
        expr = results[key]["formula"]
        for name in formula_names(expr):
            if name in results:
                resolve(name, chain + [key])
        values[key] = safe_eval(expr, values, f"results.{key}")  # unknown names are reported here

    for key in results:
        resolve(key, [])
    return values


def crosscheck(key: str, q, spec: dict) -> dict:
    if "none" in spec:
        return {"key": key, "status": "none", "reason": str(spec["none"])}
    ref = Q_(float(spec["value"]), spec.get("unit") or "")
    try:
        ours = q.to(ref.units).magnitude
    except pint.DimensionalityError:
        raise EpisodeError(f"results.{key}.crosscheck", f"unit {ref.units} doesn't match the result ({q.units})") from None
    tol = float(spec.get("tolerance", DEFAULT_TOLERANCE))
    diff = (ours - ref.magnitude) / ref.magnitude if ref.magnitude else math.inf
    return {"key": key, "status": "warn" if abs(diff) > tol else "ok", "ours": ours,
            "published": ref.magnitude, "unit": unit_labels(str(ref.units))[1] or "", "diff": diff,
            "tolerance": tol, "source": spec["source"]}


def build_records(ep: dict, values: dict) -> dict:
    records = {}
    for section, kind in (("assumptions", "assumption"), ("results", "result")):
        for key, spec in ep[section].items():
            rec = make_record(f"{section}.{key}", values[key], spec.get("display_unit"),
                              int(spec.get("sig_figs", DEFAULT_SIG_FIGS)), kind)
            rec["key"] = key
            if kind == "assumption":
                rec["source"] = spec["source"]
                rec["input"] = f"{spec['value']} {spec.get('unit') or ''}".strip()
            else:
                rec["formula"] = str(spec["formula"])
                rec["inputs"] = sorted(formula_names(spec["formula"]))
            records[key] = rec
    for key, spec in ep["literal"].items():
        records[key] = literal_record(key, spec)
    return records


# ---------------------------------------------------------------- script rendering (D4, D13)

PLACEHOLDER = re.compile(r"\{\{\s*([A-Za-z_]\w*)(?:\.(display|number|spoken|metric))?\s*\}\}")
NUMBER_WORDS = (
    "two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
    "sixteen seventeen eighteen nineteen twenty thirty forty fifty sixty seventy eighty ninety "
    "hundred hundreds thousand thousands million millions billion billions trillion trillions "
    "dozen dozens"
).split()
NUMBER_WORD_RE = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.IGNORECASE)
DIGIT_TOKEN_RE = re.compile(r"[-+]?\d[\d,]*(?:\.\d+)?")


def unspoken_mask(line: str) -> str:
    """Blank out parts that are never read aloud: [stage notes] and <!-- comments -->."""
    line = re.sub(r"<!--.*?-->", lambda m: " " * len(m.group()), line)
    return re.sub(r"\[[^\]]*\]", lambda m: " " * len(m.group()), line)


def check_script(text: str, records: dict, terms: list[str], literal_numbers: set[str]) -> list[str]:
    """Flag bare digits and written number words outside {{placeholders}} (D4, D13)."""
    problems = []
    in_comment = False
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw
        if in_comment:
            if "-->" not in line:
                continue
            line = line.split("-->", 1)[1]
            in_comment = False
        if "<!--" in line and "-->" not in line.split("<!--", 1)[1]:
            line, in_comment = line.split("<!--", 1)[0], True
        if line.lstrip().startswith("#"):
            continue  # headings aren't spoken
        for m in PLACEHOLDER.finditer(line):
            if m.group(1) not in records:
                problems.append(f"line {n}: unknown number {{{{{m.group(1)}}}}} (not in episode.yaml)")
        line = PLACEHOLDER.sub(lambda m: " " * len(m.group()), unspoken_mask(line))
        if "{" in line or "}" in line:
            problems.append(f"line {n}: broken placeholder near '{line.strip()[:40]}' (use {{{{key}}}})")
        for term in sorted(terms, key=len, reverse=True):
            line = re.sub(re.escape(term), lambda m: " " * len(m.group()), line, flags=re.IGNORECASE)
        for m in DIGIT_TOKEN_RE.finditer(line):
            token = m.group().rstrip(",")
            if token.lstrip("+-") in literal_numbers:
                continue
            problems.append(f"line {n}: bare number '{token}' — use a {{{{key}}}} placeholder, "
                            f"or declare it under literal: or terms:")
        for m in NUMBER_WORD_RE.finditer(line):
            problems.append(f"line {n}: number word '{m.group()}' — use a {{{{key}}}} placeholder, "
                            f"or declare it under literal: or terms:")
    return problems


FUTURE_RE = re.compile(r"(\bwill\b|\bwon[\'’]t\b|[\'’]ll\b|\bgoing to\b|\bwould\b|\bwouldn[\'’]t\b|[\'’]d\b"
                       r"|\bcould\b|\bmight\b|\bmay\b|\bshall\b|\bset to\b|\bdue to\b)", re.IGNORECASE)
PAST_FORM_RE = re.compile(r"\b(didn[\'’]t|did not|hadn[\'’]t|had|wasn[\'’]t|was|were|weren[\'’]t)\b", re.IGNORECASE)
SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")
TENSE_OK = "<!-- tense-ok"


def check_tense(text: str, records: dict, this_year: int | None = None) -> list[str]:
    """Catch the tense slip a viewer found in Apophis Short 1 ("In 2029 it skims past Earth.
    What if it didn't miss?"). Two rules, both blocking:
    1. a sentence that names a future year needs a future or conditional verb (will, 'll, would, could…);
    2. in a script about a future event, a "what if" line can't use past forms (didn't, had, was…).
    A line reviewed and found correct can carry <!-- tense-ok: reason -->."""
    this_year = this_year or datetime.now().year
    future_keys = {k for k, r in records.items()
                   if r["kind"] == "literal:year" and r["si_value"] > this_year}
    if not future_keys:
        return []
    has_future = any(m.group(1) in future_keys for m in PLACEHOLDER.finditer(text))
    problems = []
    for n, raw in enumerate(text.splitlines(), 1):
        if TENSE_OK in raw:
            continue
        heading = raw.lstrip().startswith("#")
        line = raw.lstrip("# ") if heading else unspoken_mask(raw)
        for sent in SENTENCE_SPLIT.split(line.strip()):
            years = [m.group(1) for m in PLACEHOLDER.finditer(sent) if m.group(1) in future_keys]
            if years and not FUTURE_RE.search(sent):
                problems.append(f"line {n}: '{sent.strip()[:60]}' is about {records[years[0]]['display']} "
                                f"(the future) but has no future verb. Write 'will pass', 'won't hit', "
                                f"'would', not 'passes' or 'passed'")
            if has_future and re.search(r"\bwhat if\b", sent, re.IGNORECASE):
                m = PAST_FORM_RE.search(sent)
                if m:
                    problems.append(f"line {n}: '{sent.strip()[:60]}' uses '{m.group()}' for a future event. "
                                    f"Ask 'What if it doesn't miss?' / 'What if it hits?', not 'didn't' or 'had'")
    return problems


def render_script(text: str, records: dict) -> str:
    def sub(m):
        rec = records[m.group(1)]
        field = m.group(2) or "display"
        val = rec.get(field)
        return val if val is not None else rec["display"]
    return PLACEHOLDER.sub(sub, text)


# ---------------------------------------------------------------- cards (D6)

def to_tex(node, symbols: dict) -> str:
    def atom(n):
        s = to_tex(n, symbols)
        return s if isinstance(n, (ast.Name, ast.Constant, ast.Call)) else r"\left(" + s + r"\right)"

    if isinstance(node, ast.Expression):
        return to_tex(node.body, symbols)
    if isinstance(node, ast.Name):
        if node.id == "pi":
            return r"\pi"
        return symbols.get(node.id) or r"\mathrm{" + node.id.replace("_", r"\_") + "}"
    if isinstance(node, ast.Constant):
        v = node.value
        return str(int(v)) if float(v).is_integer() else str(v)
    if isinstance(node, ast.UnaryOp):
        return ("-" if isinstance(node.op, ast.USub) else "+") + atom(node.operand)
    if isinstance(node, ast.BinOp):
        lt, rt = node.left, node.right
        if isinstance(node.op, ast.Div):
            return r"\frac{" + to_tex(lt, symbols) + "}{" + to_tex(rt, symbols) + "}"
        if isinstance(node.op, ast.Pow):
            return "{" + atom(lt) + "}^{" + to_tex(rt, symbols) + "}"
        if isinstance(node.op, ast.Mult):
            def factor(n):
                weak = isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub))
                return atom(n) if weak else to_tex(n, symbols)
            return factor(lt) + r" \cdot " + factor(rt)
        op = " + " if isinstance(node.op, ast.Add) else " - "
        right = to_tex(rt, symbols)
        if isinstance(node.op, ast.Sub) and isinstance(rt, ast.BinOp) and isinstance(rt.op, (ast.Add, ast.Sub)):
            right = r"\left(" + right + r"\right)"
        return to_tex(lt, symbols) + op + right
    if isinstance(node, ast.Call):
        args = ", ".join(to_tex(a, symbols) for a in node.args)
        if node.func.id == "sqrt":
            return r"\sqrt{" + args + "}"
        return r"\mathrm{" + node.func.id + r"}\left(" + args + r"\right)"
    return ast.unparse(node)


def card_text(key: str, ep: dict, records: dict) -> dict:
    """Everything a card shows, so the still card and the animated one (hf_card.py) match.
    tex and legend lines are matplotlib mathtext ($...$)."""
    spec = ep["results"][key]
    rec = records[key]
    symbols = {k: v["symbol"] for s in ("assumptions", "results") for k, v in ep[s].items()
               if isinstance(v, dict) and v.get("symbol")}
    lhs = symbols.get(key) or r"\mathrm{" + key.replace("_", r"\_") + "}"
    tex = "$" + lhs + " = " + to_tex(ast.parse(str(spec["formula"]), mode="eval"), symbols) + "$"
    legend = []
    for name in sorted(formula_names(spec["formula"])):
        if name in records:
            label = symbols.get(name) or r"\mathrm{" + name.replace("_", r"\_") + "}"
            legend.append(f"${label}$ = {records[name]['display']}")
    return {
        "title": spec["title"],
        "display": rec["display"],
        "metric": rec.get("metric") or "",
        "tex": spec.get("latex", tex),
        "legend": legend,
        "notes": "Assumes: " + "; ".join(str(a) for a in spec.get("assumptions", [])),
    }


def render_card(key: str, ep: dict, records: dict, out_png: Path, size: tuple[int, int]) -> None:
    """The still math card in the brand v2 look: the animated card's last frame (hf_card.py), drawn
    with PIL and matplotlib only, so it still works when HyperFrames fails (make_video falls back to it).
    9:16 (Shorts): one column kept in x 84-944, y 200-1240, clear of the captions and YouTube's overlay.
    16:9 (long videos): the result on the left, the working on the right."""
    from io import BytesIO

    from PIL import Image

    import brand
    from hf_card import count_spec   # same number/unit split as the animated card

    card = card_text(key, ep, records)
    w, h = size
    count = count_spec(card["display"])
    num, unit = (count["display"][:len(count["display"]) - len(count["rest"])], count["rest"].strip()) \
        if count else (card["display"], "")

    def math_img(lines, fontsize, color):
        buf = BytesIO()
        brand.mathtext_png(lines, fontsize, color, buf)
        buf.seek(0)
        return Image.open(buf).convert("RGBA")

    head = [("brand", 0), ("title", 50, card["title"]), ("big", 34, num, unit)]
    if card["metric"]:
        head.append(("metric", 14, f"({card['metric']})"))
    work = [("img", 0, math_img([card["tex"]], 50, brand.PAPER), 140)]
    if card["legend"]:
        work.append(("img", 26, math_img(card["legend"], 30, brand.MUTED), 220 if h > w else 300))
    work += [("notes", 30, card["notes"]), ("footer", 16)]

    img = Image.new("RGB", size, brand.INK)
    if h > w:
        _paste_fit(img, _card_column(head + [("rule", 42)] + work, 860), 84, 200, 1040)
    else:
        left, right = _card_column(head, 840), _card_column(work, 700)
        tall = min(840, max(left.height, right.height))
        top = 120 + (840 - tall) // 2
        _paste_fit(img, left, 120, top, 840)
        _paste_fit(img, right, 1100, top, 840)
        img.paste(brand.rgb(brand.LINE), (1038, top, 1041, top + tall))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png)


def _paste_fit(img, col, x: int, y: int, room: int) -> None:
    """Paste a column, shrunk as a whole (like the animated card's scale) if it is taller than room."""
    from PIL import Image
    if col.height > room:
        col = col.resize((round(col.width * room / col.height), room), Image.LANCZOS)
    img.paste(col, (x, y))


def _card_column(blocks: list[tuple], width: int):
    """Draw card blocks top to bottom into one column; sizes match hf_card.page's CSS.
    Each block is (kind, margin_top, *args); the first block's margin is dropped."""
    from PIL import Image, ImageDraw, ImageFont

    import brand

    def font(path, px):
        return ImageFont.truetype(str(path), max(1, round(px)))

    def baseline(f, line_h):          # where CSS puts the baseline in a line box of line_h
        a, d = f.getmetrics()
        return (line_h - (a + d)) / 2 + a

    def tracked_w(f, text, track):
        return sum(f.getlength(c) + track for c in text)

    def tracked(x, base, text, f, track, fill):
        for c in text:
            draw.text((x, base), c, font=f, fill=fill, anchor="ls")
            x += f.getlength(c) + track

    def wrap(text, f, room):
        lines, cur = [], ""
        for word in text.split():
            trial = (cur + " " + word).strip()
            if cur and f.getlength(trial) > room:
                lines.append(cur)
                cur = word
            else:
                cur = trial
        return lines + ([cur] if cur else [])

    def para(y, text, f, line_h, fill):
        for i, ln in enumerate(wrap(text, f, width)):
            draw.text((0, y + i * line_h + baseline(f, line_h)), ln, font=f, fill=fill, anchor="ls")
        return len(wrap(text, f, width)) * line_h

    paper, muted = brand.rgb(brand.PAPER), brand.rgb(brand.MUTED)
    col = Image.new("RGB", (width, 4000), brand.INK)
    draw = ImageDraw.Draw(col)
    y = 0
    for i, (kind, margin, *args) in enumerate(blocks):
        y += margin if i else 0
        if kind == "brand":
            mark = brand.mark_image(52)
            col.paste(mark, (0, round(y)), mark)
            f = font(brand.MONO_FONT, 24)
            a, d = f.getmetrics()
            tracked(72, y + 26 + (a - d) / 2, "RUN THE NUMBERS MATH", f, 0.14 * 24, muted)
            y += 52
        elif kind == "title":
            f = font(brand.TITLE_FONT, 78)
            y += para(y, args[0], f, 78 * 1.04, paper)
        elif kind == "big":
            num, unit = args
            px = 240
            fn = font(brand.MONO_BOLD_FONT, px)
            while tracked_w(fn, num, -0.045 * px) > width and px > 40:
                px *= 0.92
                fn = font(brand.MONO_BOLD_FONT, px)
            fu = font(brand.TITLE_FONT, 104)
            unit = unit.upper()
            nw, uw, lh_n = tracked_w(fn, num, -0.045 * px), tracked_w(fu, unit, 0.02 * 104), px * 0.95
            bn, bu = baseline(fn, lh_n), baseline(fu, 104)
            if unit and nw + 30 + uw <= width:        # one line, baselines aligned (flex baseline)
                base = y + max(bn, bu)
                tracked(0, base, num, fn, -0.045 * px, brand.rgb(brand.SIGNAL))
                tracked(nw + 30, base, unit, fu, 0.02 * 104, paper)
                y += max(bn, bu) + max(lh_n - bn, 104 - bu)
            else:                                     # the unit wraps under the number, as in the CSS
                tracked(0, y + bn, num, fn, -0.045 * px, brand.rgb(brand.SIGNAL))
                y += lh_n
                for ln in wrap(unit, fu, width):
                    tracked(0, y + bu, ln, fu, 0.02 * 104, paper)
                    y += 104
        elif kind == "metric":
            f = font(brand.MONO_FONT, 34)
            y += para(y, args[0], f, sum(f.getmetrics()), muted)
        elif kind == "rule":
            draw.rectangle([0, y, width - 1, y + 2], fill=brand.rgb(brand.LINE))
            y += 3 + 36
        elif kind == "img":
            im, max_h = args
            s = min(1.0, width / im.width, max_h / im.height)
            if s < 1:
                im = im.resize((round(im.width * s), round(im.height * s)), Image.LANCZOS)
            col.paste(im, (0, round(y)), im)
            y += im.height
        elif kind == "notes":
            f = font(brand.MONO_FONT, 27)
            y += para(y, args[0], f, 27 * 1.45, muted)
        elif kind == "footer":
            f = font(brand.MONO_FONT, 22)
            tracked(0, y + sum(f.getmetrics()) - f.getmetrics()[1], "SOURCES IN THE DESCRIPTION", f, 2.2,
                    brand.mix(brand.MUTED, brand.INK, 0.75))
            y += sum(f.getmetrics())
    return col.crop((0, 0, width, round(y)))


# ---------------------------------------------------------------- reports

def factcheck_md(ep, records, checks, script_problems, digest) -> str:
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    out = [f"# Fact-check: {ep['title']}", "",
           f"Generated {now} from inputs `{digest}`. Rerun whatif_calc after any value change; "
           "an old report doesn't cover new numbers.", "", "## Assumptions (open every source)", "",
           "| key | input | display | source |", "|---|---|---|---|"]
    for k, r in records.items():
        if r["kind"] == "assumption":
            out.append(f"| {k} | {r['input']} | {r['display']} | {r['source']} |")
    out += ["", "## Results", "", "| key | formula | display | metric | spoken |", "|---|---|---|---|---|"]
    for k, r in records.items():
        if r["kind"] == "result":
            out.append(f"| {k} | `{r['formula']}` | {r['display']} | {r['metric'] or ''} | {r['spoken']} |")
    out += ["", "## Cross-checks (model vs a published figure)", ""]
    if checks:
        out += ["| result | ours | published | diff | status | source |", "|---|---|---|---|---|---|"]
        for c in checks:
            if c["status"] == "none":
                out.append(f"| {c['key']} | | | | NOT CHECKED: {c['reason']} | |")
            else:
                status = "**WARNING** off by more than ±{:.0%}".format(c["tolerance"]) if c["status"] == "warn" else "ok"
                out.append(f"| {c['key']} | {c['ours']:.4g} {c['unit']} | {c['published']:.4g} {c['unit']} | "
                           f"{c['diff']:+.1%} | {status} | {c['source']} |")
    else:
        out.append("No headline results.")
    lits = [r for r in records.values() if r["kind"].startswith("literal")]
    if lits:
        out += ["", "## Literals", "", "| key | display | spoken |", "|---|---|---|"]
        out += [f"| {r['key']} | {r['display']} | {r['spoken']} |" for r in lits]
    out += ["", "## Script check", ""]
    out += [f"- {p}" for p in script_problems] or ["- No bare numbers, number words or tense slips found."]
    out += ["", "## Human checklist", "",
            "- [ ] Every source opened; the value in episode.yaml matches it",
            "- [ ] Every headline assumption is reasonable and is on the card",
            "- [ ] Every cross-check warning is explained or the model is fixed",
            "- [ ] The rendered script reads right with the numbers filled in", ""]
    return "\n".join(out)


def sources_md(ep, records) -> str:
    lines = ["Sources:"]
    for k, a in ep["assumptions"].items():
        label = a.get("label") or k.replace("_", " ")
        lines.append(f"- {label}: {a['source']}")
    for k, r in ep["results"].items():
        cc = r.get("crosscheck") or {}
        if cc.get("source"):
            lines.append(f"- {r.get('title') or k} (published figure): {cc['source']}")
    seen, out = set(), []
    for line in lines:
        if line not in seen:
            seen.add(line)
            out.append(line)
    return "\n".join(out) + "\n"


# ---------------------------------------------------------------- main

def run(episode_yaml: Path, out_dir: Path | None = None, cards: bool = True) -> int:
    episode_yaml = Path(episode_yaml)
    ep_dir = episode_yaml.parent
    out_dir = Path(out_dir) if out_dir else ROOT / ".tmp" / "episodes" / ep_dir.name
    try:
        ep = load_episode(episode_yaml)
        values = evaluate(ep)
        records = build_records(ep, values)
        checks = [crosscheck(k, values[k], r["crosscheck"])
                  for k, r in ep["results"].items() if r.get("headline")]
    except EpisodeError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1

    scripts = sorted(p for p in ep_dir.glob("*.md")
                     if p.name.lower() != "readme.md" and not p.name.startswith("description"))
    literal_numbers = {r["number"].replace(",", "") for r in records.values() if r["kind"].startswith("literal")}
    literal_numbers |= {r["number"] for r in records.values() if r["kind"].startswith("literal")}
    problems, rendered = [], {}
    for p in scripts:
        text = p.read_text()
        probs = check_script(text, records, ep["terms"], literal_numbers) + check_tense(text, records)
        problems += [f"{p.name} {x}" for x in probs]
        if not probs:
            rendered[p.name] = render_script(text, records)

    h = hashlib.sha256(episode_yaml.read_bytes())
    for p in scripts:
        h.update(p.read_bytes())
    digest = h.hexdigest()[:12]

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "numbers.json").write_text(json.dumps(
        {"title": ep["title"], "inputs": digest, "numbers": records}, indent=2, ensure_ascii=False) + "\n")
    (out_dir / "factcheck.md").write_text(factcheck_md(ep, records, checks, problems, digest))
    (out_dir / "sources.md").write_text(sources_md(ep, records))
    for name, text in rendered.items():
        (out_dir / name).write_text(text)
    if cards:
        for k, r in ep["results"].items():
            if r.get("headline"):
                render_card(k, ep, records, out_dir / "cards" / f"{k}_9x16.png", (1080, 1920))
                render_card(k, ep, records, out_dir / "cards" / f"{k}_16x9.png", (1920, 1080))

    for c in checks:
        if c["status"] == "warn":
            print(f"warning: {c['key']} is {c['diff']:+.0%} off its published figure "
                  f"({c['published']:g} {c['unit']}, {c['source']}). Check the model.", file=sys.stderr)
        elif c["status"] == "none":
            print(f"note: {c['key']} has no cross-check ({c['reason']})", file=sys.stderr)
    print(f"wrote {out_dir}/numbers.json, factcheck.md, sources.md"
          + (f", {len(rendered)} script(s)" if rendered else "")
          + (", cards/" if cards and checks else ""))
    if not scripts:
        print("note: no script .md files yet; draft script.md with {{key}} placeholders next")
    if problems:
        print("script check failed (scripts not rendered):", file=sys.stderr)
        for p in problems:
            print(f"  {p}", file=sys.stderr)
        return 1
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("episode_yaml", type=Path)
    ap.add_argument("--out", type=Path, help="output folder (default .tmp/episodes/<slug>)")
    ap.add_argument("--no-cards", action="store_true", help="skip card rendering")
    args = ap.parse_args(argv)
    return run(args.episode_yaml, args.out, cards=not args.no_cards)


if __name__ == "__main__":
    sys.exit(main())
