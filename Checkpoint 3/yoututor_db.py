"""SQLite operations for YouTutor. Open an existing Checkpoint3-dbase.sqlite3 file."""

from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
import unicodedata


class SessionChangedError(ValueError):
    """The session changed while an AI response was being generated."""


class YouTutorDB:
    """Read study history and save each user action in an atomic transaction."""

    def __init__(self, path=None):
        """Open the SQLite database with foreign keys enabled and verify schema objects."""
        database = Path(path) if path is not None else Path(__file__).with_name(
            "Checkpoint3-dbase.sqlite3"
        )
        database = database.expanduser().resolve()
        if not database.is_file():
            raise ValueError(f"Database file not found: {database}")
        self.connection = sqlite3.connect(
            database.as_uri() + "?mode=rw", uri=True, isolation_level=None, timeout=5
        )
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        required = {
            "Students", "Courses", "Topics", "CourseEnrollments", "TopicViews",
            "LearningSessions", "AIMessages", "PracticeQuestions", "QuestionAttempts",
            "CompletedTopicProgress", "track_new_session",
        }
        found = {row[0] for row in self.connection.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table', 'view', 'trigger')"
        )}
        if not required.issubset(found):
            self.close()
            raise ValueError("The selected file is missing YouTutor tables, view, or trigger.")

    def close(self):
        """Close the database connection."""
        self.connection.close()

    @contextmanager
    def _write(self):
        """Wrap write operations in an immediate atomic transaction with rollback on error."""
        self.connection.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.connection.commit()
        except BaseException:
            self.connection.rollback()
            raise

    def _rows(self, sql, values=()):
        """Execute a parameterized SELECT query and return rows as dictionaries."""
        return [dict(row) for row in self.connection.execute(sql, values)]

    def _student(self, student_id):
        """Verify that `student_id` refers to an active student account."""
        row = self.connection.execute(
            "SELECT student_id, name FROM Students WHERE student_id = ? AND active = 1",
            (student_id,),
        ).fetchone()
        if row is None:
            raise ValueError("Choose an active student account.")
        return row

    def _course(self, course_id):
        """Verify that `course_id` exists in Courses."""
        row = self.connection.execute(
            "SELECT course_id FROM Courses WHERE course_id = ?", (course_id,)
        ).fetchone()
        if row is None:
            raise ValueError("That course does not exist.")

    def _enrollment(self, student_id, course_id):
        """Verify that the student holds an active enrollment in `course_id`."""
        row = self.connection.execute(
            """SELECT 1 FROM CourseEnrollments
               WHERE student_id = ? AND course_id = ? AND status = 'active'""",
            (student_id, course_id),
        ).fetchone()
        if row is None:
            raise ValueError("An active enrollment in this course is required.")

    def _session(self, student_id, session_id, active=False):
        """Verify session ownership and, if `active` is True, that the session is still active."""
        self._student(student_id)
        row = self.connection.execute(
            """SELECT s.*, t.course_id, t.title AS topic, c.course_code
               FROM LearningSessions AS s
               JOIN Topics AS t ON t.topic_id = s.topic_id
               JOIN Courses AS c ON c.course_id = t.course_id
               WHERE s.session_id = ? AND s.student_id = ?""",
            (session_id, student_id),
        ).fetchone()
        if row is None:
            raise ValueError("Choose one of your own sessions.")
        if active and row["status"] != "active":
            raise ValueError("This session is completed. Start a new session to practice.")
        return row

    def students(self):
        """List the active demo accounts available in the student picker."""
        return self._rows(
            "SELECT student_id, name, email FROM Students WHERE active = 1 ORDER BY student_id"
        )

    def courses(self, student_id):
        """Show every course with this student's enrollment, enrolled date, and topic count."""
        self._student(student_id)
        return self._rows(
            """SELECT c.course_id, c.course_code, c.title,
                      COALESCE(e.status, 'not enrolled') AS enrollment,
                      e.enrolled_at,
                      COUNT(t.topic_id) AS topics
               FROM Courses AS c
               LEFT JOIN CourseEnrollments AS e
                   ON e.course_id = c.course_id AND e.student_id = ?
               LEFT JOIN Topics AS t ON t.course_id = c.course_id
               GROUP BY c.course_id, c.course_code, c.title, e.status, e.enrolled_at
               ORDER BY c.course_code""",
            (student_id,),
        )

    def topics(self, student_id, course_id):
        """List a course's topics, question counts, and whether the student viewed each."""
        self._student(student_id)
        self._course(course_id)
        return self._rows(
            """SELECT t.topic_id, t.title, t.sequence_no,
                      COUNT(q.question_id) AS questions,
                      EXISTS (
                          SELECT 1 FROM TopicViews AS tv
                          WHERE tv.student_id = ? AND tv.topic_id = t.topic_id
                      ) AS viewed
               FROM Topics AS t
               LEFT JOIN PracticeQuestions AS q ON q.topic_id = t.topic_id
               WHERE t.course_id = ?
               GROUP BY t.topic_id, t.title, t.sequence_no
               ORDER BY t.sequence_no""",
            (student_id, course_id),
        )

    def create_topic(self, student_id, course_id, title):
        """Add a custom topic to an actively enrolled course using the next sequence number."""
        if not isinstance(title, str) or not title.strip() or len(title.strip()) > 150:
            raise ValueError("Topic title must be between 1 and 150 characters.")
        clean = re.sub(r"\s+", " ", title.strip())
        with self._write():
            self._student(student_id)
            self._course(course_id)
            self._enrollment(student_id, course_id)
            exists = self.connection.execute(
                "SELECT 1 FROM Topics WHERE course_id = ? AND LOWER(title) = LOWER(?)",
                (course_id, clean),
            ).fetchone()
            if exists is not None:
                raise ValueError("That topic already exists in this course.")
            seq = self.connection.execute(
                "SELECT COALESCE(MAX(sequence_no), 0) + 1 FROM Topics WHERE course_id = ?",
                (course_id,),
            ).fetchone()[0]
            cursor = self.connection.execute(
                "INSERT INTO Topics (course_id, title, sequence_no) VALUES (?, ?, ?)",
                (course_id, clean, seq),
            )
            return {
                "topic_id": cursor.lastrowid,
                "course_id": course_id,
                "title": clean,
                "sequence_no": seq,
                "questions": 0,
            }

    def set_enrollment(self, student_id, course_id, status):
        """Enroll, reactivate, or withdraw a student without deleting study history."""
        if status not in ("active", "withdrawn"):
            raise ValueError("Enrollment status must be active or withdrawn.")
        with self._write():
            self._student(student_id)
            self._course(course_id)
            exists = self.connection.execute(
                "SELECT status FROM CourseEnrollments WHERE student_id = ? AND course_id = ?",
                (student_id, course_id),
            ).fetchone()
            if status == "withdrawn" and exists is None:
                raise ValueError("You are not enrolled in that course.")
            self.connection.execute(
                """INSERT INTO CourseEnrollments (student_id, course_id, status)
                   VALUES (?, ?, ?)
                   ON CONFLICT(student_id, course_id)
                   DO UPDATE SET status = excluded.status""",
                (student_id, course_id, status),
            )

    def sessions(self, student_id, course_id=None):
        """Show a student's saved sessions with attempt and fork counts, optionally by course."""
        self._student(student_id)
        if course_id is not None:
            self._course(course_id)
        return self._rows(
            """SELECT s.session_id, c.course_id, c.course_code, c.title AS course_title,
                      t.title AS topic, s.status, s.share_status, s.parent_session_id,
                      s.started_at, s.ended_at,
                      COUNT(DISTINCT a.attempt_no) AS attempts,
                      COUNT(DISTINCT f.session_id) AS forks
               FROM LearningSessions AS s
               JOIN Topics AS t ON t.topic_id = s.topic_id
               JOIN Courses AS c ON c.course_id = t.course_id
               LEFT JOIN QuestionAttempts AS a ON a.session_id = s.session_id
               LEFT JOIN LearningSessions AS f ON f.parent_session_id = s.session_id
               WHERE s.student_id = ?
                 AND (? IS NULL OR c.course_id = ?)
               GROUP BY s.session_id, c.course_id, c.course_code, c.title, t.title,
                        s.status, s.share_status, s.parent_session_id, s.started_at, s.ended_at
               ORDER BY c.course_code, s.started_at DESC, s.session_id DESC""",
            (student_id, course_id, course_id),
        )

    def shared_sessions(self, student_id, course_id=None):
        """List other students' shared sessions in the student's active courses."""
        self._student(student_id)
        if course_id is not None:
            self._course(course_id)
        return self._rows(
            """SELECT s.session_id, c.course_id, c.course_code, c.title AS course_title,
                      t.title AS topic, st.name AS shared_by, s.started_at,
                      COUNT(f.session_id) AS forks
               FROM LearningSessions AS s
               JOIN Topics AS t ON t.topic_id = s.topic_id
               JOIN Courses AS c ON c.course_id = t.course_id
               JOIN Students AS st ON st.student_id = s.student_id
               JOIN CourseEnrollments AS e
                   ON e.course_id = c.course_id AND e.student_id = ?
                      AND e.status = 'active'
               LEFT JOIN LearningSessions AS f ON f.parent_session_id = s.session_id
               WHERE s.share_status = 'shared' AND s.student_id <> ?
                 AND (? IS NULL OR c.course_id = ?)
               GROUP BY s.session_id, c.course_id, c.course_code, c.title, t.title,
                        st.name, s.started_at
               ORDER BY c.course_code, t.title, s.started_at DESC, s.session_id DESC""",
            (student_id, student_id, course_id, course_id),
        )

    _TOPIC_STARTERS = {
        "Joins": (
            "Welcome to **Joins** ({course_code}). We can compare `INNER JOIN`, `LEFT JOIN`, "
            "and `NULL` filtering for unmatched rows.\n\n"
            "Try asking: *\"When does a `LEFT JOIN` produce `NULL` columns?\"*"
        ),
        "Grouping and Aggregation": (
            "Welcome to **Grouping and Aggregation** ({course_code}). We can cover `GROUP BY`, "
            "`HAVING` vs `WHERE`, and how `COUNT(*)` differs from `COUNT(col)` with `NULL` values.\n\n"
            "Try asking: *\"Why use `HAVING` instead of `WHERE` for group counts?\"*"
        ),
        "Transactions": (
            "Welcome to **Transactions** ({course_code}). We can walk through atomicity, "
            "`COMMIT`, `ROLLBACK`, and partial rollbacks with `SAVEPOINT`.\n\n"
            "Try asking: *\"How is `ROLLBACK TO` different from `ROLLBACK`?\"*"
        ),
        "Recursion": (
            "Welcome to **Recursion** ({course_code}). We can trace base cases, recursive steps, "
            "and call-stack depth using examples like factorial ($n! = n \\cdot (n - 1)!$).\n\n"
            "Try asking: *\"Why does $0! = 1$ serve as the base case?\"*"
        ),
        "Graph Traversal": (
            "Welcome to **Graph Traversal** ({course_code}). We can compare BFS and DFS, "
            "queue vs stack order, and $O(V + E)$ runtime.\n\n"
            "Try asking: *\"Why does BFS find shortest unweighted paths?\"*"
        ),
        "Limits": (
            "Welcome to **Limits** ({course_code}). We can practice evaluating expressions like "
            "$\\lim_{x \\to 2} \\frac{x^2 - 4}{x - 2}$, simplifying indeterminate forms, and checking one-sided limits.\n\n"
            "Try asking: *\"When does a two-sided limit exist?\"*"
        ),
        "Derivatives": (
            "Welcome to **Derivatives** ({course_code}). We can work through the power rule "
            "$\\frac{d}{dx}(x^n) = n x^{n-1}$, the chain rule, and rate-of-change intuition.\n\n"
            "Try asking: *\"How do I apply the chain rule to $(2x + 1)^4$?\"*"
        ),
        "Requirements": (
            "Welcome to **Requirements** ({course_code}). We can distinguish functional requirements "
            "(system behavior) from nonfunctional requirements (performance, security, reliability).\n\n"
            "Try asking: *\"How do I write a testable functional requirement?\"*"
        ),
        "Software Testing": (
            "Welcome to **Software Testing** ({course_code}). We can cover unit tests, "
            "integration tests, edge cases, and regression checks.\n\n"
            "Try asking: *\"How do unit tests differ from integration tests?\"*"
        ),
    }

    @classmethod
    def _welcome_message(cls, topic):
        """Build a topic-tailored starter prompt for a new study session."""
        lead = cls._TOPIC_STARTERS.get(topic["topic"])
        if lead is None:
            lead = (
                f"Welcome to **{topic['topic']}** ({topic['course_code']} — {topic['course_title']}). "
                "Ask a question below to start exploring this topic."
            )
        else:
            lead = lead.replace("{course_code}", topic["course_code"])
        count = topic["questions"]
        if count:
            noun = "question" if count == 1 else "questions"
            return f"{lead} Or try one of the {count} practice {noun} in the Practice panel."
        return lead

    def start_session(self, student_id, topic_id, parent_session_id=None):
        """Start a private session with a topic starter message, or copy messages when forking."""
        with self._write():
            self._student(student_id)
            topic = self.connection.execute(
                """SELECT t.course_id, t.title AS topic, c.course_code, c.title AS course_title,
                          (SELECT COUNT(*) FROM PracticeQuestions AS q WHERE q.topic_id = t.topic_id) AS questions
                   FROM Topics AS t
                   JOIN Courses AS c ON c.course_id = t.course_id
                   WHERE t.topic_id = ?""",
                (topic_id,),
            ).fetchone()
            if topic is None:
                raise ValueError("That topic does not exist.")
            self._enrollment(student_id, topic["course_id"])
            cursor = self.connection.execute(
                """INSERT INTO LearningSessions (student_id, topic_id, parent_session_id)
                   VALUES (?, ?, ?)""",
                (student_id, topic_id, parent_session_id),
            )
            session_id = cursor.lastrowid
            if parent_session_id is not None:
                self.connection.execute(
                    """INSERT INTO AIMessages (session_id, message_no, role, content)
                       SELECT ?, message_no, role, content FROM AIMessages
                       WHERE session_id = ? ORDER BY message_no""",
                    (session_id, parent_session_id),
                )
            has_messages = self.connection.execute(
                "SELECT 1 FROM AIMessages WHERE session_id = ? LIMIT 1",
                (session_id,),
            ).fetchone()
            if not has_messages:
                self.connection.execute(
                    """INSERT INTO AIMessages (session_id, message_no, role, content)
                       VALUES (?, 1, 'assistant', ?)""",
                    (session_id, self._welcome_message(topic)),
                )
            return session_id

    def conversation(self, student_id, session_id):
        """Read an owned session or a shared session in an actively enrolled course."""
        self._student(student_id)
        row = self.connection.execute(
            """SELECT s.*, t.title AS topic, c.course_code, st.name AS student_name,
                      EXISTS (
                          SELECT 1 FROM CourseEnrollments AS own_enrollment
                          WHERE own_enrollment.student_id = s.student_id
                            AND own_enrollment.course_id = t.course_id
                            AND own_enrollment.status = 'active'
                      ) AS enrolled
               FROM LearningSessions AS s
               JOIN Topics AS t ON t.topic_id = s.topic_id
               JOIN Courses AS c ON c.course_id = t.course_id
               JOIN Students AS st ON st.student_id = s.student_id
               WHERE s.session_id = ? AND
                   (s.student_id = ? OR
                    (s.share_status = 'shared' AND EXISTS (
                        SELECT 1 FROM CourseEnrollments AS e
                        WHERE e.student_id = ? AND e.course_id = t.course_id
                          AND e.status = 'active'
                    )))""",
            (session_id, student_id, student_id),
        ).fetchone()
        if row is None:
            raise ValueError("This session is private or outside your active courses.")
        attempts = self._rows(
            """SELECT a.attempt_no, a.question_id, q.prompt, a.response, a.is_correct,
                      a.feedback, a.submitted_at
               FROM QuestionAttempts AS a
               JOIN PracticeQuestions AS q ON q.question_id = a.question_id
               WHERE a.session_id = ? ORDER BY a.attempt_no""",
            (session_id,),
        )
        for attempt in attempts:
            attempt["prompt"], _ = self._split_prompt(attempt["prompt"])
        return {
            "session": dict(row),
            "messages": self._rows(
                """SELECT message_no, role, content, created_at FROM AIMessages
                   WHERE session_id = ? ORDER BY message_no""",
                (session_id,),
            ),
            "attempts": attempts,
        }

    _CHOICE_MARKER = "\n<!--choices:"

    @classmethod
    def _split_prompt(cls, raw_prompt):
        """Separate an optional embedded choices payload from a question prompt."""
        if cls._CHOICE_MARKER in raw_prompt and raw_prompt.endswith("-->"):
            text, suffix = raw_prompt.rsplit(cls._CHOICE_MARKER, 1)
            try:
                choices = json.loads(suffix[:-3])
                if isinstance(choices, list) and choices:
                    return text, choices
            except ValueError:
                pass
        return raw_prompt, None

    @classmethod
    def _encode_prompt(cls, prompt, choices):
        """Embed optional multiple-choice options in the prompt without altering the schema."""
        clean = prompt.strip()
        if not choices:
            return clean
        return f"{clean}{cls._CHOICE_MARKER}{json.dumps(choices, separators=(',', ':'))}-->"

    _QUESTION_CHOICES = {
        6: [
            {"value": "0", "label": "0"},
            {"value": "1", "label": "1"},
            {"value": "2", "label": "2"},
            {"value": "3", "label": "3"},
        ],
        10: [
            {"value": "0", "label": "0"},
            {"value": "1", "label": "1"},
            {"value": "n", "label": "$n$"},
            {"value": "Undefined", "label": "Undefined"},
        ],
        11: [
            {"value": "2", "label": "2"},
            {"value": "3", "label": "3"},
            {"value": "4", "label": "4"},
            {"value": "6", "label": "6"},
        ],
        14: [
            {"value": "0", "label": "0"},
            {"value": "2", "label": "2"},
            {"value": "4", "label": "4"},
            {"value": "Does not exist", "label": "Does not exist"},
        ],
        16: [
            {"value": "x^2", "label": "$x^2$"},
            {"value": "3x", "label": "$3x$"},
            {"value": "3x^2", "label": "$3x^2$"},
            {"value": "3x^3", "label": "$3x^3$"},
        ],
        17: [
            {"value": "4(2x + 1)^3", "label": "$4(2x + 1)^3$"},
            {"value": "8(2x + 1)^3", "label": "$8(2x + 1)^3$"},
            {"value": "8(2x + 1)^4", "label": "$8(2x + 1)^4$"},
            {"value": "2(2x + 1)^3", "label": "$2(2x + 1)^3$"},
        ],
    }

    def questions(self, student_id, session_id):
        """List a session's question bank with attempt counts without exposing answer keys."""
        session = self._session(student_id, session_id, active=True)
        self._enrollment(student_id, session["course_id"])
        rows = self._rows(
            """SELECT q.question_id, q.prompt, q.difficulty,
                      COUNT(a.attempt_no) AS attempts,
                      COALESCE(MAX(a.is_correct), 0) AS solved
               FROM PracticeQuestions AS q
               LEFT JOIN QuestionAttempts AS a
                   ON a.question_id = q.question_id AND a.session_id = ?
               WHERE q.topic_id = ?
               GROUP BY q.question_id, q.prompt, q.difficulty
               ORDER BY q.difficulty, q.question_id""",
            (session_id, session["topic_id"]),
        )
        for row in rows:
            clean_prompt, embedded_choices = self._split_prompt(row["prompt"])
            row["prompt"] = clean_prompt
            row["choices"] = self._QUESTION_CHOICES.get(row["question_id"]) or embedded_choices
        return rows

    def create_question(self, student_id, session_id, generated):
        """Save an AI-generated practice question for the active session's topic."""
        prompt = generated["prompt"].strip()
        answer_key = generated["answer_key"].strip()
        explanation = generated["explanation"].strip()
        difficulty = generated["difficulty"]
        choices = generated.get("choices") or None
        if not prompt or not answer_key or not explanation or not 1 <= difficulty <= 5:
            raise ValueError("Generated question details are incomplete.")
        with self._write():
            session = self._session(student_id, session_id, active=True)
            self._enrollment(student_id, session["course_id"])
            stored_prompt = self._encode_prompt(prompt, choices)
            cursor = self.connection.execute(
                """INSERT INTO PracticeQuestions (topic_id, prompt, answer_key, explanation, difficulty)
                   VALUES (?, ?, ?, ?, ?)""",
                (session["topic_id"], stored_prompt, answer_key, explanation, difficulty),
            )
            return {
                "question_id": cursor.lastrowid,
                "prompt": prompt,
                "difficulty": difficulty,
                "attempts": 0,
                "solved": 0,
                "choices": choices,
            }

    @staticmethod
    def _answer_key(text):
        """Normalize an answer string for whitespace- and case-insensitive fallback comparison."""
        text = unicodedata.normalize("NFKC", text).casefold().strip()
        text = re.sub(r"\s+", " ", text)
        return re.sub(r"\s*([(),+*/^=<>-])\s*", r"\1", text)

    @staticmethod
    def mask_answer(explanation, answer_key):
        """Mask the answer key inside an explanation so clues guide without spoiling."""
        key = (answer_key or "").strip()
        if not key:
            return explanation
        return re.sub(rf"(?i)(?<!\w){re.escape(key)}(?!\w)", "____", explanation)

    def _check_message_version(self, session_id, expected_message_no):
        """Ensure no concurrent messages were added since the client last loaded the session."""
        current = self.connection.execute(
            "SELECT COALESCE(MAX(message_no), 0) FROM AIMessages WHERE session_id = ?",
            (session_id,),
        ).fetchone()[0]
        if expected_message_no is not None and expected_message_no != current:
            raise SessionChangedError("This conversation changed. Reload it before sending again.")
        return current

    def tutor_context(self, student_id, session_id):
        """Load an owned active session and its conversation for a Gemini request."""
        session = self._session(student_id, session_id, active=True)
        self._enrollment(student_id, session["course_id"])
        return self.conversation(student_id, session_id)

    def save_exchange(self, student_id, session_id, prompt, reply, expected_message_no):
        """Save both chat messages only if the session still matches the request."""
        if not prompt.strip() or not reply.strip():
            raise ValueError("A chat exchange needs a question and a response.")
        with self._write():
            session = self._session(student_id, session_id, active=True)
            self._enrollment(student_id, session["course_id"])
            number = self._check_message_version(session_id, expected_message_no)
            self.connection.executemany(
                """INSERT INTO AIMessages (session_id, message_no, role, content)
                   VALUES (?, ?, ?, ?)""",
                [(session_id, number + 1, "student", prompt),
                 (session_id, number + 2, "assistant", reply)],
            )

    def practice_question(self, student_id, session_id, question_id):
        """Read a question and its answer key on the server for practice grading."""
        session = self._session(student_id, session_id, active=True)
        self._enrollment(student_id, session["course_id"])
        question = self.connection.execute(
            """SELECT question_id, prompt, answer_key, explanation FROM PracticeQuestions
               WHERE question_id = ? AND topic_id = ?""",
            (question_id, session["topic_id"]),
        ).fetchone()
        if question is None:
            raise ValueError("Choose a question from this session's topic.")
        data = dict(question)
        data["prompt"], _ = self._split_prompt(data["prompt"])
        return data

    def submit_answer(self, student_id, session_id, question_id, response,
                      assessment=None, expected_message_no=None):
        """Atomically save a graded answer and its conversation messages."""
        if not isinstance(response, str) or not response.strip():
            raise ValueError("Enter an answer before submitting.")
        response = response.strip()
        if assessment is not None:
            if (not isinstance(assessment, dict)
                    or type(assessment.get("is_correct")) is not bool
                    or not isinstance(assessment.get("feedback"), str)
                    or not assessment["feedback"].strip()):
                raise ValueError("The practice assessment is incomplete.")
        with self._write():
            session = self._session(student_id, session_id, active=True)
            self._enrollment(student_id, session["course_id"])
            self._check_message_version(session_id, expected_message_no)
            question = self.connection.execute(
                """SELECT prompt, answer_key, explanation FROM PracticeQuestions
                   WHERE question_id = ? AND topic_id = ?""",
                (question_id, session["topic_id"]),
            ).fetchone()
            if question is None:
                raise ValueError("Choose a question from this session's topic.")
            correct = int(self._answer_key(response) == self._answer_key(question["answer_key"]))
            if correct:
                feedback = "Correct. " + question["explanation"]
            else:
                clue = self.mask_answer(question["explanation"], question["answer_key"])
                feedback = f"Not quite yet. {clue} Try revising your answer."
            if assessment is not None:
                correct = int(assessment["is_correct"])
                feedback = assessment["feedback"].strip()
            attempt_no = self.connection.execute(
                "SELECT COALESCE(MAX(attempt_no), 0) + 1 FROM QuestionAttempts WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            question_attempts = self.connection.execute(
                "SELECT COUNT(*) FROM QuestionAttempts WHERE session_id = ? AND question_id = ?",
                (session_id, question_id),
            ).fetchone()[0] + 1
            self.connection.execute(
                """INSERT INTO QuestionAttempts
                   (session_id, attempt_no, question_id, response, is_correct, feedback)
                   VALUES (?, ?, ?, ?, ?, ?)""",
                (session_id, attempt_no, question_id, response, correct, feedback),
            )
            message_no = self.connection.execute(
                "SELECT COALESCE(MAX(message_no), 0) + 1 FROM AIMessages WHERE session_id = ?",
                (session_id,),
            ).fetchone()[0]
            clean_prompt, _ = self._split_prompt(question["prompt"])
            assistant_summary = (
                f"{feedback} (Answer: {question['answer_key']})" if correct else feedback
            )
            self.connection.executemany(
                """INSERT INTO AIMessages (session_id, message_no, role, content)
                   VALUES (?, ?, ?, ?)""",
                [
                    (session_id, message_no, "assistant", clean_prompt),
                    (session_id, message_no + 1, "student", response),
                    (session_id, message_no + 2, "assistant", assistant_summary),
                ],
            )
            return {
                "attempt_no": attempt_no,
                "question_attempts": question_attempts,
                "is_correct": correct,
                "answer_key": question["answer_key"] if (correct or question_attempts >= 2) else None,
                "explanation": question["explanation"] if correct else None,
                "feedback": feedback,
            }

    def complete_session(self, student_id, session_id):
        """Close an owned active session while preserving its conversation and attempts."""
        with self._write():
            self._session(student_id, session_id, active=True)
            self.connection.execute(
                """UPDATE LearningSessions SET status = 'completed',
                          ended_at = MAX(CURRENT_TIMESTAMP, started_at)
                   WHERE session_id = ? AND student_id = ?""",
                (session_id, student_id),
            )

    def set_sharing(self, student_id, session_id, shared):
        """Change visibility for a completed session owned by the current student."""
        if not isinstance(shared, bool):
            raise ValueError("Choose shared or private.")
        with self._write():
            session = self._session(student_id, session_id)
            if session["status"] != "completed":
                raise ValueError("Complete the session before changing its visibility.")
            if not shared and self.connection.execute(
                "SELECT 1 FROM LearningSessions WHERE parent_session_id = ? LIMIT 1",
                (session_id,),
            ).fetchone():
                raise ValueError("A session with forks must remain shared.")
            self.connection.execute(
                "UPDATE LearningSessions SET share_status = ? WHERE session_id = ? AND student_id = ?",
                ("shared" if shared else "private", session_id, student_id),
            )

    def progress(self, student_id):
        """Summarize completed practice per actively enrolled topic, including zero attempts."""
        self._student(student_id)
        return self._rows(
            """SELECT c.course_code, t.title AS topic, COALESCE(p.attempts, 0) AS attempts,
                      COALESCE(p.correct_answers, 0) AS correct_answers, p.accuracy_pct,
                      COALESCE(p.progress, 'not practiced') AS progress
               FROM CourseEnrollments AS e
               JOIN Courses AS c ON c.course_id = e.course_id
               JOIN Topics AS t ON t.course_id = c.course_id
               LEFT JOIN CompletedTopicProgress AS p
                   ON p.student_id = e.student_id AND p.topic_id = t.topic_id
               WHERE e.student_id = ? AND e.status = 'active'
               ORDER BY c.course_code, t.sequence_no""",
            (student_id,),
        )

    def leaderboard(self, student_id, course_id):
        """Rank active enrolled students with completed practice by course accuracy."""
        self._student(student_id)
        self._course(course_id)
        self._enrollment(student_id, course_id)
        return self._rows(
            """WITH scores AS (
                   SELECT st.student_id, st.name, SUM(p.attempts) AS attempts,
                          SUM(p.correct_answers) AS correct_answers
                   FROM Students AS st
                   JOIN CourseEnrollments AS e
                       ON e.student_id = st.student_id AND e.status = 'active'
                   JOIN Topics AS t ON t.course_id = e.course_id
                   JOIN CompletedTopicProgress AS p
                       ON p.student_id = st.student_id AND p.topic_id = t.topic_id
                   WHERE st.active = 1 AND e.course_id = ?
                   GROUP BY st.student_id, st.name
               )
               SELECT DENSE_RANK() OVER (
                          ORDER BY 1.0 * correct_answers / attempts DESC
                      ) AS rank,
                      name, attempts, correct_answers,
                      ROUND(100.0 * correct_answers / attempts, 1) AS accuracy_pct
               FROM scores
               ORDER BY rank, name, student_id""",
            (course_id,),
        )

    def delete_session(self, student_id, session_id):
        """Delete an owned private session with no forks; dependent rows cascade."""
        with self._write():
            session = self._session(student_id, session_id)
            if session["share_status"] != "private":
                raise ValueError("Make the session private before deleting it.")
            if self.connection.execute(
                "SELECT 1 FROM LearningSessions WHERE parent_session_id = ?",
                (session_id,),
            ).fetchone():
                raise ValueError("This session has forks and must remain in the study history.")
            self.connection.execute(
                "DELETE FROM LearningSessions WHERE session_id = ? AND student_id = ?",
                (session_id, student_id),
            )
