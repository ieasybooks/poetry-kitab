#!/usr/bin/env python3
"""Simple local HTTP server for PoetryKitab playground on port 8001."""
import os
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

WEB_DIR = Path("/home/alifadel/repositories/poetry-kitab/web")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8001


class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cache-Control", "no-cache")
        super().end_headers()


if __name__ == "__main__":
    os.chdir(WEB_DIR)
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), partial(Handler, directory=str(WEB_DIR)))
    print(f"PoetryKitab playground serving on http://0.0.0.0:{PORT}/")
    srv.serve_forever()
