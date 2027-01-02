# Reach your Mac mini from anywhere with Cloudflare

English | [繁體中文](cloudflare-remote-access.zh-TW.md)

Use SSH and Screen Sharing (VNC) on your Mac mini when you are away from home, without opening ports on the router. Only devices you enroll can connect, and only to the ports you allow.

```text
Your laptop or phone (Cloudflare One Client, signed in as you)
   │ encrypted
Cloudflare Zero Trust (checks who you are and which port)
   │ tunnel, opened by the Mac mini from the inside
Mac mini (cloudflared) → SSH 22, Screen Sharing 5900
```

macstrap sets up the Mac mini. You do the part on the Cloudflare website by hand, because automating it would need a powerful API key, and a mistake there could open access to others.

> **What has been tested:** the steps in the Cloudflare dashboard and the resulting connection, in December 2026 on macOS 27 with a `.internal` name. Two parts have not been tried from start to finish: the `cloudflared` role on a Mac without an existing tunnel, and a subdomain as the private name. Follow [step 6](#6-test-from-another-network) carefully. Cloudflare also renames menus from time to time; its documentation has the current names.

## Before you start

- [ ] SSH and Screen Sharing already work at home, see [From unboxing to a working Mac mini](mac-mini-setup.md)
- [ ] You have macstrap 1.7.0 or later and a config directory such as `my-mac`
- [ ] You have a Cloudflare account with **two-factor authentication** on. Whoever gets into the Cloudflare dashboard can remove every restriction below
- [ ] You have chosen a private name for the Mac

| Name | Use it? |
|---|---|
| Subdomain of a domain you own, such as `mini-01.home.example.com` | **Yes.** It needs no public DNS record |
| `something.internal` | Only if you own no domain. Needs one extra step, see [step 5](#5-set-up-your-laptop) |
| `something.local` | No. It conflicts with the names on your local network, and macstrap does not accept it |
| An ending you made up | No. It may become a real domain later |

The examples use `mini-01.home.example.com`. At home you can keep using `mini-01.local`, which does not go through Cloudflare.

## Where you will work

Each step starts by naming the place. There are four:

| Where | What it is |
|---|---|
| **Cloudflare dashboard** | The [Cloudflare Zero Trust dashboard](https://one.dash.cloudflare.com), open in a browser on any computer. Paths such as **Networking → Tunnels** are menus on this website, not in macOS System Settings |
| **Controller** | The Mac where macstrap is installed. You run commands in Terminal |
| **Mac mini** | The Mac you want to reach. You can work on it over SSH from the controller |
| **Laptop, phone** | The devices you use when you are away. The laptop can be the controller |

## 1. Create the organization

**Where: Cloudflare dashboard**

1. Open the [Cloudflare Zero Trust dashboard](https://one.dash.cloudflare.com) in a browser, create a Zero Trust organization and write down the **team name**.
2. In the Cloudflare dashboard, go to **Team & Resources → Devices → Management → Device enrollment permissions → Manage**.
3. Add a policy that allows **only your own email address**. Do not use "Emails ending in", which lets in a whole domain.
4. As login method, **One-time PIN** is enough. The code goes to your mailbox, so protect that with two-factor authentication as well.

## 2. Create the tunnel and set up the Mac mini

**Where: first the Cloudflare dashboard, then the controller**

1. In the Cloudflare dashboard, go to **Networking → Tunnels → Create a tunnel**, choose macOS as the operating system and copy the install command shown on the page. Do not run it; you need it in item 3. It contains the tunnel token, which is as sensitive as a password.
2. Back on the controller, add this to `my-mac/settings.toml`:

   ```toml
   [roles]
   homebrew = true
   cloudflared = true

   [cloudflared]
   hostname = "mini-01.home.example.com"
   ```

   If `[roles]` already exists, add the lines there; a file cannot contain the same section twice.
3. With the controller on your **home network**, open Terminal, then preview and apply it. Paste the command or the token when macstrap asks for it; the input is not shown:

   ```bash
   macstrap run --check --tag cloudflared --dir my-mac mini-01.local
   macstrap run --tag cloudflared --dir my-mac mini-01.local
   macstrap verify --dir my-mac mini-01.local
   ```

`verify` should show four passing lines under "Cloudflare Tunnel", and the Cloudflare dashboard should show the tunnel as **Healthy**.

macstrap also installs `dnsmasq`, a small DNS server that answers only on the Mac mini itself. `cloudflared` needs it to find the private name. It always returns the current address, so the Mac mini does not need a fixed IP.

## 3. Route the name to the tunnel

**Where: Cloudflare dashboard**

1. In the Cloudflare dashboard, go to **Networking → Tunnels**, open your tunnel, then **Routes → Add route → Private hostname**. Enter `mini-01.home.example.com` and choose **Only this hostname**.
2. In the Cloudflare dashboard, go to **Traffic controls → Traffic settings → Proxy and inspection** and turn on **Allow Secure Web Gateway to proxy traffic** for TCP and UDP.

## 4. Limit who can connect, and to what

**Where: Cloudflare dashboard**

**Finish this step before you enroll any device.** By default, every enrolled device can reach everything behind the tunnel.

### Who: an Access application

In the Cloudflare dashboard, go to **Access controls → Applications → Create new application → Self-hosted and private**:

- Add the private hostname `mini-01.home.example.com` with port `22`
- Add it again with port `5900`. Each entry takes one port or one range
- Policy: **Allow**, Include → Emails → your own address
- Turn on **Authenticate with Cloudflare One Client**

If you see `allow_authenticate_via_warp cannot be set`, first set a session duration for client authentication in the Cloudflare dashboard under **Access controls → Access settings**, for example 24 hours. When the session ends you have to authenticate again.

### What: two firewall rules

These rules belong to Cloudflare's firewall, not the one built into macOS. In the Cloudflare dashboard, go to **Traffic controls → Firewall policies → Network** and create these in this order:

| Order | Action | Conditions |
|---|---|---|
| 1 | **Allow** | `Self-hosted Access App with Private Address` is `Present` **and** `Destination Port` in `22`, `5900` |
| 2 | **Block** | `Destination IP` in `172.64.128.0/20`, `2606:4700:0cf1:4000::/64`, `192.168.0.0/16`, `10.0.0.0/8`, `172.16.0.0/12` |

Rule 1 does not skip the Access policy. Without it, rule 2 would block SSH and Screen Sharing too.

Keep both the port condition and all the ranges. In our test, other ports stayed reachable until both were in place.

#### What the addresses in rule 2 mean

| Range | From – to | Meaning |
|---|---|---|
| `172.64.128.0/20` | 172.64.128.0 – 172.64.143.255 | Stand-in addresses: Cloudflare uses them to represent private names (IPv4) |
| `2606:4700:0cf1:4000::/64` | The whole IPv6 range | Stand-in addresses (IPv6) |
| `192.168.0.0/16` | 192.168.0.0 – 192.168.255.255 | Private addresses, the most common on home routers |
| `10.0.0.0/8` | 10.0.0.0 – 10.255.255.255 | Private addresses, common in companies and on some routers |
| `172.16.0.0/12` | 172.16.0.0 – 172.31.255.255 | Private addresses, less common |

`172.64…` and `172.16…` look alike, but private addresses end at `172.31`. `172.64…` are public addresses that belong to Cloudflare.

When you connect from outside, the laptop only ever sees a stand-in address:

```text
Laptop looks up mini-01.home.example.com → Cloudflare answers with a stand-in, such as 172.64.128.5
Laptop connects to the stand-in → Cloudflare knows which name it represents and uses the tunnel
cloudflared on the Mac mini finds the real address, such as 192.168.1.100 → connects to SSH
```

This is why nothing conflicts when the Wi-Fi you are on also uses `192.168.1.x`.

- **Why block the private addresses too:** in our test, other ports stayed reachable with only the stand-in addresses blocked. Cloudflare probably also compares the real address with the rules, but we have not confirmed this in its documentation.
- **Why all three private ranges:** after a new router or a move, the Mac mini may get an address in another range. This way the rule still fits.
- **Your home network is not affected:** the rule only covers traffic that goes through Cloudflare. With Split Tunnels set as in step 5, connections to a printer or NAS at home do not.

If you already use this organization for other private networks, rule 2 blocks those as well. Add Allow rules for them first.

## 5. Set up your laptop

### First, the device profile

**Where: Cloudflare dashboard**

In the Cloudflare dashboard, go to **Team & Resources → Devices → Device profiles** and edit the default profile:

- **Mode:** Traffic and DNS
- **Split Tunnels:** switch to **Include** and add the entries below. Do not empty the list in Exclude mode, which would send all your traffic through Cloudflare

| Type | Value | Why |
|---|---|---|
| IP | `172.64.128.0/20` | Private names, IPv4 |
| IP | `2606:4700:0cf1:4000::/64` | Private names, IPv6 |
| Domain | `<team name>.cloudflareaccess.com` | Needed to authenticate again when the session ends |
| IP | `104.19.194.29/32`, `104.19.195.29/32` | The same, in case the domain entry does not work |

Normal web traffic then does not go through Cloudflare, but DNS queries still do.

**Only for a `.internal` name:** remove `internal` from **Local Domain Fallback** in the same profile, or the name is not found. Keep `local`.

### On the laptop

**Where: laptop**

1. Install the [Cloudflare One Client](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/download/), sign in with your team name and allow notifications. They tell you when to authenticate again.
2. Add this to `~/.ssh/config`, so SSH uses the host key you already accepted at home:

   ```text
   Host mini-01.home.example.com
     User <account>
     HostKeyAlias mini-01.local
   ```

After every change to the profile in the Cloudflare dashboard, disconnect and reconnect the client on each device.

On a computer from your employer, check first whether you may install the client. Another VPN can usually run at the same time if it only carries company traffic, but we have not tested this.

### On a phone

**Where: phone**

Install **Cloudflare One Agent** (not 1.1.1.1) and sign in the same way. Create a new SSH key on the phone instead of copying the one from your laptop. For Screen Sharing, the app must support logging in with a macOS account; not all VNC apps do.

## 6. Test from another network

**Where: laptop**

First, **at home**, check that port 5000 answers. Otherwise the last test below proves nothing:

```bash
curl -s -m 8 -i http://mini-01.local:5000/      # AirPlay Receiver normally answers with 403
```

If nothing answers, use the port of any other service running on the Mac mini, here and below.

Then connect the laptop to your **phone's hotspot**, connect the Cloudflare One Client and run:

```bash
nslookup mini-01.home.example.com               # 172.64.128.0 to 172.64.143.255
ssh mini-01.home.example.com hostname           # the name of the Mac mini
open vnc://mini-01.home.example.com             # the login window appears
curl -s -m 8 -i http://mini-01.home.example.com:5000/; echo "exit $?"   # no content, exit is not 0
```

- [ ] All four results match
- [ ] With the client disconnected, SSH and Screen Sharing no longer work
- [ ] After the Mac mini restarts, you can connect again without anyone logging in to its desktop. With FileVault on, someone has to unlock the disk first

**Do not use `nc` to check whether a port is blocked.** Cloudflare accepts the connection before it applies the rules, so a blocked port also looks open.

## Opening another port

**For a quick test**, forward the port over SSH. Nothing changes in Cloudflare, and it also works for services that listen only on `localhost`:

```bash
ssh -N -L 3000:localhost:3000 mini-01.home.example.com      # then open http://localhost:3000
```

**For regular use**, open the Cloudflare dashboard and add the port to the Access application and to `Destination Port` in firewall rule 1. The service must listen on the network address of the Mac mini, so devices on your home network can reach it too.

## Troubleshooting

| Problem | What to do |
|---|---|
| `Connection reset by peer` right after connecting | Cloudflare closed the connection. Open Cloudflare One on the laptop or phone first: if the session has expired, authenticate again. It may still say "Connected" |
| `Please enable WARP` when you authenticate again | The team domain is missing in Split Tunnels in the Cloudflare dashboard, see step 5. Reconnect the client after adding it |
| Still blocked with a valid session | In the Cloudflare dashboard, look at **Insights → Logs → Network logs** for port 22 or 5900. `Block` shows the rule that stopped it. With `Allow`, look at the Access authentication logs |
| The name is not found | Run `macstrap verify` at home. If it passes, check the hostname route in the Cloudflare dashboard, and that the client is connected. For `.internal`, also check Local Domain Fallback |
| The tunnel is down | On the Mac mini, read `/Library/Logs/com.cloudflare.cloudflared.err.log` |

## Maintenance

| Task | How |
|---|---|
| Update `cloudflared` | From home, on the Mac mini: `brew upgrade cloudflared`, then `sudo launchctl kickstart -k system/com.cloudflare.cloudflared`. This interrupts the tunnel |
| The token leaked | Open the tunnel in the Cloudflare dashboard, choose **Rotate token** and also disconnect existing replicas. Then store the new token from the controller, as shown below |
| A laptop or phone is lost | Revoke the device and its user sessions in the Cloudflare dashboard, and remove its key from `~/.ssh/authorized_keys` on the Mac mini |
| Remove everything | On the Mac mini: `sudo "$(command -v cloudflared)" service uninstall`. Then set `cloudflared = false` on the controller and delete the tunnel in the Cloudflare dashboard |

To replace the token from the controller without leaving it in the shell history (zsh):

```bash
read -rs "T?New token: "; echo
MACSTRAP_CLOUDFLARED_TOKEN="$T" macstrap run --tag cloudflared --dir my-mac mini-01.local; unset T
```

Never put the tunnel token in a repository.

## References

- [Private hostnames](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/private-net/cloudflared/connect-private-hostname/)
- [Private applications and Access policies](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/non-http/self-hosted-private-app/)
- [Device enrollment](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/deployment/device-enrollment/)
- [Split Tunnels](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/warp/configure-warp/route-traffic/split-tunnels/)
