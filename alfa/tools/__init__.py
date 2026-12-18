"""ALFA Tools package re-exporting all domain submodules and tools.

Provides backward-compatible flat namespace imports for all 140+ tools and
utilities previously located directly in tools.py.
"""

import logging

import plugins
from alfa.core.apex import (
    apex_computer_use_action,
    apex_neuro_symbolic_verify,
    apex_repo_architect_build,
    apex_run_dreaming_consolidation,
    apex_software_factory_build,
    apex_synthesize_dynamic_tool,
    apex_system_telemetry,
    apex_temporal_graphrag_query,
    rea_clone_and_build_app,
)
from alfa.core.brain.learning_loop import (
    query_learned_skills,
    record_agent_experience,
)
from alfa.core.runtime_ctx import current_chat_id_var as current_chat_id_var
from alfa.core.runtime_ctx import current_user_id_var as current_user_id_var
from alfa.core.runtime_ctx import current_user_prompt_var as current_user_prompt_var
from alfa.core.runtime_ctx import get_current_chat_id as get_current_chat_id
from alfa.core.runtime_ctx import get_current_user_id as get_current_user_id
from alfa.core.runtime_ctx import get_current_user_prompt as get_current_user_prompt
from alfa.tools import (
    academic_tools,
    desktop_tools,
    extras,
    filesystem_tools,
    media_tools,
    memory_tools,
    registry,
    system_tools,
    web_tools,
)
from alfa.tools import (
    system as system,
)
from alfa.tools.academic_tools import *  # noqa: F401, F403
from alfa.tools.desktop_tools import *  # noqa: F401, F403
from alfa.tools.filesystem_tools import *  # noqa: F401, F403
from alfa.tools.filesystem_tools import (
    _CODE_CHUNK_LINES as _CODE_CHUNK_LINES,
)  # noqa: E402
from alfa.tools.filesystem_tools import _CODE_INDEX_DB as _CODE_INDEX_DB
from alfa.tools.filesystem_tools import _CODE_INDEX_MAX_CHUNKS as _CODE_INDEX_MAX_CHUNKS
from alfa.tools.filesystem_tools import _CODE_INDEX_SKIP_DIRS as _CODE_INDEX_SKIP_DIRS
from alfa.tools.filesystem_tools import _MAX_EDIT_FILE_BYTES as _MAX_EDIT_FILE_BYTES
from alfa.tools.filesystem_tools import _chunk_code_lines as _chunk_code_lines
from alfa.tools.filesystem_tools import _code_index_connect as _code_index_connect
from alfa.tools.filesystem_tools import (
    _detect_gdrive_auth_mode as _detect_gdrive_auth_mode,
)
from alfa.tools.filesystem_tools import (
    _get_default_gdrive_folder_id as _get_default_gdrive_folder_id,
)
from alfa.tools.filesystem_tools import _get_gdrive_service as _get_gdrive_service
from alfa.tools.filesystem_tools import _index_freshness as _index_freshness
from alfa.tools.filesystem_tools import _index_one_file as _index_one_file
from alfa.tools.filesystem_tools import _iter_code_files as _iter_code_files
from alfa.tools.filesystem_tools import _py_syntax_guard as _py_syntax_guard
from alfa.tools.filesystem_tools import _resolve_host_path as _resolve_host_path
from alfa.tools.media_tools import *  # noqa: F401, F403
from alfa.tools.memory_tools import *  # noqa: F401, F403
from alfa.tools.registry import *  # noqa: F401, F403
from alfa.tools.rekap_layout import tidy_rekap_excel
from alfa.tools.system.guardian import (  # noqa: F401 — registrasi tool Penjaga
    guardian_daily_report,
    schedule_daily_guardian_task,
)
from alfa.tools.system.smart_search import (  # noqa: F401 — registrasi tool ranked
    memory_search_ranked,
    wa_search_ranked,
)
from alfa.tools.system.threads_watch import (  # noqa: F401 — registrasi Threads
    schedule_threads_watch_task,
    threads_fetch_profile,
    threads_watch_check,
    threads_watch_last,
)

# Explicit re-exports for private helpers and constants starting with _
from alfa.tools.system_tools import *  # noqa: F401, F403
from alfa.tools.system_tools import (
    _BASH_BLOCK_PATTERNS as _BASH_BLOCK_PATTERNS,
)  # noqa: E402
from alfa.tools.system_tools import _DOCKER_AVAILABLE_CACHE as _DOCKER_AVAILABLE_CACHE
from alfa.tools.system_tools import _RM_DANGER_TARGETS as _RM_DANGER_TARGETS
from alfa.tools.system_tools import _SANDBOX_IMAGE as _SANDBOX_IMAGE
from alfa.tools.system_tools import _SOURCE_CODE_EXTS as _SOURCE_CODE_EXTS
from alfa.tools.system_tools import _bash_blocked_reason as _bash_blocked_reason
from alfa.tools.system_tools import _clean_code_snippet as _clean_code_snippet
from alfa.tools.system_tools import _docker_available as _docker_available
from alfa.tools.system_tools import _ensure_sandbox_image as _ensure_sandbox_image
from alfa.tools.system_tools import _sandbox_base as _sandbox_base
from alfa.tools.telecom_tools import (
    boq_check_project_anomalies,
    boq_compare_and_diff,
    boq_consolidate_master_workbook,
    boq_reconcile_with_field_reports,
    calculate_material_return_and_scrap,
    consolidate_delivery_orders_to_stock_ledger,
    dispatch_instant_material_anomaly_alert,
    generate_daily_executive_briefing,
    inspect_field_surat_jalan_image,
    parse_delivery_order_document,
    reconcile_whatsapp_material_group,
    render_cluster_kml_map,
    schedule_daily_briefing_task,
    transcribe_field_voice_note,
    wa_relay_send_from_telegram,
)
from alfa.tools.web_tools import *  # noqa: F401, F403

logger = logging.getLogger("AgentTools")

AVAILABLE_TOOLS = [
    find_user_files,
    universal_deep_scraper,
    scrape_custom_urls_batch,
    vault_store_secret,
    vault_get_secret,
    vault_list_secrets,
    vault_delete_secret,
    audit_website_security,
    get_system_stats,
    execute_bash_command,
    execute_python_sandbox,
    web_search,
    fetch_web_page_content,
    deep_research_topic,
    browser_open_url,
    browser_click_element,
    browser_type_text,
    browser_capture_screenshot,
    browser_close_tab,
    open_url_in_system_browser,
    play_youtube_music,
    desktop_click_coordinate,
    desktop_type_keys,
    desktop_launch_app,
    spawn_background_subagent,
    check_subagent_status,
    add_recurring_task,
    list_recurring_tasks,
    cancel_recurring_task,
    mcp_connect,
    mcp_device_poll,
    mcp_status,
    mcp_call,
    audit_project_honesty,
    list_managed_sites,
    serve_site,
    generate_pdf_report,
    pdf_merge_documents,
    pdf_split_document,
    pdf_extract_full_text,
    pdf_encrypt_password,
    pdf_decrypt_password,
    pdf_rotate_pages,
    pdf_apply_watermark_text,
    pdf_insert_page_numbers,
    pdf_convert_to_images,
    images_convert_to_pdf,
    upscale_image_hd,
    pdf_inspect_metadata,
    pdf_compress_and_optimize,
    affiliate_hunt_trending_products,
    affiliate_generate_viral_content,
    affiliate_broadcast_deal,
    affiliate_list_campaigns,
    scrape_real_product_data,
    scrape_large_scale_batch,
    marketplace_search_products,
    generate_promo_video_from_images,
    generate_excel_spreadsheet,
    update_excel_sheet,
    restore_excel_backup,
    boq_consolidate_master_workbook,
    boq_compare_and_diff,
    boq_reconcile_with_field_reports,
    boq_check_project_anomalies,
    generate_daily_executive_briefing,
    schedule_daily_briefing_task,
    parse_delivery_order_document,
    consolidate_delivery_orders_to_stock_ledger,
    calculate_material_return_and_scrap,
    render_cluster_kml_map,
    transcribe_field_voice_note,
    wa_relay_send_from_telegram,
    reconcile_whatsapp_material_group,
    tidy_rekap_excel,
    inspect_field_surat_jalan_image,
    dispatch_instant_material_anomaly_alert,
    generate_presentation_pptx,
    control_linux_hardware,
    send_file_to_chat,
    compress_folder_to_zip,
    record_desktop_screen,
    read_clipboard,
    manage_api_keys,
    manage_custom_agents,
    conduct_ai_meeting,
    query_token_usage,
    list_wa_drive_uploads,
    write_to_clipboard,
    show_desktop_notification,
    ssh_execute_command,
    query_database,
    send_email,
    list_running_processes,
    kill_process,
    edit_image,
    git_operations,
    translate_text,
    download_file_from_url,
    generate_secure_password,
    vision_click_target,
    auto_diagnose_and_heal_system,
    text_to_audio_file,
    convert_media_format,
    extract_audio_from_video,
    analyze_dataset_csv_json,
    audit_network_security,
    clean_system_storage,
    manage_system_services,
    manage_crontab_jobs,
    extract_and_link_knowledge,
    export_knowledge_base,
    start_focus_session,
    libreoffice_convert_document,
    libreoffice_render_page_previews,
    libreoffice_create_document,
    libreoffice_extract_document_text,
    proactive_ambient_agent_config,
    manage_wa_sheets_bot,
    wa_add_format,
    wa_clear_history,
    wa_delete_format,
    wa_get_records,
    wa_list_formats,
    wa_toggle_format,
    wa_get_chats,
    wa_get_history_archive,
    wa_get_incoming,
    wa_get_me,
    wa_get_messages,
    wa_mark_read,
    wa_post_status,
    wa_search_messages,
    wa_send_message,
    open_web_dashboard,
    self_add_new_tool,
    list_dynamic_plugins,
    delete_dynamic_plugin,
    semantic_search_vector_brain,
    ingest_document_to_vector_brain,
    list_vector_brain_documents,
    self_restart_service,
    proactive_system_guardian_config,
    markitdown_convert_document,
    smart_excel_inspector,
    scrapling_stealth_fetch,
    scrapy_spider_quick_scrape,
    crawlee_web_scraper,
    crawl4ai_web_crawler,
    browser_use_autonomous_task,
    firecrawl_scrape_and_crawl,
    scrcpy_android_control,
    gdrive_status,
    gdrive_list_files,
    gdrive_upload_file,
    gdrive_download_file,
    gdrive_create_folder,
    gdrive_sync_to_second_brain,
    gdrive_list_mounted_files,
    gdrive_copy_to_drive,
    gdrive_copy_from_drive,
    save_knowledge_memory,
    search_knowledge_memory,
    read_local_file,
    write_local_file,
    search_workspace_files,
    grep_workspace,
    edit_file_precise,
    apply_unified_diff,
    index_codebase,
    search_codebase,
    generate_codebase_repomap,
    lsp_find_symbol_definition,
    lsp_find_symbol_references,
    lsp_analyze_module_hierarchy,
    git_worktree_sandbox_create,
    git_worktree_sandbox_verify_and_merge,
    git_worktree_sandbox_rollback,
    git_worktree_sandbox_list,
    browser_visual_test_page,
    academic_deep_research_paper,
    schedule_reminder,
    capture_desktop_screenshot,
    capture_webcam_frame,
    scan_local_network,
    wa_search_ranked,
    memory_search_ranked,
    guardian_daily_report,
    schedule_daily_guardian_task,
    threads_watch_check,
    threads_fetch_profile,
    threads_watch_last,
    schedule_threads_watch_task,
    record_agent_experience,
    query_learned_skills,
    rea_android_device_control,
    rea_synthesize_skill_from_code,
    apex_synthesize_dynamic_tool,
    apex_neuro_symbolic_verify,
    apex_run_dreaming_consolidation,
    apex_system_telemetry,
    apex_computer_use_action,
    apex_temporal_graphrag_query,
    apex_software_factory_build,
    apex_repo_architect_build,
    rea_clone_and_build_app,
    *plugins.load_all_plugin_tools(),
]


# Sinkronkan dengan registry.
#
# registry.AVAILABLE_TOOLS adalah sumber kebenaran tunggal. Tiga hal harus benar:
#   1. Tool yang diregistrasi lewat dekorator tapi belum ada di daftar ini
#      (mis. seluruh layer RAG/vector) ikut ditambahkan.
#   2. Tool yang ada di daftar ini tapi belum punya entri registry didaftarkan
#      otomatis agar punya metadata (kategori/tags/schema).
#   3. registry.AVAILABLE_TOOLS disamakan dengan daftar final.
registry.AVAILABLE_TOOLS.clear()
registry.AVAILABLE_TOOLS.extend(AVAILABLE_TOOLS)
_added = registry.sync_available_from_registry()
for _fn in list(registry.AVAILABLE_TOOLS):
    _n = getattr(_fn, "__name__", None)
    if _n and not any(getattr(t, "__name__", None) == _n for t in AVAILABLE_TOOLS):
        AVAILABLE_TOOLS.append(_fn)
registry.sync_registry_from_available(AVAILABLE_TOOLS)
registry.AVAILABLE_TOOLS.clear()
registry.AVAILABLE_TOOLS.extend(AVAILABLE_TOOLS)
# Selaraskan peta domain statis dengan registry (SSOT).
registry.sync_domains_from_registry()
if _added:
    logger.info(
        "Registry sinkron: %d tool ditambahkan ke AVAILABLE_TOOLS (%s)",
        len(_added),
        ", ".join(sorted(_added)[:8]),
    )


__all__ = [
    "registry",
    "system_tools",
    "filesystem_tools",
    "web_tools",
    "desktop_tools",
    "academic_tools",
    "media_tools",
    "memory_tools",
    "extras",
    "AVAILABLE_TOOLS",
    "current_chat_id_var",
    "current_user_id_var",
    "get_current_chat_id",
    "get_current_user_id",
    "SANDBOX_DIR",
    "normalize_path",
    "logger",
    "_bash_blocked_reason",
    "_docker_available",
    "_clean_code_snippet",
    "_ensure_sandbox_image",
    "_BASH_BLOCK_PATTERNS",
    "_RM_DANGER_TARGETS",
    "_sandbox_base",
    "_DOCKER_AVAILABLE_CACHE",
    "_SANDBOX_IMAGE",
    "_SOURCE_CODE_EXTS",
    "_MAX_EDIT_FILE_BYTES",
    "_CODE_INDEX_DB",
    "_CODE_INDEX_MAX_CHUNKS",
    "_CODE_CHUNK_LINES",
    "_CODE_INDEX_SKIP_DIRS",
    "_chunk_code_lines",
    "_code_index_connect",
    "_detect_gdrive_auth_mode",
    "_get_default_gdrive_folder_id",
    "_get_gdrive_service",
    "_index_freshness",
    "_index_one_file",
    "_iter_code_files",
    "_py_syntax_guard",
    "_resolve_host_path",
] + [name for name in dir() if not name.startswith("_")]
