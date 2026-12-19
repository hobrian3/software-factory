"""Synthetic loopback service. Never run this fixture outside its image."""

import os
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

mode = os.environ["MODE"]


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"state":"wrong"}' if mode == "wrong" else b'{"state":"ok"}')
        if mode == "exit":
            os._exit(0)


if mode == "slow":
    time.sleep(60)
HTTPServer(("127.0.0.1", 8080), Handler).serve_forever()
