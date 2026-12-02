import json
import os
import sqlite3
from datetime import datetime
import subprocess
import sys
import tempfile
from pathlib import Path

import streamlit as st
from dotenv import load_dotenv
from groq import Groq

try:
    from streamlit_ace import st_ace
    ACE_EDITOR_AVAILABLE = True
except ImportError:
    ACE_EDITOR_AVAILABLE = False

load_dotenv()

st.set_page_config(
    page_title = "Cynbit Studio",
    page_icon = "💻",
    layout = "centered"
)

st.title("💻 Cynbit Studio")
st.caption("An AI-powered Python coding practice and evaluation app")

DATABASE_FILE = Path(__file__).with_name("cynbit_history.db")


# ---------------- DATABASE FUNCTIONS ----------------

def create_database():
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS evaluations (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                student_name TEXT NOT NULL,
                student_id TEXT NOT NULL DEFAULT '',
                question_title TEXT NOT NULL,
                score INTEGER NOT NULL,
                passed_tests INTEGER NOT NULL,
                total_tests INTEGER NOT NULL,
                submitted_code TEXT NOT NULL,
                ai_feedback TEXT,
                created_at TEXT NOT NULL
            )
            """
        )

        columns = [
            row[1]
            for row in connection.execute("PRAGMA table_info(evaluations)").fetchall()
        ]

        if "student_id" not in columns:
            connection.execute(
                "ALTER TABLE evaluations ADD COLUMN student_id TEXT NOT NULL DEFAULT ''"
            )


def save_evaluation(
    student_name,
    student_id,
    question_title,
    score,
    passed,
    total,
    code,
    feedback
):
    with sqlite3.connect(DATABASE_FILE) as connection:
        connection.execute(
            """
            INSERT INTO evaluations
            (
                student_name,
                student_id,
                question_title,
                score,
                passed_tests,
                total_tests,
                submitted_code,
                ai_feedback,
                created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                student_name,
                student_id,
                question_title,
                score,
                passed,
                total,
                code,
                feedback,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            )
        )


def get_evaluation_history():
    with sqlite3.connect(DATABASE_FILE) as connection:
        return connection.execute(
            """
            SELECT
                student_name,
                student_id,
                question_title,
                score,
                passed_tests,
                total_tests,
                created_at
            FROM evaluations
            ORDER BY id DESC
            LIMIT 20
            """
        ).fetchall()


create_database()


# ---------------- LOAD QUESTIONS ----------------

QUESTION_FILE = Path(__file__).with_name("questions.json")

try:
    with open(QUESTION_FILE, "r", encoding="utf-8") as file:
        questions = json.load(file)

except Exception as error:
    st.error(f"Could not load questions.json: {error}")
    st.stop()


# ---------------- STUDENT IDENTIFICATION ----------------

st.subheader("👤 Student Identification")

student_name = st.text_input(
    "Student Name",
    placeholder="Enter your full name"
)

student_id = st.text_input(
    "Student ID",
    placeholder="Enter your student / candidate ID"
)


# ---------------- SELECT QUESTION ----------------

selected_title = st.selectbox(
    "Choose a coding question",
    [q["title"] for q in questions]
)

question = next(
    q for q in questions
    if q["title"] == selected_title
)

st.subheader(question["title"])
st.write(question["description"])

st.caption(
    f"Difficulty: {question['difficulty']} | Topic: {question['topic']}"
)

with st.expander("Example"):
    st.code(question["example"], language="python")


# ---------------- PYTHON CODE EDITOR ----------------

st.subheader("💻 Python Code Editor")

if ACE_EDITOR_AVAILABLE:

    code = st_ace(
        value=question["starter_code"],
        language="python",
        theme="monokai",
        keybinding="vscode",
        tab_size=4,
        font_size=14,
        show_gutter=True,
        show_print_margin=False,
        wrap=True,
        auto_update=True,
        height=300,
        key=f"python_editor_{selected_title}"
    ) or ""

else:

    st.warning(
        "For automatic Python indentation, install streamlit-ace "
        "using: pip install streamlit-ace"
    )

    code = st.text_area(
        "Write your Python solution",
        value=question["starter_code"],
        height=300
    )


# ---------------- TEST CASE EXECUTION ----------------

def run_test_cases(source_code, selected_question):

    test_cases = selected_question["test_cases"]
    function_name = selected_question["function_name"]

    harness = (
        "import json\n"
        "try:\n"
        "    namespace = {}\n"
        "    exec(compile(USER_SOURCE, '<student_code>', 'exec'), namespace)\n"
        f"    solution = namespace[{function_name!r}]\n"
        "    results = []\n"
        "    for case in TEST_CASES:\n"
        "        try:\n"
        "            actual = solution(*case['args'])\n"
        "            results.append({'name': case['name'], 'passed': actual == case['expected'], "
        "'expected': case['expected'], 'actual': actual})\n"
        "        except Exception as exc:\n"
        "            results.append({'name': case['name'], 'passed': False, "
        "'expected': case['expected'], 'actual': f'Error: {type(exc).__name__}: {exc}'})\n"
        "    print('__CYNBIT_RESULT__' + json.dumps(results, default=str))\n"
        "except Exception as exc:\n"
        "    print('__CYNBIT_ERROR__' + f'{type(exc).__name__}: {exc}')\n"
    )

    runner = (
        "USER_SOURCE = " + repr(source_code) + "\n"
        "TEST_CASES = " + repr(test_cases) + "\n"
        + harness
    )

    with tempfile.TemporaryDirectory() as temp_dir:

        script_path = Path(temp_dir) / "student_test.py"

        script_path.write_text(
            runner,
            encoding="utf-8"
        )

        try:
            completed = subprocess.run(
                [sys.executable, str(script_path)],
                capture_output=True,
                text=True,
                timeout=5
            )

        except subprocess.TimeoutExpired:
            return {
                "error": "Execution timed out. Check for an infinite loop."
            }

    for line in reversed(completed.stdout.splitlines()):

        if line.startswith("__CYNBIT_RESULT__"):

            try:
                return {
                    "results": json.loads(
                        line.replace("__CYNBIT_RESULT__", "", 1)
                    )
                }

            except json.JSONDecodeError:
                return {
                    "error": "Could not read the test results."
                }

        if line.startswith("__CYNBIT_ERROR__"):
            return {
                "error": line.replace("__CYNBIT_ERROR__", "", 1)
            }

    message = (
        completed.stderr.strip()
        or completed.stdout.strip()
        or "No output returned."
    )

    return {
        "error": message[-1500:]
    }


# ---------------- GROQ AI FEEDBACK ----------------

def generate_ai_feedback(
    source_code,
    selected_question,
    test_summary
):

    api_key = os.getenv("GROQ_API_KEY")

    if not api_key:
        return (
            "AI feedback is not enabled. "
            "Add GROQ_API_KEY to your .env file."
        )

    try:

        client = Groq(api_key=api_key)

        prompt = (
            "You are a supportive coding mentor helping a beginner.\n\n"
            f"Question: {selected_question['title']}\n"
            f"Task: {selected_question['description']}\n"
            f"Student code:\n{source_code}\n\n"
            f"Test results: {test_summary}\n\n"
            "Use these headings:\n"
            "1. What the code does\n"
            "2. What is correct or incorrect\n"
            "3. Time and space complexity (if determinable)\n"
            "4. One or two improvements\n"
            "5. Interview takeaway\n\n"
            "Explain simply. Be encouraging. "
            "Never claim a test passed unless the results show that."
        )

        response = client.chat.completions.create(
            model="openai/gpt-oss-120b",
            messages=[
                {
                    "role": "user",
                    "content": prompt
                }
            ],
            temperature=0.2,
            max_completion_tokens=900
        )

        return (
            response.choices[0].message.content
            or "No feedback was returned."
        )

    except Exception as error:
        return f"AI feedback could not be generated: {error}"


# ---------------- RUN EVALUATION ----------------

if st.button(
    "Run Evaluation",
    type="primary",
    use_container_width=True
):

    if not code.strip():
        st.warning("Please write your solution first.")
        st.stop()

    with st.spinner("Running test cases..."):
        evaluation = run_test_cases(code, question)

    if "error" in evaluation:

        st.error("Your code could not be evaluated.")
        st.code(evaluation["error"])
        st.stop()

    results = evaluation["results"]

    passed = sum(
        1 for result in results
        if result["passed"]
    )

    total = len(results)

    score = (
        round(passed / total * 100)
        if total else 0
    )

    st.subheader("Evaluation Results")

    col1, col2 = st.columns(2)

    col1.metric(
        "Test cases passed",
        f"{passed}/{total}"
    )

    col2.metric(
        "Score",
        f"{score}%"
    )

    for result in results:

        if result["passed"]:

            st.success(
                f"✓ {result['name']} — Passed"
            )

        else:

            st.error(
                f"✗ {result['name']} — Failed"
            )

            st.write(
                f"Expected: `{result['expected']}`"
            )

            st.write(
                f"Actual: `{result['actual']}`"
            )

    summary = (
        f"{passed} out of {total} test cases passed. "
        f"Score: {score}%."
    )

    st.subheader("AI Feedback")

    with st.spinner("Generating AI feedback..."):
        feedback = generate_ai_feedback(
            code,
            question,
            summary
        )

    st.markdown(feedback)

    # Save evaluation in SQLite database.
    saved_name = student_name.strip() or "Guest"

    save_evaluation(
        saved_name,
        student_id.strip(),
        question["title"],
        score,
        passed,
        total,
        code,
        feedback
    )

    st.success(
        "Evaluation saved to your local history."
    )


# ---------------- EVALUATION HISTORY ----------------

st.divider()
st.subheader("📚 Evaluation History")

history = get_evaluation_history()

if history:

    for record in history:

        (
            name,
            saved_student_id,
            title,
            saved_score,
            saved_passed,
            saved_total,
            created_at
        ) = record

        display_id = (
            saved_student_id
            or "Not provided"
        )

        with st.expander(
            f"{name} | ID: {display_id} | "
            f"{title} | {saved_score}% | {created_at}"
        ):

            st.write(f"**Student Name:** {name}")

            st.write(
                f"**Student ID:** {display_id}"
            )

            st.write(
                f"**Test cases passed:** "
                f"{saved_passed}/{saved_total}"
            )

else:

    st.info(
        "No evaluations have been saved yet. "
        "Run your first evaluation to see it here."
    )

# ---------------- FOOTER ----------------

st.caption(
    "Cynbit Studio | coding evaluation project"
)

