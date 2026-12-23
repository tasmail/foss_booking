"""A local HTTPS server for the feed tests of M3c: a throw-away CA, a certificate for the test names, and routes that
serve feeds and every kind of misbehaviour (redirects, oversized and slow bodies, stalls, web pages, errors).

Nothing leaves the container: the tests resolve the test names with a fake resolver to a public-looking address and the
transport's connector maps that address to this server. The CA is trusted ONLY by the ssl context the tests inject;
the product has no setting that does the same.
"""

import http.server
import os
import shutil
import socket
import ssl
import subprocess
import tempfile
import threading
import time

IDN = "xn--80a1acn3a.xn--j1amh"  # пошта.укр
NAMES = ("feed.test", "rebind.test", "private.test", IDN)
TEST_IP = "93.184.216.34"  # a public address by `netguard`; no packet is ever sent to it
CRLF = "\r\n"


def vevent(start, end=None, extra="", zone=None):
	"""One VEVENT; `start` and `end` are `YYYYMMDDTHHMMSS` texts, with `zone` a TZID, else UTC (`Z`)."""
	tail = "Z" if zone is None else ""
	prefix = "" if zone is None else f";TZID={zone}"
	lines = [
		"BEGIN:VEVENT",
		f"UID:zz-{start}-{abs(hash(extra)) % 10**6}@test",
		f"DTSTART{prefix}:{start}{tail}",
	]
	if end:
		lines.append(f"DTEND{prefix}:{end}{tail}")
	if extra:
		lines.append(extra)
	lines.append("END:VEVENT")
	return CRLF.join(lines) + CRLF


def calendar(*events):
	return f"BEGIN:VCALENDAR{CRLF}VERSION:2.0{CRLF}PRODID:-//ZZ//test//EN{CRLF}{''.join(events)}END:VCALENDAR{CRLF}"


def make_pki(folder):
	def run(*args):
		subprocess.run(args, cwd=folder, check=True, capture_output=True)

	with open(os.path.join(folder, "ext.cnf"), "w") as handle:
		# the key identifiers and the key usage of the CA: Python 3.13+ verifies a chain strictly (VERIFY_X509_STRICT)
		handle.write(
			"basicConstraints=CA:FALSE\nsubjectKeyIdentifier=hash\nauthorityKeyIdentifier=keyid\nsubjectAltName="
			+ ",".join(f"DNS:{n}" for n in NAMES)
			+ "\n"
		)
	run(
		"openssl",
		"req",
		"-x509",
		"-newkey",
		"rsa:2048",
		"-nodes",
		"-keyout",
		"ca.key",
		"-out",
		"ca.pem",
		"-days",
		"2",
		"-subj",
		"/CN=ZZ test CA",
		"-addext",
		"keyUsage=critical,keyCertSign,cRLSign",
	)
	run(
		"openssl",
		"req",
		"-newkey",
		"rsa:2048",
		"-nodes",
		"-keyout",
		"srv.key",
		"-out",
		"srv.csr",
		"-subj",
		"/CN=feed.test",
	)
	run(
		"openssl",
		"x509",
		"-req",
		"-in",
		"srv.csr",
		"-CA",
		"ca.pem",
		"-CAkey",
		"ca.key",
		"-CAcreateserial",
		"-out",
		"srv.pem",
		"-days",
		"2",
		"-extfile",
		"ext.cnf",
	)


class Server:
	"""`start()` returns the port; `state["feed"]` is the text served at `/feed`, `state["mode"]` changes what `/feed`
	does (`ok`, `500`, `stall`, `html`); `log` holds `(path, headers)` of every request; `sent` the bytes of `/big`."""

	def __init__(self):
		self.folder = tempfile.mkdtemp(prefix="zz-m3c-")
		self.state = {"feed": calendar(), "mode": "ok"}
		self.log, self.sent, self.port, self.httpd = [], {}, None, None
		self.ca = os.path.join(self.folder, "ca.pem")

	def client_context(self):
		"""The context that trusts the throw-away CA (and nothing else is changed: names are still verified)."""
		return ssl.create_default_context(cafile=self.ca)

	def start(self):
		make_pki(self.folder)
		server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
		server_context.load_cert_chain(
			os.path.join(self.folder, "srv.pem"), os.path.join(self.folder, "srv.key")
		)
		self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
		self.httpd.daemon_threads = True
		self.httpd.socket = server_context.wrap_socket(self.httpd.socket, server_side=True)
		self.port = self.httpd.server_address[1]
		threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
		return self.port

	def stop(self):
		if self.httpd:
			self.httpd.shutdown()
			self.httpd.server_close()
		shutil.rmtree(self.folder, ignore_errors=True)  # a folder this class made with mkdtemp

	def connect_to(self, address, timeout):
		"""The connector of the injected transport: only the test address, always the local server."""
		if address[0] != TEST_IP:
			raise AssertionError(f"a connection to {address[0]} was attempted")
		self.connected = getattr(self, "connected", 0) + 1
		return socket.create_connection(("127.0.0.1", self.port), timeout)

	def _handler(self):
		server = self

		class Handler(http.server.BaseHTTPRequestHandler):
			def log_message(self, *args):
				pass

			def reply(self, body=b"", status=200, ctype="text/calendar; charset=utf-8", extra=None):
				self.send_response(status)
				if ctype:
					self.send_header("Content-Type", ctype)
				for key, value in (extra or {}).items():
					self.send_header(key, value)
				self.send_header("Content-Length", str(len(body)))
				self.end_headers()
				self.wfile.write(body)

			def redirect(self, location, status=302):
				self.reply(b"", status, None, {"Location": location})

			def drip(self, pieces, delay):
				try:
					for piece in pieces:
						self.wfile.write(piece)
						self.wfile.flush()
						if delay:
							time.sleep(delay)
				except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
					pass

			def stream(self, chunks, key=None, delay=0.0):
				self.send_response(200)
				self.send_header("Content-Type", "text/calendar")
				self.end_headers()
				total = 0
				try:
					for chunk in chunks:
						self.wfile.write(chunk)
						self.wfile.flush()
						total += len(chunk)
						if key:
							server.sent[key] = total
						if delay:
							time.sleep(delay)
				except (BrokenPipeError, ConnectionResetError, ssl.SSLError):
					pass

			def do_GET(self):
				path = self.path.split("?", 1)[0]
				server.log.append((self.path, dict(self.headers)))
				state = server.state
				if path == "/feed":
					mode = state["mode"]
					if mode == "500":
						return self.reply(b"boom", 500)
					if mode == "html":
						return self.reply(b"<html>hello</html>", 200, "text/html")
					if mode == "stall":
						self.send_response(200)
						self.send_header("Content-Type", "text/calendar")
						self.end_headers()
						self.wfile.flush()
						time.sleep(30)
						return None
					return self.reply(state["feed"].encode())
				redirects = {
					"/redir-ok": "/feed",
					"/redir-private": "https://127.0.0.1/feed",
					"/redir-meta": "https://169.254.169.254/latest/meta-data",
					"/redir-mapped": "https://[::ffff:127.0.0.1]/feed",
					"/redir-http": "http://feed.test/feed",
					"/redir-private-name": "https://private.test/feed",
					"/redir-rebind": "https://rebind.test/feed",
					"/r1": "/r2",
					"/r2": "/r3",
					"/r3": "/feed",
					"/c1": "/c2",
					"/c2": "/c3",
					"/c3": "/c4",
					"/c4": "/feed",
				}
				if path == "/drip-headers":  # a header line every 1.2 s, for ever
					self.wfile.write(b"HTTP/1.1 200 OK\r\n")
					return self.drip((b"X-%d: y\r\n" % i for i in range(30)), 1.2)
				if path == "/drip-byte":  # one byte of a header line per second
					self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Type: text/calendar\r\nX-Slow: ")
					return self.drip((b"a" for _ in range(30)), 1.0)
				if path == "/drip-chunk":  # a chunk-size line, one byte per second
					self.wfile.write(
						b"HTTP/1.1 200 OK\r\nContent-Type: text/calendar\r\nTransfer-Encoding: chunked\r\n\r\n"
					)
					return self.drip((b"1" for _ in range(30)), 1.0)
				if path == "/huge-headers":  # 100 header lines of 60 KB: more than the byte budget
					self.wfile.write(b"HTTP/1.1 200 OK\r\n")
					return self.drip((b"X-%d: " % i + b"a" * 60000 + b"\r\n" for i in range(100)), 0)
				if path in redirects:
					return self.redirect(redirects[path])
				if path == "/big":
					return self.stream((b"X" * 65536 for _ in range(300)), "big", 0.002)
				if path == "/slow":
					return self.stream(
						(b"BEGIN:VCALENDAR\r\n" if i == 0 else b" " for i in range(200)), "slow", 0.4
					)
				if path in ("/events100k", "/events15k", "/events4k"):
					count = int(path[len("/events") : -1]) * 1000
					day = lambda i: f"2030{1 + (i // 28) % 12:02d}{1 + i % 28:02d}"
					events = (
						vevent(f"{day(i)}T{i % 24:02d}0000", f"{day(i)}T{i % 24:02d}1000")
						for i in range(count)
					)
					return self.stream(
						(e.encode() for e in [f"BEGIN:VCALENDAR{CRLF}", *events, f"END:VCALENDAR{CRLF}"]),
						"events",
					)
				self.reply(b"not found", 404, "text/plain")

		return Handler
