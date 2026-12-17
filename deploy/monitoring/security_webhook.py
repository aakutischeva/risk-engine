import json
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/graylog":
            self.send_error(404)
            return

        size = int(self.headers.get("Content-Length", "0"))
        if not 0 < size <= 65536:
            self.send_error(400)
            return

        try:
            data = json.loads(self.rfile.read(size))
            event = data.get("event", {})

            result = {
                "received_at": datetime.now(timezone.utc).isoformat(),
                "event_definition": data.get("event_definition_title"),
                "event_id": event.get("id"),
                "priority": event.get("priority"),
                "message": event.get("message"),
                "status": "received"
            }

            print(json.dumps(result, ensure_ascii=False), flush=True)

            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"OK")
        except (ValueError, TypeError, AttributeError):
            self.send_error(400)

HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()
