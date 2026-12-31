"""Loopback-published disposable SMTP inbox. No relay or persistent messages."""
from collections import deque
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import StreamRequestHandler, ThreadingTCPServer
from threading import Thread

messages = deque(maxlen=50)


class SMTP(StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(15)
        self.wfile.write(b"220 AIOL Preview inbox\r\n")
        while line := self.rfile.readline(65537):
            command = line.split(maxsplit=1)[0].upper() if line.strip() else b""
            if command == b"QUIT":
                self.wfile.write(b"221 Bye\r\n")
                return
            if command == b"DATA":
                self.wfile.write(b"354 End with a dot\r\n")
                body = bytearray()
                while item := self.rfile.readline(65537):
                    if item == b".\r\n":
                        break
                    body.extend(item[1:] if item.startswith(b"..") else item)
                    if len(body) > 262144:
                        self.wfile.write(b"552 Message too large\r\n")
                        return
                if not item:
                    return
                messages.appendleft(body.decode("utf-8", errors="replace"))
            elif command not in {b"EHLO", b"HELO", b"MAIL", b"RCPT", b"RSET", b"NOOP"}:
                self.wfile.write(b"502 Unsupported command\r\n")
                continue
            self.wfile.write(b"250 OK\r\n")


class Inbox(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/":
            self.send_error(404)
            return
        body = ("<!doctype html><meta charset=utf-8><title>AIOL Preview inbox</title>"
                "<h1>AIOL Preview inbox</h1>" +
                "".join("<pre>" + escape(msg) + "</pre>" for msg in messages.copy())).encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; frame-ancestors 'none'")
        self.end_headers()
        self.wfile.write(body)


with ThreadingTCPServer(("0.0.0.0", 1025), SMTP) as smtp:
    Thread(target=smtp.serve_forever, daemon=True).start()
    ThreadingHTTPServer(("0.0.0.0", 8025), Inbox).serve_forever()
