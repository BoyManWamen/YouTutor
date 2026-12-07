"""Run `python yoututor_app.py` and select a sample student to study.

Use --database PATH to open another populated YouTutor database.
"""

import argparse
from pathlib import Path
import sqlite3
import sys
import textwrap

from yoututor_db import YouTutorDB


class CancelInput(Exception):
    """Return to the menu when a required prompt is left blank."""


def ask(prompt):
    """Read a nonempty value, or cancel the current operation."""
    value = input(prompt).strip()
    if not value:
        raise CancelInput
    return value


def ask_id(prompt, optional=False):
    """Read a positive integer ID, with optional blank input."""
    while True:
        value = input(prompt).strip()
        if not value:
            if optional:
                return None
            raise CancelInput
        try:
            number = int(value)
            if number > 0:
                return number
        except ValueError:
            pass
        print("Enter a positive whole number.")


def ask_choice(prompt, choices):
    """Read one of the displayed numbered choices."""
    while True:
        value = ask(prompt)
        if value in choices:
            return value
        print("Choose one of the displayed options.")


def table(rows, columns):
    """Print bounded columns for catalog and report results."""
    if not rows:
        print("No matching records.")
        return
    rendered = []
    for row in rows:
        values = []
        for key, label, limit in columns:
            value = row[key]
            text = "-" if value is None else str(value)
            values.append(textwrap.shorten(text, width=limit, placeholder="..."))
        rendered.append(values)
    widths = []
    for index, (_, label, _) in enumerate(columns):
        widths.append(max(len(label), max(len(row[index]) for row in rendered)))
    print("  ".join(label.ljust(width) for (_, label, _), width in zip(columns, widths)))
    print("  ".join("-" * width for width in widths))
    for row in rendered:
        print("  ".join(value.ljust(width) for value, width in zip(row, widths)))


def choose_student(database):
    """Choose an active sample student for the current study session."""
    students = database.students()
    if not students:
        raise ValueError("There are no active students in this database.")
    table(students, [("student_id", "ID", 8), ("name", "Student", 30)])
    by_id = {student["student_id"]: student for student in students}
    while True:
        student_id = ask_id("Student ID (blank exits): ")
        if student_id in by_id:
            return by_id[student_id]
        print("Choose an active student from the list.")


def show_courses(database, student_id):
    """Show courses and the selected student's enrollment status."""
    table(database.courses(student_id), [
        ("course_id", "ID", 8), ("course_code", "Course", 12),
        ("title", "Title", 36), ("enrollment", "Enrollment", 12),
        ("topics", "Topics", 8),
    ])


def show_sessions(database, student_id):
    """List the current student's saved sessions."""
    table(database.sessions(student_id), [
        ("session_id", "ID", 8), ("course_code", "Course", 12),
        ("topic", "Topic", 26), ("status", "Status", 12),
        ("share_status", "Sharing", 10), ("attempts", "Attempts", 8),
    ])


def browse_catalog(database, student_id):
    show_courses(database, student_id)
    course_id = ask_id("Course ID to view topics: ")
    table(database.topics(student_id, course_id), [
        ("topic_id", "ID", 8), ("sequence_no", "Order", 8),
        ("title", "Topic", 40), ("questions", "Questions", 10),
    ])


def change_enrollment(database, student_id):
    show_courses(database, student_id)
    course_id = ask_id("Course ID: ")
    choice = ask_choice("1. Enroll / reactivate  2. Withdraw: ", {"1", "2"})
    status = {"1": "active", "2": "withdrawn"}[choice]
    database.set_enrollment(student_id, course_id, status)
    print(f"Enrollment is now {status}.")


def start_session(database, student_id):
    show_courses(database, student_id)
    course_id = ask_id("Course ID: ")
    topics = database.topics(student_id, course_id)
    table(topics, [
        ("topic_id", "ID", 8), ("sequence_no", "Order", 8),
        ("title", "Topic", 40), ("questions", "Questions", 10),
    ])
    topic_id = ask_id("Topic ID: ")
    if topic_id not in {topic["topic_id"] for topic in topics}:
        raise ValueError("Choose a topic from the selected course.")
    parent_id = ask_id("Shared source session ID (blank starts a new session): ", optional=True)
    session_id = database.start_session(student_id, topic_id, parent_id)
    print(f"Started private session {session_id}.")


def session_history(database, student_id):
    show_sessions(database, student_id)
    session_id = ask_id("Session ID to read: ")
    history = database.conversation(student_id, session_id)
    session = history["session"]
    print(f"\nSession {session_id} - {session['topic']} ({session['status']})")
    if history["messages"]:
        for message in history["messages"]:
            print(f"\n{message['message_no']}. {message['role']}  {message['created_at']}")
            print(message["content"])
    else:
        print("No saved conversation yet.")
    print("\nPractice attempts")
    for attempt in history["attempts"]:
        outcome = "Correct" if attempt["is_correct"] else "Incorrect"
        print(f"\nAttempt {attempt['attempt_no']} - {outcome}")
        print(attempt["prompt"])
        print(f"Response: {attempt['response']}")
        if attempt["feedback"]:
            print(attempt["feedback"])
    if not history["attempts"]:
        print("No practice attempts yet.")


def practice(database, student_id):
    show_sessions(database, student_id)
    session_id = ask_id("Active session ID: ")
    questions = database.questions(student_id, session_id)
    table(questions, [
        ("question_id", "ID", 8), ("prompt", "Question", 66),
        ("difficulty", "Level", 8), ("attempts", "Attempts", 8),
    ])
    if not questions:
        return
    by_id = {question["question_id"]: question for question in questions}
    question_id = ask_id("Question ID: ")
    if question_id not in by_id:
        raise ValueError("Choose a question from this session's topic.")
    print("\n" + by_id[question_id]["prompt"])
    print("Use a short answer. Capitalization and extra spaces are ignored.")
    response = ask("Your answer: ")
    result = database.submit_answer(student_id, session_id, question_id, response)
    outcome = "Correct" if result["is_correct"] else "Incorrect"
    print(f"{outcome}. Saved attempt {result['attempt_no']}.")
    print(f"Answer: {result['answer_key']}")
    print(result["explanation"])


def complete_session(database, student_id):
    show_sessions(database, student_id)
    session_id = ask_id("Active session ID to complete: ")
    database.complete_session(student_id, session_id)
    print(f"Session {session_id} completed.")


def change_sharing(database, student_id):
    show_sessions(database, student_id)
    session_id = ask_id("Completed session ID: ")
    choice = ask_choice("1. Share  2. Make private: ", {"1", "2"})
    database.set_sharing(student_id, session_id, choice == "1")
    status = "shared" if choice == "1" else "private"
    print(f"Session {session_id} is now {status}.")


def browse_shared(database, student_id):
    table(database.shared_sessions(student_id), [
        ("session_id", "ID", 8), ("course_code", "Course", 12),
        ("topic", "Topic", 30), ("shared_by", "Shared by", 24),
        ("forks", "Forks", 8),
    ])


def topic_progress(database, student_id):
    table(database.progress(student_id), [
        ("course_code", "Course", 12), ("topic", "Topic", 30),
        ("attempts", "Attempts", 8), ("correct_answers", "Correct", 8),
        ("accuracy_pct", "Accuracy %", 10), ("progress", "Progress", 16),
    ])


def course_leaderboard(database, student_id):
    show_courses(database, student_id)
    course_id = ask_id("Course ID: ")
    table(database.leaderboard(student_id, course_id), [
        ("rank", "Rank", 8), ("name", "Student", 30),
        ("attempts", "Attempts", 8), ("correct_answers", "Correct", 8),
        ("accuracy_pct", "Accuracy %", 10),
    ])


def delete_session(database, student_id):
    show_sessions(database, student_id)
    session_id = ask_id("Private session ID to delete: ")
    print("This also deletes the session's messages and practice attempts.")
    confirmation = ask("Type DELETE to confirm: ")
    if confirmation != "DELETE":
        print("Deletion cancelled.")
        return
    database.delete_session(student_id, session_id)
    print(f"Deleted session {session_id}.")


OPERATIONS = {
    "1": ("Browse courses and topics", browse_catalog),
    "2": ("Change course enrollment", change_enrollment),
    "3": ("Start or fork a session", start_session),
    "4": ("Read session history", session_history),
    "5": ("Practice a question", practice),
    "6": ("Complete a session", complete_session),
    "7": ("Change session sharing", change_sharing),
    "8": ("Browse shared sessions", browse_shared),
    "9": ("View topic progress", topic_progress),
    "10": ("View course leaderboard", course_leaderboard),
    "11": ("Delete a private session", delete_session),
}


def main():
    """Open the selected database and run the numbered study menu."""
    parser = argparse.ArgumentParser(description="YouTutor course and practice menu.")
    parser.add_argument("--database", type=Path,
                        default=Path(__file__).with_name("Checkpoint3-dbase.sqlite3"),
                        help="populated SQLite database (default: beside this script)")
    parser.add_argument("--student", type=int, help="active sample student ID to select at startup")
    args = parser.parse_args()
    try:
        database = YouTutorDB(args.database)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"Could not open YouTutor: {error}", file=sys.stderr)
        return 1
    try:
        print("YouTutor\nChoose a sample student. Leave a required prompt blank to go back.")
        if args.student is None:
            student = choose_student(database)
        else:
            students = {row["student_id"]: row for row in database.students()}
            if args.student not in students:
                print("Choose an active student ID with --student.", file=sys.stderr)
                return 1
            student = students[args.student]
        while True:
            print(f"\nYouTutor - {student['name']}")
            for number, (label, _) in OPERATIONS.items():
                print(f"{number}. {label}")
            print("12. Switch student\n0. Exit")
            try:
                choice = ask_choice("Choose an option: ", set(OPERATIONS) | {"0", "12"})
                if choice == "0":
                    break
                if choice == "12":
                    student = choose_student(database)
                else:
                    OPERATIONS[choice][1](database, student["student_id"])
            except CancelInput:
                continue
            except (ValueError, sqlite3.Error) as error:
                print(f"Could not complete that operation: {error}")
    except (EOFError, KeyboardInterrupt, CancelInput):
        print()
    except (ValueError, sqlite3.Error) as error:
        print(f"Could not continue: {error}", file=sys.stderr)
        return 1
    finally:
        database.close()
    print("Goodbye.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
