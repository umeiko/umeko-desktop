#!/usr/bin/env bash
# Run the Linux UI smoke list with one private desktop environment per script.
set -euo pipefail

if [[ ${1:-} == --run-one ]]; then
  log_dir=$2
  script=$3
  name=${script##*/}
  log="$log_dir/$name.log"
  started=$SECONDS
  status=0
  (
    profile=$(mktemp -d "${RUNNER_TEMP:-/tmp}/umeko-ui.XXXXXX")
    trap 'rm -rf -- "$profile"' EXIT
    export XDG_DATA_HOME="$profile/data" XDG_CONFIG_HOME="$profile/config"
    export XDG_CACHE_HOME="$profile/cache" XDG_RUNTIME_DIR="$profile/run"
    export UMEKO_DATA_DIR="$profile/profile"
    export PI_CODING_AGENT_DIR="$profile/agent"
    mkdir -p "$XDG_DATA_HOME" "$XDG_CONFIG_HOME" "$XDG_CACHE_HOME" "$XDG_RUNTIME_DIR" "$UMEKO_DATA_DIR"
    chmod 700 "$XDG_RUNTIME_DIR"
    dbus-run-session -- bash -ec '
      start_keyring() {
        local output line
        output=$(printf "ci-ephemeral-password" | gnome-keyring-daemon --replace --daemonize --unlock --components=secrets 2>/dev/null || true)
        while IFS= read -r line; do
          if [[ $line =~ ^[A-Za-z_][A-Za-z0-9_]*= ]]; then
            export "$line"
          fi
        done <<< "$output"
      }
      probe_keyring() {
        .venv/bin/python - <<'\''PY'\''
import time
try:
    import secretstorage
except Exception:
    raise SystemExit(0)
deadline = time.monotonic() + 5.0
last_error = None
while time.monotonic() < deadline:
    try:
        conn = secretstorage.dbus_init()
        try:
            col = secretstorage.get_default_collection(conn)
            if col.is_locked():
                col.unlock()
            if not col.is_locked():
                item = col.create_item("ci-probe", {"service": "umeko-ci-probe"}, b"ok", replace=True)
                item.delete()
                raise SystemExit(0)
        finally:
            conn.close()
    except Exception as exc:
        last_error = exc
    time.sleep(0.05)
raise SystemExit(f"gnome-keyring readiness check failed: {last_error}")
PY
      }
      start_keyring
      if [[ "${DBUS_SESSION_BUS_ADDRESS:-}" != fixture:* && -x .venv/bin/python ]]; then
        if ! probe_keyring; then
          start_keyring
          probe_keyring
        fi
      fi
      .venv/bin/python -X faulthandler "$1"
    ' _ "$script"
  ) >"$log" 2>&1 || status=$?
  elapsed=$((SECONDS - started))
  printf '%s\t%s\t%s\n' "$script" "$elapsed" "$status" >"$log_dir/$name.result"
  # One output lock keeps completed-script groups readable while xargs schedules.
  {
    flock 9
    echo "::group::UI smoke: $script (exit=$status, ${elapsed}s)"
    if (( status == 0 )); then tail -n 10 "$log"; else cat "$log"; fi
    echo '::endgroup::'
    if (( status != 0 )); then echo "::error file=$script::UI smoke failed: $script (exit $status)"; fi
  } 9>"$log_dir/.output.lock"
  # Do not return 255: xargs must finish the remaining scripts after a failure.
  if (( status != 0 )); then exit 1; fi
  exit 0
fi

list_only=false
jobs=${CI_UI_SMOKE_JOBS:-}
shard_spec=${CI_UI_SMOKE_SHARD:-}
while (( $# > 0 )); do
  case "$1" in
    --list) list_only=true; shift ;;
    --jobs)
      if (( $# < 2 )); then echo 'Usage: bash scripts/ci-ui-smokes.bash [--list] [--jobs N] [--shard K/N]' >&2; exit 2; fi
      jobs=$2
      shift 2
      ;;
    --shard)
      if (( $# < 2 )); then echo 'Usage: bash scripts/ci-ui-smokes.bash [--list] [--jobs N] [--shard K/N]' >&2; exit 2; fi
      shard_spec=$2
      shift 2
      ;;
    *)
      echo 'Usage: bash scripts/ci-ui-smokes.bash [--list] [--jobs N] [--shard K/N]' >&2
      exit 2
      ;;
  esac
done
if [[ -z $jobs ]]; then
  jobs=$(nproc 2>/dev/null || getconf _NPROCESSORS_ONLN 2>/dev/null || echo 1)
fi
if [[ ! $jobs =~ ^[1-9][0-9]*$ ]]; then
  echo 'Usage: bash scripts/ci-ui-smokes.bash [--list] [--jobs N] [--shard K/N]' >&2
  exit 2
fi
shard_index=1
shard_total=1
if [[ -n $shard_spec ]]; then
  if [[ ! $shard_spec =~ ^([1-9][0-9]*)/([1-9][0-9]*)$ ]]; then
    echo "Invalid --shard specification: $shard_spec (expected K/N)" >&2
    exit 2
  fi
  shard_index=${BASH_REMATCH[1]}
  shard_total=${BASH_REMATCH[2]}
  if (( shard_index > shard_total )); then
    echo "Invalid --shard specification: $shard_spec (index > total)" >&2
    exit 2
  fi
fi

# Interleave four balanced queues, starting a long smoke on each shard.
# Two workers per shard, replayed against desktop run 52413862553.
smokes=(
  tests/composer_attachments_ui_smoke.py
  tests/cowork_creation_ui_smoke.py
  tests/cowork_sidebar_ui_smoke.py
  tests/scheduled_tasks_ui_smoke.py
  tests/desktop_pet_task_ui_smoke.py
  tests/desktop_plugins_ui_smoke.py
  tests/sidebar_project_workspace_ui_smoke.py
  tests/im_bot_ui_smoke.py
  tests/pet_catalog_ui_smoke.py
  tests/theme_marketplace_ui_smoke.py
  tests/desktop_pet_ui_smoke.py
  tests/pi_capabilities_ui_smoke.py
  tests/git_install_ui_smoke.py
  tests/cowork_builder_ui_smoke.py
  tests/global_agents_ui_smoke.py
  tests/multimodal_ui_smoke.py
  tests/steering_status_ui_smoke.py
  tests/large_chat_ui_smoke.py
  tests/cowork_widgets_ui_smoke.py
  tests/local_subagent_admission_ui_smoke.py
  tests/batch_ui_smoke.py
  tests/thinking_stream_ui_smoke.py
  tests/image_providers_ui_smoke.py
  tests/subagent_collection_ui_smoke.py
  tests/side_chat_ui_smoke.py
  tests/pi_management_ui_smoke.py
  tests/appearance_ui_smoke.py
  tests/viewport_cache_ui_smoke.py
  tests/recent_session_panes_ui_smoke.py
  tests/workspace_group_chat_ui_smoke.py
  tests/session_requests_ui_smoke.py
  tests/workspace_group_selection_ui_smoke.py
  tests/subagent_pane_ui_smoke.py
  tests/skill_manager_host_ui_smoke.py
  tests/sidebar_animation_ui_smoke.py
  tests/scroll_oscillation_ui_smoke.py
  tests/characters_ui_smoke.py
  tests/provider_welcome_ui_smoke.py
  tests/local_project_creation_ui_smoke.py
  tests/voice_input_ui_smoke.py
  tests/extension_details_ui_smoke.py
  tests/provider_popup_ui_smoke.py
  tests/model_reasoning_ui_smoke.py
  tests/codearts_plugin_ui_smoke.py
  tests/sidebar_project_reorder_ui_smoke.py
  tests/video_ui_smoke.py
  tests/global_group_chat_ui_smoke.py
  tests/sidebar_scrollbar_ui_smoke.py
  tests/scroll_paging_ui_smoke.py
  tests/reasoning_detection_ui_smoke.py
  tests/change_review_ui_smoke.py
  tests/preview_resize_ui_smoke.py
  tests/desktop_settings_ui_smoke.py
  tests/hooks_settings_ui_smoke.py
  tests/chat_loading_ui_smoke.py
  tests/global_agent_self_ui_smoke.py
  tests/subagent_reaction_ui_smoke.py
  tests/question_navigator_ui_smoke.py
  tests/grouped_loading_ui_smoke.py
  tests/auxiliary_vision_ui_smoke.py
  tests/chat_font_shortcuts_ui_smoke.py
  tests/motion_ui_smoke.py
  tests/api_proxy_layout_ui_smoke.py
  tests/recent_history_ui_smoke.py
  tests/sidebar_menu_position_ui_smoke.py
  tests/model_popup_ui_smoke.py
  scripts/smoke-plugin-sessions.py
  tests/large_markdown_ui_smoke.py
  tests/history_window_ui_smoke.py
  tests/selection_attachment_ui_smoke.py
  tests/request_details_ui_smoke.py
  tests/session_workspace_ui_smoke.py
  tests/subagent_queue_ui_smoke.py
  tests/sidebar_highlight_ui_smoke.py
  tests/sidebar_elapsed_status_ui_smoke.py
  tests/clipboard_paste_ui_smoke.py
  tests/browser_menus_ui_smoke.py
  tests/desktop_pet_drag_ui_smoke.py
  tests/provider_error_ui_smoke.py
  tests/task_state_ui_smoke.py
  tests/composer_shortcut_hint_ui_smoke.py
  tests/conversation_search_ui_smoke.py
  tests/pi_manager_initial_tools_ui_smoke.py
  tests/slash_commands_ui_smoke.py
  tests/skill_manager_ui_smoke.py
  tests/group_chat_polling_ui_smoke.py
  tests/activity_fold_ui_smoke.py
  tests/mermaid_ui_smoke.py
  tests/login_startup_ui_smoke.py
  tests/login_startup_launch_smoke.py
  tests/input_method_ui_smoke.py
  tests/update_notes_ui_smoke.py
  tests/subagent_report_status_ui_smoke.py
  tests/third_party_update_ui_smoke.py
  tests/provider_login_cancel_ui_smoke.py
  tests/pid_thread_ui_smoke.py
  tests/reasoning_auto_ui_smoke.py
  tests/remote_chatbox_preview_ui_smoke.py
  tests/conversation_titles_ui_smoke.py
  tests/auto_title_rename_ui_smoke.py
  tests/composer_running_ui_smoke.py
  tests/quotemem_settings_ui_smoke.py
  tests/local_capabilities_ui_smoke.py
  tests/irodori_tts_ui_smoke.py
  tests/database_ui_offscreen.py
  tests/database_materials_offscreen.py
  tests/database_chips_offscreen.py
  tests/chatbox_video_ui_smoke.py
  tests/scroll_restore_ui_smoke.py
  tests/briefing_playback_ui_smoke.py
)

# Preserve the existing Linux CI scope. These legacy scripts were outside
# the timed suite (including Windows-only checks). Remove an entry to opt it
# in. New *_ui_smoke.py files are included by default, in bytewise order.
excluded=(
  tests/about_native_fallback_ui_smoke.py
  tests/about_ui_smoke.py
  tests/api_proxy_ui_smoke.py
  tests/async_compaction_ui_smoke.py
  tests/attachment_ui_smoke.py
  tests/auto_update_ui_smoke.py
  tests/background_job_details_ui_smoke.py
  tests/browser_control_ui_smoke.py
  tests/browser_dom_ui_smoke.py
  tests/chat_drop_ui_smoke.py
  tests/chat_width_hover_ui_smoke.py
  tests/chat_width_ui_smoke.py
  tests/chatbox_audio_ui_smoke.py
  tests/chatbox_ui_smoke.py
  tests/common_providers_ui_smoke.py
  tests/context_diagnosis_ui_smoke.py
  tests/cowork_mode_switch_ui_smoke.py
  tests/cowork_quick_launch_ui_smoke.py
  tests/document_modes_ui_smoke.py
  tests/document_preview_ui_smoke.py
  tests/external_pet_qml_ui_smoke.py
  tests/image_preview_decode_ui_smoke.py
  tests/installer_ui_smoke.py
  tests/markdown_table_ui_smoke.py
  tests/mcp_add_ui_smoke.py
  tests/message_actions_ui_smoke.py
  tests/network_retry_ui_smoke.py
  tests/notifications_ui_smoke.py
  tests/output_limit_ui_smoke.py
  tests/page_controls_ui_smoke.py
  tests/preferences_ui_smoke.py
  tests/provider_plugins_ui_smoke.py
  tests/question_navigation_ui_smoke.py
  tests/reasoning_effect_ui_smoke.py
  tests/remote_project_toast_ui_smoke.py
  tests/reply_file_ui_smoke.py
  tests/request_headers_ui_smoke.py
  tests/selection_click_ui_smoke.py
  tests/settings_interaction_ui_smoke.py
  tests/settings_loading_ui_smoke.py
  tests/sidebar_ui_smoke.py
  tests/streaming_ui_smoke.py
  tests/study_buddy_ui_smoke.py
  tests/system_character_ui_smoke.py
  tests/task_records_ui_smoke.py
  tests/theme_ui_smoke.py
  tests/tool_catalog_ui_smoke.py
  tests/tooltip_click_ui_smoke.py
  tests/tray_ui_smoke.py
  tests/umeko_control_ui_smoke.py
  tests/webview_ui_smoke.py
  tests/white_theme_ui_smoke.py
  tests/window_resize_ui_smoke.py
  tests/windows_webview_ui_smoke.py
  tests/workbench_ui_smoke.py
)
declare -A known=()
for script in "${smokes[@]}" "${excluded[@]}"; do
  known["$script"]=1
done
discover_smokes() {
  local LC_ALL=C script
  for script in tests/*_ui_smoke.py; do
    if [[ -f "$script" && ! ${known["$script"]+present} ]]; then
      smokes+=("$script")
    fi
  done
}
discover_smokes

selected=()
for i in "${!smokes[@]}"; do
  if (( (i % shard_total) + 1 == shard_index )); then
    selected+=("${smokes[$i]}")
  fi
done

if $list_only; then
  if (( ${#selected[@]} )); then printf '%s\n' "${selected[@]}"; fi
  exit 0
fi

mkdir -p build
log_dir=$(mktemp -d "$PWD/build/ui-smokes.XXXXXX")
started=$SECONDS
if (( shard_total > 1 )); then
  echo "Running ${#selected[@]} of ${#smokes[@]} UI smokes (shard $shard_index/$shard_total) across $jobs workers"
else
  echo "Running ${#selected[@]} UI smokes across $jobs workers"
fi
status=0
if (( ${#selected[@]} > 0 )); then
  printf '%s\0' "${selected[@]}" | xargs -0 -n 1 -P "$jobs" bash "$0" --run-one "$log_dir" || status=$?
fi
echo "ui_smokes completed in $((SECONDS - started)) seconds (exit=$status)"
if (( status != 0 )); then exit 1; fi
exit 0
