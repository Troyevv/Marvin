"""Desktop initiative selection and correlation. No provider data collection here."""

from typing import Literal

Source = Literal["resources", "storage", "network", "edgpt", "core", "desktop", "codex", "steam", "server"]
LEGACY = ("resources", "storage", "edgpt", "codex")
PERMISSIONS = {
    "server": ("dot_proactive", "dot_notify"),
    "steam": ("steam_wishlist_read", "steam_news_read"),
    "resources": ("system_inventory", "system_app_inventory", "system_event_metadata"),
    "storage": ("system_inventory", "system_file_metadata"),
    "network": ("system_inventory", "system_network"),
    "edgpt": ("edgpt_game", "edgpt_read"),
    "core": ("read", "operations"),
    "desktop": ("desktop_metadata",),
    "codex": ("codex_observations",),
}
GROUPS = {
    "steam": ("steam.discount_started", "steam.price_dropped", "steam.wishlist_released",
              "steam.official_news_published", "steam.research_requested"),
    "resources": ("system.resource_alert", "system.process_growth", "system.log_error_cluster"),
    "storage": ("system.volume_space", "system.free_space_drop", "system.folder_growth",
                "system.disk_health_degraded", "system.file_analysis_completed"),
    "network": ("system.network_degraded",),
    "edgpt": ("edgpt.session", "edgpt.navigation_risk", "edgpt.mission_attention", "edgpt.source_degraded"),
    "core": ("core.component_failed", "core.operation_needs_review", "core.update_available",
             "core.update_check_failed", "core.update_rollback", "core.readiness_degraded"),
    "codex": ("codex.task_completed",),
}
SOURCE = {kind: group for group, kinds in GROUPS.items() for kind in kinds}


def companion(db, obs, transition, now, grant, receiver):
    """Attach the second symptom to a live incident without changing its signed identity."""
    if transition not in ("point", "entered"):
        return
    if obs.kind in ("system.volume_space", "system.free_space_drop"):
        other = "system.free_space_drop" if obs.kind == "system.volume_space" else "system.volume_space"
        subject = obs.subject_id
    elif obs.kind == "system.process_growth":
        other, subject = "system.resource_alert", None
    elif obs.kind == "system.resource_alert" and obs.facts.get("metric") == "ram_percent":
        other, subject = "system.process_growth", None
    else:
        return
    return db.execute(
        """SELECT id FROM significant_events WHERE kind=? AND (subject=? OR ? IS NULL)
        AND (kind!='system.resource_alert' OR json_extract(body,'$.facts.metric')='ram_percent')
        AND transition IN ('entered','point') AND state IN ('waiting','sending','delivered')
        AND expires>? AND coalesce(reply_by,deliver_by)>? AND abs(observed-?)<=120
        AND grant_id=? AND receiver=? ORDER BY created DESC LIMIT 1""",
        (other, subject, subject, now, now, obs.observed_at.timestamp(), grant, receiver),
    ).fetchone()
