#!/usr/bin/env python3
"""Small privileged input opener. Emits JSON; never runs the desktop UI as root."""
import argparse
import fcntl
import json
import os
import select
import signal
import sys

from rfid_reader import Decoder, EVENT, GRAB, KEYS, drop_privileges, find_reader


def emit(event, **data):
    print(json.dumps({"event": event, **data}), flush=True)


def main(serial=None):
    fd = None
    grabbed = False
    try:
        path = find_reader(serial)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        drop_privileges()
        try:
            fcntl.ioctl(fd, GRAB, 1)
        except OSError as error:
            raise RuntimeError("Reader is busy. Stop the terminal scanner console first.") from error
        grabbed = True
        emit("ready", device=str(path))
        decoder = Decoder()
        buffer = b""
        skip_frame = False
        while True:
            ready, _, _ = select.select([fd, sys.stdin], [], [], 1)
            if sys.stdin in ready:
                break  # A stop command or EOF from the desktop app releases capture.
            if fd not in ready:
                continue
            data = os.read(fd, EVENT.size * 256)
            if not data:
                break
            buffer += data
            while len(buffer) >= EVENT.size:
                _, _, kind, code, value = EVENT.unpack(buffer[:EVENT.size])
                buffer = buffer[EVENT.size:]
                if kind == 0 and code == 3:
                    skip_frame = True
                    decoder.buffer = ""
                    emit("invalid", message="Input overflow; incomplete ID discarded.")
                elif kind == 1 and value == 1 and code in KEYS:
                    char = KEYS[code]
                    if skip_frame:
                        if char == "\n":
                            skip_frame = False
                        continue
                    before = decoder.invalid_frames
                    tags = decoder.feed(char)
                    if decoder.invalid_frames != before:
                        emit("invalid", message="Incomplete or joined tag ID discarded.")
                    for tag in tags:
                        emit("tag", tag=tag)
                    if len(decoder.buffer) > 4096:
                        decoder.buffer = ""
                        skip_frame = True
                        emit("invalid", message="Unterminated reader output discarded.")
    except (OSError, RuntimeError) as error:
        emit("error", message=str(error))
    except KeyboardInterrupt:
        pass
    finally:
        if fd is not None:
            if grabbed:
                try:
                    fcntl.ioctl(fd, GRAB, 0)
                except OSError:
                    pass
            os.close(fd)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--serial")
    args = parser.parse_args()
    def stop(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        main(args.serial)
    except BrokenPipeError:
        pass
