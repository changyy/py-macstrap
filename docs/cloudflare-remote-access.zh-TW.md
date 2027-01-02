# 用 Cloudflare 從外面連回 Mac mini

[English](cloudflare-remote-access.md) | 繁體中文

人在外面時，也能用 SSH 和螢幕共享（VNC）操作家裡的 Mac mini，而且路由器不用開 port。只有你註冊過的裝置能連，也只能連到你允許的 port。

```text
你的筆電或手機（Cloudflare One Client，登入自己的帳號）
   │ 加密連線
Cloudflare Zero Trust（檢查身分與 port）
   │ 由 Mac mini 從內部主動建立的 Tunnel
Mac mini（cloudflared）→ SSH 22、螢幕共享 5900
```

Mac mini 由 macstrap 設定，Cloudflare 網站上的設定則要自己動手。要自動化這部分，需要權限很高的 API 金鑰，設錯可能會讓其他人連得進來。

> **實測範圍：** Cloudflare 後台的步驟與最後的連線，已於 2026 年 12 月在 macOS 27 上以 `.internal` 名稱實測。有兩部分還沒有從頭到尾試過：在還沒有 Tunnel 的 Mac 上執行 `cloudflared` role，以及用子網域當私有名稱。請務必照[第 6 步](#6-換個網路測試)驗證。Cloudflare 也常更改選單名稱，找不到時以官方文件為準。

## 開始前

- [ ] 在家裡已經能用 SSH 和螢幕共享，見 [Mac mini 從開箱到可用](mac-mini-setup.zh-TW.md)
- [ ] 已安裝 macstrap 1.7.0 以上，並有設定目錄，例如 `my-mac`
- [ ] Cloudflare 帳號已開啟**兩步驟驗證**。能登入 Cloudflare 後台的人，就能移除以下所有限制
- [ ] 已替這台 Mac 選好私有名稱

| 名稱 | 是否建議 |
|---|---|
| 自己網域的子網域，例如 `mini-01.home.example.com` | **建議**，不需要建立公開 DNS 紀錄 |
| `某名稱.internal` | 沒有網域時才用，要多做一個步驟，見[第 5 步](#5-設定筆電) |
| `某名稱.local` | 不要用，會和區域網路的名稱衝突，macstrap 也不接受 |
| 自己亂取的字尾 | 不要用，以後可能變成真正的網域 |

以下以 `mini-01.home.example.com` 為例。在家仍可使用 `mini-01.local`，不會經過 Cloudflare。

## 會在哪裡操作

每一步開頭都會標明**操作位置**，共有四種：

| 操作位置 | 說明 |
|---|---|
| **Cloudflare 後台** | 用瀏覽器開啟 [Cloudflare Zero Trust 後台](https://one.dash.cloudflare.com)，任何電腦都可以。文中像 **Networking → Tunnels** 這樣的路徑，都是這個網站左側的選單，不是 macOS 的「系統設定」 |
| **控制端** | 安裝了 macstrap 的那台 Mac，用「終端機」執行指令 |
| **Mac mini** | 要被連入的那台，可以從控制端用 SSH 操作 |
| **筆電、手機** | 人在外面時，用來連回家的裝置。筆電可以和控制端是同一台 |

## 1. 建立組織

**操作位置：Cloudflare 後台**

1. 用瀏覽器開啟 [Cloudflare Zero Trust 後台](https://one.dash.cloudflare.com)，建立 Zero Trust 組織，記下 **team name**。
2. 在 Cloudflare 後台前往 **Team & Resources → Devices → Management → Device enrollment permissions → Manage**。
3. 新增政策，**只允許自己的 email**。不要用「Emails ending in」，那會放行整個網域。
4. 登入方式用 **One-time PIN** 就夠了。驗證碼會寄到信箱，所以信箱也要開啟兩步驟驗證。

## 2. 建立 Tunnel 並設定 Mac mini

**操作位置：先在 Cloudflare 後台，再到控制端**

1. 在 Cloudflare 後台前往 **Networking → Tunnels → Create a tunnel**，作業系統選 macOS，複製網頁上顯示的安裝指令，但不要執行，第 3 項會用到。指令裡含有 Tunnel token，要當成密碼保管。
2. 回到控制端，在 `my-mac/settings.toml` 加入：

   ```toml
   [roles]
   homebrew = true
   cloudflared = true

   [cloudflared]
   hostname = "mini-01.home.example.com"
   ```

   已經有 `[roles]` 時，把設定加在原本那一段；同一個檔案不能有兩個同名區段。
3. 控制端連著**家裡的網路**，在「終端機」預覽並套用。macstrap 詢問時，貼上整行指令或 token 都可以，輸入內容不會顯示：

   ```bash
   macstrap run --check --tag cloudflared --dir my-mac mini-01.local
   macstrap run --tag cloudflared --dir my-mac mini-01.local
   macstrap verify --dir my-mac mini-01.local
   ```

`verify` 的「Cloudflare Tunnel」下方應有四項通過，Cloudflare 後台的 Tunnel 也應顯示 **Healthy**。

macstrap 會一併安裝 `dnsmasq`。它是只在 Mac mini 本機回應的小型 DNS 伺服器，`cloudflared` 要靠它找到私有名稱。它會回報目前的 IP，所以 Mac mini 不需要固定 IP。

## 3. 把名稱指向 Tunnel

**操作位置：Cloudflare 後台**

1. 在 Cloudflare 後台前往 **Networking → Tunnels**，打開你的 Tunnel，選 **Routes → Add route → Private hostname**，填入 `mini-01.home.example.com`，並選 **Only this hostname**。
2. 在 Cloudflare 後台前往 **Traffic controls → Traffic settings → Proxy and inspection**，開啟 **Allow Secure Web Gateway to proxy traffic**，勾選 TCP 和 UDP。

## 4. 限制誰能連、能連什麼

**操作位置：Cloudflare 後台**

**先完成這一步，再註冊任何裝置。** 預設情況下，所有已註冊的裝置都能連到 Tunnel 後面的所有服務。

### 誰能連：Access 應用程式

在 Cloudflare 後台前往 **Access controls → Applications → Create new application → Self-hosted and private**：

- 新增私有名稱 `mini-01.home.example.com`，port 填 `22`
- 同一個名稱再新增一筆，port 填 `5900`。每一筆只能填一個 port 或一段範圍
- 政策：**Allow**，Include → Emails → 自己的 email
- 開啟 **Authenticate with Cloudflare One Client**

如果出現 `allow_authenticate_via_warp cannot be set`，先到 Cloudflare 後台的 **Access controls → Access settings** 設定用戶端驗證的有效時間，例如 24 小時。過期後需要重新驗證。

### 能連什麼：兩條防火牆規則

這裡設定的是 Cloudflare 的防火牆，不是 macOS 內建的防火牆。在 Cloudflare 後台前往 **Traffic controls → Firewall policies → Network**，依序建立：

| 順序 | 動作 | 條件 |
|---|---|---|
| 1 | **Allow** | `Self-hosted Access App with Private Address` is `Present`，**And** `Destination Port` in `22`、`5900` |
| 2 | **Block** | `Destination IP` in `172.64.128.0/20`、`2606:4700:0cf1:4000::/64`、`192.168.0.0/16`、`10.0.0.0/8`、`172.16.0.0/12` |

第 1 條不會跳過 Access 政策。少了它，第 2 條會把 SSH 和螢幕共享也一起擋掉。

port 條件和所有網段都要保留。實測時，兩者都設好之後，其他 port 才真的被擋住。

#### 第 2 條的 IP 是什麼

| 網段 | 範圍 | 意義 |
|---|---|---|
| `172.64.128.0/20` | 172.64.128.0–172.64.143.255 | 代號 IP：Cloudflare 用來代表私有名稱（IPv4） |
| `2606:4700:0cf1:4000::/64` | 整段 IPv6 | 代號 IP（IPv6） |
| `192.168.0.0/16` | 192.168.0.0–192.168.255.255 | 私有 IP，家用路由器最常見 |
| `10.0.0.0/8` | 10.0.0.0–10.255.255.255 | 私有 IP，常見於公司網路和部分路由器 |
| `172.16.0.0/12` | 172.16.0.0–172.31.255.255 | 私有 IP，較少見 |

`172.64…` 和 `172.16…` 看起來很像，但私有 IP 只到 `172.31`，`172.64…` 是 Cloudflare 的公開 IP。

從外面連線時，筆電只會看到代號 IP：

```text
筆電查詢 mini-01.home.example.com → Cloudflare 回覆代號 IP，例如 172.64.128.5
筆電連到代號 IP → Cloudflare 知道它代表這個名稱，送進 Tunnel
Mac mini 的 cloudflared 查到真實 IP，例如 192.168.1.100 → 連到 SSH
```

所以就算外面的 Wi-Fi 剛好也用 `192.168.1.x`，也不會和家裡衝突。

- **為什麼也要擋私有 IP：** 實測只擋代號 IP 時，其他 port 仍連得到，加上私有 IP 後才擋住。推測 Cloudflare 比對規則時也會用到真實 IP，但我們沒有在官方文件確認。
- **為什麼三段都列：** 換路由器或搬家後，Mac mini 的 IP 可能落在另一段，這樣就不用改規則。
- **不影響家裡的網路：** 這條規則只管經過 Cloudflare 的流量。照第 5 步設定 Split Tunnels 後，連家裡的印表機或 NAS 都不會經過它。

如果這個組織還連接其他私有網路，第 2 條也會擋掉它們，請先替它們加上 Allow 規則。

## 5. 設定筆電

### 先設定裝置規則

**操作位置：Cloudflare 後台**

在 Cloudflare 後台前往 **Team & Resources → Devices → Device profiles**，編輯預設的 profile：

- **模式：** Traffic and DNS
- **Split Tunnels：** 改成 **Include**，並加入下表的項目。不要在 Exclude 模式下清空清單，那會讓所有流量都經過 Cloudflare

| 類型 | 值 | 用途 |
|---|---|---|
| IP | `172.64.128.0/20` | 私有名稱（IPv4） |
| IP | `2606:4700:0cf1:4000::/64` | 私有名稱（IPv6） |
| Domain | `<team name>.cloudflareaccess.com` | 過期後重新驗證時需要 |
| IP | `104.19.194.29/32`、`104.19.195.29/32` | 同上，網域項目失效時備用 |

這樣一般上網流量不會經過 Cloudflare，但 DNS 查詢仍會。

**只有使用 `.internal` 名稱時：** 在同一個 profile 的 **Local Domain Fallback** 移除 `internal`，否則會查不到名稱。`local` 要保留。

### 在筆電上

**操作位置：筆電**

1. 安裝 [Cloudflare One Client](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/download/)，用 team name 登入，並允許它顯示通知，需要重新驗證時才會知道。
2. 在 `~/.ssh/config` 加入以下內容，讓 SSH 沿用你在家已確認過的主機金鑰：

   ```text
   Host mini-01.home.example.com
     User <帳號>
     HostKeyAlias mini-01.local
   ```

每次在 Cloudflare 後台修改 profile 後，所有裝置上的用戶端都要中斷再重新連線。

公司配發的電腦，請先確認是否允許安裝。其他 VPN 如果只轉送公司的流量，通常可以同時使用，但我們沒有實測。

### 在手機上

**操作位置：手機**

安裝 **Cloudflare One Agent**（不是 1.1.1.1），用同樣的方式登入。SSH 金鑰請在手機上另外產生，不要複製筆電的私鑰。螢幕共享 App 必須支援用 macOS 帳號登入，並非所有 VNC App 都支援。

## 6. 換個網路測試

**操作位置：筆電**

先**在家裡**確認 port 5000 有回應，否則下面最後一項測試沒有意義：

```bash
curl -s -m 8 -i http://mini-01.local:5000/      # AirPlay 接收器通常會回應 403
```

沒有回應的話，這裡和下面都改用 Mac mini 上其他服務的 port。

接著讓筆電連上**手機熱點**，連線 Cloudflare One Client 後執行：

```bash
nslookup mini-01.home.example.com               # 172.64.128.0 到 172.64.143.255
ssh mini-01.home.example.com hostname           # 顯示 Mac mini 的名稱
open vnc://mini-01.home.example.com             # 出現登入畫面
curl -s -m 8 -i http://mini-01.home.example.com:5000/; echo "exit $?"   # 沒有內容，exit 不是 0
```

- [ ] 四項結果都符合
- [ ] 中斷用戶端後，SSH 和螢幕共享都連不上
- [ ] Mac mini 重開機後，不必有人登入桌面也能再次連入。有開 FileVault 時，要先有人解鎖磁碟

**不要用 `nc` 判斷 port 有沒有被擋。** Cloudflare 會先接受連線再套用規則，所以被擋的 port 看起來也像是開著的。

## 開放其他 port

**臨時測試**時，用 SSH 轉接即可。Cloudflare 不用改，只聽 `localhost` 的服務也能用：

```bash
ssh -N -L 3000:localhost:3000 mini-01.home.example.com      # 然後打開 http://localhost:3000
```

**長期使用**時，在 Cloudflare 後台把 port 加到 Access 應用程式，以及第 1 條防火牆規則的 `Destination Port`。該服務必須聽 Mac mini 的網路位址，所以家裡網路上的其他裝置也連得到。

## 疑難排解

| 狀況 | 處理方式 |
|---|---|
| 剛連上就出現 `Connection reset by peer` | 連線是被 Cloudflare 中斷的。先打開筆電或手機上的 Cloudflare One，如果工作階段已過期就重新驗證；這時它可能仍顯示「已連線」 |
| 重新驗證時出現 `Please enable WARP` | Cloudflare 後台的 Split Tunnels 少了 team 網域，見第 5 步。加入後要重新連線用戶端 |
| 工作階段有效卻仍被擋 | 到 Cloudflare 後台的 **Insights → Logs → Network logs** 找 port 22 或 5900。`Block` 會顯示是哪條規則擋的；如果是 `Allow`，改看 Access authentication logs |
| 查不到名稱 | 在家執行 `macstrap verify`。通過的話，檢查 Cloudflare 後台的私有名稱路由，以及用戶端是否已連線；使用 `.internal` 時，也要檢查 Local Domain Fallback |
| Tunnel 斷線 | 在 Mac mini 上查看 `/Library/Logs/com.cloudflare.cloudflared.err.log` |

## 維護

| 工作 | 做法 |
|---|---|
| 更新 `cloudflared` | 在家操作，於 Mac mini 執行 `brew upgrade cloudflared`，再執行 `sudo launchctl kickstart -k system/com.cloudflare.cloudflared`。Tunnel 會中斷一下 |
| token 外洩 | 在 Cloudflare 後台打開該 Tunnel，選 **Rotate token**，並一併中斷現有的連線，再到控制端用下方指令存入新的 token |
| 筆電或手機遺失 | 在 Cloudflare 後台撤銷該裝置與使用者的工作階段，並從 Mac mini 的 `~/.ssh/authorized_keys` 移除它的公鑰 |
| 全部移除 | 在 Mac mini 執行 `sudo "$(command -v cloudflared)" service uninstall`，再到控制端設定 `cloudflared = false`，最後到 Cloudflare 後台刪除 Tunnel |

在控制端更換 token，而且不留在指令歷史裡（zsh）：

```bash
read -rs "T?新的 token: "; echo
MACSTRAP_CLOUDFLARED_TOKEN="$T" macstrap run --tag cloudflared --dir my-mac mini-01.local; unset T
```

不要把 Tunnel token 放進任何 repo。

## 參考資料

- [私有名稱](https://developers.cloudflare.com/cloudflare-one/networks/connectors/cloudflare-tunnel/private-net/cloudflared/connect-private-hostname/)
- [私有應用程式與 Access 政策](https://developers.cloudflare.com/cloudflare-one/access-controls/applications/non-http/self-hosted-private-app/)
- [裝置註冊](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/cloudflare-one-client/deployment/device-enrollment/)
- [Split Tunnels](https://developers.cloudflare.com/cloudflare-one/team-and-resources/devices/warp/configure-warp/route-traffic/split-tunnels/)
