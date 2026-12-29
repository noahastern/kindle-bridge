"""Local integration test. No real reader, external network or model required."""
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import os
from pathlib import Path
import plistlib
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
import xml.etree.ElementTree as ET
import zipfile


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def request(url, token="", data=None):
    headers = {"Authorization": "Bearer " + token} if token else {}
    with urlopen(Request(url, data, headers), timeout=5) as response:
        return response.read()


class FakeModel(BaseHTTPRequestHandler):
    def do_POST(self):
        payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), payload))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"choices":[{"message":{"content":"Short result"}}]}')


class BridgeTest(unittest.TestCase):
    def test_summaries(self):
        with tempfile.TemporaryDirectory() as temp, HTTPServer(("127.0.0.1", 0), FakeModel) as model:
            model.calls = []
            threading.Thread(target=model.serve_forever, daemon=True).start()
            env = dict(os.environ, BRIDGE_HOME=temp, BRIDGE_LLM_MODEL="test-model",
                       BRIDGE_LLM_BASE_URL=f"http://127.0.0.1:{model.server_port}/v1",
                       BRIDGE_LLM_API_KEY="test-only", BRIDGE_LLM_CHARS="1000")
            path = Path(temp) / "Book.txt"
            path.write_text("Long text. " * 200)
            def add(source, *flags):
                result = subprocess.check_output([sys.executable, "kindle.py", "add", str(source), *flags], env=env)
                return json.loads(result)
            try:
                self.assertEqual(add(path)["status"], "added")
                self.assertFalse(model.calls)
                book = add(path, "--summarize")
                self.assertEqual(book["status"], "added")
                self.assertEqual(add(path, "--summarize")["status"], "already")
                self.assertGreater(len(model.calls), 1)
                for endpoint, header, body in model.calls:
                    self.assertEqual(endpoint, "/v1/chat/completions")
                    self.assertEqual(header, "Bearer test-only")
                    self.assertEqual(body["model"], "test-model")
                    self.assertEqual(set(body), {"model", "messages"})
                with zipfile.ZipFile(book["path"]) as archive:
                    content = archive.read("EPUB/text.xhtml")
                    self.assertIn(b"Short result", content)
                    self.assertNotIn(b"Long text", content)
                env["BRIDGE_LLM_API_KEY"] = ""
                self.assertEqual(add(book["path"], "--summarize")["status"], "added")
                self.assertIsNone(model.calls[-1][1])
            finally:
                model.shutdown()

    def test_round_trip(self):
        with tempfile.TemporaryDirectory() as temp:
            home = Path(temp)
            env = dict(os.environ, BRIDGE_HOME=temp, BRIDGE_LLM_BASE_URL="", BRIDGE_LLM_MODEL="", BRIDGE_LLM_API_KEY="")
            send, read = port(), port()
            web = f"http://127.0.0.1:{send}"
            feed = f"http://127.0.0.1:{read}"
            post = web + "/api/kindle/share"
            server = subprocess.Popen([sys.executable, "bridge.py", "serve", "--lan", "127.0.0.1",
                                       "--port", str(read), "--send-port", str(send)], env=env)
            try:
                for _ in range(100):
                    try:
                        self.assertIn(b"Send to Kindle", request(web))
                        break
                    except OSError:
                        time.sleep(.1)
                else:
                    self.fail("Server did not start")
                sender = (home / "sender").read_text().strip()
                reader = (home / "reader").read_text().strip()
                self.assertNotEqual(reader, sender)
                for url, token, data in [(post, reader, b"text=no"), (feed+"/opds", sender, None),
                                         (feed+"/opds", "", None)]:
                    with self.assertRaises(HTTPError) as error:
                        request(url, token, data)
                    self.assertEqual(error.exception.code, 403)
                with self.assertRaises(HTTPError) as error:
                    request(post, sender, b"text=skip&summarize=true")
                self.assertEqual(error.exception.code, 503)
                request(post, data=urlencode(dict(text="First note", key=sender)).encode())
                for _ in range(100):
                    entries = ET.fromstring(request(feed+"/opds", reader)).findall("{*}entry")
                    if entries:
                        break
                    time.sleep(.1)
                self.assertEqual(len(entries), 1)
                link = entries[0].find("{*}link").attrib["href"]
                book = home / "check.epub"
                book.write_bytes(request(feed + link, reader))
                with zipfile.ZipFile(book) as archive:
                    self.assertIn(b"First note", archive.read("EPUB/text.xhtml"))
                (home/"library"/"link.txt").symlink_to(home/"sender")
                with self.assertRaises(HTTPError):
                    request(feed+"/files/link.txt", reader)
                shortcut = home/"test.shortcut"
                subprocess.run([sys.executable, "make_shortcut.py", "https://example.invalid", str(shortcut)],
                               env=env, check=True)
                workflow = str(plistlib.loads(shortcut.read_bytes()))
                self.assertIn(sender, workflow)
                self.assertNotIn(reader, workflow)
                self.assertIn("https://example.invalid/api/kindle/share", workflow)
            finally:
                server.terminate()
                server.wait(timeout=10)


if __name__ == "__main__":
    unittest.main()
