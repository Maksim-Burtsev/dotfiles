"""mitmproxy addon: strips YouTube app ads using Maasea's script (via worker.js) and answers DNS for youtubei."""
import base64
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time

from mitmproxy import dns, http
from mitmproxy.proxy import server_hooks

HERE = os.path.dirname(os.path.abspath(__file__))
NODE_IP = ipaddress.ip_address(os.environ["YTSTRIP_IP"])  # tailnet IPs of the yt-proxy node
NODE_IP6 = ipaddress.ip_address(os.environ["YTSTRIP_IP6"])
HOST = "youtubei.googleapis.com"
PATTERN = re.compile(
    r"^/youtubei/v1/"
    r"(browse|next|player|search|reel/reel_watch_sequence|guide|account/get_setting|get_watch)(\?.*)?$"
)
FEED = re.compile(r"^/youtubei/v1/(browse|next|search)(\?.*)?$")
AD_BREAK = re.compile(r"^/youtubei/v1/player/ad_break(\?.*)?$")


# The iOS app can fetch the player response through googlevideo "onesie" requests, which bypass
# this proxy and keep pre-roll/mid-roll ads. Its keys arrive in hotConfigGroup inside responseContext:
# responseContext(1) > globalConfigGroup(16) > hotConfigGroup(7) > mediaHotConfig(138536474)
# > onesieHotConfig(146311580). Deleting onesieHotConfig alone leaves a previously cached 3-day key
# intact if the phone received hotConfigGroup during a Tailscale reconnect, and leaving hot_hash_data
# unchanged lets the client ignore the rewritten config. Instead we replace onesieHotConfig with an
# expired/disabled message and tag hot_hash_data (field 4 of globalConfigGroup) so the app always
# overwrites any unstripped cache as soon as it reconnects through this proxy.
ONESIE_PATH = [1, 16, 7, 138536474]
ONESIE_FIELD = 146311580
HOT_HASH_PATH = [1, 16]
HOT_HASH_FIELD = 4
HOT_HASH_TAG = b"\x98\x06\x01"  # 3-byte unknown protobuf varint (field 99 = 1); keeps base64 alignment


def varint(b, i):
    n = shift = 0
    while True:
        c = b[i]
        i += 1
        n |= (c & 0x7F) << shift
        shift += 7
        if c < 0x80:
            return n, i


def enc_varint(n):
    out = bytearray()
    while True:
        c, n = n & 0x7F, n >> 7
        out.append(c | (0x80 if n else 0))
        if not n:
            return bytes(out)


# OnesieHotConfig with keyExpiresInSeconds(3)=0 and useHotConfigToCreateOnesieRequest(30)=false.
DISABLED_ONESIE = enc_varint(3 << 3) + enc_varint(0) + enc_varint(30 << 3) + enc_varint(0)


def rewrite_field(msg, path, field, replacement):
    """Rewrite length-delimited `field` at `path`. `replacement` is None (drop), bytes, or fn(old)->bytes|None."""
    out, i, hit = bytearray(), 0, False
    while i < len(msg):
        start = i
        key, i = varint(msg, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            _, i = varint(msg, i)
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        elif wt == 2:
            ln, j = varint(msg, i)
            i = j + ln
            if not path and num == field:
                if replacement is None:
                    hit = True
                    continue
                new_val = replacement(msg[j:i]) if callable(replacement) else replacement
                if new_val is not None:
                    out += enc_varint(key) + enc_varint(len(new_val)) + new_val
                    hit = True
                    continue
            if path and num == path[0]:
                sub = rewrite_field(msg[j:i], path[1:], field, replacement)
                if sub is not None:
                    out += enc_varint(key) + enc_varint(len(sub)) + sub
                    hit = True
                    continue
        else:
            return None  # groups: not used by these messages
        out += msg[start:i]
    return bytes(out) if hit else None


def drop_field(msg, path, field):
    return rewrite_field(msg, path, field, None)


def keep_fields(msg, keep):
    """Return `msg` keeping only top-level field numbers in `keep`, or None if nothing was dropped."""
    out, i, dropped = bytearray(), 0, False
    while i < len(msg):
        start = i
        key, i = varint(msg, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            _, i = varint(msg, i)
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        elif wt == 2:
            ln, j = varint(msg, i)
            i = j + ln
        else:
            return None
        if num in keep:
            out += msg[start:i]
        else:
            dropped = True
    return bytes(out) if dropped else None


def _b64_decode(s):
    urlsafe = "-" in s or "_" in s
    norm = s.replace("-", "+").replace("_", "/") if urlsafe else s
    raw = base64.b64decode(norm + "=" * (-len(norm) % 4), validate=True)
    return raw, urlsafe, s.endswith("=")


def _b64_encode(raw, urlsafe, keep_pad):
    out = (base64.urlsafe_b64encode(raw) if urlsafe else base64.b64encode(raw)).decode("ascii")
    return out if keep_pad else out.rstrip("=")


def tag_hot_hash(val):
    try:
        s = val.decode("ascii")
        raw, urlsafe, keep_pad = _b64_decode(s)
        if raw.endswith(HOT_HASH_TAG):
            return None
        return _b64_encode(raw + HOT_HASH_TAG, urlsafe, keep_pad).encode("ascii")
    except Exception:
        return None if val.endswith(b"-y") else val + b"-y"


def untag_hot_hash(s):
    try:
        raw, urlsafe, keep_pad = _b64_decode(s)
        if raw.endswith(HOT_HASH_TAG):
            return _b64_encode(raw[:-len(HOT_HASH_TAG)], urlsafe, keep_pad)
    except Exception:
        if s.endswith("-y"):
            return s[:-2]
    return None


def disable_onesie(msg):
    """Replace onesieHotConfig with a disabled copy and tag hot_hash_data, or return None if absent."""
    out = rewrite_field(msg, ONESIE_PATH, ONESIE_FIELD, DISABLED_ONESIE)
    if out is None:
        return None
    tagged = rewrite_field(out, HOT_HASH_PATH, HOT_HASH_FIELD, tag_hot_hash)
    return tagged if tagged is not None else out


def tag_config(msg):
    """Tag hot_hash_data in a response that carries a hot config without onesie keys, or return None.
    With every config that passes through here tagged, an untagged hash in a request means the app
    fetched a config around the proxy."""
    return rewrite_field(msg, HOT_HASH_PATH, HOT_HASH_FIELD, tag_hot_hash)


# Feed ads the script misses: since 2026-12 the app loads in-feed ads through extra browse calls whose
# items sit under a wrapper the script does not know (onResponseReceivedAction > 49399797 > 32 > 1 > 6 > 1).
# Wherever an itemSectionRenderer appears, drop its items (field 1) that carry Google ad markers, as the
# script does on the paths it knows. Markers are checked per item, so a normal video next to an ad stays.
ITEM_SECTION_KEY = enc_varint(50195462 << 3 | 2)  # itemSectionRenderer
ELEMENT_KEY = enc_varint(153515154 << 3 | 2)  # elementRenderer
AD_MARKERS = (b"/pagead/", b"googleadservices.com", b"engagement_panel_about_this_ad")


def drop_feed_ads(msg, in_section=False):
    """Return msg without ad items, or None if there were none (or msg is not a message)."""
    out, i, hit = bytearray(), 0, False
    while i < len(msg):
        start = i
        key, i = varint(msg, i)
        num, wt = key >> 3, key & 7
        if wt == 0:
            _, i = varint(msg, i)
        elif wt == 1:
            i += 8
        elif wt == 5:
            i += 4
        elif wt == 2:
            ln, j = varint(msg, i)
            i = j + ln
            body = msg[j:i]
            if i <= len(msg) and any(m in body for m in AD_MARKERS):
                if in_section and num == 1 and ELEMENT_KEY in body:
                    hit = True
                    continue
                if num == 50195462 or ITEM_SECTION_KEY in body:
                    sub = drop_feed_ads(body, in_section=(num == 50195462))
                    if sub is not None:
                        out += enc_varint(key) + enc_varint(len(sub)) + sub
                        hit = True
                        continue
        else:
            return None
        if i > len(msg):
            return None
        out += msg[start:i]
    return bytes(out) if hit else None


def log(line):
    with open(os.path.expanduser("~/Library/Logs/ytstrip/strip.log"), "a") as f:
        f.write(time.strftime("%m-%d %H:%M:%S ") + line + "\n")


class YtStrip:
    def __init__(self):
        self.lock = threading.Lock()
        self.proc = None
        self.upstream = None  # (ip, expires_at)

    def worker(self):
        if self.proc is None or self.proc.poll() is not None:
            self.proc = subprocess.Popen(
                ["/opt/homebrew/bin/node", os.path.join(HERE, "worker.js")],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
            )
        return self.proc

    def real_ip(self):
        # The Mac mini's own resolver follows the same split DNS rule and would hand back
        # yt-proxy, so the proxy would dial itself. Ask public resolvers instead.
        if self.upstream and time.time() < self.upstream[1]:
            return self.upstream[0]
        qname = b"".join(bytes([len(p)]) + p.encode() for p in HOST.split(".")) + b"\0"
        query = b"\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00" + qname + b"\x00\x01\x00\x01"
        r = None
        for resolver in ("1.1.1.1", "8.8.8.8"):
            try:
                with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                    s.settimeout(2)
                    s.sendto(query, (resolver, 53))
                    r = s.recv(4096)
                    break
            except OSError:
                continue
        if r is None:
            if self.upstream:
                return self.upstream[0]
            raise RuntimeError(f"DNS lookup timed out for {HOST}")
        i, ancount = len(query), int.from_bytes(r[6:8], "big")
        for _ in range(ancount):  # answer names are 2-byte compression pointers
            rtype, ttl, rdlen = int.from_bytes(r[i + 2:i + 4], "big"), int.from_bytes(r[i + 6:i + 10], "big"), int.from_bytes(r[i + 10:i + 12], "big")
            if rtype == 1:
                a = socket.inet_ntoa(r[i + 12:i + 16])
                break
            i += 12 + rdlen
        else:
            raise RuntimeError(f"no A record for {HOST}")
        self.upstream = (a, time.time() + max(ttl, 60))
        return self.upstream[0]

    def server_connect(self, data: server_hooks.ServerConnectionHookData):
        if data.server.address and data.server.address[0] == HOST:
            data.server.address = (self.real_ip(), data.server.address[1])

    def request(self, flow: http.HTTPFlow):
        flow.request.host_header = HOST  # keep the real name when dialing the resolved IP
        h = flow.request.headers.get("x-youtube-hot-hash-data")
        if h:
            orig = untag_hot_hash(h)
            if orig is not None:
                flow.request.headers["x-youtube-hot-hash-data"] = orig
            else:
                # App holds an unstripped hot config (e.g. from a Tailscale reconnect).
                # Drop the hash so Google resends hotConfigGroup and we overwrite its onesie keys.
                flow.request.headers.pop("x-youtube-hot-hash-data", None)
                log(f"BYPASS: untagged hot hash in {flow.request.path[:40]} (the app got a config around the proxy)")

    def dns_request(self, flow: dns.DNSFlow):
        q = flow.request.question
        if q and q.name.rstrip(".").lower() == HOST:
            answers = []
            if q.type == dns.types.A:
                answers = [dns.ResourceRecord.A(q.name, NODE_IP, ttl=300)]
            elif q.type == dns.types.AAAA:  # an empty answer here would leave IPv6 open to other resolvers
                answers = [dns.ResourceRecord.AAAA(q.name, NODE_IP6, ttl=300)]
            flow.response = flow.request.succeed(answers)
        else:
            flow.response = flow.request.fail(dns.response_codes.REFUSED)  # not an open resolver

    def response(self, flow: http.HTTPFlow):
        if flow.response.status_code != 200 or not flow.response.content:
            return
        if AD_BREAK.match(flow.request.path):
            size = len(flow.response.content)
            try:
                stripped = keep_fields(flow.response.content, {1})  # keep responseContext only
            except IndexError:
                stripped = None
            if stripped is not None:
                flow.response.content = stripped
            log(f"ad_break {size} -> {len(flow.response.content) if stripped is not None else 'unchanged'}")
        elif PATTERN.match(flow.request.path):
            started = time.time()
            msg = json.dumps({
                "url": f"https://{HOST}{flow.request.path}",
                "reqHeaders": dict(flow.request.headers),
                "status": flow.response.status_code,
                "headers": dict(flow.response.headers),
                "body": base64.b64encode(flow.response.content).decode(),
            })
            with self.lock:
                p = self.worker()
                p.stdin.write(msg + "\n")
                p.stdin.flush()
                out = json.loads(p.stdout.readline() or '{"body": null}')
            size = len(flow.response.content)
            if out["body"]:
                flow.response.content = base64.b64decode(out["body"])
            log(f"strip {flow.request.path[:60]} {size} -> {len(flow.response.content) if out['body'] else 'unchanged'} {time.time() - started:.2f}s")
        if FEED.match(flow.request.path):
            try:
                no_ads = drop_feed_ads(flow.response.content)
            except IndexError:
                no_ads = None
            if no_ads is not None:
                log(f"feed ads dropped in {flow.request.path[:40]} {len(flow.response.content)} -> {len(no_ads)}")
                flow.response.content = no_ads
        try:
            no_onesie = disable_onesie(flow.response.content)
        except IndexError:
            no_onesie = None
        if no_onesie is not None:
            flow.response.content = no_onesie
            log(f"onesie disabled in {flow.request.path[:40]}")
        else:
            try:
                tagged = tag_config(flow.response.content)
            except IndexError:
                tagged = None
            if tagged is not None:
                flow.response.content = tagged


addons = [YtStrip()]
