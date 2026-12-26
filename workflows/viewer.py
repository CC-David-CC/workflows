"""An offline graph and excerpt composer. No endpoint, credential or network access."""

import json
import os
from pathlib import Path


def export(data, target):
    template = Path(__file__).with_name("viewer.html").read_text(encoding="utf-8")
    encoded = json.dumps(data, ensure_ascii=True).replace("<", "\\u003c")
    with os.fdopen(
        os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8"
    ) as out:
        out.write(template.replace("GRAPH_DATA", encoded))
    return {"html": str(target.absolute()), "nodes": len(data["nodes"])}
