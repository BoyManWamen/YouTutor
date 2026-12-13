/**
 * YouTutor client controller: manages student selection, course enrollment,
 * study sessions, Gemini chat, practice questions, and progress/leaderboard views.
 */
"use strict";

const byId = (id) => document.getElementById(id);
const state = { csrf: "", student: null, courses: [], course: null, session: null, questions: [], questionId: null, busy: false, sessionTab: "own", gemini: false };

/** Create a DOM element with optional text content and CSS class. */
function node(tag, text, className = "") {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  if (className) item.className = className;
  return item;
}

/** Show or clear a status/error banner in `#notice`. */
function notify(text, error = false) {
  byId("notice").textContent = text;
  byId("notice").classList.toggle("error", error);
  byId("notice").hidden = !text;
}

/** Send a JSON API request with the session CSRF token and throw on HTTP errors. */
async function api(path, method = "GET", data = undefined) {
  const response = await fetch(`/api${path}`, {
    method,
    headers: { "Content-Type": "application/json", "X-CSRF-Token": state.csrf },
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "This action could not be completed.");
  return result;
}

/** Lock controls while running an async UI action and surface errors in `#notice`. */
async function perform(action) {
  if (state.busy) return;
  state.busy = true;
  byId("page-lock").disabled = true;
  byId("page-lock").setAttribute("aria-busy", "true");
  notify("");
  try {
    await action();
  } catch (error) {
    notify(error.message || "Could not reach the server. Please reload the page.", true);
  } finally {
    state.busy = false;
    byId("page-lock").disabled = false;
    byId("page-lock").setAttribute("aria-busy", "false");
  }
}

/** Switch between top-level views (`courses`, `sessions`, `study`, `progress`). */
function showView(name) {
  for (const view of ["courses", "sessions", "study", "progress"]) {
    byId(`${view}-view`).hidden = view !== name;
  }
  for (const view of ["courses", "sessions", "progress"]) {
    byId(`${view}-nav`).classList.toggle("active", view === name || (view === "sessions" && name === "study"));
  }
}

/** Format a SQLite UTC timestamp (`YYYY-MM-DD HH:MM:SS`) into a short local label. */
function formatTime(value) {
  if (!value) return "";
  const iso = value.includes("T") ? value : `${value.replace(" ", "T")}Z`;
  const parsed = new Date(iso);
  if (Number.isNaN(parsed.getTime())) return value;
  return parsed.toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" });
}

/** Initialize CSRF/session state and load the student picker or course workspace. */
async function bootstrap() {
  const result = await api("/bootstrap");
  state.csrf = result.csrf;
  state.student = result.student;
  state.gemini = result.gemini_configured;
  byId("student-select").replaceChildren(...result.students.map((student) => {
    const option = node("option", `${student.name} (${student.email})`);
    option.value = student.student_id;
    return option;
  }));
  byId("welcome").hidden = Boolean(state.student);
  byId("shell").hidden = !state.student;
  if (state.student) {
    byId("student-name").textContent = state.student.name;
    byId("student-email").textContent = state.student.email;
    byId("gemini-status").hidden = state.gemini;
    await loadCourses();
  }
}

/** Load all courses with enrollment status and refresh topics for the selected course. */
async function loadCourses() {
  state.courses = (await api("/courses")).courses;
  byId("course-select").replaceChildren(...state.courses.map((course) => {
    const option = node("option", `${course.course_code} - ${course.title}`);
    option.value = course.course_id;
    return option;
  }));
  if (state.course && state.courses.some((course) => course.course_id === state.course.course_id)) {
    byId("course-select").value = state.course.course_id;
  }
  await loadTopics();
  showView("courses");
}

/** Render topics and enrollment actions for the currently selected course. */
async function loadTopics() {
  const courseId = Number(byId("course-select").value);
  state.course = state.courses.find((course) => course.course_id === courseId);
  const list = byId("topic-list");
  list.replaceChildren();
  if (!state.course) return;
  const active = state.course.enrollment === "active";
  const enrolledDate = state.course.enrolled_at ? ` - ${formatTime(state.course.enrolled_at)}` : "";
  byId("enrollment-status").textContent = (active ? "Enrolled" : state.course.enrollment) + enrolledDate;
  byId("enrollment-button").textContent = active ? "Withdraw from course" : "Enroll in course";
  byId("toggle-add-topic").disabled = !active;
  if (!active) byId("add-topic-form").hidden = true;
  const result = await api(`/courses/${courseId}/topics`);
  for (const topic of result.topics) {
    const row = node("div", undefined, "topic-row");
    const description = node("div");
    const titleRow = node("div", undefined, "topic-title-row");
    titleRow.append(node("h2", topic.title));
    if (topic.viewed) titleRow.append(node("span", "Viewed", "viewed-badge"));
    const countLabel = `${topic.questions} practice ${topic.questions === 1 ? "question" : "questions"}`;
    description.append(titleRow, node("p", countLabel, "muted"));
    const start = node("button", "Start session");
    start.type = "button";
    start.disabled = !active;
    start.addEventListener("click", () => perform(async () => {
      const created = await api("/sessions", "POST", { topic_id: topic.topic_id });
      await openSession(created.session_id);
    }));
    row.append(description, start);
    list.append(row);
  }
  if (!result.topics.length) list.append(node("p", "This course has no topics yet.", "empty"));
}

/** Load and render personal, forked, or shared classmate sessions grouped by course. */
async function loadSessions(tab = "own") {
  state.sessionTab = tab;
  byId("new-session-form").hidden = true;
  const filterSelect = byId("session-course-filter");

  state.courses = (await api("/courses")).courses;
  const availableCourses = state.courses.filter((course) => course.enrollment === "active");
  const prev = filterSelect.value;
  const allOption = node("option", "All enrolled courses");
  allOption.value = "";
  filterSelect.replaceChildren(
    allOption,
    ...availableCourses.map((course) => {
      const option = node("option", `${course.course_code} - ${course.title}`);
      option.value = course.course_id;
      return option;
    })
  );
  if (availableCourses.some((course) => String(course.course_id) === prev)) {
    filterSelect.value = prev;
  } else {
    filterSelect.value = "";
  }
  const query = filterSelect.value ? `?course_id=${encodeURIComponent(filterSelect.value)}` : "";

  const result = await api(`/sessions${query}`);
  const rows = tab === "shared"
    ? result.shared
    : tab === "forked"
      ? result.sessions.filter((row) => row.parent_session_id !== null)
      : result.sessions.filter((row) => row.parent_session_id === null);
  byId("own-sessions").setAttribute("aria-pressed", String(tab === "own"));
  byId("forked-sessions").setAttribute("aria-pressed", String(tab === "forked"));
  byId("shared-sessions").setAttribute("aria-pressed", String(tab === "shared"));
  const list = byId("session-list");
  list.replaceChildren();
  let currentGroup = null;
  for (const row of rows) {
    const groupLabel = `${row.course_code} - ${row.course_title}`;
    if (groupLabel !== currentGroup) {
      currentGroup = groupLabel;
      list.append(node("h2", groupLabel, "session-group-title"));
    }
    const container = node("div", undefined, "session-row");
    const button = node("button");
    button.type = "button";
    button.append(node("strong", `${row.topic} - Session ${row.session_id}`));
    const forkText = row.forks ? ` - ${row.forks} ${row.forks === 1 ? "fork" : "forks"}` : "";
    const parentText = tab === "forked" ? ` - Forked from session ${row.parent_session_id}` : "";
    const timeText = row.started_at ? ` - ${formatTime(row.started_at)}` : "";
    const details = tab === "shared"
      ? `Shared by ${row.shared_by} - ${row.forks} ${row.forks === 1 ? "fork" : "forks"}${timeText}`
      : `${row.status} - ${row.share_status} - ${row.attempts} ${row.attempts === 1 ? "attempt" : "attempts"}${parentText}${forkText}${timeText}`;
    button.append(node("p", details, "muted"));
    button.addEventListener("click", () => perform(() => openSession(row.session_id)));
    container.append(button);
    list.append(container);
  }
  if (!rows.length) {
    const emptyMsg = filterSelect.value
      ? "No sessions found for this course."
      : tab === "shared"
        ? "No shared sessions are available in your enrolled courses."
        : tab === "forked"
          ? "Fork a session from Shared by others to see it here."
          : "Start a session from Courses & topics or click + New session.";
    list.append(node("p", emptyMsg, "empty"));
  }
  showView("sessions");
}

/** Return the latest saved message number for optimistic concurrency checks. */
function messageVersion() {
  const messages = state.session.messages;
  return messages.length ? messages[messages.length - 1].message_no : 0;
}

/** Render saved attempts newest-first, scoped to `questionId` during active practice. */
function renderAttemptList(attempts, questionId = null, active = false) {
  const list = byId("attempt-list");
  const heading = byId("attempts-heading");
  list.replaceChildren();
  const filtered = active && questionId !== null
    ? attempts.filter((attempt) => attempt.question_id === questionId)
    : attempts;

  if (active && questionId !== null) {
    const qIndex = state.questions.findIndex((item) => item.question_id === questionId);
    heading.textContent = qIndex >= 0 ? `Saved attempts - Q${qIndex + 1}` : "Saved attempts";
  } else {
    heading.textContent = "Saved attempts";
  }

  for (const attempt of [...filtered].reverse()) {
    const item = node("div", undefined, "attempt");
    const head = node("div", undefined, "attempt-head");
    const timeLabel = attempt.submitted_at ? ` - ${formatTime(attempt.submitted_at)}` : "";
    head.append(
      node("strong", `Attempt ${attempt.attempt_no}${timeLabel}`),
      node("span", attempt.is_correct ? "Correct" : "Review", `attempt-badge ${attempt.is_correct ? "correct" : "incorrect"}`)
    );
    item.append(head);
    if (!active) {
      const promptEl = node("div", undefined, "formatted-block");
      renderFormattedText(promptEl, attempt.prompt);
      item.append(promptEl);
    }
    item.append(node("p", `Your answer: ${attempt.response}`));
    if (attempt.feedback) {
      const feedbackEl = node("div", undefined, "formatted-block");
      renderFormattedText(feedbackEl, attempt.feedback);
      item.append(feedbackEl);
    }
    list.append(item);
  }
  if (!filtered.length) {
    list.append(node("p", active ? "No attempts for this question yet." : "No attempts in this session yet.", "muted"));
  }
}

/** Sync question selector pills/dropdown and solved progress indicator. */
function renderQuestionControls() {
  const tabs = byId("question-tabs");
  const select = byId("question-select");
  const selectLabel = byId("question-select-label");
  const progress = byId("practice-progress");
  const useTabs = state.questions.length > 0 && state.questions.length <= 6;

  tabs.hidden = !useTabs;
  select.hidden = useTabs || !state.questions.length;
  selectLabel.hidden = select.hidden;

  const solvedCount = state.questions.filter((q) => q.solved).length;
  progress.hidden = !state.questions.length;
  if (state.questions.length) {
    progress.textContent = `${solvedCount} / ${state.questions.length} solved`;
  }

  if (!state.questions.some((q) => q.question_id === state.questionId)) {
    state.questionId = state.questions.length ? state.questions[0].question_id : null;
  }

  tabs.replaceChildren(...state.questions.map((question, index) => {
    const marker = question.solved ? " Solved" : question.attempts > 0 ? " Tried" : "";
    const btn = node("button", `Q${index + 1}${marker}`, `question-tab${question.solved ? " solved" : ""}`);
    btn.type = "button";
    btn.setAttribute("role", "tab");
    btn.setAttribute("aria-selected", String(question.question_id === state.questionId));
    btn.title = `Level ${question.difficulty}`;
    btn.addEventListener("click", () => selectQuestion(question.question_id));
    return btn;
  }));

  select.replaceChildren(...state.questions.map((question, index) => {
    const marker = question.solved ? " - Solved" : question.attempts > 0 ? ` - ${question.attempts} tries` : "";
    const option = node("option", `Q${index + 1} - Level ${question.difficulty}${marker}`);
    option.value = question.question_id;
    return option;
  }));
  if (state.questionId !== null) select.value = String(state.questionId);
}

/** Switch the active practice question and reset transient hint/feedback boxes. */
function selectQuestion(questionId) {
  if (state.questionId !== questionId) {
    byId("practice-hint").hidden = true;
    byId("practice-hint").replaceChildren();
    byId("practice-feedback").hidden = true;
    byId("practice-feedback").replaceChildren();
  }
  state.questionId = questionId;
  renderQuestionControls();
  showQuestion();
}

/** Display styled grading feedback and unlock answer reveal after multiple tries. */
function showPracticeFeedback(result) {
  const box = byId("practice-feedback");
  box.replaceChildren();
  box.className = `feedback-card ${result.is_correct ? "is-correct" : "is-review"}`;
  box.append(node("div", result.is_correct ? "Correct" : "Keep going", "feedback-badge"));
  const body = node("div", undefined, "formatted-block");
  renderFormattedText(body, result.feedback);
  box.append(body);

  const renderAnswer = () => {
    const ans = node("div", undefined, "feedback-answer");
    renderFormattedText(ans, `**Expected answer:** ${result.answer_key}`);
    return ans;
  };

  if (result.is_correct) {
    box.append(renderAnswer());
  } else {
    box.append(node("p", "Try revising your answer above, or ask the tutor in chat for help.", "muted"));
    if (result.answer_key) {
      const reveal = node("button", "Reveal answer", "show-answer-btn");
      reveal.type = "button";
      reveal.addEventListener("click", () => reveal.replaceWith(renderAnswer()));
      box.append(reveal);
    }
  }
  box.hidden = false;
}

/** Open a study session, load its conversation and questions, and configure controls. */
async function openSession(sessionId) {
  const sameSession = state.session && state.session.session.session_id === sessionId;
  if (!sameSession) {
    state.questionId = null;
    byId("generate-form").hidden = true;
    byId("practice-hint").hidden = true;
    byId("practice-hint").replaceChildren();
    byId("practice-feedback").hidden = true;
    byId("practice-feedback").replaceChildren();
  }
  const history = await api(`/sessions/${sessionId}`);
  state.session = history;
  const session = history.session;
  const owned = session.student_id === state.student.student_id;
  const active = owned && session.status === "active" && Boolean(session.enrolled);
  byId("session-meta").textContent = `${session.course_code} - Session ${session.session_id}`;
  byId("session-title").textContent = session.topic;
  const sessionTimes = [
    session.started_at ? `Started ${formatTime(session.started_at)}` : "",
    session.ended_at ? `Ended ${formatTime(session.ended_at)}` : "",
  ].filter(Boolean).join(" - ");
  byId("session-status").textContent = `${session.status} - ${session.share_status}${session.parent_session_id ? ` - Forked from session ${session.parent_session_id}` : ""}${sessionTimes ? ` - ${sessionTimes}` : ""}`;
  byId("complete").hidden = !owned || session.status !== "active";
  byId("sharing").hidden = !owned || session.status !== "completed";
  byId("sharing").textContent = session.share_status === "shared" ? "Make private" : "Share session";
  byId("delete").hidden = !owned || session.share_status !== "private";
  byId("fork").hidden = owned || session.share_status !== "shared";
  byId("chat-form").hidden = !active;
  byId("read-only").hidden = active;
  if (!owned) {
    byId("read-only").textContent = "You are reading a shared session. Fork it to continue with your own tutor.";
  } else if (session.status === "active") {
    byId("read-only").textContent = "Enroll in this course to continue studying. Your saved history is available here.";
  } else {
    byId("read-only").textContent = "This session is complete. Start a new session to keep studying.";
  }
  byId("send").disabled = !state.gemini;
  const messages = byId("messages");
  messages.replaceChildren();
  for (const message of history.messages) {
    const item = node("article", undefined, `message ${message.role}`);
    const content = node("div", undefined, "content");
    renderFormattedText(content, message.content);
    const author = message.role === "student" ? "Student" : "Tutor";
    const timeLabel = message.created_at ? ` - ${formatTime(message.created_at)}` : "";
    item.append(node("div", `${author}${timeLabel}`, "author"), content);
    messages.append(item);
  }
  if (!history.messages.length) messages.append(node("p", "Ask a question about this topic, or try a practice question.", "empty"));
  byId("practice-form").hidden = !active;
  byId("practice-progress").hidden = !active;
  byId("generate-question").hidden = !active;
  byId("generate-question").disabled = !state.gemini;
  byId("practice-unavailable").hidden = active;
  byId("practice-unavailable").textContent = "Practice is available in your active sessions.";
  if (!active) {
    byId("generate-form").hidden = true;
    byId("practice-hint").hidden = true;
    byId("practice-feedback").hidden = true;
    renderAttemptList(history.attempts, null, false);
  }
  if (active) {
    state.questions = (await api(`/sessions/${sessionId}/questions`)).questions;
    renderQuestionControls();
    byId("submit-answer").disabled = !state.questions.length;
    byId("hint-button").disabled = !state.questions.length;
    showQuestion();
  }
  showView("study");
  messages.scrollTop = messages.scrollHeight;
}

/** Render the selected question prompt, MC choices or free-response box, and attempts. */
function showQuestion() {
  const question = state.questions.find((item) => item.question_id === state.questionId);
  const choiceList = byId("choice-list");
  const responseLabel = byId("response-label");
  const responseBox = byId("response");
  choiceList.replaceChildren();

  if (question) {
    const status = question.solved
      ? "Solved"
      : question.attempts === 0
        ? "Not tried"
        : `${question.attempts} ${question.attempts === 1 ? "attempt" : "attempts"}`;
    byId("question-meta").textContent = `Level ${question.difficulty} - ${status}`;
    renderFormattedText(byId("question-prompt"), question.prompt);

    const choices = Array.isArray(question.choices) ? question.choices : null;
    if (choices && choices.length) {
      choiceList.hidden = false;
      responseLabel.hidden = true;
      responseBox.hidden = true;
      responseBox.required = false;
      responseBox.disabled = true;
      choices.forEach((choice, index) => {
        const label = node("label", undefined, "choice-option");
        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = "practice-choice";
        radio.value = choice.value;
        radio.required = index === 0;
        const text = node("span", undefined, "choice-label");
        renderFormattedText(text, choice.label);
        label.append(radio, text);
        choiceList.append(label);
      });
    } else {
      choiceList.hidden = true;
      responseLabel.hidden = false;
      responseBox.hidden = false;
      responseBox.required = true;
      responseBox.disabled = false;
    }
  } else {
    byId("question-meta").textContent = "";
    byId("question-prompt").textContent = "No practice questions are available for this topic.";
    choiceList.hidden = true;
    responseLabel.hidden = false;
    responseBox.hidden = false;
    responseBox.required = false;
    responseBox.disabled = true;
  }

  if (state.session) {
    renderAttemptList(state.session.attempts, state.questionId, true);
  }
}

/**
 * Load ranked course accuracy standings for the selected active course.
 */
async function loadLeaderboard() {
  const select = byId("leaderboard-course");
  const tbody = byId("leaderboard-rows");
  tbody.replaceChildren();
  const courseId = Number(select.value);
  if (!courseId) {
    const td = node("td", "Enroll in a course to see its leaderboard.");
    td.colSpan = 5;
    const tr = node("tr");
    tr.append(td);
    tbody.append(tr);
    return;
  }
  const result = await api(`/courses/${courseId}/leaderboard`);
  for (const row of result.leaderboard) {
    const isSelf = state.student && row.name === state.student.name;
    const tr = node("tr", undefined, isSelf ? "leaderboard-self" : "");
    const label = isSelf ? `${row.name} (you)` : row.name;
    for (const value of [`#${row.rank}`, label, row.attempts, row.correct_answers, `${row.accuracy_pct}%`]) {
      tr.append(node("td", String(value)));
    }
    tbody.append(tr);
  }
  if (!result.leaderboard.length) {
    const td = node("td", "No completed practice attempts in this course yet.");
    td.colSpan = 5;
    const tr = node("tr");
    tr.append(td);
    tbody.append(tr);
  }
}

/**
 * Load completed-session progress and active course leaderboard standings.
 */
async function loadProgress() {
  const [progressResult, coursesResult] = await Promise.all([api("/progress"), api("/courses")]);
  state.courses = coursesResult.courses;
  byId("progress-rows").replaceChildren();
  for (const row of progressResult.progress) {
    const tr = node("tr");
    for (const value of [row.course_code, row.topic, row.attempts, row.correct_answers, row.accuracy_pct === null ? " - " : `${row.accuracy_pct}%`, row.progress]) {
      tr.append(node("td", String(value)));
    }
    byId("progress-rows").append(tr);
  }
  if (!progressResult.progress.length) {
    const td = node("td", "Enroll in a course to see its topics here.");
    td.colSpan = 6;
    const tr = node("tr");
    tr.append(td);
    byId("progress-rows").append(tr);
  }

  const activeCourses = state.courses.filter((course) => course.enrollment === "active");
  const select = byId("leaderboard-course");
  const prev = select.value;
  select.replaceChildren(...activeCourses.map((course) => {
    const option = node("option", `${course.course_code} - ${course.title}`);
    option.value = course.course_id;
    return option;
  }));
  select.disabled = !activeCourses.length;
  if (activeCourses.some((course) => String(course.course_id) === prev)) {
    select.value = prev;
  }
  await loadLeaderboard();
  showView("progress");
}

byId("student-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    const studentId = Number(byId("student-select").value);
    state.csrf = (await api("/bootstrap")).csrf;
    await api("/student", "POST", { student_id: studentId });
    state.course = null;
    await bootstrap();
  });
});
byId("courses-nav").addEventListener("click", () => perform(loadCourses));
byId("sessions-nav").addEventListener("click", () => perform(() => loadSessions()));
byId("progress-nav").addEventListener("click", () => perform(loadProgress));
byId("leaderboard-course").addEventListener("change", () => perform(loadLeaderboard));
byId("history-button").addEventListener("click", () => perform(() => loadSessions()));
byId("own-sessions").addEventListener("click", () => perform(() => loadSessions("own")));
byId("forked-sessions").addEventListener("click", () => perform(() => loadSessions("forked")));
byId("shared-sessions").addEventListener("click", () => perform(() => loadSessions("shared")));
byId("session-course-filter").addEventListener("change", () => perform(() => loadSessions(state.sessionTab)));
/** Populate the inline new-session topic dropdown for the chosen course. */
async function loadSessionTopics() {
  const courseId = Number(byId("session-course-select").value);
  const topicSelect = byId("session-topic-select");
  const submit = byId("start-session-submit");
  topicSelect.replaceChildren();
  if (!courseId) {
    topicSelect.disabled = true;
    submit.disabled = true;
    return;
  }
  const result = await api(`/courses/${courseId}/topics`);
  topicSelect.replaceChildren(...result.topics.map((topic) => {
    const option = node("option", topic.title);
    option.value = topic.topic_id;
    return option;
  }));
  const hasTopics = result.topics.length > 0;
  topicSelect.disabled = !hasTopics;
  submit.disabled = !hasTopics;
}

/** Open and populate the inline new-session picker using active enrollments. */
async function openNewSessionForm() {
  const form = byId("new-session-form");
  if (!form.hidden) {
    form.hidden = true;
    return;
  }
  state.courses = (await api("/courses")).courses;
  const activeCourses = state.courses.filter((course) => course.enrollment === "active");
  const courseSelect = byId("session-course-select");
  courseSelect.replaceChildren(...activeCourses.map((course) => {
    const option = node("option", `${course.course_code} - ${course.title}`);
    option.value = course.course_id;
    return option;
  }));
  const hasCourses = activeCourses.length > 0;
  courseSelect.disabled = !hasCourses;
  byId("new-session-empty").hidden = hasCourses;
  await loadSessionTopics();
  form.hidden = false;
}

byId("course-select").addEventListener("change", () => perform(async () => {
  byId("add-topic-form").hidden = true;
  await loadTopics();
}));
byId("toggle-add-topic").addEventListener("click", () => {
  const form = byId("add-topic-form");
  form.hidden = !form.hidden;
  if (!form.hidden) byId("new-topic-title").focus();
});
byId("cancel-add-topic").addEventListener("click", () => {
  byId("add-topic-form").hidden = true;
});
byId("add-topic-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    await api(`/courses/${state.course.course_id}/topics`, "POST", { title: byId("new-topic-title").value });
    byId("new-topic-title").value = "";
    byId("add-topic-form").hidden = true;
    await loadTopics();
    notify("Topic added.");
  });
});
byId("toggle-new-session").addEventListener("click", () => perform(openNewSessionForm));
byId("cancel-new-session").addEventListener("click", () => {
  byId("new-session-form").hidden = true;
});
byId("session-course-select").addEventListener("change", () => perform(loadSessionTopics));
byId("new-session-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    const created = await api("/sessions", "POST", { topic_id: Number(byId("session-topic-select").value) });
    byId("new-session-form").hidden = true;
    await openSession(created.session_id);
  });
});
byId("enrollment-button").addEventListener("click", () => perform(async () => {
  await api("/enrollment", "POST", { course_id: state.course.course_id, status: state.course.enrollment === "active" ? "withdrawn" : "active" });
  await loadCourses();
}));
byId("fork").addEventListener("click", () => perform(async () => {
  const source = state.session.session;
  const result = await api("/sessions", "POST", { topic_id: source.topic_id, parent_session_id: source.session_id });
  await openSession(result.session_id);
}));
byId("complete").addEventListener("click", () => perform(async () => {
  const id = state.session.session.session_id;
  await api(`/sessions/${id}/complete`, "POST", {});
  await openSession(id);
}));
byId("sharing").addEventListener("click", () => perform(async () => {
  const current = state.session.session;
  await api(`/sessions/${current.session_id}/sharing`, "POST", { shared: current.share_status !== "shared" });
  await openSession(current.session_id);
}));
byId("question-select").addEventListener("change", () => selectQuestion(Number(byId("question-select").value)));
byId("generate-question").addEventListener("click", () => {
  const form = byId("generate-form");
  form.hidden = !form.hidden;
  if (!form.hidden) byId("generate-focus").focus();
});
byId("generate-cancel").addEventListener("click", () => {
  byId("generate-form").hidden = true;
});
byId("generate-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    notify("Generating a tailored practice question.");
    const id = state.session.session.session_id;
    const rawDifficulty = byId("generate-difficulty").value;
    const payload = {
      focus: byId("generate-focus").value.trim() || null,
      difficulty: rawDifficulty ? Number(rawDifficulty) : null,
      question_type: byId("generate-type").value,
    };
    const result = await api(`/sessions/${id}/questions/generate`, "POST", payload);
    byId("generate-form").hidden = true;
    byId("generate-focus").value = "";
    byId("practice-hint").hidden = true;
    byId("practice-hint").replaceChildren();
    byId("practice-feedback").hidden = true;
    byId("practice-feedback").replaceChildren();
    state.questionId = result.question.question_id;
    await openSession(id);
    notify("");
  });
});
byId("hint-button").addEventListener("click", () => perform(async () => {
  if (state.questionId === null) return;
  notify("Getting a hint.");
  const id = state.session.session.session_id;
  const result = await api(`/sessions/${id}/hint`, "POST", { question_id: state.questionId });
  const box = byId("practice-hint");
  renderFormattedText(box, result.hint);
  box.hidden = false;
  notify("");
}));
byId("chat-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    notify("Gemini is thinking.");
    const id = state.session.session.session_id;
    await api(`/sessions/${id}/chat`, "POST", { message: byId("message").value, expected_message_no: messageVersion() });
    byId("message").value = "";
    await openSession(id);
    notify("");
  });
});
byId("practice-form").addEventListener("submit", (event) => {
  event.preventDefault();
  perform(async () => {
    const question = state.questions.find((item) => item.question_id === state.questionId);
    const selected = byId("choice-list").querySelector("input[name='practice-choice']:checked");
    const responseText = question && question.choices ? (selected ? selected.value : "") : byId("response").value;
    if (!responseText.trim()) {
      notify("Choose or enter an answer before submitting.", true);
      return;
    }
    notify(state.gemini ? "Gemini is reviewing your answer." : "Checking your answer.");
    const id = state.session.session.session_id;
    const result = await api(`/sessions/${id}/attempts`, "POST", {
      question_id: state.questionId, response: responseText,
      expected_message_no: messageVersion(),
    });
    byId("response").value = "";
    byId("practice-hint").hidden = true;
    byId("practice-hint").replaceChildren();
    await openSession(id);
    showPracticeFeedback(result);
    notify("");
  });
});
byId("delete").addEventListener("click", () => byId("delete-dialog").showModal());
byId("cancel-delete").addEventListener("click", () => byId("delete-dialog").close());
byId("confirm-delete").addEventListener("click", () => perform(async () => {
  byId("delete-dialog").close();
  await api(`/sessions/${state.session.session.session_id}`, "DELETE");
  state.session = null;
  await loadSessions();
}));
byId("exit").addEventListener("click", () => perform(async () => {
  state.csrf = (await api("/bootstrap")).csrf;
  await api("/exit", "POST", {});
  state.session = null;
  await bootstrap();
}));
perform(bootstrap);
