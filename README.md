# session-remote

用 iPhone 查看和操作 Mac 上 iTerm2 裡的 Claude Code 工作階段。

## 最近更新
<!-- readme:recent 自動產生，不要手改 -->
- [2026-12-06](docs/worklog/2026-12-06.md)：docs(readme): 更新最近更新；docs(readme): 重寫說明與架構
- [2026-12-05](docs/worklog/2026-12-05.md)：支援在列表中辨識開在其他電腦上的工作階段，並顯示所屬機器；可以指定機器開啟工作階段，繼續先前的對話時也會回到原本的機器
- [2026-12-04](docs/worklog/2026-12-04.md)：docs(readme): 更新最近更新；feat: 開新 session 可帶 resume（接回收掉的 Claude session）
- [2026-12-03](docs/worklog/2026-12-03.md)：docs(readme): 更新最近更新；docs(readme): 重寫說明與架構
- [2026-12-02](docs/worklog/2026-12-02.md)：修正背景對話的狀態辨識，讓手機上的等待數量更準確，回覆後也能及時更新；減少載入對話列表的等待時間，不再逐一讀取分頁畫面猜測狀態
- [2026-12-01](docs/worklog/2026-12-01.md)：docs(readme): 更新最近更新
- [2026-11-30](docs/worklog/2026-11-30.md)：修復手機上的工作階段列表，使用 MyTerm 時也能正常看到終端機分頁；修正列出分頁時可能意外開啟未使用終端機的問題
<!-- /readme:recent -->

## 這是什麼
<!-- readme:about 2026-12-06 -->
用 iPhone 查看並操作 Mac 上的 Claude Code 工作階段。

session-remote 適合離開電腦時仍想掌握工作進度的人。它把兩個帳號的工作階段放在同一份列表中，讓你閱讀對話、回答選項題和權限提示、輸入文字、中斷工作，或開啟新的工作階段。

App 可以顯示背景工作、額度和 context 使用比例，也提供小工具、鎖定畫面與動態島。設定推播後，等待回答時可收到通知；完工通知可以自行開啟。還沒配對時，可以先用展示模式體驗介面。

Mac 服務與手機 app 已上線，主要操作流程已在 iPhone 上驗證；TestFlight 公開發布仍在準備中。也支援辨識其他電腦上的工作階段、查看對話及在原機繼續工作。Mac 需要保持喚醒並開啟 Tailscale。目前有一項待查疑慮：送出文字時，若其他分頁剛好關閉，文字可能送到錯誤分頁。
<!-- /readme:about -->

## 架構
<!-- readme:arch 2026-12-06 -->
iPhone 上的 SwiftUI app 負責顯示工作階段、對話和操作畫面，透過 API 向 Mac 服務取得資料或送出操作。小工具使用共用的連線設定自行取得列表；展示模式則使用 app 內建的假資料。

Mac 上的 FastAPI 服務接收手機請求，交由服務層整理工作階段狀態、處理操作與通知，再透過資料存取程式查詢程序、讀取檔案或控制終端機。Claude Code 的 hook 回報工作階段事件，對話內容直接讀取既有紀錄。

手機透過 Tailscale 連線並使用通行碼；狀態改變時，服務透過事件串流通知手機更新。設定推播後，通知與即時狀態更新經 Apple 推播服務送出。其他電腦上的工作階段透過 SSH 連接，對話留在原機。專案沒有資料庫或網頁前端，持久化資料以 JSON 檔案儲存。

```mermaid
flowchart TD
    App["iPhone app"] -->|API 請求與通行碼| Server["Mac 上的 FastAPI 服務"]
    Server -->|工作階段資料與事件串流| App
    Widget["iPhone 小工具"] -->|API 請求與通行碼| Server
    Server -->|工作階段清單| Widget
    Claude["終端機裡的 Claude Code"] -->|工作階段事件| Hook["hooks/report.mjs"]
    Hook -->|HTTP POST /hook 事件| Server
    Server -->|AppleScript 文字與按鍵| Claude
    Claude -->|分頁資訊與終端機畫面| Server
    Files["本機對話、額度與 context 檔案"] -->|JSONL 對話與 JSON 狀態| Server
    Server -->|工作階段與裝置資料| State["Mac 上的 JSON 狀態檔"]
    State -->|已儲存的狀態與裝置資料| Server
    Server -->|SSH 對話讀取與照片上傳| Remote["其他電腦上的 Claude Code"]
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
    Store -->|網址與通行碼| Shared["ios/Shared/SharedConfig.swift"]
    Store -->|工作階段狀態| Live["ios/Sources/LiveActivityController.swift"]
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
    API -->|事件串流版本| Events["backend/app/services/events.py"]
    Sessions -->|狀態變更| Events
    Sessions -->|查詢分頁與畫面| Terminal["backend/app/repositories/iterm.py"]
    Actions -->|送字與控制分頁| Terminal
    Sessions -->|讀取對話紀錄| Transcripts["backend/app/repositories/transcripts.py"]
    Sessions -->|查詢 Claude 與背景程序| Procs["backend/app/repositories/procs.py"]
    Sessions -->|狀態變更通知| Notify["backend/app/services/notify.py"]
    Notify -->|推播內容| APNs["backend/app/repositories/apns.py"]
    Transcripts -->|遠端對話讀取| Hosts["backend/app/repositories/hosts.py"]
    Actions -->|遠端照片上傳| Hosts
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
<!-- readme:run 2026-12-06 -->
需要一台安裝 iTerm2、Tailscale、Node.js 和 Python 3.10 以上版本的 Mac，並在 iTerm2 中執行 Claude Code。iPhone 也需要安裝 Tailscale，並登入同一個帳號。

公開安裝流程可先預覽變更，再安裝後端、設定常駐服務並產生配對 QR code：

```bash
git clone https://github.com/bruuucechang/session-remote.git
cd session-remote
tools/install.sh --dry-run
tools/install.sh
```

安裝後用 iPhone 相機掃描 QR code。已開啟的 Claude Code 必須重新啟動才會被看到；首次從手機操作時，請允許 macOS 控制 iTerm2。TestFlight 公開連結尚未上線；推播功能需要另行設定推播金鑰。

開發環境可在專案根目錄執行：

```bash
# 安裝並啟動 Mac 常駐服務
tools/install-agent.sh

# 編譯並安裝 iPhone app
tools/install-ios.sh

# 顯示配對 QR code
backend/.venv/bin/python tools/pair.py
```

若要直接執行後端，先停止常駐服務：

```bash
launchctl bootout gui/$(id -u)/com.bruce.session-remote
./run.sh
```

後端單元測試：

```bash
cd backend && .venv/bin/pytest
```

以下指令在專案根目錄執行：

```bash
# 介面測試，預設使用已解鎖的 iPhone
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
