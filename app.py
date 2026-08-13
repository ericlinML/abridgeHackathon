"""Recovery Navigator Streamlit UI over the local imported-resource database."""

from urllib.parse import urlparse

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from sqlmodel import select  # noqa: E402

from src import agent, status  # noqa: E402
from src.database import fetch_pairs, get_session, init_db  # noqa: E402
from src.models import (  # noqa: E402
    HumanNote,
    ImportRun,
    Resource,
    ResourceSource,
    VerificationEvent,
)

st.set_page_config(page_title="Recovery Navigator", page_icon="🧭", layout="wide")

STATE_BADGES = {
    status.FRESH: ":green[✓ fresh]",
    status.OVERDUE: ":orange[? overdue]",
    status.CONFLICTING: ":red[⚠ conflicting]",
    status.UNKNOWN: ":gray[? not directly verified]",
}

METHOD_ICONS = {
    "directory_import": "📄",
    "capacity_dashboard_import": "▦",
    "phone": "☎",
    "email": "✉",
}

EXAMPLE_PROMPTS = [
    "Find opioid treatment resources near Palo Alto for a Veteran who needs MOUD.",
    "Which residential programs have reported SUTS capacity, and how old is it?",
]

TOOL_NARRATION = {
    "search_resources": "Searching the imported resource network",
    "get_resource_evidence": "Pulling the evidence timeline",
    "prioritize_verification": "Adding resources to the verification queue",
    "add_human_note": "Saving clinician note",
}


def bootstrap() -> None:
    if "db_ready" not in st.session_state:
        init_db()
        st.session_state.db_ready = True
    st.session_state.setdefault("chat", [])
    st.session_state.setdefault("result_ids", [])


def load_resource(
    resource_id: int,
) -> tuple[
    Resource | None,
    list[VerificationEvent],
    list[HumanNote],
    list[ResourceSource],
]:
    with get_session() as session:
        resource = session.get(Resource, resource_id)
        events = session.exec(
            select(VerificationEvent).where(
                VerificationEvent.resource_id == resource_id
            )
        ).all()
        notes = session.exec(
            select(HumanNote).where(HumanNote.resource_id == resource_id)
        ).all()
        sources = session.exec(
            select(ResourceSource).where(ResourceSource.resource_id == resource_id)
        ).all()
    return resource, list(events), list(notes), list(sources)


def latest_answered(
    events: list[VerificationEvent], field: str
) -> VerificationEvent | None:
    return next(
        (
            event
            for event in status.events_for_field(events, field)
            if event.outcome == "answered"
        ),
        None,
    )


def evidence_field_line(
    events: list[VerificationEvent], field: str, label: str
) -> str:
    answered = [
        event
        for event in status.events_for_field(events, field)
        if event.outcome == "answered"
    ]
    if not answered:
        return f"**{label}:** :gray[unknown — no explicit source]"
    event = answered[0]
    if status.field_conflict(events, field):
        other = answered[1]
        return (
            f"**{label}:** :red[⚠ conflicting] — {event.value} "
            f"({event.source}, {event.observed_at:%b %d, %Y}) vs "
            f"{other.value} ({other.source}, {other.observed_at:%b %d, %Y})"
        )
    wording = (
        "reported"
        if event.method in status.SOURCE_IMPORT_METHODS
        else "verified"
    )
    metadata = (
        f"{wording} {event.observed_at:%b %d, %Y} · "
        f"{event.source} · {event.confidence} confidence"
    )
    return f"**{label}:** {event.value} — :gray[{metadata}]"


def _source_link(event: VerificationEvent) -> str:
    if not event.source_url:
        return event.source
    host = urlparse(event.source_url).hostname or "source"
    return f"[{event.source}]({event.source_url}) · {host}"


def render_card(resource_id: int) -> None:
    resource, events, notes, sources = load_resource(resource_id)
    if resource is None or not resource.is_active:
        return
    resource_status = status.resource_state(resource, events)
    panel = latest_answered(events, "medi_cal_panel_status")
    capacity_groups = status.latest_claim_groups(
        events, "capacity_dashboard_import"
    )

    with st.container(border=True):
        left, right = st.columns([0.72, 0.28])
        left.markdown(f"**{resource.name}**")
        right.markdown(STATE_BADGES[resource_status])
        location = ", ".join(
            part
            for part in [resource.address, resource.city, resource.state, resource.postal_code]
            if part
        )
        st.caption(
            " · ".join(
                part
                for part in [resource.category, location, resource.phone]
                if part
            )
        )

        st.markdown(
            evidence_field_line(events, "accepting_new_patients", "Accepting new patients")
        )
        st.markdown(evidence_field_line(events, "intake_hours", "Intake hours"))
        st.markdown(
            evidence_field_line(events, "va_community_care", "VA Community Care")
        )
        st.markdown(
            evidence_field_line(events, "medi_cal_panel_status", "Drug Medi-Cal panel")
        )
        if panel:
            st.caption(
                "Drug Medi-Cal panel status is directory-scoped evidence; it does not "
                "establish general acceptance."
            )

        for group in capacity_groups:
            available = group.get("available_capacity")
            if available is None:
                continue
            capacity_text = f"**Reported capacity:** {available.value} available"
            if "contracted_capacity" in group:
                capacity_text += f" / {group['contracted_capacity'].value} contracted"
            if "level_of_care" in group:
                capacity_text += f" · {group['level_of_care'].value}"
            if "geography" in group:
                capacity_text += f" · {group['geography'].value}"
            capacity_text += f" — :gray[as of {available.observed_at:%b %d, %Y}]"
            st.markdown(capacity_text)
        if capacity_groups:
            st.caption(
                "County-reported capacity is not a guarantee of admission or current "
                "bed availability. Source values are shown without correction."
            )

        details = []
        if resource.services:
            details.append("Services: " + ", ".join(resource.services))
        if resource.modalities:
            details.append("Modalities: " + ", ".join(resource.modalities))
        if resource.languages:
            details.append("Languages: " + ", ".join(resource.languages))
        if details:
            st.caption(" · ".join(details))

        action_columns = st.columns([0.28, 0.72])
        if resource.website:
            action_columns[0].link_button("Provider website", resource.website)
        active_sources = sum(source.is_active for source in sources)
        action_columns[1].caption(
            f"{active_sources} active source mapping"
            f"{'s' if active_sources != 1 else ''}"
        )

        with st.expander(
            f"Evidence timeline ({len(events)} claims · {len(notes)} notes)"
        ):
            for note in sorted(notes, key=lambda item: item.created_at, reverse=True):
                st.markdown(
                    f"🗒 **{note.created_at:%b %d, %Y}** — "
                    f"*{note.author_role}*: {note.content}"
                )
            for event in sorted(
                events, key=lambda item: item.observed_at, reverse=True
            ):
                icon = METHOD_ICONS.get(event.method, "•")
                label = event.field.replace("_", " ")
                st.markdown(
                    f"{icon} **Observed {event.observed_at:%b %d, %Y}** — "
                    f"{label}: {event.value} — {_source_link(event)} "
                    f"({event.confidence})"
                )
                if event.created_at.date() != event.observed_at.date():
                    st.caption(f"Imported {event.created_at:%b %d, %Y}")
                if event.transcript:
                    st.markdown(f"> {event.transcript}")

        with st.popover("Add clinician note"):
            role = st.text_input(
                "Author role", "VA social work team", key=f"role_{resource_id}"
            )
            content = st.text_area(
                "Note",
                key=f"note_{resource_id}",
                placeholder="Example: Historically responsive to VA referrals.",
            )
            if st.button("Save note", key=f"save_{resource_id}") and content.strip():
                with get_session() as session:
                    session.add(
                        HumanNote(
                            resource_id=resource_id,
                            author_role=role,
                            content=content.strip(),
                        )
                    )
                    session.commit()
                st.rerun()


def run_agent_with_retry(client, history, on_tool) -> str:
    try:
        return agent.chat_turn(client, history, on_tool)
    except Exception:
        try:
            return agent.chat_turn(client, history, on_tool)
        except Exception as error:
            return (
                "Connection hiccup talking to OpenAI — please try again in a "
                f"moment. ({type(error).__name__})"
            )


def navigator_tab(client) -> None:
    chat_column, result_column = st.columns([0.5, 0.5], gap="large")

    with chat_column:
        st.subheader("Clinician chat")
        with st.expander("Example prompts"):
            for prompt in EXAMPLE_PROMPTS:
                st.code(prompt, language=None)
            if st.button("Search MOUD resources without chat"):
                result = agent.run_search("MOUD")
                st.session_state.result_ids = [
                    resource["id"] for resource in result["resources"]
                ]
                st.session_state.chat.extend(
                    [
                        {"role": "user", "content": "Show MOUD resources."},
                        {
                            "role": "assistant",
                            "content": (
                                f"Found {result['count']} imported MOUD resources. "
                                "Cards show dated evidence and unknown operational facts."
                            ),
                        },
                    ]
                )
                st.rerun()
        for message in st.session_state.chat:
            with st.chat_message(message["role"]):
                st.markdown(message["content"])

    with result_column:
        st.subheader("Resource network")
        if not st.session_state.result_ids:
            with get_session() as session:
                resource_count = len(
                    session.exec(select(Resource).where(Resource.is_active)).all()
                )
            if resource_count:
                st.caption("Search results appear here as evidence-backed cards.")
            else:
                st.info("No imported resources are available yet.")
                st.code("uv run python -m src.ingest --source all", language="bash")
        for resource_id in st.session_state.result_ids:
            render_card(resource_id)

    prompt = st.chat_input("Ask about Santa Clara County addiction-care resources…")
    if not prompt:
        return
    st.session_state.chat.append({"role": "user", "content": prompt})
    with chat_column:
        with st.chat_message("user"):
            st.markdown(prompt)
        with st.chat_message("assistant"):
            if client is None:
                reply = (
                    "Chat requires OPENAI_API_KEY. The database search and imported "
                    "evidence remain available without it."
                )
                st.markdown(reply)
            else:
                with st.status("Working…", expanded=True) as tool_status:

                    def on_tool(name, tool_input):
                        st.markdown(f"{TOOL_NARRATION.get(name, name)} — `{tool_input}`")

                    history = [
                        {"role": message["role"], "content": message["content"]}
                        for message in st.session_state.chat
                    ]
                    reply = run_agent_with_retry(client, history, on_tool)
                    tool_status.update(
                        label="Done", state="complete", expanded=False
                    )
                st.markdown(reply)
    st.session_state.chat.append({"role": "assistant", "content": reply})
    if agent.last_search_ids:
        st.session_state.result_ids = list(agent.last_search_ids)
    st.rerun()


def _latest_runs(runs: list[ImportRun]) -> list[ImportRun]:
    latest: dict[str, ImportRun] = {}
    for run in sorted(runs, key=lambda item: item.started_at, reverse=True):
        latest.setdefault(run.source, run)
    return list(latest.values())


def ops_tab() -> None:
    st.subheader("Verification Ops")
    st.caption(
        "Streamlit reads the local database only. Scheduled imports run outside "
        "the app; no scraper or outreach adapter runs during a rerun."
    )
    st.info(
        "Real outreach is not configured. Prioritized resources are retained as a "
        "queue for a future adapter; prioritizing does not contact a facility."
    )

    with get_session() as session:
        pairs = fetch_pairs(session)
        runs = list(
            session.exec(
                select(ImportRun).order_by(ImportRun.started_at.desc())  # type: ignore[union-attr]
            ).all()
        )
        source_mappings = list(session.exec(select(ResourceSource)).all())
        recent_events = list(
            session.exec(
                select(VerificationEvent)
                .order_by(VerificationEvent.created_at.desc())  # type: ignore[union-attr]
                .limit(12)
            ).all()
        )

    states = {resource.id: status.resource_state(resource, events) for resource, events in pairs}
    queue = status.due_queue(pairs)
    latest_runs = _latest_runs(runs)
    unhealthy = [run for run in latest_runs if run.status != "succeeded"]
    quarantined = sum(run.quarantined_count for run in latest_runs)

    metric_columns = st.columns(4)
    metric_columns[0].metric("Active resources", len(pairs))
    metric_columns[1].metric(
        "Active source records", sum(mapping.is_active for mapping in source_mappings)
    )
    metric_columns[2].metric("Sources needing attention", len(unhealthy))
    metric_columns[3].metric("Latest quarantined rows", quarantined)

    st.markdown("**Source health**")
    if latest_runs:
        source_rows = []
        for run in sorted(latest_runs, key=lambda item: item.source):
            source_rows.append(
                {
                    "Source": run.source,
                    "Status": run.status,
                    "Started": run.started_at.strftime("%Y-%m-%d %H:%M"),
                    "Publication / as of": (
                        run.source_published_at.strftime("%Y-%m-%d")
                        if run.source_published_at
                        else "unknown"
                    ),
                    "Records": run.records_seen,
                    "Changed": run.resources_created
                    + run.resources_updated
                    + run.resources_retired,
                    "Quarantined": run.quarantined_count,
                    "Warnings": len(run.warnings),
                    "Error": run.error,
                }
            )
        st.dataframe(source_rows, width="stretch", hide_index=True)
        for run in latest_runs:
            if run.warnings:
                with st.expander(f"{run.source}: {len(run.warnings)} import warnings"):
                    for warning in run.warnings:
                        st.markdown(f"- {warning}")
    else:
        st.info("No import runs recorded.")
        st.code("uv run python -m src.ingest --source all", language="bash")

    st.markdown("**Verification queue**")
    st.caption(
        "Operational facts from directory/capacity imports remain unknown; source "
        "claims do not refresh this queue."
    )
    queue_rows = []
    for resource, events in queue:
        last_verified = status.last_verified(events)
        queue_rows.append(
            {
                "Priority": "yes" if resource.priority_flag else "",
                "Resource": resource.name,
                "Category": resource.category,
                "Status": states[resource.id],
                "Last direct verification": (
                    last_verified.strftime("%Y-%m-%d") if last_verified else "never"
                ),
                "Cadence": f"{resource.cadence_days}d",
            }
        )
    if queue_rows:
        st.dataframe(queue_rows, width="stretch", hide_index=True)
    else:
        st.success("No resources are currently due.")

    names = {resource.id: resource.name for resource, _ in pairs}
    st.markdown("**Recent imported evidence**")
    if not recent_events:
        st.caption("No evidence claims recorded.")
    for event in recent_events:
        icon = METHOD_ICONS.get(event.method, "•")
        st.caption(
            f"{icon} observed {event.observed_at:%Y-%m-%d} — "
            f"{names.get(event.resource_id, 'retired resource')} — "
            f"{event.field.replace('_', ' ')}: {event.value} ({event.source})"
        )


def main() -> None:
    bootstrap()
    client = agent.get_client()

    with st.sidebar:
        st.markdown("### 🧭 Recovery Navigator")
        st.caption("Santa Clara County attributed resource evidence")
        if client is not None:
            st.success("OpenAI chat connected")
        else:
            st.warning("No OPENAI_API_KEY — chat disabled")
        st.divider()
        with get_session() as session:
            latest_success = session.exec(
                select(ImportRun)
                .where(ImportRun.status == "succeeded")
                .order_by(ImportRun.completed_at.desc())  # type: ignore[union-attr]
            ).first()
        if latest_success and latest_success.completed_at:
            st.caption(
                f"Last import: {latest_success.source} · "
                f"{latest_success.completed_at:%b %d, %Y %H:%M}"
            )
        else:
            st.caption("No successful import recorded")
        st.code("uv run python -m src.ingest --source all", language="bash")

    st.title("Recovery Navigator")
    st.caption("Santa Clara County substance-use treatment resource evidence")
    st.warning(
        "External directory and capacity data are attributed source claims, not "
        "live admission confirmation. Verify time-sensitive facts before referral."
    )

    navigator, operations = st.tabs(["🧭 Navigator", "Verification Ops"])
    with navigator:
        navigator_tab(client)
    with operations:
        ops_tab()


main()
