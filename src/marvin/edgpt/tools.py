"""MCP adapters. The server validates grants again after every call."""

import asyncio
import json
from datetime import UTC
from typing import Annotated, Literal

from pydantic import AwareDatetime, Field

from marvin.mcp.probe import READ, WRITE, Key, Result, result

from .contracts import (
    Category,
    Cursor,
    GamePage,
    Knowledge,
    KnowledgePage,
    KnowledgeResult,
    Limit,
    ReportReceipt,
    Scope,
    Short,
)
from marvin.core.station_search import SystemFilter
from .atlas import AtlasPage
from .guidance import Address, GuidanceState
from .stations import Origin, Sort, StationFilter, StationPage
from .knowledge import Notebook
from .legacy import Legacy
from .queries import SECTION_TOOLS

DefaultScope = Annotated[
    str,
    Field(
        max_length=2048,
        description="Opaque scope returned by edgpt_list_sessions. Empty selects the default.",
    ),
]
Id = Annotated[str, Field(pattern=r"^[a-f0-9]{32}$")]
Revision = Annotated[int, Field(ge=1, strict=True)]
VIEW = Literal["current", "activity"]
GAME = "edgpt_game"
BOOK = "edgpt_knowledge"
DOMAINS = {
    "commander": "commander, ranks, statistics, credit balance (CR) and current location",
    "ships": "active ship, loadout slots, engineering, damage and power",
    "fleet": "stored ships, modules and their last known locations",
    "inventory": "materials, vessel cargo (tonnes), Odyssey locker, backpack, suits and weapons",
    "engineers": "engineer access, rank, progress and known engineering activity",
    "missions": "mission IDs, objectives, confirmed progress, rewards, status and passengers",
    "navigation": "current system, telemetry, route revisions, legs, actual jumps and distances in ly",
    "economy": "stations, market and service snapshots, trade and finance activity in CR",
    "combat": "observed combat damage, bounties and possible mission links; use activity for kills",
    "exploration": "surveys, exploration, Codex discoveries and exobiology",
    "carrier": "fleet carrier identity, location, finance and services",
    "powerplay": "Powerplay rank, merits and activity",
    "colonisation": "colony claims, construction and deliveries",
}
PAGE_HELP = (
    " Requires local edgpt_game. Read only. Omit scope for the latest observed commander/save, or obtain it "
    "from edgpt_list_sessions. Rows identify kind/key/owner, quality, source time and original observation. "
    "A path denotes a JSON Pointer fragment; text_offset counts characters. Follow next_cursor with identical "
    "filters. Live appends preserve the first page's view. Restart on stale_cursor; not_found means unknown scope or ID. Null means unobserved."
)


def interval(start, end):
    if start and end and start >= end:
        raise ValueError("invalid_argument")
    return {
        "start": start.astimezone(UTC).isoformat() if start else None,
        "end": end.astimezone(UTC).isoformat() if end else None,
    }


def register(gateway, module):
    from .engineering.tools import register as register_engineering
    register_engineering(gateway, module)
    gateway.errors.update(
        edgpt_response_too_large="Ответ прежнего инструмента слишком велик. Используйте постраничный запрос EDGPT.",
        not_found="Запись или игровая сессия не найдена.",
        stale_cursor="Данные или условия запроса изменились. Начните чтение с первой страницы.",
    )
    service, book, legacy = module.queries, Notebook(module.store), Legacy(module)

    async def page(mode, scope, cursor, limit, **opts):
        data = await asyncio.to_thread(
            service.page,
            mode,
            scope,
            cursor,
            limit,
            grant_epoch=gateway.probe.access.generation(GAME),
            **opts,
        )
        response = result(
            GamePage(**data), "edgpt.sqlite", data["observed_at"], str(data["revision"])
        )
        response.meta.source_time = data["source_time"]
        response.meta.limitations = data["limitations"]
        response.meta.completeness = "partial" if data["limitations"] else "complete"
        return response

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_search_galaxy(
        kind: Literal["station", "system"],
        station: StationFilter | None = None,
        system: SystemFilter | None = None,
        scope: DefaultScope = "",
        origin: Origin | None = None,
        sort: Sort = "distance_ly",
        limit: Limit = 10,
        cursor: Cursor | None = None,
    ) -> Result[StationPage | AtlasPage]:
        """Search Elite Dangerous ports or a system atlas. Requires edgpt_game. kind=system defaults to current system. For example {"kind":"system","system":{"name":"Sol","body_type":"moon"}}. Omit station and origin for atlas. Use an exact system_address from candidates if ambiguous. items contain bodies with local body_id, parent_id, source, source_time, temperature_k, gravity_g, arrival_ls and observed composition. Null means unknown. Ports in the atlas are informational. Check limitations and known_bodies; never assume full coverage. With local consent, Spansh receives system name or ID. For stations use kind=station with station filters. station.ship takes an exact sale model e.g. Python Mk II or Python_NX. Verify matched_ship and shipyard_updated_at. Shipyard service alone does not establish availability. Example {"kind":"station","station":{"trader":"raw","pad":"auto","max_ly":70}}. Omit origin for the current system or pass an exact system name. Pad auto uses the active ship. All services, trader and module must match one port. For a specific module use station.module={"name":"Frame Shift Drive","class":6,"rating":"A","variant":"SCO"}. Omit variant for standard FSD. Only matched_module with its own outfitting_updated_at indicates an observed offer, never guaranteed stock. The outfitting service alone does not confirm equipment. Pad compatibility does not check ship slots. Sort by straight-line distance_ly or arrival_ls from arrival star, verified matches first. Returns items, origin mode, ship, source times, eligibility, provider state and coverage limits. Empty/partial samples do not prove absence. Check permits in game. Repeat identical filters with next_cursor, restart on stale_cursor. Use data.revision and an eligible item’s string system_address and market_id for edgpt_set_guidance only on explicit user request. No route edits. Local Journal only unless the player explicitly enables Spansh for MCP in Command. Then sends only reference system and filters on demand. Errors/429 may return dated cache or local records."""
        access = gateway.probe.access
        epoch = access.require(GAME)
        if kind == "system":
            if station is not None or origin is not None or sort != "distance_ly":
                raise ValueError("invalid_argument")
            system = system or SystemFilter()
        elif system is not None or station is None:
            raise ValueError("invalid_argument")
        page = await module.galaxy.search(station or StationFilter(), system=system, scope=scope, origin=origin, sort=sort,
            limit=limit, cursor=cursor, grant=access.generation(GAME),
            check_grant=lambda: gateway.probe.check(GAME, epoch))
        response = result(page, page.source, revision=page.revision)
        response.meta.completeness = "partial"
        response.meta.limitations = page.limitations
        return response

    def guidance_check():
        probe = gateway.probe
        ticket = probe.check("edgpt_guidance")
        probe.check(GAME, ticket)

        def verify():
            probe.check("edgpt_guidance", ticket)
            probe.check(GAME, ticket)
            return ticket

        return verify

    def guidance_result(state):
        return result(state, "EDGPT", state.observed_at)

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_guidance() -> Result[GuidanceState]:
        """Read the current session's station target, Journal route match, docking and clipboard acknowledgement. Requires edgpt_game. No arguments or effects. None means no target. Pending is not confirmation of copying. Only docked proves arrival at this station."""
        return guidance_result(await module.galaxy.guidance.get())

    @gateway.guarded("edgpt_guidance", annotations=WRITE.model_copy(update={"destructiveHint": True}))
    async def edgpt_set_guidance(
        search_revision: Id, system_address: Address, market_id: Address, expected_target_id: Id | None = None
    ) -> Result[GuidanceState]:
        """Select one eligible station from edgpt_search_galaxy for the live session. Requires edgpt_game and edgpt_guidance. Use data.revision (search_revision) and both decimal string IDs from one item within five minutes. For replacement pass current target.target_id from edgpt_get_guidance or conflict. On stale_target search again. On success shows the target in Command/HUD and requests one automatic clipboard overwrite with the system name. Command keeps a private last-destination link across restarts without automatic guidance. Repeating the same current target does not copy again. Check clipboard status with edgpt_get_guidance. No game input, route edits or external queries."""
        check = guidance_check()
        state = await module.galaxy.guidance.set(search_revision, system_address, market_id, expected_target_id,
            grant=gateway.probe.access.generation(GAME), check=check)
        return guidance_result(state)

    @gateway.guarded("edgpt_guidance", annotations=WRITE)
    async def edgpt_cancel_guidance(target_id: Id) -> Result[GuidanceState]:
        """Clear the current session's EDGPT station target by target.target_id from edgpt_get_guidance. Requires edgpt_game and edgpt_guidance. Returns none if already clear, conflict for a different target. Keeps Command's local last-destination link. No change to clipboard, game or NavRoute."""
        return guidance_result(await module.galaxy.guidance.cancel(target_id, guidance_check()))

    def section_tool(section, name):
        async def query(
            scope: DefaultScope = "",
            view: Literal["current", "activity", "science", "expedition"] if section == "exploration" else VIEW = "current",
            cursor: Cursor | None = None,
            limit: Limit = 20,
        ) -> Result[GamePage]:
            return await page(section, scope, cursor, limit, view=view)

        gateway.guarded(
            GAME,
            name=name,
            annotations=READ,
            description="Read "
            + DOMAINS[section]
            + ". Use view=current for projected records or activity for event history."
            + (" Use view=science for current-system FSS, biological bodies, DSS genera, separate Journal observations and partial base CR estimates without bonuses. ScanOrganic cycles, progress and skips are per body. Only Analyse completes a set. Use fresh position_time only. Never treat candidates as confirmed. Use view=expedition for local expedition_summary (observed aboard sets, base and conditional bonus in CR, coverage and resume), expedition_interval (UTC start/end, elapsed and play seconds, goal, sales during the period and attributable CR/h), expedition_finding (Analyse by system/body/species), expedition_sale (Journal event ID and zero-based line index, actual Value and Bonus in CR, attribution), expedition_stop and expedition_event. Match trip_id and stop_id within scope. Uncertain sales or losses are not confirmed inventory. No game input or writes." if section == "exploration" else "")
            + PAGE_HELP,
        )(query)

    for section, name in SECTION_TOOLS.items():
        section_tool(section, name)

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_list_sessions(
        scope: DefaultScope = "", cursor: Cursor | None = None, limit: Limit = 20
    ) -> Result[GamePage]:
        """List commander/world/save scopes and session IDs, newest first. Omit scope for all. Rows include observed boundaries, ship and source. Continue with next_cursor. Requires edgpt_game."""
        return await page("sessions", scope, cursor, limit)

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_history(
        scope: Scope,
        session: Short | None = None,
        section: Short | None = None,
        action: Short | None = None,
        object_id: Short | None = None,
        start: AwareDatetime | None = None,
        end: AwareDatetime | None = None,
        cursor: Cursor | None = None,
        limit: Limit = 20,
    ) -> Result[GamePage]:
        """Read EDGPT changes newest first by exact session, history section, Journal action or object ID (string). Optional timezone-aware [start,end). Includes stable change IDs, time, provenance and archive/live origin. Use next_cursor with same filters; stale_cursor requests a restart. Requires edgpt_game."""
        return await page(
            "history",
            scope,
            cursor,
            limit,
            session=session,
            section=section,
            action=action,
            object_id=object_id,
            **interval(start, end),
        )

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_observations(
        scope: DefaultScope = "",
        session: Short | None = None,
        seq: Annotated[int, Field(ge=1, le=2**63 - 1)] | None = None,
        generation: Annotated[int, Field(ge=1, le=2**63 - 1)] | None = None,
        fields: bool = False,
        cursor: Cursor | None = None,
        limit: Limit = 20,
    ) -> Result[GamePage]:
        """Trace evidence to original EDGPT SQLite observations. Supply a scope, an exact provenance.seq, or a generation from coverage/journal_files. Session needs its scope. Ascending ingestion positions include damaged records. fields=true includes decoded original game fields with exact IDs. Read only; requires edgpt_game."""
        if (not scope and not seq and not generation) or (session and not scope):
            raise ValueError("invalid_argument")
        return await page(
            "observations",
            scope,
            cursor,
            limit,
            session=session,
            seq=seq,
            generation=generation,
            fields=fields,
        )

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_ledger(
        scope: Scope,
        session: Short | None = None,
        start: AwareDatetime | None = None,
        end: AwareDatetime | None = None,
        cursor: Cursor | None = None,
        limit: Limit = 20,
    ) -> Result[GamePage]:
        """Trace known credit transactions and balance observations in CR to Journal positions. UTC or offset-aware [start,end). Only amount_cr contributes to observed net. Null denotes missing evidence. Requires edgpt_game."""
        return await page(
            "ledger", scope, cursor, limit, session=session, **interval(start, end)
        )

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_session_summary(
        scope: Scope, session: Short, cursor: Cursor | None = None, limit: Limit = 20
    ) -> Result[GamePage]:
        """Summarize an observed session by ID from list_sessions. Includes boundaries, duration in seconds when known, change counts, gaps and observed net CR. Trace amounts through get_ledger and counts through get_history using the same scope/session. Requires edgpt_game."""
        return await page("session_summary", scope, cursor, limit, session=session)

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_coverage(
        dataset: Literal[
            "registry",
            "journal_files",
            "unhandled",
            "unattributed_snapshots",
            "source_errors",
        ] = "registry",
        cursor: Cursor | None = None,
        limit: Limit = 20,
    ) -> Result[GamePage]:
        """Read projection coverage, fixture and tool map, or inspect imported file offsets, errors and attribution gaps for real archive acceptance. No absolute paths. Data concerns the local EDGPT archive. Requires edgpt_game."""
        return await page(
            "archive" if dataset == "journal_files" else "coverage",
            None,
            cursor,
            limit,
            dataset=dataset,
        )

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_compare_states(
        scope: Scope,
        before: Id,
        after: Id,
        cursor: Cursor | None = None,
        limit: Limit = 20,
    ) -> Result[GamePage]:
        """Compare two saved snapshots in the same scope. Pass report IDs from completed snapshot tasks. Reports differences in value, quality or freshness, with evidence on both sides. Row quality is conservative across the observed sides, and either stale observation makes freshness last_known. Page with next_cursor. Requires edgpt_game."""
        return await page("compare", scope, cursor, limit, before=before, after=after)

    @gateway.guarded(
        GAME, annotations=WRITE, conditions=(("queue a report", "jobs", "additional"),)
    )
    async def edgpt_prepare_report(
        idempotency_key: Key,
        scope: Scope,
        kind: Literal["period", "snapshot"],
        start: AwareDatetime | None = None,
        end: AwareDatetime | None = None,
    ) -> Result[ReportReceipt]:
        """Queue an immutable full-state snapshot or period summary. Period requires timezone-aware [start,end); omit dates for snapshot. Same key and plan returns the same task. Requires edgpt_game and jobs. Poll marvin_get_task, then edgpt_get_report with result.report_id. No Journal rescan."""
        if (kind == "period" and not (start and end)) or (
            kind == "snapshot" and (start or end)
        ):
            raise ValueError("invalid_argument")
        if not module.reports:
            raise ValueError("source_unavailable")
        identifier = await module.reports.submit(
            idempotency_key, scope, kind, **interval(start, end)
        )
        return result(ReportReceipt(task_id=identifier), "task_manager")

    @gateway.guarded(GAME, annotations=READ)
    async def edgpt_get_report(
        scope: Scope, report_id: Id, cursor: Cursor | None = None, limit: Limit = 20
    ) -> Result[GamePage]:
        """Read saved snapshot values or the immutable period summary and its contributing history/ledger observations. Use report_id from the completed task. Follow next_cursor. Requires edgpt_game."""
        return await page("report", scope, cursor, limit, report_id=report_id)

    async def search(filters, archived, cursor, limit):
        data = await asyncio.to_thread(book.search, filters, archived, cursor, limit)
        return result(
            KnowledgePage.model_validate_json(json.dumps(data)), "edgpt.knowledge"
        )

    @gateway.guarded(BOOK, annotations=READ)
    async def edgpt_search_knowledge(
        category: Category | None = None,
        system: Short | None = None,
        station: Short | None = None,
        material: Short | None = None,
        tag: Short | None = None,
        text: Short | None = None,
        entry_id: Id | None = None,
        revision: Revision | None = None,
        archived: bool = False,
        cursor: Cursor | None = None,
        limit: Limit = 10,
    ) -> Result[KnowledgePage]:
        """Search the commander's local notebook before external lookup. Exact case-folded place/material/tag; text is a literal substring of title, notes or method. Filters combine. Pass only entry_id and revision to read a prior version and source. Use archived=true for archived entries. Returns sources, revision and age since verification. Requires edgpt_knowledge."""
        if revision is not None:
            if not entry_id or any(
                (category, system, station, material, tag, text, cursor, archived)
            ):
                raise ValueError("invalid_argument")
            data = await asyncio.to_thread(book.revision, entry_id, revision)
            return result(
                KnowledgePage.model_validate_json(json.dumps(data)), "edgpt.knowledge"
            )
        return await search(
            {
                "category": category,
                "system": system,
                "station": station,
                "materials": material,
                "tags": tag,
                "text": text,
                "id": entry_id,
            },
            archived,
            cursor,
            limit,
        )

    @gateway.guarded(BOOK, annotations=READ)
    async def edgpt_list_knowledge(
        archived: bool = False, cursor: Cursor | None = None, limit: Limit = 10
    ) -> Result[KnowledgePage]:
        """List notebook entries by stable ID. Default active only; archived=true lists restorable entries. Follow next_cursor. Requires local edgpt_knowledge."""
        return await search({}, archived, cursor, limit)

    async def change(key, operation, record, identifier, revision, distinct, epoch):
        data = await asyncio.to_thread(
            book.change,
            key,
            operation,
            record,
            identifier,
            revision,
            distinct,
            lambda: gateway.probe.check(BOOK, epoch),
        )
        return result(KnowledgeResult(**data), "edgpt.knowledge")

    @gateway.guarded(BOOK, annotations=WRITE)
    async def edgpt_save_knowledge(
        idempotency_key: Key, record: Knowledge, distinct: bool = False
    ) -> Result[KnowledgeResult]:
        """With local edgpt_knowledge enabled, proactively save a useful game finding with its source. External findings require a URL. An identical retry is safe. Similar places return candidate IDs; inspect before intentionally saving a distinct record with a new key and distinct=true. Personal verification needs dated personal evidence."""
        return await change(
            idempotency_key,
            "save",
            record,
            None,
            None,
            distinct,
            gateway.probe.check(BOOK),
        )

    @gateway.guarded(BOOK, annotations=WRITE)
    async def edgpt_update_knowledge(
        idempotency_key: Key,
        entry_id: Id,
        expected_revision: Revision,
        record: Knowledge,
    ) -> Result[KnowledgeResult]:
        """Replace one notebook record, preserving previous content and sources. Supply its current revision from search/list; conflict means re-read. Updating an archived entry restores it. Same key and payload is idempotent. Requires edgpt_knowledge."""
        return await change(
            idempotency_key,
            "update",
            record,
            entry_id,
            expected_revision,
            False,
            gateway.probe.check(BOOK),
        )

    @gateway.guarded(BOOK, annotations=WRITE)
    async def edgpt_delete_knowledge(
        idempotency_key: Key, entry_id: Id, expected_revision: Revision
    ) -> Result[KnowledgeResult]:
        """Archive a notebook entry after one-time local approval showing its title, ID and revision. Timeout, refusal or conflict leaves it intact. Reversible with update. Requires edgpt_knowledge."""
        epoch = gateway.probe.check(BOOK)
        prior = await asyncio.to_thread(
            book.archived_receipt, idempotency_key, entry_id, expected_revision
        )
        if prior:
            return result(KnowledgeResult(**prior), "edgpt.knowledge")
        title = await asyncio.to_thread(book.title, entry_id, expected_revision)
        await asyncio.to_thread(
            gateway.probe.window.call,
            BOOK,
            epoch,
            {"title": title, "entry_id": entry_id, "revision": str(expected_revision)},
        )
        return await change(
            idempotency_key, "archive", None, entry_id, expected_revision, False, epoch
        )

    def old(name):
        async def read():
            return await asyncio.to_thread(legacy.read, name)

        gateway.guarded(
            GAME,
            name=name,
            annotations=READ,
            structured_output=False,
            description="EDGPT compatibility adapter (7def706). Read "
            + name
            + " from the committed SQLite archive. Requires edgpt_game. For paged results with source metadata use edgpt_get_navigation or edgpt_get_state.",
        )(read)

    for name in ("get_elite_state", "get_status", "get_navroute"):
        old(name)

    @gateway.guarded(GAME, annotations=READ, structured_output=False)
    async def get_recent_events(count: int = 250):
        """Legacy EDGPT: newest count journal events of latest commander/save in chronological order. Default 250, clamped to 1–5000. Requires edgpt_game. Use edgpt_get_history for stable pagination and provenance."""
        return await asyncio.to_thread(legacy.read, "get_recent_events", count)
