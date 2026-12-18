"""Check Notion connectivity or run the synthetic quiz demonstration."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
import threading
from datetime import datetime, timezone
from pathlib import Path
from time import monotonic, sleep
from uuid import UUID, uuid4

import requests
from dotenv import load_dotenv

if __package__:
    from .grading import grade_quiz
    from .input_validation import validate_inputs
    from .llm_transform import (ERROR_OUTPUT_INVALID, EXIT_DELIVERY, EXIT_INPUT, EXIT_LLM,
                                EXIT_OK, LLMError, build_llm_payload, build_prompt, call_llm,
                                fail)
    from .output_validation import build_report, validate_llm_response
    from .report_blocks import MAX_BLOCKS, chunk_blocks, image_block, report_blocks
    from .report_charts import build_charts
    from .sample_report import EXAMPLES, sample_blocks, sample_inputs, sample_report
else:
    from grading import grade_quiz
    from input_validation import validate_inputs
    from llm_transform import (ERROR_OUTPUT_INVALID, EXIT_DELIVERY, EXIT_INPUT, EXIT_LLM,
                               EXIT_OK, LLMError, build_llm_payload, build_prompt, call_llm,
                               fail)
    from output_validation import build_report, validate_llm_response
    from report_blocks import MAX_BLOCKS, chunk_blocks, image_block, report_blocks
    from report_charts import build_charts
    from sample_report import EXAMPLES, sample_blocks, sample_inputs, sample_report

API = "https://api.notion.com/v1/"
TITLE = "Ironhack - Notion connectivity test"
REPORT_TITLE = "Quiz Report \u2013 QUIZ001"
ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
QUIZ_PATH = DATA / "quiz_questions.csv"
RESPONSES_PATH = DATA / "student_responses.csv"
EVIDENCE = ROOT / "evidence_local"
PUBLISHED_EVIDENCE = ROOT / "evidence_published"
DELIVERY_DB = EVIDENCE / "delivery_state.sqlite3"
PAUSE_APPEND = 0.4
MAX_PAYLOAD_BYTES = 450_000
SPINNER_FRAMES = ("|", "/", "-", "\\")
SPINNER_INTERVAL = 0.1

NOTION_AUTH_FAILED = "NOTION_AUTH_FAILED"
NOTION_PARENT_NOT_FOUND = "NOTION_PARENT_NOT_FOUND"
NOTION_RATE_LIMITED = "NOTION_RATE_LIMITED"
NOTION_REQUEST_FAILED = "NOTION_REQUEST_FAILED"
NOTION_DELIVERY_UNCERTAIN = "NOTION_DELIVERY_UNCERTAIN"
NOTION_PUBLISH_PARTIAL = "NOTION_PUBLISH_PARTIAL"
NOTION_DUPLICATE_AMBIGUOUS = "NOTION_DUPLICATE_AMBIGUOUS"
NOTION_VERIFY_FAILED = "NOTION_VERIFY_FAILED"
NOTION_CONFIGURATION = "NOTION_CONFIGURATION"
NOTION_DELIVERY_IN_PROGRESS = "NOTION_DELIVERY_IN_PROGRESS"


class NotionError(Exception):
    """Safe to display without exposing credentials or page identifiers."""

    def __init__(self, message, code=NOTION_REQUEST_FAILED, uncertain=False,
                 page_id=None, batch=None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.uncertain = uncertain
        self.page_id = page_id
        self.batch = batch


# Avoid animation output when stderr is captured, redirected or dumb.
def progress_enabled(stream=None):
    stream = sys.stderr if stream is None else stream
    try:
        return stream.isatty() and os.environ.get("TERM", "") != "dumb"
    except (AttributeError, ValueError):
        return False


# Show an in-place terminal activity line while a long request is running.
class Spinner:
    def __init__(self, label, stream=None, enabled=None, interval=SPINNER_INTERVAL):
        self.label = label
        self.stream = sys.stderr if stream is None else stream
        if enabled is None:
            enabled = progress_enabled(self.stream)
        self.enabled = enabled
        self.interval = interval
        self._lock = threading.Lock()
        self._done = threading.Event()
        self._paused = threading.Event()
        self._thread = None
        self._start = monotonic()
        self._frame = 0
        self._last_len = 0
        self._rendered = False

    def _line(self):
        frame = SPINNER_FRAMES[self._frame % len(SPINNER_FRAMES)]
        return f"{frame} {self.label}... {monotonic() - self._start:.1f}s"

    def _write_locked(self):
        if not self.enabled or self._paused.is_set():
            return
        line = self._line()
        padding = " " * max(0, self._last_len - len(line))
        self.stream.write("\r" + line + padding)
        self.stream.flush()
        self._last_len = max(self._last_len, len(line))
        self._rendered = True
        self._frame += 1

    def _clear_locked(self):
        if self._rendered or self._last_len:
            self.stream.write("\r" + " " * self._last_len + "\r")
            self.stream.flush()
        self._last_len = 0
        self._rendered = False

    def _run(self):
        while not self._done.is_set():
            with self._lock:
                self._write_locked()
            self._done.wait(self.interval)

    def start(self):
        if not self.enabled or self._thread is not None:
            return self
        self._start = monotonic()
        with self._lock:
            self._write_locked()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        return self

    def pause(self):
        if not self.enabled:
            return
        self._paused.set()
        with self._lock:
            self._clear_locked()

    def resume(self):
        if not self.enabled or self._done.is_set() or not self._paused.is_set():
            return
        self._paused.clear()
        with self._lock:
            self._write_locked()

    def stop(self, final=None):
        if not self.enabled:
            return
        self._done.set()
        thread = self._thread
        self._thread = None
        if thread is not None:
            thread.join(timeout=max(0.5, self.interval * 5))
        with self._lock:
            self._clear_locked()
            if final:
                self.stream.write(final + "\n")
                self.stream.flush()


# Read a required setting without echoing its value.
def setting(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise NotionError(f"Missing {name}", code=NOTION_CONFIGURATION)
    return value


# Normalize Notion IDs before comparing them or using them in URLs.
def page_id(value):
    try:
        return str(UUID(str(value)))
    except (ValueError, AttributeError, TypeError):
        raise NotionError("Invalid Notion page identifier.",
                          code=NOTION_CONFIGURATION) from None


# Validate the configuration before making any requests.
def configuration():
    token = setting("NOTION_API_KEY")
    try:
        parent = page_id(setting("NOTION_PARENT_PAGE_ID"))
    except NotionError:
        raise NotionError("Missing or invalid NOTION_PARENT_PAGE_ID",
                          code=NOTION_CONFIGURATION) from None
    headers = {"Authorization": "Bearer " + token, "Notion-Version": "2026-03-11"}
    return headers, parent


# Retry transient reads and explicit rate limits. Never replay an uncertain write.
def request(headers, method, route, **kwargs):
    not_found_code = kwargs.pop("not_found_code", NOTION_REQUEST_FAILED)
    failure = "Notion request failed."
    code = NOTION_REQUEST_FAILED
    for attempt in range(3):
        delay = 2 ** attempt
        try:
            reply = requests.request(method, API + route, headers=headers,
                                     timeout=15, allow_redirects=False, **kwargs)
        except requests.RequestException:
            if method in ("POST", "PATCH"):
                raise NotionError("Delivery uncertain. Check Notion before retrying.",
                                  code=NOTION_DELIVERY_UNCERTAIN, uncertain=True) from None
            failure = "Notion connection failed."
            code = NOTION_REQUEST_FAILED
        else:
            status = reply.status_code
            if 200 <= status < 300:
                try:
                    data = reply.json()
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    uncertain = method in ("POST", "PATCH")
                    raise NotionError(
                        "Invalid Notion response. Check the page before retrying.",
                        code=NOTION_DELIVERY_UNCERTAIN if uncertain else NOTION_REQUEST_FAILED,
                        uncertain=uncertain)
                return data
            failure = f"Notion returned HTTP {status}."
            if status == 429:
                code = NOTION_RATE_LIMITED
                wait = reply.headers.get("Retry-After", "")
                if wait.isdigit():
                    delay = max(delay, int(wait))
            elif method in ("POST", "PATCH") and status >= 500:
                raise NotionError(failure + " Delivery uncertain. Check Notion before retrying.",
                                  code=NOTION_DELIVERY_UNCERTAIN, uncertain=True)
            elif status in (401, 403):
                raise NotionError(failure + " Check credentials and page permissions.",
                                  code=NOTION_AUTH_FAILED)
            elif status == 404:
                raise NotionError(failure + " Check the parent page and permissions.",
                                  code=not_found_code)
            elif status not in (500, 502, 503, 504):
                raise NotionError(failure + " Check credentials and page permissions.",
                                  code=NOTION_REQUEST_FAILED)
            else:
                code = NOTION_REQUEST_FAILED
        if attempt < 2:
            sleep(delay)
    raise NotionError(failure + " Retry limit reached.", code=code)


# Upload one local chart image to Notion and return its file upload ID.
def upload_image(headers, path, content_type="image/png"):
    path = Path(path)
    created = request(headers, "POST", "file_uploads", json={
        "mode": "single_part", "filename": path.name,
        "content_type": content_type})
    upload_id = created.get("id") if isinstance(created, dict) else None
    if not isinstance(upload_id, str) or not upload_id:
        raise NotionError("Notion did not return a file upload ID.",
                          code=NOTION_REQUEST_FAILED)
    payload = path.read_bytes()
    sent = request(headers, "POST", f"file_uploads/{upload_id}/send",
                   files={"file": (path.name, payload, content_type)})
    if not isinstance(sent, dict) or sent.get("status") != "uploaded":
        raise NotionError("Notion did not confirm the chart upload.",
                          code=NOTION_REQUEST_FAILED)
    return upload_id


# Build chart image blocks best-effort so chart problems never block publishing.
def chart_image_blocks(headers, report, facts, run_dir):
    try:
        charts = build_charts(report, facts, Path(run_dir) / "charts")
    except Exception:
        print("Warning: Dashboard charts could not be generated; "
              "continuing without them.", file=sys.stderr)
        return []
    blocks = []
    for chart in charts:
        try:
            upload_id = upload_image(headers, chart["path"])
        except (NotionError, OSError, KeyError, TypeError):
            print("Warning: A dashboard chart could not be uploaded; "
                  "continuing without it.", file=sys.stderr)
            continue
        blocks.append(image_block(upload_id, chart["caption"]))
    return blocks


# Search every page of child blocks and return all exact title matches.
def matching_pages(headers, parent, title):
    params = {}
    found = []
    while True:
        data = request(headers, "GET", f"blocks/{parent}/children", params=params,
                       not_found_code=NOTION_PARENT_NOT_FOUND)
        if not isinstance(data.get("results"), list) or not isinstance(data.get("has_more"), bool):
            raise NotionError("Incomplete Notion lookup. Creation stopped.")
        for block in data["results"]:
            if not isinstance(block, dict) or not isinstance(block.get("type"), str):
                raise NotionError("Invalid child block. Creation stopped.")
            if block["type"] == "child_page":
                child = block.get("child_page")
                if not isinstance(child, dict) or not isinstance(child.get("title"), str):
                    raise NotionError("Missing child page title. Creation stopped.")
                if child["title"] == title:
                    found.append(page_id(block.get("id")))
        if not data["has_more"]:
            return found
        cursor = data.get("next_cursor")
        if not cursor or cursor == params.get("start_cursor"):
            raise NotionError("Incomplete Notion pagination. Creation stopped.")
        params = {"start_cursor": cursor}


# Reject ambiguous test-page matches before deciding whether to create one.
def find_test_page(headers, parent, title=TITLE):
    found = matching_pages(headers, parent, title)
    if len(found) > 1:
        raise NotionError("Multiple matching pages found. Please review them.",
                          code=NOTION_DUPLICATE_AMBIGUOUS)
    return found[0] if found else None


# Send only fixed test content to the configured parent.
def create_test_page(headers, parent):
    text = "Python connectivity test only. No student data or LLM calls."
    payload = {
        "parent": {"page_id": parent},
        "properties": {"title": {"title": [{"type": "text", "text": {"content": TITLE}}]}},
        "children": [{"object": "block", "type": "paragraph", "paragraph": {
            "rich_text": [{"type": "text", "text": {"content": text}}]}}],
    }
    created = request(headers, "POST", "pages", json=payload)
    return page_id(created.get("id"))


# Verify access, reuse the existing test page and confirm its parent.
def check_notion(create=False):
    headers, parent = configuration()
    request(headers, "GET", "users/me")
    request(headers, "GET", f"pages/{parent}", not_found_code=NOTION_PARENT_NOT_FOUND)
    child = find_test_page(headers, parent)
    action = "Existing"
    if not child:
        if not create:
            return "Parent accessible. Test page absent. Use --create-test-page to create it."
        child = create_test_page(headers, parent)
        action = "Created"
    page = request(headers, "GET", f"pages/{child}",
                   not_found_code=NOTION_VERIFY_FAILED)
    if page_id(page.get("parent", {}).get("page_id")) != parent:
        raise NotionError("Test page belongs to a different parent.",
                          code=NOTION_VERIFY_FAILED)
    return f"{action} test page verified under the configured parent."


# Verify the demo marker and all visible text before accepting an existing page.
def verify_sample(headers, child, parent, blocks):
    page = request(headers, "GET", f"pages/{child}",
                   not_found_code=NOTION_VERIFY_FAILED)
    if page_id(page.get("parent", {}).get("page_id")) != parent:
        raise NotionError("Unexpected report parent.", code=NOTION_VERIFY_FAILED)
    content = request(headers, "GET", f"blocks/{child}/children",
                      params={"page_size": 100}, not_found_code=NOTION_VERIFY_FAILED)
    actual = content.get("results", [])
    if content.get("has_more", True) or len(actual) != len(blocks):
        raise NotionError("Report length differs. Review in Notion before retrying.",
                          code=NOTION_VERIFY_FAILED)
    for received, expected in zip(actual, blocks):
        kind = expected["type"]
        text = "".join(t["plain_text"] for t in received.get(kind, {}).get("rich_text", []))
        if text != expected[kind]["rich_text"][0]["text"]["content"]:
            raise NotionError("Same title but different content. Review in Notion.",
                              code=NOTION_VERIFY_FAILED)


# Read every block on a page before comparing a report with its expected content.
def all_blocks(headers, child):
    params = {"page_size": 100}
    results = []
    while True:
        data = request(headers, "GET", f"blocks/{child}/children", params=params,
                       not_found_code=NOTION_VERIFY_FAILED)
        if not isinstance(data.get("results"), list) or not isinstance(data.get("has_more"), bool):
            raise NotionError("Incomplete report lookup. Creation stopped.")
        results.extend(data["results"])
        if not data["has_more"]:
            return results
        cursor = data.get("next_cursor")
        if not cursor or cursor == params.get("start_cursor"):
            raise NotionError("Incomplete report pagination. Creation stopped.")
        params = {"page_size": 100, "start_cursor": cursor}


# Join visible rich text from either expected request or Notion response parts.
def rich_text_value(parts):
    if not isinstance(parts, list):
        return ""
    return "".join(part.get("plain_text", part.get("text", {}).get("content", ""))
                   for part in parts if isinstance(part, dict))


# Recover one visible text value from a Notion block.
def block_text(block):
    if not isinstance(block, dict) or not isinstance(block.get("type"), str):
        raise NotionError("Invalid report block. Creation stopped.")
    content = block.get(block["type"])
    if not isinstance(content, dict):
        return ""
    if isinstance(content.get("rich_text"), list):
        return rich_text_value(content["rich_text"])
    return ""


# Return the existing page for this exact run, if there is exactly one.
def find_delivered_report(headers, parent, title, run_id):
    marker = f"Run ID: {run_id}"
    matches = []
    for child in matching_pages(headers, parent, title):
        blocks = all_blocks(headers, child)
        if marker in [block_text(block) for block in blocks]:
            matches.append((child, blocks))
    if len(matches) > 1:
        raise NotionError("Multiple reports found for this run. Review them in Notion.",
                          code=NOTION_DUPLICATE_AMBIGUOUS)
    return matches[0] if matches else None


# Count a block and all nested children so requests stay within Notion limits.
def block_tree_count(block):
    if not isinstance(block, dict):
        return 1
    kind = block.get("type")
    content = block.get(kind, {}) if isinstance(kind, str) else {}
    children = content.get("children", []) if isinstance(content, dict) else []
    return 1 + sum(block_tree_count(child) for child in children)


# Split blocks into ordered batches that stay below Notion request limits.
def batch_blocks(blocks):
    batches = []
    current = []
    current_count = 0
    for block in blocks:
        block_count = block_tree_count(block)
        candidate = current + [block]
        size = len(json.dumps({"children": candidate}, ensure_ascii=False).encode("utf-8"))
        if current and (current_count + block_count > MAX_BLOCKS
                        or size > MAX_PAYLOAD_BYTES):
            batches.append(current)
            current = [block]
            current_count = block_count
        else:
            current = candidate
            current_count += block_count
    if current:
        batches.append(current)
    return batches


# Check that a page contains the run marker and the terminating review note.
def looks_complete_report(blocks, run_id):
    texts = [block_text(block) for block in blocks]
    return (bool(texts) and texts[0] == f"Run ID: {run_id}"
            and texts[-1].startswith("Review note:"))


# Try to remove a partially delivered page without hiding the original failure.
def archive_page(headers, child):
    try:
        request(headers, "PATCH", f"pages/{child}", json={"archived": True})
        return True
    except NotionError:
        return False


# Create one page and append the remaining report blocks in safe batches.
def create_report_page(headers, parent, title, blocks):
    batches = batch_blocks(blocks)
    if not batches:
        raise NotionError("Report has no content. Creation stopped.")
    total = len(batches)
    child = None
    for number, batch in enumerate(batches, 1):
        print(f"Publishing batch {number}/{total} ({len(batch)} blocks)...",
              file=sys.stderr)
        if number == 1:
            payload = {
                "parent": {"page_id": parent},
                "properties": {"title": {"title": [
                    {"type": "text", "text": {"content": title}}]}},
                "children": batch,
            }
            created = request(headers, "POST", "pages", json=payload)
            try:
                child = page_id(created.get("id"))
            except NotionError:
                raise NotionError(
                    "Delivery uncertain. Notion returned a page without a valid ID. "
                    "Check Notion before retrying.",
                    code=NOTION_DELIVERY_UNCERTAIN, uncertain=True) from None
        else:
            sleep(PAUSE_APPEND)
            try:
                request(headers, "PATCH", f"blocks/{child}/children",
                        json={"children": batch})
            except NotionError as exc:
                raise NotionError(
                    f"Publishing failed at batch {number}/{total} ({len(batch)} blocks): "
                    f"{exc.message} Partial page retained; review in Notion. "
                    "No second page created.",
                    code=NOTION_PUBLISH_PARTIAL, page_id=child, batch=number) from None
    return child


# Compare one nested block, fetching its children when the layout has them.
def verify_block(headers, received, expected):
    if not isinstance(received, dict) or not isinstance(expected, dict):
        raise NotionError("Same title but different content. Review in Notion.",
                          code=NOTION_VERIFY_FAILED)
    kind = expected.get("type")
    if received.get("type") != kind:
        raise NotionError("Same title but different content. Review in Notion.",
                          code=NOTION_VERIFY_FAILED)
    exp = expected.get(kind, {})
    rec = received.get(kind, {})
    if not isinstance(exp, dict) or not isinstance(rec, dict):
        raise NotionError("Same title but different content. Review in Notion.",
                          code=NOTION_VERIFY_FAILED)
    if kind == "divider":
        return
    if kind == "image":
        if rich_text_value(rec.get("caption")) != rich_text_value(exp.get("caption")):
            raise NotionError("Same title but different content. Review in Notion.",
                              code=NOTION_VERIFY_FAILED)
        return
    if kind == "table":
        for field in ("table_width", "has_column_header", "has_row_header"):
            if rec.get(field) != exp.get(field):
                raise NotionError("Same title but different content. Review in Notion.",
                                  code=NOTION_VERIFY_FAILED)
        expected_children = exp.get("children", [])
        actual_children = all_blocks(headers, received.get("id")) if expected_children else []
        verify_children(headers, actual_children, expected_children)
        return
    if kind in ("column_list", "column"):
        expected_children = exp.get("children", [])
        actual_children = all_blocks(headers, received.get("id")) if expected_children else []
        verify_children(headers, actual_children, expected_children)
        return
    if kind == "table_row":
        expected_cells = exp.get("cells", [])
        actual_cells = rec.get("cells", [])
        if len(actual_cells) != len(expected_cells) or any(
                rich_text_value(actual) != rich_text_value(wanted)
                for actual, wanted in zip(actual_cells, expected_cells)):
            raise NotionError("Same title but different content. Review in Notion.",
                              code=NOTION_VERIFY_FAILED)
        return
    if isinstance(exp.get("rich_text"), list):
        if rich_text_value(rec.get("rich_text")) != rich_text_value(exp.get("rich_text")):
            raise NotionError("Same title but different content. Review in Notion.",
                              code=NOTION_VERIFY_FAILED)


# Verify nested table, column and callout content in order.
def verify_children(headers, actual, expected):
    if len(actual) != len(expected):
        raise NotionError("Report length differs. Review in Notion before retrying.",
                          code=NOTION_VERIFY_FAILED)
    for received, wanted in zip(actual, expected):
        verify_block(headers, received, wanted)


# Compare the delivered page with the prepared report before reporting success.
def verify_report(headers, child, parent, blocks):
    page = request(headers, "GET", f"pages/{child}",
                   not_found_code=NOTION_VERIFY_FAILED)
    if page_id(page.get("parent", {}).get("page_id")) != parent:
        raise NotionError("Unexpected report parent.", code=NOTION_VERIFY_FAILED)
    actual = all_blocks(headers, child)
    if len(actual) != len(blocks):
        raise NotionError("Report length differs. Review in Notion before retrying.",
                          code=NOTION_VERIFY_FAILED)
    for received, expected in zip(actual, blocks):
        verify_block(headers, received, expected)


# Look for an already delivered report and report whether it is complete.
def reconcile_report(headers, parent, title, run_id, blocks=None):
    existing = find_delivered_report(headers, parent, title, run_id)
    if not existing:
        return None, False
    child, page_blocks = existing
    if blocks is None:
        return child, looks_complete_report(page_blocks, run_id)
    try:
        verify_report(headers, child, parent, blocks)
    except NotionError:
        return child, False
    return child, True


# Create and verify one new full-class report.
def publish_report(headers, parent, title, blocks, run_id):
    child = create_report_page(headers, parent, title, blocks)
    try:
        verify_report(headers, child, parent, blocks)
    except NotionError as exc:
        raise NotionError(
            f"Published page could not be verified: {exc.message} Page: {child}. "
            "Review in Notion before retrying.",
            code=NOTION_VERIFY_FAILED, page_id=child) from None
    return "Full-class report created and verified.", child


def evidence_folder(student_id, folder=EVIDENCE):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", student_id) or "student"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = Path(folder) / f"{safe}_{stamp}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def destination_record(run_dir, parent, run_id, status, blocks=0, page_id=None,
                       verified=False, failed_batch=None):
    record = {
        "run_id": run_id,
        "title": REPORT_TITLE,
        "parent_page_id": parent,
        "page_id": page_id,
        "status": status,
        "verified": bool(verified),
        "blocks": blocks,
        "recorded_at": datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ"),
    }
    if failed_batch is not None:
        record["failed_batch"] = failed_batch
    write_json(Path(run_dir) / "destination.json", record)
    return record


def usage_text(usage):
    if not isinstance(usage, dict):
        return "tokens=unavailable"
    fields = [f"{name}={usage[name]}" for name in
              ("input_tokens", "output_tokens", "total_tokens") if name in usage]
    return "tokens=" + (", ".join(fields) if fields else "unavailable")


def run_live_student(student_id, folder=EVIDENCE, post=None, pause=None):
    validation = sample_inputs(EXAMPLES)
    if not validation["can_grade"]:
        raise ValueError(validation["stop_reason"])
    grades = grade_quiz(validation)
    matches = [s for s in grades["students"] if s["student_id"] == student_id]
    if len(matches) != 1:
        raise ValueError(f"Unknown student ID: {student_id}")
    student = matches[0]
    if not student["needs_learning_support"]:
        raise ValueError(f"{student_id} has no incorrect or missing answers; no LLM call made")
    questions = validation["questions"]["valid_rows"]
    answers = {(row["student_id"], row["question_id"]): row["selected_option"]
               for row in validation["responses"]["valid_rows"]}
    payload = build_llm_payload(student, questions, answers)
    prompt = build_prompt(payload)
    run_dir = evidence_folder(student_id, folder)
    write_json(run_dir / "payload.json", payload)
    (run_dir / "prompt.txt").write_text(prompt, encoding="utf-8")
    metadata = {"student_id": student_id, "status": "started", "model": None,
                "retries": 0, "usage": None}
    write_json(run_dir / "run.json", metadata)
    diagnostics = {}
    try:
        raw = call_llm(payload, post=post, pause=pause, diagnostics=diagnostics)
    except LLMError as exc:
        metadata.update(diagnostics)
        metadata.update(status="failed", error=str(exc))
        write_json(run_dir / "run.json", metadata)
        (run_dir / "error.txt").write_text(str(exc), encoding="utf-8")
        raise
    (run_dir / "raw_reply.txt").write_text(raw, encoding="utf-8")
    metadata.update(diagnostics)
    metadata["status"] = "reply_received"
    write_json(run_dir / "run.json", metadata)
    try:
        validate_llm_response(raw, student, questions)
        report = build_report(validation, grades, {student_id: raw})
    except (ValueError, KeyError) as exc:
        metadata.update(status="validation_failed", error=str(exc))
        write_json(run_dir / "run.json", metadata)
        (run_dir / "error.txt").write_text(str(exc), encoding="utf-8")
        fail(ERROR_OUTPUT_INVALID,
             f"The model reply failed validation: {exc}. "
             f"The raw reply was saved to {run_dir / 'raw_reply.txt'}.")
    write_json(run_dir / "report.json", report)
    metadata["status"] = "validated"
    write_json(run_dir / "run.json", metadata)
    return report, run_dir, diagnostics


def live_summary(report, run_dir, diagnostics, student_id):
    student = next(s for s in report["students"] if s["student_id"] == student_id)
    return "\n".join([
        f"Live validated: {student_id}, {student['score']}/{student['max_score']} points, "
        f"{len(student['exercises'])} exercises.",
        f"Model: {diagnostics.get('model') or 'unknown'} | "
        f"Retries: {diagnostics.get('retries', 0)} | "
        f"{usage_text(diagnostics.get('usage'))}",
        f"Evidence: {run_dir}",
        "No Notion page created.",
    ])


# Hash raw input bytes so a report is tied to the exact CSV snapshot.
def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def input_digests():
    return file_digest(QUIZ_PATH), file_digest(RESPONSES_PATH)


def class_run_id(digests):
    return f"QUIZ001-{digests[0]}-{digests[1]}"


# Give every invocation its own identity while retaining the input fingerprints.
def new_run_id(digests):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return f"{class_run_id(digests)}-{stamp}-{uuid4().hex[:8]}"


# Add token usage from one student response to the run totals.
def add_usage(total, usage):
    if not isinstance(usage, dict):
        return
    for name in ("input_tokens", "output_tokens", "total_tokens"):
        value = usage.get(name)
        if isinstance(value, int):
            total[name] = total.get(name, 0) + value


# Generate and validate one student's raw reply while saving per-student evidence.
def generate_full_student_reply(student, questions, answers, folder,
                                post=None, pause=None, activity=None):
    payload = build_llm_payload(student, questions, answers)
    prompt = build_prompt(payload)
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    write_json(folder / "payload.json", payload)
    (folder / "prompt.txt").write_text(prompt, encoding="utf-8")
    diagnostics = {}
    try:
        raw = call_llm(payload, post=post, pause=pause, diagnostics=diagnostics,
                       activity=activity)
    except LLMError as exc:
        write_json(folder / "diagnostics.json", diagnostics)
        (folder / "error.txt").write_text(str(exc), encoding="utf-8")
        raise
    (folder / "raw_reply.txt").write_text(raw, encoding="utf-8")
    try:
        validate_llm_response(raw, student, questions)
    except ValueError as exc:
        write_json(folder / "diagnostics.json", diagnostics)
        (folder / "error.txt").write_text(str(exc), encoding="utf-8")
        fail(ERROR_OUTPUT_INVALID,
             f"The model reply failed validation: {student['student_id']}: {exc}. "
             f"The raw reply was saved to {folder / 'raw_reply.txt'}.")
    write_json(folder / "diagnostics.json", diagnostics)
    return raw, diagnostics


# Derive class and per-student display facts without changing grading results.
def report_facts(validation, grades):
    questions = validation["questions"]["valid_rows"]
    skills = sorted({question["skill"] for question in questions.values()})
    student_skills = {}
    for grade in grades["students"]:
        possible = dict.fromkeys(skills, 0)
        correct = dict.fromkeys(skills, 0)
        for question_id in grade["used_question_ids"] + grade["missing_question_ids"]:
            possible[questions[question_id]["skill"]] += 1
        for question_id in grade["correct_question_ids"]:
            correct[questions[question_id]["skill"]] += 1
        student_skills[grade["student_id"]] = {
            skill: round(100 * correct[skill] / possible[skill], 2)
            if possible[skill] else None for skill in skills}
    return {
        "questions": len(questions),
        "max_points": sum(question["points"] for question in questions.values()),
        "students_needing_support": sum(
            1 for grade in grades["students"] if grade["needs_learning_support"]),
        "students_needing_support_ids": [
            grade["student_id"] for grade in grades["students"]
            if grade["needs_learning_support"]],
        "perfect_score_students": [
            grade["student_id"] for grade in grades["students"] if grade["perfect_exam"]],
        "student_skills": student_skills,
    }


def short_run_id(run_id):
    parts = run_id.split("-")
    if len(parts) >= 5:
        return f"{parts[0]}-{parts[1][:8]}-{parts[2][:8]}-{parts[-1][:8]}"
    if len(parts) == 3:
        return f"{parts[0]}-{parts[1][:8]}-{parts[2][:8]}"
    return run_id[:18]


# Use a per-evidence-folder database so tests stay isolated from local history.
def delivery_db_path(folder=EVIDENCE, db_path=None):
    return Path(db_path) if db_path is not None else Path(folder) / "delivery_state.sqlite3"


def db_connection(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=5)
    connection.row_factory = sqlite3.Row
    return connection


def init_delivery_db(path):
    with db_connection(path) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS deliveries ("
            "parent_page_id TEXT NOT NULL, run_id TEXT NOT NULL, status TEXT NOT NULL, "
            "page_id TEXT, block_count INTEGER, failed_batch INTEGER, "
            "updated_at TEXT NOT NULL, PRIMARY KEY (parent_page_id, run_id))")


def get_delivery(path, parent, run_id):
    init_delivery_db(path)
    with db_connection(path) as connection:
        row = connection.execute(
            "SELECT * FROM deliveries WHERE parent_page_id = ? AND run_id = ?",
            (parent, run_id)).fetchone()
    return dict(row) if row else None


def save_delivery(path, parent, run_id, status, page_id=None, block_count=None,
                  failed_batch=None):
    init_delivery_db(path)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    with db_connection(path) as connection:
        connection.execute(
            "INSERT INTO deliveries (parent_page_id, run_id, status, page_id, "
            "block_count, failed_batch, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(parent_page_id, run_id) DO UPDATE SET status = excluded.status, "
            "page_id = excluded.page_id, block_count = excluded.block_count, "
            "failed_batch = excluded.failed_batch, updated_at = excluded.updated_at",
            (parent, run_id, status, page_id, block_count, failed_batch, stamp))


def claim_delivery(path, parent, run_id):
    init_delivery_db(path)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    connection = db_connection(path)
    try:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT status FROM deliveries WHERE parent_page_id = ? AND run_id = ?",
            (parent, run_id)).fetchone()
        if row is None:
            connection.execute(
                "INSERT INTO deliveries (parent_page_id, run_id, status, updated_at) "
                "VALUES (?, ?, 'claimed', ?)", (parent, run_id, stamp))
            connection.commit()
            return "claimed"
        if row["status"] == "failed":
            connection.execute(
                "UPDATE deliveries SET status = 'claimed', page_id = NULL, "
                "block_count = NULL, failed_batch = NULL, updated_at = ? "
                "WHERE parent_page_id = ? AND run_id = ?", (stamp, parent, run_id))
            connection.commit()
            return "claimed"
        connection.commit()
        return "in_progress" if row["status"] == "claimed" else row["status"]
    finally:
        connection.close()


def clear_delivery(path, parent, run_id):
    init_delivery_db(path)
    with db_connection(path) as connection:
        connection.execute(
            "DELETE FROM deliveries WHERE parent_page_id = ? AND run_id = ? "
            "AND status != 'delivered'", (parent, run_id))


def load_validated_evidence(evidence_dir, input_run_id, validation, grades, questions):
    evidence_dir = Path(evidence_dir)
    try:
        metadata = json.loads((evidence_dir / "run.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise ValueError("Evidence run metadata is missing or invalid. No Notion page created.")
    saved_run_id = metadata.get("run_id")
    if not (saved_run_id == input_run_id or
            (isinstance(saved_run_id, str) and saved_run_id.startswith(input_run_id + "-"))):
        raise ValueError("Evidence run ID does not match current inputs. Run again.")
    if metadata.get("status") not in ("validated", "delivered"):
        raise ValueError("Evidence was not validated. No Notion page created.")
    replies = {}
    for grade in grades["students"]:
        if not grade["needs_learning_support"]:
            continue
        student_id = grade["student_id"]
        raw_path = evidence_dir / student_id / "raw_reply.txt"
        if not raw_path.is_file():
            fail(ERROR_OUTPUT_INVALID,
                 f"Saved model reply is missing for {student_id}. No Notion page created.")
        raw = raw_path.read_text(encoding="utf-8")
        try:
            validate_llm_response(raw, grade, questions)
        except (ValueError, KeyError) as exc:
            fail(ERROR_OUTPUT_INVALID,
                 f"Saved model reply failed validation for {student_id}: {exc}. "
                 "No Notion page created.")
        replies[student_id] = raw
    try:
        report = build_report(validation, grades, replies)
    except ValueError as exc:
        fail(ERROR_OUTPUT_INVALID,
             f"The saved model replies failed report validation: {exc}. "
             "No Notion page created.")
    return report, metadata


# Generate or reuse validated replies, then optionally publish one full-class report.
def run_full_class(folder=EVIDENCE, post=None, pause=None, publish=False,
                   delivery_db=None, evidence=None,
                   published_folder=PUBLISHED_EVIDENCE):
    digests = input_digests()
    input_key = class_run_id(digests)
    run_key = new_run_id(digests)
    validation = validate_inputs(QUIZ_PATH, RESPONSES_PATH)
    if not validation["can_grade"]:
        raise ValueError(validation["stop_reason"])
    if input_digests() != digests:
        raise ValueError("Input files changed during validation. Run again.")
    if publish and evidence is not None:
        raise ValueError("--evidence is only available for dry runs; publish always generates fresh output.")
    grades = grade_quiz(validation)
    questions = validation["questions"]["valid_rows"]
    answers = {(row["student_id"], row["question_id"]): row["selected_option"]
               for row in validation["responses"]["valid_rows"]}
    eligible = [student for student in grades["students"]
                if student["needs_learning_support"]]
    run_root = Path(published_folder) if publish else Path(folder)
    db_path = delivery_db_path(run_root, delivery_db)
    headers = parent = None
    claimed = False

    if publish:
        headers, parent = configuration()
        init_delivery_db(db_path)
        claim = claim_delivery(db_path, parent, run_key)
        if claim != "claimed":
            raise NotionError(
                "Another publish is already in progress for this run. Wait and retry.",
                code=NOTION_DELIVERY_IN_PROGRESS)
        claimed = True

    try:
        evidence_dir = None
        if evidence is not None:
            evidence_dir = Path(evidence)
            if not evidence_dir.is_dir():
                raise ValueError("Evidence folder not found. No Notion page created.")
        if evidence_dir is not None:
            report, metadata = load_validated_evidence(
                evidence_dir, input_key, validation, grades, questions)
            run_dir = evidence_dir
            metadata.update(run_id=run_key, students=len(grades["students"]),
                            eligible_students=len(eligible), status="validated",
                            evidence_reused=True)
            metadata.setdefault("calls", 0)
            metadata.setdefault("retries", 0)
            metadata.setdefault("usage", {})
            metadata.setdefault("model", None)
            metadata.setdefault("page_id", None)
        else:
            run_dir = evidence_folder("full", run_root)
            metadata = {"run_id": run_key, "status": "started",
                        "students": len(grades["students"]),
                        "eligible_students": len(eligible), "calls": 0, "retries": 0,
                        "usage": {}, "model": None, "page_id": None, "blocks": 0,
                        "exercises": 0}
            write_json(run_dir / "run.json", metadata)
            replies = {}
            total_eligible = len(eligible)
            for index, student in enumerate(eligible, 1):
                student_id = student["student_id"]
                label = (f"[{index:>2}/{total_eligible}] {student_id} | "
                         "LLM generating feedback")
                spinner = Spinner(label)
                spinner.start()
                started = monotonic()
                try:
                    raw, diagnostics = generate_full_student_reply(
                        student, questions, answers, run_dir / student_id,
                        post=post, pause=pause, activity=spinner)
                except LLMError as exc:
                    spinner.stop()
                    metadata.update(status="failed", failed_student=student_id,
                                    error=str(exc))
                    write_json(run_dir / "run.json", metadata)
                    (run_dir / "error.txt").write_text(str(exc), encoding="utf-8")
                    raise
                except BaseException:
                    spinner.stop()
                    raise
                else:
                    spinner.stop(
                        final=f"[{index:>2}/{total_eligible}] {student_id} | "
                              f"validated ({monotonic() - started:.1f}s)")
                replies[student_id] = raw
                metadata["calls"] += 1
                metadata["retries"] += diagnostics.get("retries", 0)
                metadata["model"] = diagnostics.get("model") or metadata["model"]
                add_usage(metadata["usage"], diagnostics.get("usage"))
                write_json(run_dir / "run.json", metadata)
            if progress_enabled() and total_eligible:
                print(f"LLM generation complete: {total_eligible}/{total_eligible} "
                      "validated. Preparing report...", file=sys.stderr)
            try:
                report = build_report(validation, grades, replies)
            except ValueError as exc:
                metadata.update(status="validation_failed", error=str(exc))
                write_json(run_dir / "run.json", metadata)
                (run_dir / "error.txt").write_text(str(exc), encoding="utf-8")
                fail(ERROR_OUTPUT_INVALID,
                     f"The model reply failed validation: {exc}. No Notion page created.")
        write_json(run_dir / "report.json", report)
        facts = report_facts(validation, grades)
        blocks = report_blocks(report, run_key, facts)
        write_json(run_dir / "blocks.json", blocks)
        metadata.update(
            status="validated", blocks=len(blocks),
            exercises=sum(len(student["exercises"]) for student in report["students"]))
        write_json(run_dir / "run.json", metadata)
    except BaseException:
        if claimed:
            clear_delivery(db_path, parent, run_key)
        raise

    if not publish:
        return report, run_dir, metadata

    chart_blocks = chart_image_blocks(headers, report, facts, run_dir)
    metadata["charts"] = len(chart_blocks)
    if chart_blocks:
        blocks = report_blocks(report, run_key, facts, chart_blocks=chart_blocks)
        write_json(run_dir / "blocks.json", blocks)
        metadata["blocks"] = len(blocks)
    write_json(run_dir / "run.json", metadata)

    if input_digests() != digests:
        error = "Input files changed during the run. No Notion page created."
        metadata.update(status="failed", error=error)
        write_json(run_dir / "run.json", metadata)
        destination_record(run_dir, parent, run_key, "failed", blocks=len(blocks))
        (run_dir / "error.txt").write_text(error, encoding="utf-8")
        clear_delivery(db_path, parent, run_key)
        raise ValueError(error)

    save_delivery(db_path, parent, run_key, "pending_delivery",
                  block_count=len(blocks))
    try:
        child = create_report_page(headers, parent, REPORT_TITLE, blocks)
    except NotionError as exc:
        if exc.page_id:
            save_delivery(db_path, parent, run_key, "partial", page_id=exc.page_id,
                          block_count=len(blocks), failed_batch=exc.batch)
            metadata.update(status="delivery_partial", error=exc.message,
                            page_id=exc.page_id)
            write_json(run_dir / "run.json", metadata)
            destination_record(run_dir, parent, run_key, "partial", blocks=len(blocks),
                               page_id=exc.page_id, failed_batch=exc.batch)
            (run_dir / "error.txt").write_text(
                f"Error [{exc.code}]: {exc.message}", encoding="utf-8")
            raise
        if exc.uncertain:
            save_delivery(db_path, parent, run_key, "uncertain",
                          block_count=len(blocks))
            destination_record(run_dir, parent, run_key, "uncertain",
                               blocks=len(blocks))
            try:
                child, complete = reconcile_report(
                    headers, parent, REPORT_TITLE, run_key, blocks)
            except NotionError as reconciliation_error:
                raise NotionError(
                    "Create request was uncertain and reconciliation failed: "
                    f"{reconciliation_error.message} Check Notion manually; "
                    "no second page created.",
                    code=NOTION_DELIVERY_UNCERTAIN, uncertain=True) from None
            if child and complete:
                save_delivery(db_path, parent, run_key, "delivered", page_id=child,
                              block_count=len(blocks))
                metadata.update(status="delivered", page_id=child,
                                action="Full-class report created and verified.")
                write_json(run_dir / "run.json", metadata)
                destination_record(run_dir, parent, run_key, "delivered",
                                   blocks=len(blocks), page_id=child, verified=True)
                return report, run_dir, metadata
            if child:
                save_delivery(db_path, parent, run_key, "partial", page_id=child,
                              block_count=len(blocks))
                destination_record(run_dir, parent, run_key, "partial",
                                   blocks=len(blocks), page_id=child)
                raise NotionError(
                    "Create request was uncertain and the existing page is incomplete "
                    f"or differs. Page: {child}. Review in Notion; no second page created.",
                    code=NOTION_PUBLISH_PARTIAL, page_id=child)
            raise NotionError(
                "Create request was uncertain. Check Notion manually before retrying; "
                "no second page created.", code=NOTION_DELIVERY_UNCERTAIN, uncertain=True)
        clear_delivery(db_path, parent, run_key)
        metadata.update(status="delivery_failed", error=exc.message)
        write_json(run_dir / "run.json", metadata)
        destination_record(run_dir, parent, run_key, "delivery_failed",
                           blocks=len(blocks))
        (run_dir / "error.txt").write_text(
            f"Error [{exc.code}]: {exc.message}", encoding="utf-8")
        raise

    try:
        verify_report(headers, child, parent, blocks)
    except NotionError as exc:
        save_delivery(db_path, parent, run_key, "uncertain", page_id=child,
                      block_count=len(blocks))
        metadata.update(status="verification_failed", error=exc.message, page_id=child)
        write_json(run_dir / "run.json", metadata)
        destination_record(run_dir, parent, run_key, "verification_failed",
                           blocks=len(blocks), page_id=child)
        (run_dir / "error.txt").write_text(
            f"Error [{NOTION_VERIFY_FAILED}]: {exc.message}", encoding="utf-8")
        raise NotionError(
            f"Published page could not be verified: {exc.message} Page: {child}. "
            "Review in Notion; no second page created.",
            code=NOTION_VERIFY_FAILED, page_id=child) from None

    save_delivery(db_path, parent, run_key, "delivered", page_id=child,
                  block_count=len(blocks))
    metadata.update(status="delivered", action="Full-class report created and verified.",
                    page_id=child)
    write_json(run_dir / "run.json", metadata)
    destination_record(run_dir, parent, run_key, "delivered",
                       blocks=len(blocks), page_id=child, verified=True)
    return report, run_dir, metadata


def full_summary(report, run_dir, metadata):
    lines = [
        f"Full class validated: {len(report['students'])} students, "
        f"{metadata.get('exercises', 0)} exercises.",
        f"Model: {metadata.get('model') or 'unknown'} | "
        f"Calls: {metadata.get('calls', 0)} | Retries: {metadata.get('retries', 0)} | "
        f"{usage_text(metadata.get('usage'))}",
        f"Blocks: {metadata.get('blocks', 0)}",
    ]
    if metadata.get("status") == "delivered":
        lines.append("Notion: " + metadata.get("action", "delivered"))
    else:
        lines.append("No Notion page created.")
    lines.append(f"Evidence: {run_dir}")
    return "\n".join(lines)


# Only the validated synthetic example can use this delivery path.
def run_sample(publish=False):
    report = sample_report()
    blocks = sample_blocks(report)
    title = report["title"]
    if not publish:
        student = report["students"][0]
        return (f"Sample validated: {student['student_id']}, "
                f"{student['score']}/{student['max_score']} points, "
                f"{len(student['exercises'])} exercises, {len(blocks)} blocks. Offline only.")
    headers, parent = configuration()
    child = find_test_page(headers, parent, title)
    action = "Existing sample verified. Duplicate skipped."
    if not child:
        payload = {"parent": {"page_id": parent}, "children": blocks,
                   "properties": {"title": {"title": [{"type": "text", "text": {"content": title}}]}}}
        child = page_id(request(headers, "POST", "pages", json=payload).get("id"))
        action = "Synthetic report created and verified."
    verify_sample(headers, child, parent, blocks)
    return action


# Default to read-only access and report failures with a nonzero exit code.
def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--sample", action="store_true", help="Validate the sample offline")
    mode.add_argument("--publish-sample", action="store_true", help="Send the demo to a teacher-only parent")
    mode.add_argument("--create-test-page", action="store_true",
                        help="Create the connectivity test page only if absent.")
    mode.add_argument("--live-student", metavar="STUDENT_ID",
                      help="Run one live LLM call for one student without publishing.")
    mode.add_argument("--full-class", action="store_true",
                      help="Generate and validate all eligible students; add --publish to publish.")
    mode.add_argument("--publish-full-class", action="store_true",
                      help="Deprecated alias for --full-class --publish.")
    parser.add_argument("--publish", action="store_true",
                        help="Publish the full-class report; requires --full-class.")
    parser.add_argument("--evidence", metavar="PATH",
                        help="Use validated evidence from PATH with --full-class.")
    args = parser.parse_args()
    if args.publish and not (args.full_class or args.publish_full_class):
        parser.error("--publish requires --full-class")
    if args.evidence is not None and not (args.full_class or args.publish_full_class):
        parser.error("--evidence requires --full-class")
    if args.evidence is not None and (args.publish or args.publish_full_class):
        parser.error("--evidence cannot be combined with --publish; publish always generates fresh output")
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    try:
        if args.sample or args.publish_sample:
            print(run_sample(args.publish_sample))
        elif args.live_student is not None:
            report, run_dir, diagnostics = run_live_student(args.live_student)
            print(live_summary(report, run_dir, diagnostics, args.live_student))
        elif args.full_class or args.publish_full_class:
            publish = args.publish or args.publish_full_class
            report, run_dir, metadata = run_full_class(
                publish=publish, evidence=args.evidence)
            if not publish:
                print(full_summary(report, run_dir, metadata))
            else:
                print(f"Published: {metadata['page_id']} | blocks: {metadata['blocks']} | "
                      f"run: {short_run_id(metadata['run_id'])}")
        else:
            print(check_notion(args.create_test_page))
    except LLMError as exc:
        if not exc.reported:
            print(str(exc), file=sys.stderr)
        return exc.exit_code
    except NotionError as exc:
        print(f"Error [{exc.code}]: {exc.message}", file=sys.stderr)
        return EXIT_DELIVERY
    except (ValueError, OSError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INPUT
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
