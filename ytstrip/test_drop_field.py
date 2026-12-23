"""Self-check for ytstrip protobuf rewrites: python3 test_drop_field.py"""
import os
import sys
import types

for name in ["mitmproxy", "mitmproxy.dns", "mitmproxy.http", "mitmproxy.proxy", "mitmproxy.proxy.server_hooks"]:
    sys.modules[name] = types.SimpleNamespace(HTTPFlow=object, DNSFlow=object, ServerConnectionHookData=object)
sys.modules["mitmproxy"].dns = sys.modules["mitmproxy.dns"]
sys.modules["mitmproxy"].http = sys.modules["mitmproxy.http"]
sys.modules["mitmproxy.proxy"].server_hooks = sys.modules["mitmproxy.proxy.server_hooks"]
os.environ.update(YTSTRIP_IP="127.0.0.1", YTSTRIP_IP6="::1")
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

# 6. drop_feed_ads drops ad items wherever an itemSectionRenderer sits, incl. the 2026-12 ad-slot wrapper
ad_item = f(1, f(153515154, f(172660663, f(1, b"https://www.youtube.com/pagead/conversion")
                                       + f(2, f(183314536, f(1, b"video_display_button_group_layout.eml-fe"))))))
video_item = f(1, f(153515154, f(172660663, f(2, f(183314536, f(1, b"lockup.eml-fe"))))))
section = f(50195462, ad_item + video_item + f(4, b"tracking"))
feed = f(1, b"ctx") + f(10, f(49399797, f(32, f(1, f(6, f(1, section) + f(2, b"cont"))))))
clean_feed = a.drop_feed_ads(feed)
assert clean_feed is not None and b"pagead" not in clean_feed
assert b"lockup.eml-fe" in clean_feed and b"tracking" in clean_feed and b"cont" in clean_feed
assert a.drop_feed_ads(clean_feed) is None
assert a.drop_feed_ads(f(10, f(49399797, f(1, f(50195462, video_item))))) is None  # no ad: untouched
assert a.FEED.match("/youtubei/v1/browse") and a.FEED.match("/youtubei/v1/next?x=1")
assert not a.FEED.match("/youtubei/v1/player")

print("ok")

# A config without onesie keys still gets its hash tagged, so an untagged hash in a request proves a bypass
plain = f(1, f(16, f(4, hot_hash) + f(7, f(9, b"sibling")))) + v(2, 150)
assert a.disable_onesie(plain) is None
t = a.tag_config(plain)
assert t is not None and b"sibling" in t and t.endswith(v(2, 150))
sent = t[t.index(b"CJPw"):].split(b"\x3a")[0]  # tagged hash as the app would echo it (field 7 key = 0x3a)
assert a.untag_hot_hash(sent.decode()) == hot_hash.decode()
assert a.tag_config(t) is None and a.untag_hot_hash(hot_hash.decode()) is None
print("tag_config ok")
