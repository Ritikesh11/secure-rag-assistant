from pathlib import Path
from html import escape
from dataclasses import asdict
import sqlite3

import streamlit as st

from app.audit import FeedbackEvent, append_feedback_event
from app.admin import (
    deactivate_user,
    parse_departments,
    upsert_user,
    reset_password,
    upload_and_index,
)
from app.auth import authenticate, get_user_by_email, list_demo_credentials
from app.config import get_settings
from app.dashboard import read_log_rows, daily_summary, today_estimated_cost, export_log_csv
from app.health import collect_health_checks
from app.ingest import ingest
from app.rag import RagService, RetrievedSource, is_document_listing_request
from app.rbac import Classification, UserProfile, load_user_records
from app.storage import SQLiteStore
from app.history import ChatHistory, ConversationNotFound
from app.presentation import chat_markdown, clean_answer, filter_documents
from app.quota import ChatRateLimited


def _login_view() -> UserProfile | None:
    st.title("Secure RAG Assistant")
    st.caption("Northstar Analytics")

    with st.form("login_form"):
        email = st.text_input("Email")
        password = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Sign in")

    if submitted:
        user = authenticate(email, password)
        if user:
            st.session_state.user_email = user.email
            st.session_state.auth_version = user.auth_version
            st.session_state.messages = []
            st.session_state.pop("workspace_view", None)
            st.rerun()
        st.error("Invalid email or password.")

    if get_settings().demo_mode:
        with st.expander("Synthetic demo accounts"):
            for credential in list_demo_credentials():
                st.code(f"{credential.email} / {credential.demo_password}", language=None)

    return None


def _apply_chat_layout() -> None:
    st.markdown(
        """
        <style>
        .stMainBlockContainer {padding-top: 1.5rem;}
        h1 {font-size: 1.8rem !important; line-height: 1.3; letter-spacing: 0 !important;}
        h2 {font-size: 1.25rem !important; letter-spacing: 0 !important;}
        h3 {font-size: 1.1rem !important; letter-spacing: 0 !important;}
        [data-testid="stChatMessage"] {min-width: 0;}
        [data-testid="stChatMessageContent"] {min-width: 0; overflow-wrap: anywhere;}
        [data-testid="stChatMessageContent"] p {font-size: 1rem;}
        [data-testid="stDownloadButton"] button {white-space: normal;}
        </style>
        """,
        unsafe_allow_html=True,
    )


def _current_user() -> UserProfile | None:
    email = st.session_state.get("user_email")
    if not email:
        return None

    user = get_user_by_email(email)
    if not user or user.auth_version != st.session_state.get("auth_version", 0):
        st.session_state.pop("user_email", None)
        st.session_state.messages = []
        return None
    return user


def _normalize_chat_answer(answer: str) -> str:
    return clean_answer(answer)


def _clear_chat() -> None:
    st.session_state.messages = []
    st.session_state.pop("conversation_id", None)
    st.session_state["workspace_view"] = "Chat"
    for key in list(st.session_state):
        if key.startswith(("feedback_", "saved_chat_choice_")) or key in {"chat_prompt", "chat_filter"}:
            st.session_state.pop(key, None)


def _open_saved_chat(settings, user, key):
    identifier = st.session_state.get(key)
    if not identifier:
        _clear_chat()
        return
    try:
        saved = ChatHistory(settings).load(identifier, user)
    except (ConversationNotFound, PermissionError):
        _clear_chat()
        return
    st.session_state["conversation_id"] = identifier
    st.session_state["messages"] = saved["messages"]
    st.session_state["workspace_view"] = "Chat"
    for name in list(st.session_state):
        if name.startswith("feedback_"):
            st.session_state.pop(name, None)


def _render_saved_chats(settings, user):
    history = ChatHistory(settings)
    term = st.session_state.get("chat_filter", "")
    chats = history.list(user, search=term)
    current = st.session_state.get("conversation_id", "")
    if not chats and not term and not current:
        return
    st.text_input("Search chats", key="chat_filter", max_chars=200, icon=":material/search:")
    if not chats and term:
        st.caption("No matching conversations.")
    titles = {chat["id"]: chat["title"] for chat in chats}
    options = [""] + list(titles)
    key = "saved_chat_choice_" + (current or "new")
    st.selectbox("Saved chats", options, index=options.index(current) if current in options else 0,
                 format_func=lambda value: titles.get(value, "New chat"), key=key,
                 on_change=_open_saved_chat, args=(settings, user, key))
    if current:
        try:
            transcript = history.transcript(current, user)
        except (PermissionError, ConversationNotFound):
            return
        st.download_button("Download chat", transcript, file_name="conversation.txt",
                           mime="text/plain", icon=":material/download:", on_click="ignore")
        with st.popover("Delete current chat", icon=":material/delete:"):
            if st.button("Confirm deletion", key="confirm_delete", type="primary"):
                history.delete(current, user)
                st.session_state.messages = []
                st.session_state.pop("conversation_id", None)
                st.rerun()


def _render_profile_card(user: UserProfile) -> None:
    initials = "".join(part[0] for part in (user.display_name or user.email).split()[:2]).upper()
    badges = " ".join(
        f'<span style="display:inline-block;padding:2px 6px;border:1px solid #999;border-radius:4px;margin:2px;">{escape(d.title())}</span>'
        for d in user.departments
    )
    st.markdown(
        f"""
        <div style="border:1px solid rgba(128,128,128,.25);border-radius:8px;padding:14px;margin-bottom:12px;">
          <div style="display:flex;gap:10px;align-items:center;">
            <div style="width:42px;height:42px;flex-shrink:0;border-radius:50%;display:flex;align-items:center;justify-content:center;background:#1f6feb;color:white;font-weight:700;">
              {escape(initials)}
            </div>
            <div style="min-width:0;overflow-wrap:anywhere;">
              <div style="font-weight:700;overflow-wrap:anywhere;">{escape(user.display_name or user.email)}</div>
              <div style="font-size:13px;opacity:.75;">{escape(user.title or user.role.title())}</div>
            </div>
          </div>
          <div style="font-size:13px;margin-top:12px;opacity:.85;overflow-wrap:anywhere;">{escape(user.email)}</div>
          <div style="font-size:13px;margin-top:6px;"><b>{escape(user.role.title())}</b></div>
          <div style="font-size:13px;">{badges}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _render_dashboard(settings, service: RagService) -> None:
    user = _current_user()
    if not user or not user.can_view_monitoring:
        return
    usage_rows = read_log_rows(settings.db_path, "usage", limit=None)
    audit_rows = read_log_rows(settings.db_path, "audit", limit=None)
    feedback_rows = read_log_rows(settings.db_path, "feedback", limit=None)

    usage_col, audit_col, feedback_col = st.columns(3)
    daily_cost = today_estimated_cost(usage_rows)
    usage_col.metric("Today's Estimated Cost", f"${daily_cost:.6f}")
    audit_col.metric("Audit Events", len(audit_rows))
    feedback_col.metric("Feedback Items", len(feedback_rows))

    st.caption(
        "Estimates use published token prices; they are not billed charges. Local answers use no API tokens. Dates: America/New_York."
    )
    trend = daily_summary(usage_rows, audit_rows, feedback_rows)
    if not trend.empty:
        for label, columns in [
            ("Daily Requests", ["requests"]),
            ("Daily API Tokens", ["tokens"]),
            ("Daily Estimated Cost", ["estimated_cost_usd"]),
            ("Daily Active Users", ["active_users"]),
            ("Daily Feedback", ["helpful", "needs_work"]),
        ]:
            st.subheader(label)
            st.line_chart(trend[columns])
    if daily_cost >= settings.cost_alert_daily_usd:
        st.warning(f"Estimated cost is above alert threshold: ${settings.cost_alert_daily_usd:.2f}")

    st.subheader("Health")
    for check in collect_health_checks(settings, service.collection_count()):
        icon = "OK" if check.ok else "Needs attention"
        st.caption(f"{icon}: {check.name} - {check.detail}")

    from app.telemetry import performance_summary, quality_summary

    summary = quality_summary(settings, user)
    st.subheader("Answer quality")
    st.caption("Saved conversations only. Deleted chats are excluded.")
    st.dataframe([{"Outcome": key.replace("_", " ").title(), "Count": value}
                  for key, value in summary.items() if key not in
                  {"planner_calls", "rejected_plans", "planner_errors", "planner_tokens"}],
                 hide_index=True, width="stretch")
    st.caption("All recorded planner calls, including deleted chats")
    for column, key in zip(st.columns(4), ("planner_calls", "rejected_plans", "planner_errors", "planner_tokens")):
        column.metric(key.replace("_", " ").title(), summary[key])

    st.subheader("Request Performance")
    performance = performance_summary(settings)
    if performance:
        st.dataframe(performance, use_container_width=True)
        st.caption("Most recent 10,000 timing records. HTTP and RAG operations are separate; failures are exceptions or HTTP 5xx.")
    else:
        st.caption("No request timings yet.")

    st.subheader("Recent Audit Events")
    if audit_rows:
        st.dataframe(audit_rows, use_container_width=True)
    else:
        st.info("No audit events yet. Ask the chatbot a question to create one.")

    st.subheader("Recent Usage")
    if usage_rows:
        st.dataframe(usage_rows, use_container_width=True)
    else:
        st.info("No usage events yet.")

    st.subheader("Feedback")
    if feedback_rows:
        st.dataframe(feedback_rows, use_container_width=True)
    else:
        st.info("No feedback submitted yet.")
    if user.can_manage_users:
        st.subheader("Export Logs")
        for name in ["Audit", "Usage", "Feedback"]:
            st.download_button(
                f"Download {name} CSV",
                export_log_csv(settings.db_path, user, kind=name.lower()),
                file_name=f"{name.lower()}.csv",
                mime="text/csv",
                key=f"export_{name}",
            )


def _render_admin(settings) -> None:
    actor = _current_user()
    if not actor or not actor.can_manage_users:
        return
    st.subheader("User Management")
    records = load_user_records(settings.db_path)
    st.dataframe(
        [
            {
                "email": record["email"],
                "name": record.get("display_name", ""),
                "title": record.get("title", ""),
                "role": record.get("role", ""),
                "departments": ", ".join(record.get("departments", [])),
                "active": record.get("active", True),
            }
            for record in records.values()
        ],
        use_container_width=True,
    )

    with st.expander("Add or edit user"):
        with st.form("upsert_user"):
            email = st.text_input("Email")
            display_name = st.text_input("Display name")
            title = st.text_input("Title")
            role = st.selectbox("Role", ["employee", "admin", "executive"])
            departments = st.text_input("Departments", value="finance")
            password = st.text_input("New password", type="password")
            active = st.checkbox("Active", value=True)
            submitted = st.form_submit_button("Save user")
        if submitted:
            try:
                upsert_user(
                    settings.db_path,
                    email=email,
                    display_name=display_name,
                    title=title,
                    role=role,
                    departments=parse_departments(departments),
                    active=active,
                    password=password or None,
                    actor=actor,
                )
                st.success("User saved. They can sign in after refresh.")
            except (ValueError, PermissionError) as exc:
                st.error(str(exc))

    with st.expander("Deactivate user"):
        email_to_disable = st.selectbox("User", sorted(records.keys()), key="disable_user_email")
        if st.button("Deactivate selected user"):
            try:
                deactivate_user(settings.db_path, email_to_disable, actor=actor)
                st.success("User deactivated.")
            except (ValueError, PermissionError) as exc:
                st.error(str(exc))

    with st.expander("Reset user password"):
        with st.form("reset_password"):
            reset_email = st.selectbox("Account", sorted(records), key="reset_email")
            admin_password = st.text_input("Your current administrator password", type="password")
            new_password = st.text_input(
                "Replacement password (12-128 characters)", type="password"
            )
            confirm_password = st.text_input("Confirm replacement password", type="password")
            reset_submitted = st.form_submit_button("Reset password")
        if reset_submitted:
            try:
                if not authenticate(actor.email, admin_password):
                    raise ValueError("Administrator verification failed.")
                if new_password != confirm_password:
                    raise ValueError("Replacement passwords do not match.")
                reset_password(settings.db_path, reset_email, new_password, actor=actor)
                st.success("Password reset. Existing sessions expire on their next interaction.")
            except (ValueError, PermissionError) as exc:
                st.error(str(exc))

    st.subheader("Document Upload")
    uploaded_file = st.file_uploader(
        "Upload .txt, .md, or .pdf", type=["txt", "md", "pdf"], max_upload_size=10
    )
    doc_department = st.selectbox(
        "Department",
        ["company", "finance", "hr", "marketing", "engineering", "legal", "executive"],
    )
    doc_classification = st.selectbox(
        "Classification",
        [item.value for item in Classification],
        index=1,
    )
    with st.expander("Version details"):
        family = st.text_input("Document family key", key="upload_family")
        version = st.number_input("Version", min_value=1, max_value=100000, value=1, step=1)
        owner = st.text_input("Document owner", value="Operations")
        effective = st.date_input("Effective from")
        until = st.date_input("Effective until (exclusive)", value=None)
        lifecycle = st.selectbox("Document status", ["active", "archived", "draft"])
    if st.button("Save and index document", disabled=uploaded_file is None):
        try:
            path, count = upload_and_index(
                settings,
                uploaded_file,
                department=doc_department,
                classification=doc_classification,
                actor=actor,
                version_metadata=dict(document_key=family, version=int(version), owner=owner,
                    effective_from=effective, effective_until=until, status=lifecycle) if family else None,
            )
            st.success(f"Saved {path.name}; indexed {count} chunks from this document.")
            st.info("Ask for the document by title, topic, department, or file name.")
        except (ValueError, RuntimeError, PermissionError) as exc:
            st.error(str(exc))
    _render_reviews(settings, actor)


def _render_reviews(settings, actor):
    import json
    from app.reviews import ReviewQueue

    st.subheader("Answer Review")
    status = st.selectbox("Review status", ["open", "triaged", "resolved", "all"])
    queue = ReviewQueue(settings)
    reviews = queue.list(actor, status)
    if not reviews:
        st.caption("No matching reviews.")
    for row in reviews:
        with st.expander(chat_markdown(f"#{row['id']} | {row['question'][:90]}")):
            st.caption(f"{row['status']} | Request {row['request_id']}")
            st.markdown(chat_markdown(row["answer"]))
            st.text(row["reason"] or "No additional feedback.")
            st.dataframe(row["sources"], use_container_width=True)
            with st.form(f"review_form_{row['id']}"):
                state = st.selectbox("Status", ["open", "triaged", "resolved"],
                    index=["open", "triaged", "resolved"].index(row["status"]), key=f"review_state_{row['id']}")
                notes = st.text_area("Review notes", value=row["notes"], max_chars=2000)
                submitted = st.form_submit_button("Save review", icon=":material/save:")
            if submitted:
                try:
                    queue.update(actor, row["id"], state, notes)
                    st.toast("Review saved.")
                    st.rerun()
                except (ValueError, PermissionError) as exc:
                    st.error(str(exc))
            st.download_button("Export regression candidate", json.dumps(queue.candidate(actor, row["id"]), indent=2),
                file_name=f"review-{row['id']}-candidate.json", mime="application/json",
                key=f"review_export_{row['id']}", icon=":material/download:")


def _source_title(source: RetrievedSource) -> str:
    source_path = Path(source.source)
    return source.title or source_path.stem.replace("-", " ").replace("_", " ").title()


def _render_source_download(
    source: RetrievedSource, key_suffix: str, show_preview: bool, compact=False
) -> None:
    source_path = Path(source.source)
    user = _current_user()
    from app.rbac import can_access_document
    from app.ingest import parse_metadata

    if not user or not can_access_document(
        user, {"department": source.department, "classification": source.classification}
    ):
        return
    title = _source_title(source)
    details, actions = st.columns([3, 1], vertical_alignment="center") if compact else (st, st)
    details.markdown(f"**{chat_markdown(title)}**")
    details.caption(f"{source.department} / {source.classification}")
    if source.evidence_id:
        details.caption(source.evidence_id)
    if source.version:
        details.caption(chat_markdown(f"v{source.version} | {source.status} | {source.effective_from} | {source.owner}"))
    if source.page:
        details.caption(chat_markdown(f"{title} | Page {source.page}"))

    if source.distance is not None and user.can_view_monitoring:
        details.caption(f"Retrieval distance: {source.distance:.3f}")

    if show_preview:
        details.code(source.text[:1000], language=None, wrap_lines=True)

    allowed_roots = [get_settings().sample_docs_dir.resolve(), get_settings().upload_dir.resolve()]
    safe_path = any(source_path.resolve().is_relative_to(root) for root in allowed_roots)
    if (
        safe_path
        and source_path.is_file()
        and can_access_document(user, parse_metadata(source_path))
    ):
        actions.download_button(
            "Download document",
            data=source_path.read_bytes(),
            file_name=source_path.name,
            mime="application/pdf" if source_path.suffix.lower() == ".pdf" else "text/plain",
            icon=":material/download:",
            key=f"download_{source.source}_{source.page}_{key_suffix}",
        )


def _chat_placeholder(user: UserProfile) -> str:
    return "What would you like to know?"


def _render_chat(user: UserProfile, service: RagService, settings) -> None:
    identifier = st.session_state.get("conversation_id")
    if identifier:
        try:
            st.session_state.messages = ChatHistory(settings).load(identifier, user)["messages"]
        except (ConversationNotFound, PermissionError):
            _clear_chat()
            st.info("This conversation is no longer available.")
    if "messages" not in st.session_state:
        st.session_state.messages = []
    if not st.session_state.messages:
        from app.presentation import starters

        st.subheader("What would you like to know?")
        for i, prompt in enumerate(starters(user)):
            if st.button(prompt, key=f"starter_{i}", icon=":material/arrow_outward:"):
                _submit_question(prompt, user, service, settings)
    for message_index, message in enumerate(st.session_state.messages):
        with st.chat_message(message["role"]):
            sources = [RetrievedSource(**source) for source in message.get("sources", [])]
            st.markdown(chat_markdown(clean_answer(message["content"], sources)))
            if message["role"] == "assistant":
                if message.get("mode"):
                    label = {"live_llm": "Live LLM answer", "local_calculation": "Calculated from reports"}.get(
                        message["mode"], "Local extractive answer")
                    if message.get("error_code"):
                        label += " | " + {"daily_quota":"Daily model limit reached",
                            "invalid_evidence":"Supporting quote validation failed",
                            "empty_response":"Model returned an empty answer"}.get(
                                message["error_code"], "Online model unavailable")
                    st.caption(label)
                if user.can_view_monitoring and message.get("usage"):
                    usage = message["usage"]
                    st.caption(
                        f"Tokens: {usage['prompt_tokens'] + usage['completion_tokens']} | Estimated cost: ${usage['cost_usd']:.6f}"
                    )
                evidence = (message.get("usage") or {}).get("evidence", [])
                if evidence:
                    with st.expander("Supporting passages"):
                        for item in evidence:
                            label = f"{item['source_id']} | {item['title']}"
                            if item.get("page"):
                                label += f" | Page {item['page']}"
                            if item.get("version"):
                                label += f" | v{item['version']}"
                            st.caption(chat_markdown(label))
                            st.markdown(chat_markdown(item["claim"]))
                            st.text(item["quote"])
                if sources:
                    source_label = "Source documents"
                    if message.get("dialogue", {}).get("response_type") == "clarification":
                        source_label = "Related documents"
                    elif len(sources) == 1:
                        source_label = f"Source: {_source_title(sources[0])}"
                        if sources[0].page:
                            source_label += f" | Page {sources[0].page}"
                    with st.expander(chat_markdown(source_label), expanded=message.get("listing", False)):
                        for source_index, source in enumerate(sources):
                            _render_source_download(
                                source,
                                f"history_{message_index}_{source_index}",
                                not message.get("listing", False),
                            )
                if message.get("question"):
                    rating = st.feedback(
                        "thumbs",
                        key=f"feedback_{message_index}",
                        disabled=message.get("rated", False),
                    )
                    if rating is not None and not message.get("rated", False):
                        value = "helpful" if rating == 1 else "needs_work"
                        if identifier and message.get("turn_id"):
                            ChatHistory(settings).feedback(identifier, message["turn_id"], user, value)
                        else:
                            append_feedback_event(
                                settings.db_path,
                                FeedbackEvent(user.email, message["question"], message["content"], value),
                            )
                        message["rated"] = True
                        st.toast("Feedback saved.")
                        st.rerun()
                    if message.get("review") and identifier and message.get("turn_id"):
                        with st.expander("Feedback details"):
                            with st.form(f"feedback_details_{message['turn_id']}"):
                                reason = st.text_area("What needs improvement?", value=message["review"]["reason"], max_chars=1000)
                                submitted = st.form_submit_button("Save feedback details", icon=":material/save:")
                            if submitted:
                                try:
                                    ChatHistory(settings).feedback_reason(identifier, message["turn_id"], user, reason)
                                    st.toast("Feedback details saved.")
                                    st.rerun()
                                except ValueError as exc:
                                    st.error(str(exc))
                if message_index == len(st.session_state.messages) - 1:
                    options = message.get("dialogue", {}).get("options", [])
                    for n, option in enumerate(options[:4]):
                        if st.button(chat_markdown(option["label"]), key=f"option_{message_index}_{n}",
                                     icon=":material/subdirectory_arrow_right:"):
                            _submit_question(("first", "second", "third", "fourth")[n], user, service, settings)


def _submit_question(question, user, service, settings):
    st.session_state.messages.append({"role": "user", "content": question})
    with st.chat_message("user"):
        st.markdown(chat_markdown(question))
    with st.spinner("Searching company knowledge..."):
        try:
            saved = ChatHistory(settings)
            current_id = st.session_state.get("conversation_id")
            history = saved.load(current_id, user)["messages"] if current_id else []
            response = service.ask(question, user, history=history)
            identifier, turn = saved.save_turn(
                user, question, response, identifier=st.session_state.get("conversation_id"),
                listing=is_document_listing_request(question),
            )
            st.session_state["conversation_id"] = identifier
        except (ConversationNotFound, PermissionError):
            _clear_chat()
            st.warning("Please start a new chat.")
            return
        except ChatRateLimited:
            st.session_state.messages.pop()
            st.warning("Too many chat requests. Please retry shortly.")
            return
        except Exception:
            st.session_state.messages.pop()
            st.error("The question could not be completed. Please retry.")
            return
    st.session_state.messages.append(
        {
            "role": "assistant",
            "content": response.answer,
            "question": question,
            "sources": [asdict(source) for source in response.sources],
            "mode": response.usage.mode if response.usage else None,
            "error_code": response.usage.error_code if response.usage else None,
            "usage": asdict(response.usage) if response.usage else None,
            "listing": is_document_listing_request(question),
            "turn_id": turn,
            "request_id": response.request_id,
            "dialogue": response.dialogue,
        }
    )
    st.rerun()


def _render_documents(user, service):
    documents = service.list_documents("", user).sources
    query = st.text_input(
        "Search documents", key="document_query", placeholder="Title or file name"
    )
    with st.container(horizontal=True):
        department = st.selectbox(
            "Department",
            ["All departments"] + sorted({s.department for s in documents}),
            key="document_department",
        )
        file_type = st.selectbox(
            "File type",
            ["All types"] + sorted({Path(s.source).suffix.lower() for s in documents}),
            key="document_type",
        )
    matches = filter_documents(documents, query, department, file_type)
    st.caption(f"{len(matches)} document{'s' if len(matches) != 1 else ''}")
    if not matches:
        st.info("No matching documents.")
    for index, source in enumerate(matches):
        _render_source_download(source, f"library_{index}", False, compact=True)
        st.divider()


def run() -> None:
    st.set_page_config(page_title="Secure RAG Assistant", page_icon="N", layout="wide")
    _apply_chat_layout()
    settings = get_settings()
    from app.bootstrap import initialize_users

    try:
        initialize_users(settings)
    except (ValueError, OSError, sqlite3.Error):
        st.error(
            "Local storage could not be initialized. Run python -m app.migrate and check the error before retrying."
        )
        return

    user = _current_user()
    if not user:
        _login_view()
        return

    st.title("Secure RAG Assistant")
    st.caption("Northstar Analytics")

    with st.sidebar:
        _render_profile_card(user)
        st.button(
            "New chat",
            key="new_chat",
            icon=":material/add:",
            on_click=_clear_chat,
            use_container_width=True,
        )
        _render_saved_chats(settings, user)
        if st.button("Sign out", icon=":material/logout:", use_container_width=True):
            _clear_chat()
            st.session_state.pop("user_email", None)
            st.session_state.pop("workspace_view", None)
            for key in list(st.session_state):
                if key.startswith("document_"):
                    st.session_state.pop(key, None)
            st.rerun()
        if user.can_view_monitoring:
            st.divider()
            st.caption(f"Model: {settings.groq_model}")

    service = RagService(settings)
    if not service.collection_count():
        try:
            with st.spinner("Preparing the synthetic document index..."):
                ingest(settings.sample_docs_dir)
                if settings.upload_dir.exists():
                    ingest(settings.upload_dir)
        except Exception:
            st.error(
                "The document index is not ready. Run python -m app.bootstrap --index and check local logs."
            )
            return

    from app.search import ensure_keyword_index

    if settings.retrieval_mode != "vector":
        # Only a populated, real index needs a one-time lexical backfill.
        with SQLiteStore(settings.db_path).connection() as connection:
            indexed = connection.execute("SELECT 1 FROM search_chunks LIMIT 1").fetchone()
        if not indexed and settings.chroma_dir.exists():
            ensure_keyword_index(settings)

    labels = ["Chat", "Documents"]
    if user.can_view_monitoring:
        labels.append("Monitoring")
    if user.can_manage_users or user.can_manage_documents:
        labels.append("Admin")
    if st.session_state.get("workspace_view") not in labels:
        st.session_state["workspace_view"] = "Chat"
    tabs = st.tabs(labels, key="workspace_view", on_change="rerun")
    for label, tab in zip(labels, tabs, strict=True):
        if not tab.open:
            continue
        with tab:
            if label == "Chat":
                _render_chat(user, service, settings)
            elif label == "Documents":
                _render_documents(user, service)
            elif label == "Monitoring":
                _render_dashboard(settings, service)
            elif label == "Admin":
                _render_admin(settings)
    # Root placement lets Streamlit pin the composer and track sidebar resizing.
    if tabs[0].open:
        question = st.chat_input(_chat_placeholder(user), key="chat_prompt", max_chars=2000)
        if question:
            _submit_question(question, user, service, settings)
