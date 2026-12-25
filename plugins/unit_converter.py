"""Built-in deterministic unit converter plugin for Windows Skydive."""

from __future__ import annotations

PLUGIN = {
    "name": "unit_converter",
    "version": "1.0.0",
    "category": "Utility",
    "description": "Convert between common length, weight, temperature, and data-size units.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "value": {"type": "NUMBER", "description": "Numeric amount to convert"},
            "from_unit": {"type": "STRING", "description": "Source unit (e.g. km, mi, c, f, gb, mb)"},
            "to_unit": {"type": "STRING", "description": "Target unit"},
        },
        "required": ["value", "from_unit", "to_unit"],
    },
}

_FACTORS = {
    # length -> meters
    ("m", "length"): 1.0, ("km", "length"): 1000.0, ("cm", "length"): 0.01,
    ("mi", "length"): 1609.344, ("ft", "length"): 0.3048, ("in", "length"): 0.0254,
    # weight -> kg
    ("kg", "mass"): 1.0, ("g", "mass"): 0.001, ("lb", "mass"): 0.45359237, ("oz", "mass"): 0.02834952,
    # data -> bytes (binary)
    ("b", "data"): 1.0, ("kb", "data"): 1024.0, ("mb", "data"): 1024.0**2,
    ("gb", "data"): 1024.0**3, ("tb", "data"): 1024.0**4,
}


def run(parameters: dict, context: dict | None = None) -> str:
    try:
        val = float(parameters.get("value", 1))
    except (TypeError, ValueError):
        return "Provide a valid numeric 'value'."
    src = str(parameters.get("from_unit") or "km").strip().lower()
    dst = str(parameters.get("to_unit") or "mi").strip().lower()

    if src in ("c", "f", "k") and dst in ("c", "f", "k"):
        c = val if src == "c" else (val - 32) * 5 / 9 if src == "f" else val - 273.15
        out = c if dst == "c" else (c * 9 / 5 + 32) if dst == "f" else c + 273.15
        return f"{val:g} {src.upper()} = {out:.2f} {dst.upper()}"

    src_match = next(((f, dim) for (u, dim), f in _FACTORS.items() if u == src), None)
    dst_match = next(((f, dim) for (u, dim), f in _FACTORS.items() if u == dst), None)
    if not src_match or not dst_match or src_match[1] != dst_match[1]:
        return f"Cannot convert '{src}' to '{dst}'."
    out = val * src_match[0] / dst_match[0]
    return f"{val:g} {src} = {out:.4g} {dst}"
