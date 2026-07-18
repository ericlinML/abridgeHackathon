"""Recovery Navigator — Streamlit UI.

Two tabs: Navigator (clinician chat + resource cards) and Verification Ops
(the scheduled maintenance loop: due queue, cycle runner, activity log).
"""

import streamlit as st
from dotenv import load_dotenv

load_dotenv()

from sqlmodel import select  # noqa: E402

from src import agent, status  # noqa: E402
from src.database import fetch_pairs, get_session  # noqa: E402
from src.models import HumanNote, Resource, VerificationEvent  # noqa: E402
from src.seed import seed  # noqa: E402
from src.verification_runner import CYCLE_CAP, run_cycle  # noqa: E402

st.set_page_config(page_title="Recovery Navigator", page_icon="🧭", layout="wide")

STATE_BADGES = {
    status.FRESH: ":green[✓ fresh]",
    status.OVERDUE: ":orange[? overdue]",
    status.CONFLICTING: ":red[⚠ conflicting]",
    status.UNKNOWN: ":gray[? unknown]",
}

METHOD_ICONS = {"phone_simulated": "📞", "email_simulated": "✉️", "directory_import": "📄"}

DEMO_PROMPTS = [
    "Find opioid treatment resources near Palo Alto for a Veteran who needs "
    "MOUD after discharge.",
    "Prioritize the overdue and conflicting ones for this week's verification cycle.",
]

TOOL_NARRATION = {
    "search_resources": "🔍 Searching the resource network",
    "get_resource_evidence": "📜 Pulling the evidence timeline",
    "prioritize_verification": "⏫ Prioritizing for this week's verification cycle",
    "add_human_note": "🗒 Saving clinician note",
}


def bootstrap() -> None:
    if "db_ready" not in st.session_state:
        seed(reset=False)
        st.session_state.db_ready = True
    st.session_state.setdefault("chat", [])
    st.session_state.setdefault("result_ids", [])
    st.session_state.setdefault("last_cycle", None)


def load_resource(rid: int):
    with get_session() as s:
        r = s.get(Resource, rid)
        events = s.exec(
            select(VerificationEvent).where(VerificationEvent.resource_id == rid)
        ).all()
        notes = s.exec(select(HumanNote).where(HumanNote.resource_id == rid)).all()
    return r, list(events), list(notes)


def field_line(events, fname: str, label: str) -> str:
    answered = [
        e for e in status.events_for_field(events, fname) if e.outcome == "answered"
    ]
    if not answered:
        return f"**{label}:** :gray[unknown — needs verification]"
    e = answered[0]
    if status.field_conflict(events, fname):
        other = answered[1]
        return (
            f"**{label}:** :red[⚠ conflicting] — “{e.value}” "
            f"({e.source}, {e.created_at:%b %d}) vs “{other.value}” "
            f"({other.source}, {other.created_at:%b %d})"
        )
    meta = f"verified {e.created_at:%b %d} · {e.method.replace('_', ' ')} · {e.confidence}"
    return f"**{label}:** {e.value} — :gray[{meta}]"


def render_card(rid: int) -> None:
    r, events, notes = load_resource(rid)
    if r is None:
        return
    state = status.resource_state(r, events)
    with st.container(border=True):
        left, right = st.columns([0.74, 0.26])
        left.markdown(f"**{r.name}**")
        right.markdown(STATE_BADGES[state])
        nd = status.next_due(r, events)
        st.caption(
            f"{r.category} · {r.city} · {r.phone} · checked every "
            f"{r.cadence_days}d · next check {nd:%b %d}"
        )
        st.markdown(field_line(events, "accepting_new_patients", "Accepting new patients"))
        st.markdown(field_line(events, "intake_hours", "Intake hours"))
        st.markdown(field_line(events, "va_community_care", "VA Community Care"))
        st.caption(
            "Services: " + ", ".join(r.services) + " · Insurance: " + ", ".join(r.insurance)
        )
        with st.expander(f"Evidence timeline ({len(events)} events · {len(notes)} notes)"):
            for n in sorted(notes, key=lambda n: n.created_at, reverse=True):
                st.markdown(f"🗒 **{n.created_at:%b %d}** — *{n.author_role}*: {n.content}")
            for e in sorted(events, key=lambda e: e.created_at, reverse=True):
                icon = METHOD_ICONS.get(e.method, "•")
                if e.outcome == "no_answer":
                    st.markdown(f"{icon} **{e.created_at:%b %d}** — :orange[{e.value}]")
                    continue
                st.markdown(
                    f"{icon} **{e.created_at:%b %d}** — {e.field.replace('_', ' ')}: "
                    f"{e.value} — {e.source} ({e.confidence})"
                )
                if e.transcript:
                    st.caption("Simulated call · demo mode")
                    st.markdown(f"> {e.transcript}")
        with st.popover("➕ Add clinician note"):
            role = st.text_input("Author role", "VA social work team", key=f"role_{rid}")
            content = st.text_area(
                "Note",
                key=f"note_{rid}",
                placeholder="e.g., Historically responsive to VA referrals.",
            )
            if st.button("Save note", key=f"save_{rid}") and content.strip():
                with get_session() as s:
                    s.add(
                        HumanNote(
                            resource_id=rid, author_role=role, content=content.strip()
                        )
                    )
                    s.commit()
                st.rerun()


def run_agent_with_retry(client, history, on_tool) -> str:
    try:
        return agent.chat_turn(client, history, on_tool)
    except Exception:
        try:
            return agent.chat_turn(client, history, on_tool)
        except Exception as err:  # graceful stage fallback
            return (
                "⚠️ Connection hiccup talking to Claude — please try again in a "
                f"moment. ({type(err).__name__})"
            )


def navigator_tab(client) -> None:
    col_chat, col_results = st.columns([0.52, 0.48], gap="large")

    with col_chat:
        st.subheader("Clinician chat")
        with st.expander("Demo prompts"):
            for p in DEMO_PROMPTS:
                st.code(p, language=None)
            if st.button("Offline fallback — run the MOUD search without chat"):
                result = agent.run_search("MOUD")
                st.session_state.result_ids = [r["id"] for r in result["resources"]]
                by_state = ", ".join(
                    f"{v} {k}" for k, v in sorted(result["by_state"].items())
                )
                st.session_state.chat.append(
                    {"role": "user", "content": "(offline fallback) Show MOUD resources."}
                )
                st.session_state.chat.append(
                    {
                        "role": "assistant",
                        "content": (
                            f"MOUD search: {result['count']} resources — {by_state}. "
                            "Cards are on the right (offline fallback, no LLM)."
                        ),
                    }
                )
                st.rerun()
        for msg in st.session_state.chat:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

    with col_results:
        st.subheader("Resource network")
        if not st.session_state.result_ids:
            st.caption("Search results appear here as cards with verification status.")
        for rid in st.session_state.result_ids:
            render_card(rid)

    prompt = st.chat_input("Ask about addiction-care resources…")
    if prompt:
        st.session_state.chat.append({"role": "user", "content": prompt})
        with col_chat:
            with st.chat_message("user"):
                st.markdown(prompt)
            with st.chat_message("assistant"):
                if client is None:
                    reply = (
                        "⚠️ Chat requires an Anthropic API key. Copy `.env.example` "
                        "to `.env`, add `ANTHROPIC_API_KEY`, and restart. (The "
                        "Verification Ops cycle still works offline.)"
                    )
                    st.markdown(reply)
                else:
                    with st.status("Working…", expanded=True) as tool_status:

                        def on_tool(name, tool_input):
                            label = TOOL_NARRATION.get(name, name)
                            st.markdown(f"{label} — `{tool_input}`")

                        history = [
                            {"role": m["role"], "content": m["content"]}
                            for m in st.session_state.chat
                        ]
                        reply = run_agent_with_retry(client, history, on_tool)
                        tool_status.update(label="Done", state="complete", expanded=False)
                    st.markdown(reply)
        st.session_state.chat.append({"role": "assistant", "content": reply})
        if agent.last_search_ids:
            st.session_state.result_ids = list(agent.last_search_ids)
        st.rerun()


def ops_tab(client) -> None:
    st.subheader("Verification Ops — the maintenance loop")
    st.caption(
        "Resources are re-verified on a cadence: weekly for bed/slot-volatile "
        "programs (OTPs, residential, recovery residences), monthly for stable "
        f"ones. Each cycle contacts up to {CYCLE_CAP} resources — prioritized "
        "first, then most overdue. In production this runs on a schedule; here "
        "you trigger it, time-compressed."
    )

    if st.button("▶ Run this week's verification cycle (simulated)", type="primary"):
        with st.status("Running verification cycle…", expanded=True) as cyc:

            def progress(stage: str, name: str) -> None:
                lines = {
                    "calling": f"☎ Calling **{name}** — *simulated*",
                    "extracting": "&nbsp;&nbsp;⤷ extracting structured fields from transcript",
                    "recording": "&nbsp;&nbsp;⤷ writing verification events",
                    "done": "&nbsp;&nbsp;:green[✓ verified]",
                    "no_answer": "&nbsp;&nbsp;:orange[⚠ no answer — attempt logged]",
                }
                st.markdown(lines[stage], unsafe_allow_html=True)

            results = run_cycle(client, progress)
            cyc.update(
                label=f"Cycle complete — {len(results)} resources contacted",
                state="complete",
                expanded=False,
            )
        st.session_state.last_cycle = results

    if st.session_state.last_cycle:
        with st.container(border=True):
            st.markdown("**Last cycle results**")
            for res in st.session_state.last_cycle:
                if res.outcome == "answered":
                    badge = (
                        "Claude extraction" if res.extraction == "llm" else "offline fallback"
                    )
                    fields = "; ".join(
                        f"{k.replace('_', ' ')}: {v}" for k, v in res.fields.items()
                    )
                    st.markdown(
                        f":green[✓] **{res.resource_name}** — {fields}  \n"
                        f":gray[{badge} · simulated call · demo mode]"
                    )
                else:
                    st.markdown(
                        f":orange[⚠] **{res.resource_name}** — no answer, attempt logged"
                    )

    with get_session() as s:
        pairs = fetch_pairs(s)
        recent = s.exec(
            select(VerificationEvent)
            .order_by(VerificationEvent.created_at.desc())  # type: ignore[union-attr]
            .limit(10)
        ).all()
    states = {r.id: status.resource_state(r, ev) for r, ev in pairs}
    queue = status.due_queue(pairs)
    names = {r.id: r.name for r, _ in pairs}

    vals = list(states.values())
    m1, m2, m3, m4 = st.columns(4)
    m1.metric("Resources tracked", len(pairs))
    m2.metric("Due for verification", len(queue))
    m3.metric("Fresh", vals.count(status.FRESH))
    m4.metric(
        "Conflicting / overdue",
        vals.count(status.CONFLICTING) + vals.count(status.OVERDUE),
    )

    st.markdown(f"**Due queue** — next cycle processes the top {CYCLE_CAP}, prioritized first")
    rows = []
    for r, ev in queue:
        lv = status.last_verified(ev)
        rows.append(
            {
                "": "★" if r.priority_flag else "",
                "Resource": r.name,
                "Category": r.category,
                "State": states[r.id],
                "Cadence": f"{r.cadence_days}d",
                "Last verified": f"{lv:%Y-%m-%d}" if lv else "never",
                "Next due": f"{status.next_due(r, ev):%Y-%m-%d}",
            }
        )
    if rows:
        st.dataframe(rows, use_container_width=True, hide_index=True)
    else:
        st.success("Nothing due — the network is fully fresh.")

    st.markdown("**Recent verification activity**")
    for e in recent:
        icon = METHOD_ICONS.get(e.method, "•")
        st.caption(
            f"{icon} {e.created_at:%b %d %H:%M} — {names.get(e.resource_id, '?')} — "
            f"{e.field.replace('_', ' ')}: {e.value} ({e.source})"
        )


def main() -> None:
    bootstrap()
    client = agent.get_client()

    with st.sidebar:
        st.markdown("### 🧭 Recovery Navigator")
        st.caption("Continuously verified addiction-care network")
        if client is not None:
            st.success("Claude connected", icon="✅")
        else:
            st.warning(
                "No ANTHROPIC_API_KEY — chat disabled; verification cycle uses "
                "offline fallback extraction.",
                icon="⚠️",
            )
        st.divider()
        if st.button("🔄 Reset demo data"):
            seed(reset=True)
            for key in ("chat", "result_ids", "last_cycle"):
                st.session_state.pop(key, None)
            st.rerun()
        st.caption(
            "Restores the pristine demo state "
            "(3 fresh / 2 conflicting / 2 overdue on the MOUD search)."
        )

    st.title("Recovery Navigator")
    st.caption(
        "Continuously verified addiction-care network — Santa Clara County · "
        "VA Palo Alto catchment"
    )
    st.warning(
        "🧪 Demo system — organization names are real Santa Clara County "
        "providers, but **all statuses, phone numbers, transcripts, and "
        "outreach are synthetic/simulated**. Not for clinical use.",
        icon=None,
    )

    tab_nav, tab_ops = st.tabs(["🧭 Navigator", "🔄 Verification Ops"])
    with tab_nav:
        navigator_tab(client)
    with tab_ops:
        ops_tab(client)


main()
