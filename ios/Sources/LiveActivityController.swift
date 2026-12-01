import ActivityKit
import Foundation

/// 鎖定畫面與動態島的即時狀態。
///
/// app 開著時自己更新；app 不在前景時由筆電推播更新（所以要把 Activity 的推播 token 報給筆電）。
/// 沒有等你回答的就立刻結束。iOS 17.2 起還有「遠端開啟」的 token：
/// app 沒開的時候有 session 等你回答，筆電也能把它叫出來。
@MainActor
final class LiveActivityController {
    static let shared = LiveActivityController()
    private var api: API?
    private var observed = Set<String>()
    private var attached = false
    // 收掉重疊活動的那一輪還沒跑完時，後來的 sync 只記下最新內容、不動活動（Codex 審查 #36）
    private var resetting = false
    private var latest: ActivityContent<SessionsActivityAttributes.ContentState>?

    func attach(api: API) {
        self.api = api
        guard !attached else { return }
        attached = true
        for a in Activity<SessionsActivityAttributes>.activities { observe(a) }
        // 筆電遠端開的那一個也要拿到更新用的 token
        Task { for await a in Activity<SessionsActivityAttributes>.activityUpdates { observe(a) } }
        if #available(iOS 17.2, *) {
            Task {
                for await data in Activity<SessionsActivityAttributes>.pushToStartTokenUpdates {
                    try? await self.api?.registerActivity(token: data.hex, kind: "start")
                }
            }
        }
    }

    func sync(_ sessions: [SessionSummary], api: API) {
        self.api = api
        #if DEBUG
        // 模擬器驗收時不要開（會跳權限框蓋住截圖）；SR_ACTIVITY=1 才開來看動態島
        let env = ProcessInfo.processInfo.environment
        if env["SR_URL"] != nil && env["SR_ACTIVITY"] != "1" { return }
        #endif
        guard ActivityAuthorizationInfo().areActivitiesEnabled else { return }
        let state = Summary.state(sessions)
        let active = state.active
        let content = ActivityContent(state: state, staleDate: nil)
        latest = content
        if resetting { return }
        // 只更新還活著的活動，不重用已結束的活動
        let live = Activity<SessionsActivityAttributes>.activities.filter { $0.activityState == .active || $0.activityState == .stale }
        if live.count > 1 {
            // app 自己開的＋筆電遠端開的會疊在一起：以前只更新第一個、筆電也只記最後一個 token，
            // 其他的卡在舊數字（2026-12-02 動態島一直顯示 7、實際 1）。全部收掉，需要的話重開一個，
            // 新的這個的 token 會是筆電最後記住的那一個
            resetting = true
            Task {
                for a in live { await a.end(content, dismissalPolicy: .immediate) }
                self.resetting = false
                // 收的期間數字可能變了：照最新的內容、而且確定沒有活著的才重開
                let alive = Activity<SessionsActivityAttributes>.activities.contains { $0.activityState == .active || $0.activityState == .stale }
                if let c = self.latest, c.state.active, !alive { self.start(c) }
            }
        } else if let a = live.first {
            Task {
                if active {
                    await a.update(content)
                } else {
                    await a.end(content, dismissalPolicy: .immediate)
                }
            }
        } else if active {
            start(content)
        }
    }

    private func start(_ content: ActivityContent<SessionsActivityAttributes.ContentState>) {
        #if DEBUG && targetEnvironment(simulator)
        // 離線、免簽章的無頭驗收沒有 APNs entitlement；只建立本機活動。
        let pushType: PushType? = ProcessInfo.processInfo.environment["SR_ACTIVITY"] == "1" ? nil : .token
        #else
        let pushType: PushType? = .token
        #endif
        if let a = try? Activity.request(attributes: SessionsActivityAttributes(), content: content, pushType: pushType) {
            observe(a)
        }
    }

    private func observe(_ a: Activity<SessionsActivityAttributes>) {
        guard !observed.contains(a.id) else { return }
        observed.insert(a.id)
        Task {
            for await data in a.pushTokenUpdates {
                try? await self.api?.registerActivity(token: data.hex, kind: "update")
            }
        }
    }
}

extension Data {
    var hex: String { map { String(format: "%02x", $0) }.joined() }
}
