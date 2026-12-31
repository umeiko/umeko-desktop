.pragma library

// Only bundled artwork can be loaded, even for names supplied by an extension.
const artwork = {
    read: "tool-read",
    write: "tool-write",
    edit: "tool-edit",
    apply_patch: "tool-patch",
    symbol_outline: "tool-code",
    find_references: "tool-search",
    update_plan: "tool-badge-list",
    grep: "tool-grep",
    find: "tool-find",
    ls: "sidebar-folder",
    bash: "file-shell",
    powershell: "tool-powershell",
    codemode: "tool-code",
    tool_search: "tool-search",
    // Older transcripts retain the original Pi command names.
    pi: "tool-pi",
    pi_commands: "tool-pi",
    run_pi_command: "tool-pi",
    remote_files: "tool-remote-files",
    local_files: "folder",
    local_command: "file-shell",
    remote_network: "settings-provider",
    remote_command: "tool-remote-command",
    background_job: "tool-job",
    background_job_end: "tool-done",
    scheduled_task: "widget-alarm",
    computer_use: "tool-computer-use",
    browser_use: "widget-browser",
    umeko_desktop: "tool-desktop",
    super_agent: "tool-agent",
    subagent: "tool-subagent",
    batch_plan: "tool-subagent",
    steer_subagent: "tool-steer",
    get_subagent_result: "tool-result",
    spec_main_chat: "widget-chat",
    submit_to_chatbox: "tool-send",
    submit_to_chatgroup: "sidebar-group",
    reply_to_groupchat: "tool-reply",
    send_to_user: "tool-tell",
    reminder: "tool-bell",
    image_gen: "settings-image",
    voice_gen: "settings-speech",
    video_gen: "settings-video",
    audio_recognition: "settings-transcription",
    analyze_image: "settings-vision",
    analyze_video: "settings-video",
    analyze_audio: "settings-transcription",
    fast_decision: "settings-model-group",
    study_images: "tool-gallery",
    ocr_image: "tool-ocr",
    read_pdf_text: "file-pdf",
    ocr_pdf: "tool-pdf-scan",
    web_search: "tool-web-search",
    web_fetch: "settings-network",
    web_tools_config: "tool-web-config",
    web_download_pdf: "tool-pdf-download",
    study_install_skill: "widget-market",
    mcp__study_frontend_slides__validate_slide_html: "tool-slide-check",
    mcp__study_frontend_slides__extract_pptx_offline: "file-presentation",
    list_mcp_resources: "tool-resources",
    list_mcp_resource_templates: "widget-manager",
    read_mcp_resource: "settings-local"
}

function icon(name, origin) {
    // The catalog has provenance. Transcripts may only have a qualified name.
    const fromMcp = origin === "builtin:mcp" || origin.startsWith("mcp:")
    const qualified = /^mcp(?:__|[.:]|$)/i.test(name)
    if (fromMcp && !qualified && !name.includes("_mcp_")) return "tool-mcp"
    if (Object.prototype.hasOwnProperty.call(artwork, name)) return artwork[name]
    return fromMcp || qualified ? "tool-mcp" : "tool-extension"
}

function badge(action) {
    if (!["create", "list", "chat", "reply", "delete", "requests", "set_model"].includes(action)) return ""
    return "tool-badge-" + action.replace("_", "-")
}
