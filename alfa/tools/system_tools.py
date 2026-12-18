"""
System execution, sandboxing, monitoring, and administration tools.

Backward-compatibility facade module: Re-exports all functionality from
the modular `alfa.tools.system.*` packages.
"""

import logging
import os  # noqa: F401 - re-exported for backward-compat attribute access (e.g. system_tools.subprocess)
import subprocess  # noqa: F401 - re-exported for backward-compat (tests monkeypatch system_tools.subprocess)
import sys  # noqa: F401 - re-exported for backward compatibility
from typing import Any, Optional, cast  # noqa: F401, UP035 - re-export

try:
    from dotenv import load_dotenv as _dotenv_load
except ImportError:
    _dotenv_load = cast("Any", None)

from alfa.core import database  # noqa: F401 - re-exported for backward compatibility
from alfa.core.runtime_ctx import (  # noqa: F401 - re-exported for backward compatibility
    current_chat_id_var,
    current_user_id_var,
    get_current_chat_id,
    get_current_user_id,
)
from alfa.tools.registry import (
    register_tool,  # noqa: F401 - re-exported for backward compatibility
)

# Import all submodules from modular alfa.tools.system package
from alfa.tools.system.constants import (
    _BASH_BLOCK_PATTERNS,
    _DOCKER_AVAILABLE_CACHE,
    _RM_DANGER_TARGETS,
    _SANDBOX_IMAGE,
    _SOURCE_CODE_EXTS,
    SANDBOX_DIR,
    _bash_blocked_reason,
    _check_docker_available,
    _clean_code_snippet,
    _docker_available,
    _ensure_sandbox_image,
    _sandbox_base,
    generate_self_heal_hint,
    is_internal_sandbox_artifact,
    is_source_code_file,
    normalize_path,
)
from alfa.tools.system.execution import (
    execute_bash_command,
    execute_python_sandbox,
)
from alfa.tools.system.integrations import (
    generate_secure_password,
    list_wa_drive_uploads,
    manage_wa_sheets_bot,
    query_database,
    schedule_reminder,
    scrcpy_android_control,
    start_focus_session,
    wa_add_format,
    wa_clear_history,
    wa_delete_format,
    wa_get_chats,
    wa_get_history_archive,
    wa_get_incoming,
    wa_get_me,
    wa_get_messages,
    wa_get_records,
    wa_list_formats,
    wa_mark_read,
    wa_post_status,
    wa_search_messages,
    wa_send_message,
    wa_toggle_format,
)
from alfa.tools.system.management import (
    add_recurring_task,
    audit_project_honesty,
    cancel_recurring_task,
    check_subagent_status,
    conduct_ai_meeting,
    delete_dynamic_plugin,
    list_dynamic_plugins,
    list_recurring_tasks,
    manage_api_keys,
    manage_custom_agents,
    mcp_call,
    mcp_connect,
    mcp_device_poll,
    mcp_status,
    open_web_dashboard,
    query_token_usage,
    self_add_new_tool,
    spawn_background_subagent,
    system_clean_memory_and_cache,
)
from alfa.tools.system.monitoring import (
    auto_diagnose_and_heal_system,
    clean_system_storage,
    control_linux_hardware,
    get_system_stats,
    kill_process,
    list_running_processes,
    manage_crontab_jobs,
    manage_system_services,
    proactive_ambient_agent_config,
    proactive_system_guardian_config,
    self_restart_service,
)
from alfa.tools.system.network import (
    audit_network_security,
    download_file_from_url,
    inspect_api_endpoint_health,
    scan_local_network,
    send_email,
    ssh_execute_command,
)
from alfa.tools.system.reverse_engineering import (
    rea_android_device_control,
    rea_inspect_android_package,
    rea_inspect_binary_or_wasm,
    rea_inspect_js_app,
    rea_inspect_sqlite_database,
    rea_recover_js_sources,
    rea_run_command,
    rea_synthesize_skill_from_code,
)
from alfa.tools.system.sites import (
    list_managed_sites,
    serve_site,
)


def load_dotenv(*_args: Any, **_kwargs: Any) -> bool:
    """Re-export python-dotenv.load_dotenv (no-op bila tidak terpasang).

    `cast(Any, None)` + try/TypeError: stub dotenv bervariasi antar runner,
    sedangkan pemanggil bebas — kontrak legacy (bool) tetap terjaga.
    """
    if _dotenv_load is None:
        return False
    try:
        return bool(_dotenv_load(*_args, **_kwargs))
    except TypeError:
        try:
            return bool(_dotenv_load())
        except (TypeError, ValueError, KeyError, IndexError, AttributeError, RuntimeError, OSError, ArithmeticError, UnicodeError):  # noqa: BLE001 -- kontrak legacy: fallback selalu False
            return False

logger = logging.getLogger("AgentTools.System")

__all__ = [
    # constants & helpers
    "SANDBOX_DIR",
    "_sandbox_base",
    "_BASH_BLOCK_PATTERNS",
    "_RM_DANGER_TARGETS",
    "_DOCKER_AVAILABLE_CACHE",
    "_SANDBOX_IMAGE",
    "_SOURCE_CODE_EXTS",
    "_docker_available",
    "_check_docker_available",
    "_ensure_sandbox_image",
    "normalize_path",
    "_bash_blocked_reason",
    "_clean_code_snippet",
    "generate_self_heal_hint",
    "is_internal_sandbox_artifact",
    "is_source_code_file",
    # execution
    "execute_bash_command",
    "execute_python_sandbox",
    # monitoring
    "get_system_stats",
    "control_linux_hardware",
    "list_running_processes",
    "kill_process",
    "clean_system_storage",
    "manage_system_services",
    "manage_crontab_jobs",
    "auto_diagnose_and_heal_system",
    "self_restart_service",
    "proactive_system_guardian_config",
    "proactive_ambient_agent_config",
    # network
    "scan_local_network",
    "audit_network_security",
    "ssh_execute_command",
    "send_email",
    "download_file_from_url",
    "inspect_api_endpoint_health",
    # management
    "self_add_new_tool",
    "system_clean_memory_and_cache",
    "list_dynamic_plugins",
    "delete_dynamic_plugin",
    "query_token_usage",
    "open_web_dashboard",
    "manage_api_keys",
    "manage_custom_agents",
    "conduct_ai_meeting",
    "spawn_background_subagent",
    "check_subagent_status",
    "add_recurring_task",
    "list_recurring_tasks",
    "cancel_recurring_task",
    "mcp_connect",
    "mcp_device_poll",
    "mcp_status",
    "mcp_call",
    "audit_project_honesty",
    "list_managed_sites",
    "serve_site",
    # integrations
    "schedule_reminder",
    "generate_secure_password",
    "start_focus_session",
    "manage_wa_sheets_bot",
    "wa_add_format",
    "wa_clear_history",
    "wa_delete_format",
    "wa_get_records",
    "wa_list_formats",
    "wa_toggle_format",
    "wa_get_chats",
    "wa_get_history_archive",
    "wa_get_incoming",
    "wa_get_me",
    "wa_get_messages",
    "wa_mark_read",
    "wa_post_status",
    "wa_search_messages",
    "wa_send_message",
    "list_wa_drive_uploads",
    "scrcpy_android_control",
    "query_database",
    # reverse engineering
    "rea_android_device_control",
    "rea_inspect_android_package",
    "rea_inspect_binary_or_wasm",
    "rea_inspect_js_app",
    "rea_inspect_sqlite_database",
    "rea_recover_js_sources",
    "rea_run_command",
    "rea_synthesize_skill_from_code",
]
