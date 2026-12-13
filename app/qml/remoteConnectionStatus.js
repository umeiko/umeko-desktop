.pragma library

// Status line of the remote tab in the working-directory picker. A first
// connection uploads and starts the remote executor, which is a different wait
// from reconnecting after a lost link; a failure shows its own text.
// Keys are the Chinese source strings that I18n.t translates.
function describe(row, ensuring) {
    if (ensuring) return { busy: true, error: false, text: "正在连接服务器…", detail: "" }
    const state = row ? row.state : ""
    if (state === "connecting") return { busy: true, error: false, text: "正在连接并准备远程组件…", detail: "" }
    if (state === "reconnecting") return { busy: true, error: false, text: "正在重新连接", detail: "" }
    if (state === "error") return { busy: false, error: true, text: "连接失败", detail: (row && (row.message || row.sshError)) || "" }
    return { busy: false, error: false, text: "", detail: "" }
}
