import argparse
import json
import sys
import traceback
from pathlib import Path

from .l10n import set_context
from .loader import load_plugin_class
from .version import PLUGIN_API_VERSION, SDK_VERSION


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin-dir", required=True)
    parser.add_argument("--plugin-id", required=True)
    parser.add_argument("--entry", required=True)
    parser.add_argument("--language", default="en")
    args = parser.parse_args()

    result = {
        "ok": False,
        "api_version": PLUGIN_API_VERSION,
        "sdk_version": SDK_VERSION,
        "schema": None,
        "error": None,
    }
    try:
        set_context(Path(args.plugin_dir).resolve(), args.language)
        plugin_class = load_plugin_class(args.plugin_dir, args.plugin_id, args.entry)
        schema = plugin_class.config_class().get_ui_schema()
        result["schema"] = schema
        result["ok"] = True
    except Exception as e:
        result["error"] = f"{type(e).__name__}: {e}"
        traceback.print_exc(file=sys.stderr)
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
