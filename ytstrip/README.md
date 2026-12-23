# ytstrip

Strips ads from the stock YouTube app on the iPhone and iPad. Runs on the Mac mini.

How a request flows:

1. Tailscale split DNS (admin console → DNS → nameserver = the `yt-proxy` node, restricted to
   `youtubei.googleapis.com`) sends the app's API host to `yt-proxy`. Everything else, including
   the video streams from `*.googlevideo.com`, goes direct.
2. `yt-proxy` is a second, userspace `tailscaled` on the Mac mini (`dev.mburtsev.ytstrip-node`).
   It needs its own IP because the main node's port 443 belongs to Batcave's `tailscale serve`.
   Its `serve` forwards 443 to mitmproxy on `127.0.0.1:8443`. Inbound UDP 53, and port 853 with TLS,
   reach mitmproxy's DNS mode, which answers only `youtubei.googleapis.com`.
3. `addon.py` hands the API responses to `worker.js`, which runs
   [Maasea's YouTube script](https://github.com/Maasea/sgmodule) (a Surge script) and pulls its
   latest version daily into `~/.local/share/ytstrip`.

The CA in `~/.local/share/ytstrip/ca` is name-constrained to `youtubei.googleapis.com`, so the
phones trust it for nothing else. It is not in the repo. On a fresh machine:

```sh
C=~/.local/share/ytstrip/ca; mkdir -p $C ~/.local/share/ytstrip/pub && cd $C
openssl req -x509 -new -newkey rsa:2048 -nodes -keyout key.pem -out cert.pem -days 3650 \
  -subj "/CN=ytstrip (youtubei only)/O=Mac mini" \
  -addext "basicConstraints=critical,CA:TRUE,pathlen:0" -addext "keyUsage=critical,keyCertSign,cRLSign" \
  -addext "nameConstraints=critical,permitted;DNS:youtubei.googleapis.com"
cat key.pem cert.pem > mitmproxy-ca.pem && cp cert.pem mitmproxy-ca-cert.pem && cp cert.pem ../pub/ytstrip.crt
/opt/homebrew/opt/tailscale/bin/tailscale --socket=$HOME/.local/share/ytstrip/ts.sock up --hostname=yt-proxy --accept-dns=false
```

Then on each phone, in Safari (use the node's full `*.ts.net` name):

1. Open `http://<yt-proxy name>/ytstrip.crt`, install the profile, and turn it on in
   Settings → General → About → Certificate Trust Settings.
2. Open `http://<yt-proxy name>/ytstrip-dns.mobileconfig` and install it (Settings → Profile
   Downloaded). See below for why.
3. iOS 27 and later: Settings → Wi-Fi → turn off Connectivity Assist. It is on by default after an update
   from Wi-Fi Assist, and it sends requests over cellular, with the carrier's DNS, when Wi-Fi looks slow.
   [Apple says to turn it off for ad blockers](https://support.apple.com/en-us/127686).

## Ads are back while Tailscale says "Connected"

The app is talking to Google directly. It happens when it resolves `youtubei.googleapis.com` while the
tunnel is down or reconnecting: it then keeps that connection after the tunnel is back (reproduced
2026-12-24: five minutes later the proxy still saw nothing). Google also hands it a config that moves the
player request to `*.googlevideo.com/initplayback`, past this proxy, until the proxy replaces that config.

- Now: force-quit YouTube with Tailscale on and open it again. Toggling Tailscale makes it worse.
- iOS 27's Connectivity Assist does the same with the tunnel up, by sending requests over cellular. Turn it
  off (step 3 above). It was on and had used 203 MB on the phone that saw about four bypasses a day.
- The DNS profile sends `youtubei.googleapis.com` to this node over DNS over TLS even when Tailscale's own
  split DNS is not in effect. With Tailscale off YouTube then hangs instead of going direct (92 s tested).
  It does not cover the moment the tunnel comes back while YouTube is open: the app still slipped out in
  both tests. The cost: with Tailscale off or this Mac down, YouTube does not load.
- `BYPASS` lines in `~/Library/Logs/ytstrip/strip.log` count these direct contacts.

Turning it off: remove the DNS profile from the phone (or pick Automatic in Settings → General → VPN &
Device Management → DNS), then the split DNS entry in the Tailscale admin console.
