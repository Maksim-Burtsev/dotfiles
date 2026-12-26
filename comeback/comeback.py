#!/usr/bin/python3
"""Puts the terminal chats back after a power cut or a reboot.

`tick` runs at login and once a minute (dev.mburtsev.comeback.plist). It notes which Claude Code
and Gemini (agy) chats are open in Ghostty tabs. The first tick after a boot brings them back:
Ghostty reopens its tabs in their old folders by itself, each new shell asks `claim` (zsh/.zshrc)
for the chat that was open in that folder, and a chat no tab claimed gets a new one.

State is in ~/.local/state: comeback.json, and comeback.done with the id of the last boot that was
dealt with, so an ordinary new tab costs one `sysctl`. Check: `comeback.py selftest`.
"""
import contextlib
import ctypes
import fcntl
import glob
import json
import os
import plistlib
import re
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

HOME = os.path.expanduser("~")
STATE = os.environ.get("XDG_STATE_HOME", HOME + "/.local/state")
FLAGS = re.compile(r"--dangerously-skip-permissions|--(?:permission-mode|model|effort)[ =]\S+")
GRACE = 150  # s. A clean shutdown closes the chats just before the last tick; two ticks back still count.
PHONE_CHATS = 4 * 3600  # s. How long `claude remote-control` takes its own sessions back.


def run(*cmd):
    return subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, errors="replace").stdout


def boot_id():
    return run("sysctl", "-n", "kern.bootsessionuuid").strip()


def load():
    try:
        with open(STATE + "/comeback.json") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"boot": None, "at": 0, "chats": {}, "pending": []}


@contextlib.contextmanager
def state():
    os.makedirs(STATE, exist_ok=True)
    path = STATE + "/comeback.json"
    with open(STATE + "/comeback.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        s = load()
        yield s
        with open(path + ".tmp", "w") as f:
            json.dump(s, f, indent=1)
            f.flush()
            fcntl.fcntl(f, fcntl.F_FULLFSYNC)  # the power may go in the next second
        os.replace(path + ".tmp", path)


def roll(s):
    """On a new boot, everything that was open when the machine went down waits to be claimed."""
    boot = boot_id()
    if s["boot"] != boot:
        s["boot"] = boot
        s["pending"] = [i for i, c in s["chats"].items() if c["seen"] >= s["at"] - GRACE and os.path.isdir(c["dir"])]


def open_chats():
    """{chat id: folder and command that opens it again} for the chats in Ghostty tabs."""
    ps = {}
    for line in run("ps", "-Axo", "pid=,ppid=,tty=,args=").splitlines():
        row = line.split(None, 3)
        if len(row) == 4:
            ps[row[0]] = row[1:]

    def in_ghostty(pid):
        while pid in ps:
            if "/Ghostty.app/" in ps[pid][2]:
                return True
            pid = ps[pid][0]
        return False

    tools = {}
    for pid, (ppid, tty, args) in ps.items():
        name = os.path.basename(args.split()[0])
        if tty != "??" and name in ("claude", "agy", "antigravity") and in_ghostty(pid):
            flags = shlex.join(" ".join(FLAGS.findall(args)).split())  # zsh would glob --model opus[1m]
            tools[pid] = ("claude" if name == "claude" else "agy", ppid, flags)
    if not tools:
        return {}

    cwd, conversation, logs, pid, fd = {}, {}, {}, None, None
    pids = {p for pid, (_, ppid, _) in tools.items() for p in (pid, ppid)}
    for line in run("lsof", "-nP", "-Fpfn", "-p", ",".join(pids)).splitlines():
        kind, value = line[0], line[1:]
        if kind == "p":
            pid = value
        elif kind == "f":
            fd = value
        elif kind == "n" and fd == "cwd":
            cwd[pid] = value
        elif kind == "n":
            m = re.search(r"/presence/([0-9a-f-]{36})\.lock$", value)  # standalone agy holds it for the chat on screen
            if m and os.path.exists(f"{HOME}/.gemini/antigravity-cli/conversations/{m[1]}.db"):
                conversation[pid] = m[1]
            elif "/antigravity-cli/log/cli-" in value and value.endswith(".log"):
                logs[pid] = value
    for pid, log in logs.items():  # attached to the shared server: the daemon holds presence/, client logs the chat
        if pid not in conversation:
            try:
                with open(log, "rb") as f:
                    found = re.findall(rb"Streaming conversation ([0-9a-f-]{36})", f.read())
                if found:
                    chat = found[-1].decode()
                    if os.path.exists(f"{HOME}/.gemini/antigravity-cli/conversations/{chat}.db"):
                        conversation[pid] = chat
            except OSError:
                pass

    chats = {}
    for pid, (tool, ppid, flags) in tools.items():
        if tool == "claude":
            try:
                with open(f"{HOME}/.claude/sessions/{pid}.json") as f:
                    session = json.load(f)
            except (OSError, ValueError):
                continue
            chat = session.get("sessionId")
            # no transcript yet = nothing was said there
            if session.get("entrypoint") != "cli" or not glob.glob(f"{HOME}/.claude/projects/*/{chat}.jsonl"):
                continue
            cmd = f"claude {flags} --resume {chat}"
        else:
            chat = conversation.get(pid)
            cmd = f"agy {flags} --conversation {chat}"
        if chat and ppid in cwd:
            chats[chat] = {"dir": cwd[ppid], "cmd": " ".join(cmd.split()), "seen": time.time()}
    return chats


def wait_online(say=lambda: None):
    """The router comes back later than the Mac, and a chat started offline stays off the phone."""
    said = False
    while True:
        try:
            socket.create_connection(("api.anthropic.com", 443), 3).close()
            return
        except OSError:
            if not said:
                say()
                said = True
            time.sleep(2)


def claim(online=wait_online):
    """The command that reopens a chat which was open in the current folder, or nothing."""
    here = os.getcwd()
    with state() as s:
        roll(s)
        if not any(s["chats"][i]["dir"] == here for i in s["pending"]):
            return ""
    online(lambda: print("Waiting for the internet to bring this chat back. Ctrl+C to skip.", file=sys.stderr))
    with state() as s:
        for i in s["pending"]:
            if s["chats"][i]["dir"] == here:
                s["pending"].remove(i)
                return s["chats"][i]["cmd"]
    return ""


def lock_screen():
    """Only with automatic login on: otherwise someone has just typed the password and is sitting here."""
    with open("/Library/Preferences/com.apple.loginwindow.plist", "rb") as f:
        auto = plistlib.load(f).get("autoLoginUser")
    if auto:
        ctypes.CDLL("/System/Library/PrivateFrameworks/login.framework/Versions/Current/login").SACLockScreenImmediate()


def keep_phone_chats(down_at):
    """`claude remote-control` drops its sessions once its pointer file is four hours old, so a long
    outage would lose them. Only the servers that were alive at the cut get a fresh one."""
    for p in glob.glob(HOME + "/.claude/projects/*/bridge-pointer.json"):
        if down_at and os.path.getmtime(p) > down_at - PHONE_CHATS:
            os.utime(p)


def keep_agy_daemon():
    """Keeps `agy`'s Remote Control daemon alive, on the current cask binary, and with a terminal PATH."""
    plist = HOME + "/Library/LaunchAgents/com.google.antigravity-cli-daemon.plist"
    if not os.path.exists(plist) or not shutil.which("agy"):
        return
    alive = fresh = zsh_env = False
    authed = os.path.exists(HOME + "/.gemini/antigravity-cli/antigravity-oauth-token")
    try:
        with open(plist, "rb") as f:
            args = plistlib.load(f).get("ProgramArguments", [""])
            zsh_env = args[0] == "/bin/zsh" and args[1:2] == ["-lc"]
        with open(HOME + "/.gemini/antigravity-cli/daemon/cli-server.json") as f:
            d = json.load(f)
        os.kill(d["pid"], 0)
        alive = d.get("mode") == "remote-control"
        fresh = os.path.exists(d.get("exePath", ""))
    except (OSError, ValueError, KeyError, plistlib.InvalidFileException):
        pass
    if alive and fresh and zsh_env and authed:
        return
    try:
        socket.create_connection(("antigravity.google", 443), 3).close()
    except OSError:
        return
    if alive and "Active turns: 0" not in run("agy", "server", "status"):
        return
    uid = os.getuid()
    if alive:
        run("launchctl", "bootout", f"gui/{uid}/com.google.antigravity-cli-daemon")
    else:
        run("agy", "server", "stop")  # a local-mode server would hold cli-server.lock against remote-control
    run("agy", "remote-control", "start")
    try:
        with open(plist, "rb") as f:
            p = plistlib.load(f)
        p["ProgramArguments"] = [
            "/bin/zsh", "-lc",
            'export PATH="/opt/homebrew/opt/rustup/bin:$HOME/.cargo/bin:$HOME/.local/bin:/opt/homebrew/opt/python@3.13/libexec/bin:/opt/homebrew/opt/python@3.13/bin:$PATH"; '
            '[ -f "$HOME/.zshrc.local" ] && source "$HOME/.zshrc.local"; exec agy remote-control serve',
        ]
        p["WorkingDirectory"] = HOME
        p["ThrottleInterval"] = 30
        with open(plist + ".tmp", "wb") as f:
            plistlib.dump(p, f)
        os.replace(plist + ".tmp", plist)
        run("launchctl", "bootout", f"gui/{uid}/com.google.antigravity-cli-daemon")
        for _ in range(10):
            if subprocess.run(("launchctl", "bootstrap", f"gui/{uid}", plist), stderr=subprocess.DEVNULL).returncode == 0:
                break
            time.sleep(0.3)
    except (OSError, plistlib.InvalidFileException) as e:
        print("could not reload agy daemon:", e, file=sys.stderr)


def read_print_chats():
    """Headless `agy -p` runs never open in a UI, so without a view timestamp they pile up as Unread on the phone."""
    try:
        with open(HOME + "/.gemini/antigravity-cli/daemon/cli-server.json") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return
    cutoff = time.time() - 86400
    cids = set()
    for log in glob.glob(HOME + "/.gemini/antigravity-cli/log/cli-*.log"):
        try:
            if os.path.getmtime(log) >= cutoff:
                with open(log, "rb") as f:
                    cids.update(m.decode() for m in re.findall(rb"Print mode: conversation=([0-9a-f-]{36})", f.read()))
        except OSError:
            pass
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + 1))
    url = f"http://127.0.0.1:{d['port']}/exa.language_server_pb.LanguageServerService/UpdateConversationAnnotations"
    hdr = {"Content-Type": "application/json", "x-codeium-csrf-token": d["csrfToken"]}
    for cid in cids:
        db = f"{HOME}/.gemini/antigravity-cli/conversations/{cid}.db"
        pb = f"{HOME}/.gemini/antigravity-cli/annotations/{cid}.pbtxt"
        try:
            paths = [p for p in (db, db + "-wal") if os.path.exists(p)]
            if not paths:
                continue
            if os.path.exists(pb) and os.path.getmtime(pb) >= max(map(os.path.getmtime, paths)) and "last_user_view_time" in open(pb).read():
                continue
            body = json.dumps({"cascadeId": cid, "mergeAnnotations": True, "annotations": {"lastUserViewTime": now}}).encode()
            urllib.request.urlopen(urllib.request.Request(url, data=body, headers=hdr), timeout=3).read()
        except OSError:
            pass


def recover():
    keep_phone_chats(load()["at"])  # first: the Remote Control servers are starting in this same second
    try:
        lock_screen()
    except Exception as e:  # a private call; the chats must come back even if macOS drops it
        print("could not lock the screen:", e, file=sys.stderr)
    with state() as s:
        roll(s)
    wait_online()
    keep_agy_daemon()
    time.sleep(40)  # the tabs Ghostty reopened go first
    # Several rounds: after a hard cut macOS spends a minute asking whether to reopen the old apps, and
    # behind the lock screen on a busy boot a new tab is slow.
    for _ in range(5):
        for i in load()["pending"]:
            run("open", "-g", "-a", "Ghostty", load()["chats"][i]["dir"])
            time.sleep(2)
        for _ in range(20):
            if not load()["pending"]:
                break
            time.sleep(3)
    with state() as s:
        for i in s["pending"]:
            print("no tab claimed:", s["chats"][i]["dir"], s["chats"][i]["cmd"], flush=True)
        s["pending"] = []
        s["at"] = time.time()
        for c in s["chats"].values():
            c["seen"] = s["at"]  # still starting: another cut right now must not lose them
    with open(STATE + "/comeback.done", "w") as f:
        f.write(boot_id())


def tick():
    try:
        with open(STATE + "/comeback.done") as f:
            done = f.read()
    except OSError:
        done = None
    if done != boot_id():
        return recover()
    keep_agy_daemon()
    read_print_chats()
    chats = open_chats()
    with state() as s:
        s["at"] = time.time()
        s["chats"] = {**{i: c for i, c in s["chats"].items() if c["seen"] >= s["at"] - GRACE}, **chats}


def selftest():
    boot, tabs = "one", {}
    globals().update(
        boot_id=lambda: boot,
        open_chats=lambda: {i: {"dir": d, "cmd": "resume " + i, "seen": time.time()} for i, d in tabs.items()},
        run=lambda *cmd: None, wait_online=lambda: None, lock_screen=lambda: None,
        keep_phone_chats=lambda at: None, keep_agy_daemon=lambda: None, read_print_chats=lambda: None,
    )
    time.sleep = lambda s: None
    with tempfile.TemporaryDirectory() as tmp:
        globals()["STATE"] = tmp = os.path.realpath(tmp)
        a, b = tmp + "/a", tmp + "/b"
        os.makedirs(a), os.makedirs(b)

        def claims(folder, n):
            os.chdir(folder)
            return [claim(lambda say: None) for _ in range(n)]

        tick()  # the first run on a new machine
        tabs = {"a1": a, "a2": a, "b1": b}
        tick()
        with state() as s:
            s["chats"]["old"] = {"dir": b, "cmd": "resume old", "seen": s["at"] - GRACE - 1}
            s["chats"]["gone"] = {"dir": tmp + "/deleted", "cmd": "resume gone", "seen": s["at"]}
        boot = "two"
        assert claims(a, 3) == ["resume a1", "resume a2", ""], "each chat once, by folder"
        boot = "three"
        assert claims(a, 3) == ["resume a1", "resume a2", ""], "a second cut during the comeback loses nothing"
        assert claims(b, 2) == ["resume b1", ""], "a chat closed long before the cut stays closed"
        tabs = {}  # claimed, but Claude has not started yet
        tick(), tick()
        boot = "four"
        assert claims(a, 3) == ["resume a1", "resume a2", ""], "a cut right after the comeback loses nothing"
        os.chdir("/")
    print("ok")


if __name__ == "__main__":
    with contextlib.suppress(KeyboardInterrupt):
        {"tick": tick, "claim": lambda: print(claim()), "selftest": selftest}[sys.argv[1]]()
