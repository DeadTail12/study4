#!/usr/bin/env python3
"""Two TCP peers take turns adding a random integer to a shared value."""

import argparse
import json
import random
import socket
import sys
import time
from pathlib import Path


MAX_MESSAGE = 4096


class ProtocolError(Exception):
    pass


def require(condition, message):
    if not condition:
        raise ProtocolError(message)


def integer(value):
    return type(value) is int


def valid_iterations(value):
    return integer(value) and 50 <= value <= 100 and value % 2 == 0


class Channel:
    def __init__(self, connection):
        self.connection = connection
        self.reader = connection.makefile("rb")

    def send(self, message):
        data = (json.dumps(message, separators=(",", ":")) + "\n").encode("utf-8")
        require(len(data) <= MAX_MESSAGE, "Message is too large")
        self.connection.sendall(data)

    def receive(self):
        line = self.reader.readline(MAX_MESSAGE + 1)
        require(bool(line), "Peer disconnected before completion")
        require(len(line) <= MAX_MESSAGE and line.endswith(b"\n"), "Invalid frame size")
        try:
            message = json.loads(line)
        except (ValueError, UnicodeError) as exc:
            raise ProtocolError("Invalid JSON message") from exc
        require(type(message) is dict, "Message must be an object")
        return message

    def close(self):
        self.reader.close()


def validate_start(message):
    require(message.get("type") == "start" and message.get("version") == 1,
            "Expected protocol version 1 start message")
    require(valid_iterations(message.get("iterations")),
            "Iterations must be an even number from 50 to 100")
    require(integer(message.get("x")) and abs(message["x"]) <= 10**12,
            "Initial x must be an integer between -10^12 and 10^12")


def validate_step(message, iteration, node, previous):
    require(message.get("type") == "step", "Expected a step message")
    require(integer(message.get("iteration")) and message["iteration"] == iteration,
            "Unexpected iteration number")
    require(message.get("node") == node, "Unexpected computing node")
    require(integer(message.get("delta")) and 1 <= message["delta"] <= 10,
            "Delta must be an integer from 1 to 10")
    require(integer(message.get("x")) and message["x"] == previous + message["delta"],
            "Incorrect sum from peer")


def compute(channel, node, settings, seed, delay):
    rng = random.Random(seed)
    x = initial = settings["x"]
    iterations = settings["iterations"]
    local_count = 0
    total_delta = 0
    print("START node={} iterations={} initial_x={}".format(node, iterations, x), flush=True)
    for iteration in range(1, iterations + 1):
        owner = "A" if iteration % 2 else "B"
        if owner == node:
            delta = rng.randint(1, 10)
            x += delta
            local_count += 1
            if delay:
                time.sleep(delay)
            channel.send({"type": "step", "iteration": iteration,
                          "node": node, "delta": delta, "x": x})
            action = "LOCAL"
        else:
            message = channel.receive()
            validate_step(message, iteration, owner, x)
            delta, x = message["delta"], message["x"]
            action = "REMOTE"
        total_delta += delta
        print("STEP {:03d}/{} {} node={} delta=+{} x={}".format(
            iteration, iterations, action, owner, delta, x), flush=True)

    summary = {"iterations": iterations, "initial_x": initial,
               "x": x, "total_delta": total_delta}
    # A acknowledges the last step; B confirms the same final value.
    if node == "A":
        channel.send(dict(summary, type="finish"))
        require(channel.receive() == dict(summary, type="finished"),
                "Final result was not confirmed by B")
    else:
        require(channel.receive() == dict(summary, type="finish"),
                "Final result was not confirmed by A")
        channel.send(dict(summary, type="finished"))
    return dict(summary, node=node, local_iterations=local_count,
                peer_iterations=iterations - local_count, status="ok")


def connect(host, port, timeout):
    deadline = time.monotonic() + timeout
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("Timed out connecting to {}:{}".format(host, port))
        try:
            connection = socket.create_connection((host, port), timeout=min(remaining, 2))
            connection.settimeout(timeout)
            return connection
        except OSError:
            time.sleep(min(0.2, max(0, deadline - time.monotonic())))


def run(args):
    if args.role == "server":
        node = "B"
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            listener.bind((args.host, args.port))
            listener.listen(1)
            listener.settimeout(args.timeout)
            print("LISTENING {}:{} node=B".format(*listener.getsockname()), flush=True)
            connection, address = listener.accept()
            print("CONNECTED peer={}:{}".format(*address), flush=True)
    else:
        node = "A"
        connection = connect(args.host, args.port, args.timeout)
        print("CONNECTED peer={}:{}".format(args.host, args.port), flush=True)

    with connection:
        connection.settimeout(args.timeout)
        channel = Channel(connection)
        try:
            if node == "A":
                settings = {"type": "start", "version": 1,
                            "iterations": args.iterations, "x": args.x}
                channel.send(settings)
                require(channel.receive() == {"type": "ready", "node": "B"},
                        "Expected ready message from B")
            else:
                settings = channel.receive()
                validate_start(settings)
                channel.send({"type": "ready", "node": "B"})
            result = compute(channel, node, settings, args.seed, args.delay)
        finally:
            channel.close()

    if args.result:
        Path(args.result).write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print("RESULT " + json.dumps(result, sort_keys=True), flush=True)


def parse_args():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="role", required=True)
    for role in ("server", "client"):
        command = commands.add_parser(role)
        command.add_argument("--host", default="0.0.0.0" if role == "server" else "192.168.50.12")
        command.add_argument("--port", type=int, default=5000)
        command.add_argument("--seed", type=int, help="Optional repeatable random seed for this node")
        command.add_argument("--timeout", type=float, default=120,
                             help="Connect/accept and individual socket operation timeout in seconds")
        command.add_argument("--delay", type=float, default=0,
                             help="Pause before each local step, in seconds")
        command.add_argument("--result", help="Save the confirmed result as JSON")
        if role == "client":
            command.add_argument("--iterations", type=int, default=100)
            command.add_argument("--x", type=int, default=0)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535 or (args.role == "client" and args.port == 0):
        parser.error("port must be 1..65535 (server also accepts 0 for automatic selection)")
    if not 0 < args.timeout <= 3600 or not 0 <= args.delay < args.timeout:
        parser.error("timeout must be in (0, 3600]; delay must be in [0, timeout)")
    if args.role == "client":
        if not valid_iterations(args.iterations):
            parser.error("iterations must be an even number from 50 to 100")
        if abs(args.x) > 10**12:
            parser.error("x must be between -10^12 and 10^12")
    return args


def main():
    args = parse_args()
    try:
        run(args)
    except (OSError, ProtocolError) as exc:
        print("ERROR: {}".format(exc), file=sys.stderr, flush=True)
        return 1
    except KeyboardInterrupt:
        print("Interrupted", file=sys.stderr, flush=True)
        return 130
    return 0


if __name__ == "__main__":
    sys.exit(main())
