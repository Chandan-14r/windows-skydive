"""Drop-in Windows Skydive plugin template.

Copy this file (without a leading underscore) into `plugins/` or `backend/data/plugins/`
and click Reload in Mark LVIII → Plugins. User plugins start disabled until enabled.
"""

PLUGIN = {
    "name": "my_plugin",
    "version": "1.0.0",
    "category": "Utility",
    "description": "One sentence describing what this plugin does.",
    "parameters": {
        "type": "OBJECT",
        "properties": {
            "text": {"type": "STRING", "description": "Input text"},
        },
        "required": [],
    },
}


def run(parameters: dict, context: dict | None = None) -> str:
    value = str(parameters.get("text") or "world").strip()
    return f"Hello from my_plugin: {value}"
