"""Web page for SQL Copilot. It only calls the /ask API, so every safety check stays there.

Usage: start the API (uvicorn app.main:app), then: streamlit run streamlit_app.py
Set SQL_COPILOT_API to use an API somewhere other than http://127.0.0.1:8000.
"""
import os

import httpx
import pandas as pd
import streamlit as st

from scripts.demo import DEMO_STEPS

API_URL = os.environ.get("SQL_COPILOT_API", "http://127.0.0.1:8000").rstrip("/")
ID_COLUMNS = {"customer_id", "stock_code", "invoice_no"}


def ask(question: str) -> dict:
    """POST the question to the API. Failures come back as an 'error' response."""
    try:
        resp = httpx.post(f"{API_URL}/ask", json={"question": question}, timeout=120)
        resp.raise_for_status()
        return resp.json()
    except httpx.HTTPStatusError as exc:
        try:
            detail = exc.response.json().get("detail")
        except ValueError:
            detail = None
        return {"status": "error", "answer": f"API error {exc.response.status_code}: {detail or 'no detail'}"}
    except httpx.TimeoutException:
        return {"status": "error", "answer": "The API took too long to answer. Try again."}
    except httpx.HTTPError:
        return {
            "status": "error",
            "answer": f"Cannot reach the API at {API_URL}. Start it with: uvicorn app.main:app --port 8000",
        }


def plain(text: str) -> str:
    """Keep '$' from being read as maths markup."""
    return text.replace("$", "\\$")


def result_table(columns: list[str], rows: list[list]) -> pd.DataFrame:
    names: list[str] = []
    for column in columns:
        name, n = column, 2
        while name in names:
            name, n = f"{column}_{n}", n + 1
        names.append(name)
    frame = pd.DataFrame(rows, columns=names)
    for name in names:
        # Numbers can arrive as strings; ids must stay as text.
        if name not in ID_COLUMNS:
            try:
                frame[name] = pd.to_numeric(frame[name])
            except (ValueError, TypeError):
                pass
    return frame


def show(body: dict) -> None:
    status = body.get("status")
    if status == "clarify":
        st.info(plain(body.get("clarifying_question") or "Can you be more specific?"), title="One question first")
        return
    if status == "blocked":
        category = (body.get("block_category") or "unsafe").replace("_", " ")
        st.error(plain(body.get("block_reason") or "This request is not allowed."), title=f"Blocked: {category}")
    elif status == "error":
        st.error(plain(body.get("answer") or "Something went wrong."), title="No answer")
    else:
        st.subheader("Answer")
        st.markdown(plain(body.get("answer") or ""))

    if status == "answered" and body.get("rows"):
        st.dataframe(result_table(body["columns"], body["rows"]), hide_index=True, alt="Rows returned by the query")
        if body.get("truncated"):
            st.caption("Only the first rows are shown.")
    if body.get("sql"):
        label = "Generated SQL" + (f" ({body['path']} path)" if body.get("path") else "")
        with st.expander(label, expanded=status == "answered"):
            st.code(body["sql"], language="sql", wrap_lines=True)
    if body.get("definitions_used"):
        st.caption("Definitions used: " + ", ".join(body["definitions_used"]))


def pick_example(question: str) -> None:
    st.session_state.question = question
    st.session_state.run_now = True


st.set_page_config(page_title="SQL Copilot", page_icon=":material/database:")
st.title("SQL Copilot")
st.caption("Ask a business question about the retail data. It runs as read-only SQL.")

with st.container(horizontal=True):
    for index, (label, example) in enumerate(DEMO_STEPS):
        st.button(label.capitalize(), key=f"example_{index}", help=example,
                  on_click=pick_example, args=(example,))

with st.form("ask"):
    st.text_input("Question", key="question", max_chars=500, placeholder="Net revenue by country in October 2011")
    submitted = st.form_submit_button("Ask", type="primary")

if submitted or st.session_state.pop("run_now", False):
    question = st.session_state.question.strip()
    if question:
        with st.spinner("Working..."):
            st.session_state.result = ask(question)
    else:
        st.session_state.pop("result", None)
        st.warning("Type a question first.")

if "result" in st.session_state:
    st.caption(plain(f"You asked: {st.session_state.result.get('question') or st.session_state.question}"))
    show(st.session_state.result)
