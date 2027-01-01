"""Test modules in CI's critical tier (`pytest -m critical`, the Validate job).

Fast, in-process tests for the paths a break would hurt most: jobs, API, Studio,
workflows, downloads, assistant tools. Subprocess-heavy launcher, setup and
packaging suites stay in the Operations job. Keep this tier under ~30 s.
"""

from __future__ import annotations

CRITICAL_MODULES = frozenset({
    "test_api", "test_agent_policy", "test_agent_tools", "test_ci_applicability", "test_assistant_provider_selection", "test_assistant_provider_wiring",
    "test_assistant_providers", "test_backends", "test_chat_actions", "test_chat_phase1",
    "test_chat_phase3", "test_color_palette", "test_comfy_runtime", "test_config_t003", "test_db", "test_docs_panel",
    "test_editor_contract", "test_editor_inpaint", "test_gallery", "test_hardware",
    "test_job_actions", "test_job_inputs", "test_job_runtime", "test_loras",
    "test_mcp_server", "test_model_catalog", "test_model_downloads", "test_naming",
    "test_output_capabilities", "test_paid", "test_presets", "test_rating_policy",
    "test_prompt_style", "test_recipes", "test_sandbox", "test_scheduler", "test_studio",
    "test_studio_extract",
    "test_t004_frontend", "test_t006_studio_frontend", "test_t018_frontend",
    "test_t018_runtime_import_api", "test_t021_theme_frontend",
    "test_t024_gallery_frontend", "test_t025_inpaint_frontend", "test_webhooks",
    "test_workflow_import", "test_workflows",
})
