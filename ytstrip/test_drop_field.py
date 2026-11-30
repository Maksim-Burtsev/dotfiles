"""Self-check for ytstrip protobuf rewrites: python3 test_drop_field.py"""
import os
import sys
import types

for name in ["mitmproxy", "mitmproxy.dns", "mitmproxy.http", "mitmproxy.proxy", "mitmproxy.proxy.server_hooks"]:
    sys.modules[name] = types.SimpleNamespace(HTTPFlow=object, DNSFlow=object, ServerConnectionHookData=object)
sys.modules["mitmproxy"].dns = sys.modules["mitmproxy.dns"]
sys.modules["mitmproxy"].http = sys.modules["mitmproxy.http"]
sys.modules["mitmproxy.proxy"].server_hooks = sys.modules["mitmproxy.proxy.server_hooks"]
os.environ.setdefault("YTSTRIP_IP", "127.0.0.1")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import addon as a  # noqa: E402


def f(num, payload):
    return a.enc_varint(num << 3 | 2) + a.enc_varint(len(payload)) + payload


def v(num, val):
    return a.enc_varint(num << 3 | 0) + a.enc_varint(val)


# 1. drop_field still drops onesieHotConfig cleanly
onesie = f(1, b"client-key") + f(2, b"encrypt-key") + v(3, 259200) + v(30, 1)
hot_hash = b"CJPwspoGEhQxNDIwOTM5NzAxNjAzODg3"
msg = (
    f(1, f(16, f(4, hot_hash) + f(7, f(138536474, f(146311580, onesie) + f(5, b"keep")) + f(9, b"sibling"))))
    + v(2, 150)
)
dropped = a.drop_field(msg, a.ONESIE_PATH, a.ONESIE_FIELD)
assert dropped is not None and b"client-key" not in dropped and b"keep" in dropped and b"sibling" in dropped
assert dropped.endswith(v(2, 150))
assert a.drop_field(dropped, a.ONESIE_PATH, a.ONESIE_FIELD) is None

# 2. disable_onesie replaces onesieHotConfig with disabled copy and tags hot_hash_data
disabled = a.disable_onesie(msg)
assert disabled is not None
assert b"client-key" not in disabled and b"encrypt-key" not in disabled
assert a.DISABLED_ONESIE in disabled and b"keep" in disabled and b"sibling" in disabled
assert f(4, hot_hash) not in disabled
tagged_hash = a.tag_hot_hash(hot_hash)
assert tagged_hash is not None and f(4, tagged_hash) in disabled
assert a.untag_hot_hash(tagged_hash.decode("ascii")) == hot_hash.decode("ascii")
assert a.untag_hot_hash(hot_hash.decode("ascii")) is None

# 3. hot_hash_data round-trip across all base64 lengths, padding, and urlsafe alphabet
for sample in [
    "CJPwspoGEhQxNDIwOTM5NzAxNjAzODg3",      # mod 3 == 0, unpadded
    "CJPwspoGEhQxNDIwOTM5NzAxNjAzODg=",      # mod 3 == 2, padded
    "CJPwspoGEhQxNDIwOTM5NzAxNjAzOA==",      # mod 3 == 1, padded
    "CJPwspoGEhQxNDIwOTM5NzAxNjAzOA",        # mod 3 == 1, unpadded
    "ab-cd_efghij",                          # urlsafe
    "not!valid!base64",                      # non-base64 fallback
]:
    t = a.tag_hot_hash(sample.encode("ascii"))
    assert t is not None and t.decode("ascii") != sample, sample
    assert a.tag_hot_hash(t) is None, sample  # idempotent
    assert a.untag_hot_hash(t.decode("ascii")) == sample, sample

# 4. keep_fields strips player/ad_break down to responseContext (field 1)
ad_break = f(1, b"ctx-bytes") + f(2, b"player-ad-1") + v(3, 0) + f(6, b"ad-slot-1")
clean_ab = a.keep_fields(ad_break, {1})
assert clean_ab == f(1, b"ctx-bytes")
assert a.keep_fields(clean_ab, {1}) is None

# 5. Verify URL matchers
assert a.AD_BREAK.match("/youtubei/v1/player/ad_break")
assert a.AD_BREAK.match("/youtubei/v1/player/ad_break?prettyPrint=false")
assert not a.PATTERN.match("/youtubei/v1/player/ad_break")
assert a.PATTERN.match("/youtubei/v1/player?id=abc")
assert a.PATTERN.match("/youtubei/v1/get_watch?id=abc")

print("ok")
