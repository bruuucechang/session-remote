# session-remote

用 iPhone 查看和操作 Mac 上 iTerm2 裡的 Claude Code 工作階段。

## 最近更新
<!-- readme:recent 自動產生，不要手改 -->
- [2026-12-25](docs/worklog/2026-12-25.md)：docs(readme): 更新最近更新；docs(readme): 重寫說明與架構
- [2026-12-24](docs/worklog/2026-12-24.md)：修正送字時因分頁狀態變動導致字送錯格的問題，改用 session id 參照定位，並新增錯誤回報機制區分「確定沒送」與「不確定」；完成「核對後才送」功能：回覆時指定「哪個 Claude 對話的哪個問題」，分頁、程序、對話紀錄、畫面都對得上才按，最後一次核對和按鍵在同一次腳本裡完成
- [2026-12-23](docs/worklog/2026-12-23.md)：docs(readme): 更新最近更新
- [2026-12-22](docs/worklog/2026-12-22.md)：docs(readme): 更新最近更新
- [2026-12-21](docs/worklog/2026-12-21.md)：docs(readme): 更新最近更新
- [2026-12-20](docs/worklog/2026-12-20.md)：docs(readme): 更新最近更新
- [2026-12-19](docs/worklog/2026-12-19.md)：docs(readme): 更新最近更新
<!-- /readme:recent -->

## 這是什麼
<!-- readme:about 2026-12-25 -->
session-remote 是一個讓你用 iPhone 查看並操作 Mac 上 iTerm2 內 Claude Code 工作階段的專案。它適合那些離開電腦時，仍希望掌握工作進度的人。專案將兩個帳號的工作階段整合在同一份列表中，讓你能夠閱讀對話、回答選項題與權限提示、輸入文字、中斷工作，或是開啟新的工作階段。

App 不僅能顯示背景工作、額度與 context 使用比例，還提供了小工具、鎖定畫面與動態島支援。設定推播後，當等待回答時會收到通知，完工通知也可自行開啟。若尚未配對，你可以先用展示模式體驗介面。此外，專案支援辨識其他電腦上的工作階段，允許查看對話及在原機繼續工作。

Mac 服務與手機 App 已上線，主要操作流程已在 iPhone 上驗證；TestFlight 公開發布仍在準備中。Mac 需要保持喚醒並開啟 Tailscale。送出文字時若分頁剛好關閉或換了順序，系統會重新找到原本那一格再送；若找不到則回報沒送出，確保不會送錯分頁。

截至 2026 年 12 月 24 日，修正了送字時因分頁狀態變動導致送錯格的問題，改用 session id 參照定位，並新增錯誤回報機制區分「確定沒送」與「不確定」。同時完成了「核對後才送」功能，回覆時指定「哪個 Claude 對話的哪個問題」，確認分頁、程序、對話紀錄、畫面都對得上才按，最後一次核對和按鍵在同一次腳本裡完成。
<!-- /readme:about -->

## 架構
<!-- readme:arch 2026-12-25 -->
iPhone 上的 SwiftUI app 負責顯示工作階段、對話和操作畫面，透過 API 向 Mac 服務取得資料或送出操作。小工具使用共用的連線設定，自行向服務取得列表；展示模式使用 app 內建的假資料。

Mac 上的 FastAPI 服務接收手機請求，再交給服務層整理工作階段、處理操作與通知。資料存取程式負責讀取對話紀錄、查詢程序，以及透過 AppleScript 操作 iTerm2。Claude Code 的 hook 會把工作階段事件回報給服務。

手機透過 Tailscale 連線並使用通行碼。其他電腦上的工作階段透過 SSH 連接，對話留在原機；設定推播後，通知與即時狀態更新會經 Apple 推播服務送出。專案沒有資料庫或網頁前端，持久化資料以 JSON 檔案儲存。

```mermaid
flowchart TD
    App["iPhone app"] -->|API 請求與通行碼| Server["Mac 上的 FastAPI 服務"]
    Server -->|工作階段資料與事件串流| App
    Widget["iPhone 小工具"] -->|列表請求與通行碼| Server
    Server -->|工作階段清單| Widget
    Claude["iTerm2 裡的 Claude Code"] -->|工作階段事件| Hook["hooks/report.mjs"]
    Hook -->|HTTP POST /hook 事件| Server
    Server -->|AppleScript 文字與按鍵| Claude
    Claude -->|分頁資訊與終端機畫面| Server
    Files["本機對話、額度與 context 檔案"] -->|JSONL 對話與 JSON 狀態| Server
    Server -->|工作階段與裝置資料| State["Mac 上的 JSON 狀態檔"]
    State -->|已儲存的狀態與裝置資料| Server
    Server -->|SSH 對話讀取與照片上傳| Remote["其他電腦"]
    Remote -->|SSH 對話紀錄與反向通道事件| Server
    Server -->|通知與即時狀態更新| APNs["Apple 推播服務"]
    APNs -->|通知與即時狀態更新| App
```

### 手機介面

```mermaid
flowchart TD
    Entry["ios/Sources/SessionRemoteApp.swift"] -->|建立 app 狀態| Store["ios/Sources/Store.swift"]
    List["ios/Sources/SessionListView.swift"] -->|讀取列表狀態| Store
    Store -->|列表請求與事件串流| API["ios/Sources/API.swift"]
    Store -->|儲存連線設定| Shared["ios/Shared/SharedConfig.swift"]
    Widget["ios/Widgets/SessionWidgets.swift"] -->|讀取共用連線設定| Shared
    Widget -->|工作階段清單請求| API
    API -->|展示模式請求| Demo["ios/Sources/DemoBackend.swift"]
```

### Mac 後端

```mermaid
flowchart TD
    Main["backend/app/main.py"] -->|掛載手機 API| API["backend/app/routers/api.py"]
    Main -->|掛載事件回報入口| Hook["backend/app/routers/hook.py"]
    Hook -->|工作階段事件| Sessions["backend/app/services/sessions.py"]
    API -->|列表與對話查詢| Sessions
    API -->|回覆與操作請求| Actions["backend/app/services/actions.py"]
    Sessions -->|查詢分頁與畫面| Terminal["backend/app/repositories/iterm.py"]
    Actions -->|送字與控制分頁| Terminal
    Sessions -->|讀取對話紀錄| Transcripts["backend/app/repositories/transcripts.py"]
    Sessions -->|查詢 Claude 與背景程序| Procs["backend/app/repositories/procs.py"]
    Sessions -->|狀態變更通知| Notify["backend/app/services/notify.py"]
    Notify -->|推播內容| APNs["backend/app/repositories/apns.py"]
    Transcripts -->|遠端對話讀取| Hosts["backend/app/repositories/hosts.py"]
    Actions -->|遠端操作| Hosts
```

| 資料夾 | 放什麼 |
|---|---|
| `backend/app` | 後端入口、設定、路由、服務與資料存取程式 |
| `backend/tests` | 後端測試、終端機畫面範例與介面測試資料 |
| `docs` | 規格、筆記與舊版說明 |
| `docs/worklog` | 按日期記錄的工作日誌 |
| `hooks` | Claude Code 狀態回報與遠端啟動程式 |
| `ios/Sources` | iPhone app 畫面、狀態與 API 程式 |
| `ios/Shared` | app 與小工具共用的設定和畫面 |
| `ios/Widgets` | 小工具與即時狀態 |
| `ios/Resources` | 本地化文字與 app 圖示等資源 |
| `ios/UITests` | iPhone app 介面測試 |
| `launchd` | Mac 常駐服務設定 |
| `tools` | 安裝、配對、測試與其他工具 |
<!-- /readme:arch -->

## 自己裝來用（不用 Apple 開發者帳號）

需要：一台 Mac，裝好 [iTerm2](https://iterm2.com)、[Tailscale](https://tailscale.com)、node、Python 3.10 以上，
在 iTerm2 裡跑 Claude Code；iPhone 也裝 Tailscale、登入同一個帳號。

1. iPhone 從 TestFlight 公開連結裝 Sessions（連結上線後補在這裡）。
2. Mac 上：

   ```bash
   git clone https://github.com/bruuucechang/session-remote.git
   cd session-remote
   tools/install.sh --dry-run   # 先看會做什麼
   tools/install.sh             # 實際安裝，最後印出配對 QR code
   ```

   它會建 Python 環境、產通行碼寫進 `.env`、把 hook 加進 `~/.claude/settings.json`（先備份）、
   裝成開機自動啟動的服務（log 在 `~/Library/Logs/session-remote.log`）。重跑安全。
3. 用 iPhone 相機掃 QR code。已經開著的 Claude Code 要重開才會被看到；第一次從手機操作時 Mac 會問要不要讓它控制 iTerm，按允許。

限制：沒有推播（等你回答、做完的通知、鎖定畫面與動態島要作者的推播金鑰）；只認 iTerm2 裡的 Claude Code；
預設只認 `~/.claude` 一個設定目錄；Mac 要保持喚醒。

## 怎麼跑
<!-- readme:run 2026-12-25 -->
以下指令用於安裝、啟動服務與執行測試，請在專案根目錄或指定路徑下執行：

```bash
# 預覽安裝流程
tools/install.sh --dry-run

# 執行安裝並產生配對 QR code
tools/install.sh

# 安裝並啟動 Mac 常駐服務
tools/install-agent.sh

# 編譯並安裝 iPhone app
tools/install-ios.sh

# 顯示配對 QR code
backend/.venv/bin/python tools/pair.py

# 停止常駐服務並直接執行後端
launchctl bootout gui/$(id -u)/com.bruce.session-remote
./run.sh

# 執行後端單元測試
cd backend && .venv/bin/pytest

# 執行介面測試（預設使用已解鎖的 iPhone）
tools/uitest.sh

# 使用模擬器進行介面測試
tools/uitest.sh --sim

# 查看服務狀態
curl -s localhost:5391/health
```
<!-- /readme:run -->

## 工作日誌
每天做了什麼在 [`docs/worklog/`](docs/worklog/)，一天一份，檔名就是日期。
舊版 README：[`docs/README-舊版.md`](docs/README-舊版.md)

<!-- 標記外面的內容不會被自動覆寫 -->
