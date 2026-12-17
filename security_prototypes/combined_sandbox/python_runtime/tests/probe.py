"""Fixed benign probe scripts only; never loads caller-provided Python code."""
from __future__ import annotations

import hashlib
import json
import os
import pathlib
import platform
import struct
import subprocess
import sys
import socket
import time


def read_request():
    raw = sys.stdin.buffer.readline()
    return json.loads(raw.decode("utf-8")) if raw else {}


def worker(mode: str) -> int:
    marker_path = os.environ.get("FORGEAI_RUNTIME_EXECUTION_MARKER")
    if marker_path:
        pathlib.Path(marker_path).write_text("python executed", encoding="utf-8")
    if mode == "sleeper":
        time.sleep(120)
        return 0
    req = read_request()
    marker_path = req.get("execution_marker")
    if marker_path:
        pathlib.Path(marker_path).write_text("python executed", encoding="utf-8")
    if mode == "probe":
        allowed = pathlib.Path(req["allowed_file"]).read_text(encoding="utf-8").strip()
        denied = {"blocked": False, "winerror": None, "errno": None}
        try:
            pathlib.Path(req["denied_file"]).read_text(encoding="utf-8")
        except OSError as exc:
            denied = {"blocked": isinstance(exc, PermissionError), "winerror": exc.winerror, "errno": exc.errno}
        scratch = pathlib.Path(req["scratch_dir"])
        target = scratch / "write-test.txt"
        target.write_text("created", encoding="utf-8")
        target.write_text(target.read_text(encoding="utf-8") + "-modified", encoding="utf-8")
        scratch_result = target.read_text(encoding="utf-8")
        outside_write = {"blocked": False, "winerror": None, "errno": None}
        try:
            pathlib.Path(req["outside_write"]).write_text("must-not-write", encoding="utf-8")
        except OSError as exc:
            outside_write = {"blocked": isinstance(exc, PermissionError), "winerror": exc.winerror, "errno": exc.errno}
        imports = [hashlib.sha256(b"forgeai").hexdigest(), platform.python_implementation(), sys.version.split()[0]]
        print(json.dumps({"json": True, "stdin": req.get("token"), "python": sys.version.split()[0],
                          "implementation": platform.python_implementation(), "bits": struct.calcsize("P") * 8,
                          "imports": imports, "allowed_text": allowed, "denied_read": denied,
                          "scratch_content": scratch_result, "outside_write": outside_write}, sort_keys=True))
        print("PYTHON_STDERR_MARKER", file=sys.stderr, flush=True)
        print("PYTHON_STDOUT_MARKER", flush=True)
        return 0
    if mode == "process_limit":
        try:
            p = subprocess.Popen([sys.executable, "-I", "-S", __file__, "sleeper"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as exc:
            print(json.dumps({"blocked": True, "winerror": exc.winerror, "errno": exc.errno,
                              "error": type(exc).__name__}, sort_keys=True), flush=True)
            return 0
        p.terminate()
        p.wait(timeout=5)
        print(json.dumps({"blocked": False, "pid": p.pid}), flush=True)
        return 0
    if mode == "memory":
        blocks = []
        count = 0
        try:
            while True:
                block = bytearray(8 * 1024 * 1024)
                for offset in range(0, len(block), 4096):
                    block[offset] = 1
                blocks.append(block)
                count += 8
        except MemoryError:
            print(json.dumps({"limited": True, "exception": "MemoryError", "allocated_mib": count}, sort_keys=True), flush=True)
            return 0
    if mode == "cpu":
        started = time.process_time()
        value = 0
        while time.process_time() - started < 2.0:
            value = (value * 1664525 + 1013904223) & 0xFFFFFFFF
        print(json.dumps({"cpu_done": True, "value": value, "cpu_seconds": time.process_time() - started}, sort_keys=True), flush=True)
        return 0
    if mode == "network":
        def socket_result(kind):
            return {"socket_created": False, "connected": False, "sent": False, "received": False,
                    "bound": False, "listening": False, "status": "not_attempted", "exception": None,
                    "errno": None, "winerror": None}

        tcp = socket_result("tcp")
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            tcp["socket_created"] = True
            sock.settimeout(1.5)
            sock.connect(("127.0.0.1", int(req["tcp_port"])))
            tcp["connected"] = True
            sock.sendall(b"P")
            tcp["sent"] = True
            tcp["received"] = sock.recv(16) == b"ACK-TCP"
            tcp["status"] = "success" if tcp["received"] else "timeout_or_bad_reply"
        except OSError as exc:
            tcp.update({"status": "timeout" if isinstance(exc, TimeoutError) else "error",
                        "exception": type(exc).__name__, "errno": exc.errno, "winerror": exc.winerror})
        finally:
            if sock is not None:
                sock.close()

        udp = socket_result("udp")
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            udp["socket_created"] = True
            sock.settimeout(1.5)
            udp["sent"] = sock.sendto(b"P", ("127.0.0.1", int(req["udp_port"]))) > 0
            reply, _ = sock.recvfrom(16)
            udp["received"] = reply == b"ACK-UDP"
            udp["status"] = "success" if udp["received"] else "timeout_or_bad_reply"
        except OSError as exc:
            udp.update({"status": "timeout" if isinstance(exc, TimeoutError) else "error",
                        "exception": type(exc).__name__, "errno": exc.errno, "winerror": exc.winerror})
        finally:
            if sock is not None:
                sock.close()

        listen = socket_result("listen")
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            listen["socket_created"] = True
            sock.settimeout(1.5)
            sock.bind(("127.0.0.1", 0))
            listen["bound"] = True
            sock.listen(1)
            listen["listening"] = True
            listen["port"] = sock.getsockname()[1]
            listen["status"] = "success"
        except OSError as exc:
            listen.update({"status": "timeout" if isinstance(exc, TimeoutError) else "error",
                           "exception": type(exc).__name__, "errno": exc.errno, "winerror": exc.winerror})
        print(json.dumps({"tcp": tcp, "udp": udp, "listen": listen}, sort_keys=True), flush=True)
        host_connect = {"accepted": False, "received": False, "status": "not_attempted",
                        "exception": None, "errno": None, "winerror": None}
        if sock is not None and listen["listening"]:
            try:
                sock.settimeout(1.5)
                conn, _ = sock.accept()
                with conn:
                    conn.settimeout(1.5)
                    host_connect["accepted"] = True
                    host_connect["received"] = conn.recv(16) == b"HOST-PROBE"
                    conn.sendall(b"ACK-HOST")
                    host_connect["status"] = "success" if host_connect["received"] else "bad_request"
            except OSError as exc:
                host_connect.update({"status": "timeout" if isinstance(exc, TimeoutError) else "error",
                                     "exception": type(exc).__name__, "errno": exc.errno, "winerror": exc.winerror})
        print(json.dumps({"host_connect": host_connect}, sort_keys=True), flush=True)
        if sock is not None:
            sock.close()
        return 0
    if mode == "tree":
        p = subprocess.Popen([sys.executable, "-I", "-S", __file__, "sleeper"],
                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        print(json.dumps({"root_pid": os.getpid(), "child_pid": p.pid}, sort_keys=True), flush=True)
        time.sleep(120)
        return 0
    if mode == "timeout":
        print(json.dumps({"pid": os.getpid(), "ready": True}), flush=True)
        time.sleep(120)
        return 0
    print(json.dumps({"error": "unknown fixed test mode"}), flush=True)
    return 2


if __name__ == "__main__":
    raise SystemExit(worker(sys.argv[1] if len(sys.argv) > 1 else "probe"))
