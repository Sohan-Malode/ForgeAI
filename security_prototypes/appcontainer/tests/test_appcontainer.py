"""Benign probe executed only inside the AppContainer proof of concept."""
import json
import pathlib
import socket
import sys


def main():
    denied_path = pathlib.Path(sys.argv[1])
    allowed_path = pathlib.Path(__file__).with_name("allowed.txt")
    port = sys.stdin.readline().strip()
    allowed_text = allowed_path.read_text(encoding="utf-8").strip()

    denied = {"blocked": False, "winerror": None}
    try:
        denied_path.read_text(encoding="utf-8")
    except OSError as exc:
        denied = {"blocked": getattr(exc, "winerror", None) == 5 or exc.errno == 13,
                  "winerror": getattr(exc, "winerror", None),
                  "errno": exc.errno,
                  "error": type(exc).__name__}

    network = {"status": "connected", "winerror": None, "errno": None,
               "error": None, "message": None, "args": []}
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=3):
            pass
    except OSError as exc:
        winerror = getattr(exc, "winerror", None)
        network = {"status": "blocked" if winerror == 10013 else "timeout" if isinstance(exc, TimeoutError) else "error",
                   "winerror": winerror, "errno": exc.errno, "error": type(exc).__name__,
                   "message": str(exc), "args": [repr(value) for value in exc.args]}

    print(json.dumps({"stdin_port": port, "allowed_text": allowed_text,
                      "denied": denied, "network": network}, separators=(",", ":")))


main()
