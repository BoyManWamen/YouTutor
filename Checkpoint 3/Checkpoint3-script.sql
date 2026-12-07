-- CSE 111 Fall 2026: Project Checkpoint 3
-- YouTutor: Campus AI Learning Platform
-- Julian Lee and Richard Chen

-- Schema modifications: All nine table definitions are unchanged.
-- Retained the Checkpoint 2 indexes, progress view, and session trigger.

PRAGMA foreign_keys = ON;
.headers on
.mode column
.bail on

-- Summarize completed practice by student and topic.
CREATE VIEW IF NOT EXISTS CompletedTopicProgress AS
WITH topic_scores AS (
    SELECT s.student_id, s.topic_id, COUNT(*) AS attempts,
           SUM(a.is_correct) AS correct_answers
    FROM LearningSessions AS s
    JOIN QuestionAttempts AS a ON a.session_id = s.session_id
    WHERE s.status = 'completed'
    GROUP BY s.student_id, s.topic_id
)
SELECT student_id, topic_id, attempts, correct_answers,
       ROUND(100.0 * correct_answers / attempts, 1) AS accuracy_pct,
       CASE
           WHEN 100.0 * correct_answers / attempts < 70 THEN 'review'
           ELSE 'on track'
       END AS progress
FROM topic_scores;

-- Validate enrollment and fork sources, then record the viewed topic.
CREATE TRIGGER IF NOT EXISTS track_new_session
AFTER INSERT ON LearningSessions
BEGIN
    SELECT RAISE(ABORT, 'An active course enrollment is required')
    WHERE NOT EXISTS (
        SELECT 1
        FROM Topics AS t
        JOIN CourseEnrollments AS e ON e.course_id = t.course_id
        JOIN Students AS st ON st.student_id = e.student_id
        WHERE t.topic_id = NEW.topic_id AND st.student_id = NEW.student_id
          AND st.active = 1 AND e.status = 'active'
    );

    SELECT RAISE(ABORT, 'A fork requires a shared session on the same topic')
    WHERE NEW.parent_session_id IS NOT NULL AND NOT EXISTS (
        SELECT 1
        FROM LearningSessions AS parent
        WHERE parent.session_id = NEW.parent_session_id
          AND parent.topic_id = NEW.topic_id AND parent.share_status = 'shared'
    );

    INSERT INTO TopicViews (student_id, topic_id)
    VALUES (NEW.student_id, NEW.topic_id)
    ON CONFLICT (student_id, topic_id) DO NOTHING;
END;

.parameter init
.parameter set :student_id 8
.parameter set :course_id 1
.parameter set :topic_id 1
.parameter set :source_id 1
.parameter set :question_id 1
.parameter set :response "'INNER JOIN'"
.parameter set :correct 1
.parameter set :feedback "'Correct. An inner join keeps only matching rows.'"

BEGIN;

-- List the active sample student accounts.
SELECT student_id, name, email
FROM Students
WHERE active = 1
ORDER BY student_id;

-- Show the course catalog with this student's enrollment and topic counts.
SELECT c.course_id, c.course_code, c.title,
       COALESCE(e.status, 'not enrolled') AS enrollment,
       COUNT(t.topic_id) AS topics
FROM Courses AS c
LEFT JOIN CourseEnrollments AS e
    ON e.course_id = c.course_id AND e.student_id = :student_id
LEFT JOIN Topics AS t ON t.course_id = c.course_id
GROUP BY c.course_id, c.course_code, c.title, e.status
ORDER BY c.course_code;

-- List the selected course's topics with their question counts.
SELECT t.topic_id, t.title, t.sequence_no, COUNT(q.question_id) AS questions
FROM Topics AS t
LEFT JOIN PracticeQuestions AS q ON q.topic_id = t.topic_id
WHERE t.course_id = :course_id
GROUP BY t.topic_id, t.title, t.sequence_no
ORDER BY t.sequence_no;

-- Enroll or reactivate a student without duplicating their enrollment.
INSERT INTO CourseEnrollments (student_id, course_id, status)
VALUES (:student_id, :course_id, 'active')
ON CONFLICT(student_id, course_id) DO UPDATE SET status = excluded.status;

-- List shared sessions available in the student's active courses.
SELECT s.session_id, c.course_code, t.title AS topic,
       st.name AS shared_by, COUNT(f.session_id) AS forks
FROM LearningSessions AS s
JOIN Topics AS t ON t.topic_id = s.topic_id
JOIN Courses AS c ON c.course_id = t.course_id
JOIN Students AS st ON st.student_id = s.student_id
JOIN CourseEnrollments AS e
    ON e.course_id = c.course_id AND e.student_id = :student_id
       AND e.status = 'active'
LEFT JOIN LearningSessions AS f ON f.parent_session_id = s.session_id
WHERE s.share_status = 'shared' AND s.student_id <> :student_id
GROUP BY s.session_id, c.course_code, t.title, st.name
ORDER BY c.course_code, t.title, s.session_id;

-- Start a private fork; the session trigger checks enrollment and the shared source.
INSERT INTO LearningSessions (student_id, topic_id, parent_session_id)
VALUES (:student_id, :topic_id, :source_id)
RETURNING session_id, student_id, topic_id, parent_session_id;

.parameter set :session_id "(SELECT last_insert_rowid())"

-- Copy the shared source's conversation into the new private fork.
INSERT INTO AIMessages (session_id, message_no, role, content)
SELECT :session_id, message_no, role, content
FROM AIMessages
WHERE session_id = :source_id
ORDER BY message_no;

-- Save a tutoring question and its returned Gemini response together.
WITH next_message AS (
    SELECT COALESCE(MAX(message_no), 0) AS base
    FROM AIMessages WHERE session_id = :session_id
), new_messages(step, role, content) AS (
    VALUES (1, 'student', 'How does an inner join work?'),
           (2, 'assistant', 'An inner join keeps matching rows from both tables.')
)
INSERT INTO AIMessages (session_id, message_no, role, content)
SELECT :session_id, next_message.base + new_messages.step, role, content
FROM next_message CROSS JOIN new_messages
ORDER BY new_messages.step;

-- List the session's practice questions while keeping answer keys hidden.
SELECT q.question_id, q.prompt, q.difficulty, COUNT(a.attempt_no) AS attempts
FROM PracticeQuestions AS q
LEFT JOIN QuestionAttempts AS a
    ON a.question_id = q.question_id AND a.session_id = :session_id
WHERE q.topic_id = :topic_id
GROUP BY q.question_id, q.prompt, q.difficulty
ORDER BY COUNT(a.attempt_no), q.difficulty, q.question_id;

-- Record the submitted response after application grading.
INSERT INTO QuestionAttempts
    (session_id, attempt_no, question_id, response, is_correct, feedback)
SELECT :session_id, COALESCE(MAX(attempt_no), 0) + 1,
       :question_id, :response, :correct, :feedback
FROM QuestionAttempts
WHERE session_id = :session_id;

-- Save the prompt, response, and feedback in the conversation.
WITH next_message AS (
    SELECT COALESCE(MAX(message_no), 0) AS base
    FROM AIMessages WHERE session_id = :session_id
), new_messages(step, role, content) AS (
    VALUES (1, 'assistant', (SELECT prompt FROM PracticeQuestions WHERE question_id = :question_id)),
           (2, 'student', :response),
           (3, 'assistant', :feedback)
)
INSERT INTO AIMessages (session_id, message_no, role, content)
SELECT :session_id, next_message.base + new_messages.step, role, content
FROM next_message CROSS JOIN new_messages
ORDER BY new_messages.step;

-- Display the selected session's messages in conversation order.
SELECT message_no, role, content, created_at
FROM AIMessages
WHERE session_id = :session_id
ORDER BY message_no;

-- Close the student's active session.
UPDATE LearningSessions
SET status = 'completed', ended_at = MAX(CURRENT_TIMESTAMP, started_at)
WHERE session_id = :session_id AND student_id = :student_id AND status = 'active';

-- Publish the student's completed session.
UPDATE LearningSessions
SET share_status = 'shared'
WHERE session_id = :session_id AND student_id = :student_id AND status = 'completed';

-- Show completed practice progress, including enrolled topics with no attempts.
SELECT c.course_code, t.title AS topic, COALESCE(p.attempts, 0) AS attempts,
       COALESCE(p.correct_answers, 0) AS correct_answers, p.accuracy_pct,
       COALESCE(p.progress, 'not practiced') AS progress
FROM CourseEnrollments AS e
JOIN Courses AS c ON c.course_id = e.course_id
JOIN Topics AS t ON t.course_id = c.course_id
LEFT JOIN CompletedTopicProgress AS p
    ON p.student_id = e.student_id AND p.topic_id = t.topic_id
WHERE e.student_id = :student_id AND e.status = 'active'
ORDER BY c.course_code, t.sequence_no;

-- Rank active course members by accuracy across completed sessions.
WITH scores AS (
    SELECT st.student_id, st.name, SUM(p.attempts) AS attempts,
           SUM(p.correct_answers) AS correct_answers
    FROM Students AS st
    JOIN CourseEnrollments AS e
        ON e.student_id = st.student_id AND e.status = 'active'
    JOIN Topics AS t ON t.course_id = e.course_id
    JOIN CompletedTopicProgress AS p
        ON p.student_id = st.student_id AND p.topic_id = t.topic_id
    WHERE st.active = 1 AND e.course_id = :course_id
    GROUP BY st.student_id, st.name
)
SELECT DENSE_RANK() OVER (
           ORDER BY 1.0 * correct_answers / attempts DESC
       ) AS rank,
       name, attempts, correct_answers,
       ROUND(100.0 * correct_answers / attempts, 1) AS accuracy_pct
FROM scores
ORDER BY rank, name, student_id;

-- Make the completed session private before deleting it.
UPDATE LearningSessions
SET share_status = 'private'
WHERE session_id = :session_id AND student_id = :student_id AND status = 'completed'
  AND NOT EXISTS (
      SELECT 1 FROM LearningSessions AS child
      WHERE child.parent_session_id = :session_id
  );

-- Delete the private session only if no other session branches from it.
DELETE FROM LearningSessions
WHERE session_id = :session_id AND student_id = :student_id AND share_status = 'private'
  AND NOT EXISTS (
      SELECT 1 FROM LearningSessions AS child
      WHERE child.parent_session_id = :session_id
  );

-- Create a custom topic using the next sequence number in the selected course.
.parameter set :custom_title "'Checkpoint 3 Review'"
INSERT INTO Topics (course_id, title, sequence_no)
SELECT :course_id, :custom_title, COALESCE(MAX(sequence_no), 0) + 1
FROM Topics
WHERE course_id = :course_id;
.parameter set :custom_topic_id "(SELECT last_insert_rowid())"

-- Save a validated generated free-response question in the topic's question bank.
.parameter set :generated_prompt "'What do parameterized queries help prevent?'"
.parameter set :generated_answer "'SQL injection'"
.parameter set :generated_explanation "'Binding values keeps user input separate from SQL syntax.'"
.parameter set :generated_difficulty 1
INSERT INTO PracticeQuestions (topic_id, prompt, answer_key, explanation, difficulty)
VALUES (:custom_topic_id, :generated_prompt, :generated_answer,
        :generated_explanation, :generated_difficulty);

ROLLBACK;
