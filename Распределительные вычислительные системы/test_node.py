"""Integration checks using real TCP and two separate Python processes."""

import json
import random
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import contextmanager
from pathlib import Path

from node import Channel, ProtocolError


SCRIPT = Path(__file__).with_name("node.py")


class NetworkTests(unittest.TestCase):
    @contextmanager
    def temporary_directory(self):
        with tempfile.TemporaryDirectory() as folder:
            try:
                yield Path(folder)
            finally:
                # Stop processes and close log files before deleting on Windows.
                self.doCleanups()

    def start_server(self, directory):
        log = directory / "server.txt"
        stream = log.open("w", encoding="utf-8")
        process = subprocess.Popen(
            [sys.executable, str(SCRIPT), "server", "--host", "127.0.0.1",
             "--port", "0", "--timeout", "5", "--seed", "22",
             "--result", str(directory / "b.json")],
            stdout=stream, stderr=subprocess.STDOUT)

        def cleanup():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            stream.close()

        self.addCleanup(cleanup)
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            text = log.read_text(encoding="utf-8")
            match = re.search(r"LISTENING 127.0.0.1:(\d+)", text)
            if match:
                return process, int(match.group(1)), log
            if process.poll() is not None:
                self.fail(text)
            time.sleep(0.02)
        self.fail("Server did not start: " + log.read_text(encoding="utf-8"))

    def check_run(self, iterations, initial):
        with self.temporary_directory() as directory:
            server, port, log = self.start_server(directory)
            client = subprocess.run(
                [sys.executable, str(SCRIPT), "client", "--host", "127.0.0.1",
                 "--port", str(port), "--iterations", str(iterations),
                 "--x", str(initial), "--seed", "11", "--timeout", "5",
                 "--result", str(directory / "a.json")],
                capture_output=True, text=True, timeout=15)
            self.assertEqual(client.returncode, 0, client.stdout + client.stderr)
            self.assertEqual(server.wait(timeout=5), 0, log.read_text(encoding="utf-8"))
            a = json.loads((directory / "a.json").read_text(encoding="utf-8"))
            b = json.loads((directory / "b.json").read_text(encoding="utf-8"))
            expected = initial
            for seed in (11, 22):
                rng = random.Random(seed)
                expected += sum(rng.randint(1, 10) for _ in range(iterations // 2))
            for result in (a, b):
                self.assertEqual(result["x"], expected)
                self.assertEqual(result["local_iterations"], iterations // 2)
                self.assertEqual(result["peer_iterations"], iterations // 2)
                self.assertEqual(result["total_delta"], expected - initial)
                self.assertEqual(result["status"], "ok")
            for output in (client.stdout, log.read_text(encoding="utf-8")):
                self.assertEqual(output.count(" LOCAL "), iterations // 2)
                self.assertEqual(output.count(" REMOTE "), iterations // 2)

    def test_50_iterations(self):
        self.check_run(50, -17)

    def test_100_iterations(self):
        self.check_run(100, 0)

    def test_invalid_iterations(self):
        for count in (0, 49, 51, 101):
            with self.subTest(count=count):
                result = subprocess.run(
                    [sys.executable, str(SCRIPT), "client", "--iterations", str(count)],
                    capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 2)
                self.assertNotIn("RESULT ", result.stdout)

    def test_disconnect_has_no_success_result(self):
        with self.temporary_directory() as directory:
            server, port, log = self.start_server(directory)
            with socket.create_connection(("127.0.0.1", port), timeout=5):
                pass
            self.assertEqual(server.wait(timeout=5), 1)
            self.assertIn("disconnected", log.read_text(encoding="utf-8"))
            self.assertFalse((directory / "b.json").exists())

    def test_incorrect_peer_sum_is_rejected(self):
        with self.temporary_directory() as directory:
            server, port, log = self.start_server(directory)
            with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
                channel = Channel(connection)
                try:
                    channel.send({"type": "start", "version": 1, "iterations": 50, "x": 0})
                    self.assertEqual(channel.receive()["type"], "ready")
                    channel.send({"type": "step", "iteration": 1, "node": "A",
                                  "delta": 1, "x": 99})
                    self.assertEqual(server.wait(timeout=5), 1)
                finally:
                    channel.close()
            self.assertIn("Incorrect sum", log.read_text(encoding="utf-8"))
            self.assertFalse((directory / "b.json").exists())

    def test_tcp_frames_are_read_separately(self):
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            with socket.create_connection(listener.getsockname(), timeout=5) as sender:
                receiver, _ = listener.accept()
                with receiver:
                    receiver.settimeout(5)
                    channel = Channel(receiver)
                    try:
                        # One JSON frame split across writes, then two frames combined.
                        sender.sendall(b'{"type":')
                        sender.sendall(b'"one"}\n{"type":"two"}\n')
                        self.assertEqual(channel.receive(), {"type": "one"})
                        self.assertEqual(channel.receive(), {"type": "two"})
                        sender.sendall(b'x' * 4097)
                        with self.assertRaises(ProtocolError):
                            channel.receive()
                    finally:
                        channel.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
