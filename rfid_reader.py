"""Reader discovery and decoding for the tested WCH USB HID RFID reader."""
import os
from pathlib import Path
import pwd
import re
import struct

# Override for another reader with the same USB controller.
SERIAL = os.environ.get("RFID_READER_SERIAL", "20197152B5D0")
EVENT = struct.Struct("@llHHi")
GRAB = 0x40044590  # EVIOCGRAB: capture this input device only.
KEYS = dict(zip(range(2, 12), "1234567890"))
KEYS.update({30: "A", 48: "B", 46: "C", 32: "D", 18: "E", 33: "F", 28: "\n"})
PREFIX = re.compile(r"E(?:200|280)")


class Decoder:
    """Accept only complete, Enter-terminated IDs; never split damaged lines.

    Length and prefix checks cannot detect every corrupted ID: this reader
    exposes no checksum through its keyboard interface.
    """
    def __init__(self):
        self.buffer = ""
        self.discarded = 0
        self.invalid_frames = 0

    def feed(self, text):
        self.buffer += text.upper()
        result = []
        while "\n" in self.buffer:
            frame, self.buffer = self.buffer.split("\n", 1)
            if PREFIX.match(frame) and re.fullmatch(r"[0-9A-F]{24}", frame):
                result.append(frame)
            else:
                self.invalid_frames += 1
                self.discarded += len(frame)
        return result


def find_reader(serial=None):
    serial = serial or SERIAL
    matches = []
    for event in Path("/sys/class/input").glob("event*"):
        device = event / "device"
        try:
            identity = tuple((device / p).read_text().strip().lower()
                             for p in ("id/vendor", "id/product", "uniq"))
        except OSError:
            continue
        if identity == ("1a86", "e229", serial.lower()):
            matches.append(Path("/dev/input") / event.name)
    if len(matches) != 1:
        raise RuntimeError(f"Expected exactly one matching RFID reader; found {len(matches)}.")
    return matches[0]


def drop_privileges():
    if os.geteuid() != 0:
        return
    uid = os.environ.get("SUDO_UID") or os.environ.get("PKEXEC_UID")
    if not uid or int(uid) == 0:
        raise RuntimeError("Run with sudo from your regular user account.")
    account = pwd.getpwuid(int(uid))
    os.setgroups([])
    os.setgid(account.pw_gid)
    os.setuid(account.pw_uid)
