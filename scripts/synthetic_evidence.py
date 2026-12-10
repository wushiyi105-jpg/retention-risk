"""Start a synthetic model endpoint, run the sample plan and write evidence JSON."""
from __future__ import annotations

import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from retention_risk.domain.engine import run_plan  # noqa: E402
from retention_risk.domain.facts import build_facts  # noqa: E402
from tests.fixture_model import valid_output  # noqa: E402

TARGET = Path(os.environ.get("RETENTION_RISK_SYNTHETIC_EVIDENCE", "evidence/synthetic.json"))
CASE = json.loads((ROOT / "examples" / "retention-risk-case.json").read_text(encoding="utf-8"))
CONTENT = json.dumps(valid_output(build_facts(CASE)), ensure_ascii=False)


class Handler(BaseHTTPRequestHandler):
    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        body = json.dumps({"choices": [{"message": {"content": CONTENT}}]}, ensure_ascii=False)
        data = body.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # noqa: ANN002
        return


def main() -> int:
    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    os.environ["RETENTION_RISK_MODEL_BASE_URL"] = f"http://127.0.0.1:{server.server_port}/v1"
    os.environ["RETENTION_RISK_MODEL_API_KEY"] = "synthetic-key"
    os.environ["RETENTION_RISK_MODEL_NAME"] = "synthetic-model"
    os.environ["RETENTION_RISK_SYNTHETIC_EVIDENCE"] = str(TARGET)
    os.environ["RETENTION_RISK_DB"] = os.environ.get(
        "RETENTION_RISK_DB", "build/synthetic-evidence.sqlite3"
    )
    record, gate = run_plan(CASE)
    print(
        f"review_id={record['review_id']} gates={gate['checks_count']} "
        f"topics={record['topic_count']}"
    )
    print(f"evidence={TARGET} bytes={TARGET.stat().st_size}")
    server.shutdown()
    return 0 if gate["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
