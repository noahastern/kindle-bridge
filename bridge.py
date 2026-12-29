"""Run the server or install its KOReader plugin."""
import argparse
import ipaddress
import os
from pathlib import Path
import subprocess
import threading
from http.server import ThreadingHTTPServer

from settings import initialize, key, LIBRARY, STATE


def install(target, origin):
    source = Path(__file__).with_name("plugin")
    remote = "/mnt/us/koreader/plugins/kindlelibrary.koplugin"
    check = ("cd /mnt/us/koreader && test -x ./luajit && command -v curl && "
             "test -d plugins && test -d settings && "
             f"(test ! -e {remote} || test -f {remote}/.bridge) && "
             f"mkdir -p {remote} && touch {remote}/.bridge")
    ssh = ["ssh", "--", target]
    subprocess.run(ssh + [check], check=True)
    for name in ("_meta.lua", "sync.lua", "main.lua"):
        script = (source / name).read_text().replace("@HOST@", origin).replace("@KEY@", key("reader"))
        subprocess.run(ssh + [f"cd {remote} && cat > {name}.new && mv {name}.new {name}"],
                       input=script, text=True, check=True)
    print("Installed. Restart KOReader on Wi-Fi.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["serve", "install", "init"])
    parser.add_argument("--lan", type=ipaddress.IPv4Address, help="Computer's Wi-Fi or Ethernet IPv4 address")
    parser.add_argument("--port", type=int, default=8098, help="Read-only catalog port")
    parser.add_argument("--send-port", type=int, default=8099, help="Local submission port")
    parser.add_argument("--ssh", help="SSH destination for the Kindle")
    args = parser.parse_args()
    if args.action != "init" and (not args.lan or args.lan.is_unspecified or args.lan.is_multicast):
        parser.error("Supply --lan with a specific computer address")
    if args.action == "install" and not args.ssh:
        parser.error("Supply --ssh with the Kindle's SSH destination")
    os.umask(0o077)
    initialize()
    if args.action == "init":
        print("Sender key stored in", STATE / "sender")
        return
    if args.action == "install":
        install(args.ssh, f"http://{args.lan}:{args.port}")
        return

    import uvicorn
    from catalog import Handler
    from intake import app
    app.state.sender = key("sender")
    with ThreadingHTTPServer((str(args.lan), args.port), Handler) as server:
        server.auth = "Bearer " + key("reader")
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        print("Library:", LIBRARY, flush=True)
        try:
            uvicorn.run(app, host="127.0.0.1", port=args.send_port, proxy_headers=False)
        finally:
            server.shutdown()


if __name__ == "__main__":
    main()
