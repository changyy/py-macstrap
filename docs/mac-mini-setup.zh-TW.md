# Mac mini 從開箱到可用

[English](mac-mini-setup.md) | 繁體中文

把 Mac mini 設定成 24 小時運作，並從另一台 Mac（以下稱**控制端**）用 SSH 管理。只有第 1、2 步需要螢幕和鍵盤。

範例的主機名稱是 `mini-01`，`<帳號>` 是 Mac mini 上的管理員帳號。需要 macstrap 1.7.0 以上。

## 開始前先決定

| 項目 | 選擇 |
|---|---|
| **Apple 帳號** | 如果會讓程式或 AI 自動執行，可以考慮不登入 iCloud，避免它們接觸到你的檔案、照片和訊息。但沒有「尋找」，遺失時就沒有啟用鎖定保護。無論如何都請保存發票和序號 |
| **FileVault** | 開啟：失竊時資料較安全，但每次重開機都要有人先解鎖，服務才會啟動。關閉：斷電後可自行恢復，但拿到機器的人可能讀得到資料 |
| **外接碟** | 可有可無，適合放專案和建置產出。格式化會清除整顆碟，請先備份需要的資料 |

## 1. 完成 macOS 設定

**操作位置：Mac mini（接著螢幕和鍵盤）**

- [ ] 建立有密碼的**管理員**帳號，macstrap 需要用它執行 `sudo`
- [ ] 盡量接有線網路，長時間運作比 Wi-Fi 穩定
- [ ] 先更新 macOS，再關閉自動安裝更新，避免工作中重開機；之後記得定期手動更新

不需要先安裝 Xcode、Python 或 Homebrew。

## 2. 開啟遠端連線

**操作位置：Mac mini，最後到控制端確認**

在 **Mac mini** 上打開「終端機」執行：

```bash
curl -fsSL https://raw.githubusercontent.com/changyy/py-macstrap/main/bootstrap.sh | bash -s -- --vnc mini-01
```

它會設定主機名稱、關閉休眠、開啟遠端登入（SSH），並引導你開啟螢幕共享。它不會安裝任何東西，也可以[先看內容](../bootstrap.sh)。用不到桌面的話，拿掉 `--vnc`。

螢幕共享請在腳本打開的視窗裡**親手開啟**。用指令開啟只會打開連接埠，登入時會顯示 `Screen Sharing is not permitted`。

要使用外接碟時，到 Mac mini 的 macOS **系統設定 → 一般 → 共享 → 遠端登入 → ⓘ**，開啟**允許遠端使用者取用完整磁碟**，否則透過 SSH 存取外接碟可能會被 macOS 拒絕。

從控制端確認：

```bash
ssh <帳號>@mini-01.local hostname
open vnc://mini-01.local
```

螢幕共享用 macOS 帳號登入。兩項都正常，就可以拔掉螢幕和鍵盤。

## 3. 準備外接碟（選用）

**操作位置：Mac mini**

沒有外接碟就跳過。有的話，先用「磁碟工具程式」格式化成 **APFS**，**這會清除整顆碟**。除非專案需要區分大小寫，否則選一般的 APFS 即可。

接著在 Mac mini 上執行（用終端機，或從控制端 `ssh -t` 連入）：

```bash
diskutil info /Volumes/<磁碟名稱> | grep -E 'Volume UUID|Owners|File System Personality'
sudo diskutil enableOwnership /Volumes/<磁碟名稱>
sudo chown <帳號>:staff /Volumes/<磁碟名稱>
```

- **擁有權**一定要啟用，否則檔案權限在這顆碟上無效。
- **`chown`** 讓你的帳號能寫入磁碟最上層，不會改動裡面的檔案。
- **記下 UUID**，下一步會用到。重新格式化後 UUID 會改變。

## 4. 寫下想要的設定

**操作位置：控制端**

在**控制端**安裝 macstrap，並建立設定檔：

```bash
pipx install --include-deps 'macstrap[remote]'
macstrap init --dir my-mac
```

編輯 `my-mac/settings.toml`。檔案裡已經有 `[roles]`，請直接改那一段的值，不要再加一段同名的。以下範例適合 24 小時運作、接一顆外接碟的 Mac：

```toml
[roles]
homebrew = true
server = true        # 不休眠，斷電恢復後自動開機

[server]
automount = true     # 沒有人登入桌面也掛載外接碟

# 沒有外接碟就刪掉這一段
[volumes.work]
uuid = "XXXXXXXX-XXXX-XXXX-XXXX-XXXXXXXXXXXX"
case_sensitive = false
owners = true
```

沒有開啟 `automount` 時，macOS 要等有人登入桌面才會掛載外接碟，重開機後需要外接碟的服務就會失敗。

要安裝的軟體寫在 `packages-*.txt`，一行一個。繼續之前先確認兩件事：

- **`packages-appstore.txt`** 預設列出 Xcode。請刪掉那一行，或先在 Mac mini 登入 App Store。
- **`shell` role** 預設開啟，會取代 `~/.zshrc`，舊檔備份在同一個目錄。想自己管理這個檔案，就設定 `shell = false`。

密碼和 token 不要寫進這些檔案，請改用 [`macstrap vault`](../README.md#secrets)。

## 5. 套用設定

**操作位置：控制端**

```bash
macstrap ssh-auth mini-01.local --user <帳號>              # 複製 SSH 公鑰，儲存 sudo 密碼
macstrap run --tag server --dir my-mac mini-01.local      # 安裝 Command Line Tools 並套用電源設定
macstrap run --check --dir my-mac mini-01.local           # 預覽其餘變更
macstrap run --dir my-mac mini-01.local                   # 套用
macstrap verify --dir my-mac mini-01.local                # 檢查
```

- 第二個指令就會實際修改 Mac mini。先跑它，是因為完整預覽需要 Python，而 Python 隨 Command Line Tools 安裝。安裝時會有一陣子沒有輸出。
- 預覽時確認 `failed=0`；出現很多 `skipping` 是正常的。
- 設定檔列出的磁碟沒接上，或接錯磁碟時，`run` 會在安裝任何東西之前停止。

`macstrap run` 可以隨時重跑，已完成的項目會略過。

## 6. 測試重開機

**操作位置：控制端**

正式使用前先測一次。存好 Mac mini 上的工作，再執行：

```bash
ssh -t <帳號>@mini-01.local 'sudo shutdown -r now'
```

有開 FileVault 就先解鎖磁碟；沒有的話，**不要登入桌面**。等幾分鐘後，從控制端確認：

```bash
ssh <帳號>@mini-01.local 'uptime; ls /Volumes'             # 看得到外接碟
macstrap verify --dir my-mac mini-01.local                # 全部通過
open vnc://mini-01.local                                  # 出現登入畫面
```

只看 `ls /Volumes` 可能誤判，因為磁碟沒接上時，也可能留有同名的資料夾。`verify` 會比對 UUID。

- [ ] 選用：在 Mac mini 閒置時斷電再復電，確認它會自動開機

## 疑難排解

| 狀況 | 處理方式 |
|---|---|
| 找不到 `mini-01.local` | 確認兩台 Mac 在同一個網路，或改用 IP；`ssh-auth` 也要用同一個 IP 登記 |
| 重灌後 SSH 拒絕連線 | 主機金鑰已改變。確定是自己重灌的，再執行 `ssh-keygen -R mini-01.local` |
| SSH 正常，螢幕共享卻停在「Connecting…」 | 執行 `ssh -N -L 5901:localhost:5900 <帳號>@mini-01.local` 並保持開啟，再打開 `vnc://localhost:5901`。這樣能連，代表問題在兩台 Mac 之間的網路 |
| 顯示 `Screen Sharing is not permitted` | 在 Mac mini 上親手把螢幕共享關掉再打開 |
| 磁碟檢查失敗 | 依訊息處理：磁碟沒接上、UUID 不同，或沒有啟用擁有權 |
| 重開機後外接碟不見 | 確認 `automount = true`，執行 `macstrap run --tag server`，再重開機一次 |
| 改過 sudo 密碼 | `macstrap ssh-auth mini-01.local --user <帳號> --skip-key-copy --update` |

## 下一步

- [用 Cloudflare 從外面連回 Mac mini](cloudflare-remote-access.zh-TW.md)
- [所有設定與指令（英文）](../README.md)
