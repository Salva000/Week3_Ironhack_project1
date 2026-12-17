"""Check Notion connectivity or run the synthetic quiz demonstration."""
import argparse
import json
import os
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from time import sleep
from uuid import UUID

import requests
from dotenv import load_dotenv

if __package__:
    from .grading import grade_quiz
    from .llm_transform import (ERROR_OUTPUT_INVALID, EXIT_DELIVERY, EXIT_INPUT, EXIT_LLM,
                                EXIT_OK, LLMError, build_llm_payload, build_prompt, call_llm,
                                fail)
    from .output_validation import build_report, validate_llm_response
    from .sample_report import EXAMPLES, sample_blocks, sample_inputs, sample_report
else:
    from grading import grade_quiz
    from llm_transform import (ERROR_OUTPUT_INVALID, EXIT_DELIVERY, EXIT_INPUT, EXIT_LLM,
                               EXIT_OK, LLMError, build_llm_payload, build_prompt, call_llm,
                               fail)
    from output_validation import build_report, validate_llm_response
    from sample_report import EXAMPLES, sample_blocks, sample_inputs, sample_report

API = "https://api.notion.com/v1/"
TITLE = "Ironhack - Notion connectivity test"
ROOT = Path(__file__).resolve().parents[1]
EVIDENCE = ROOT / "evidence_local"


class NotionError(Exception):
    """Safe to display without exposing credentials or page identifiers."""


# Read a required setting without echoing its value.
def setting(name):
    value = os.getenv(name, "").strip()
    if not value:
        raise NotionError(f"Missing {name}")
    return value


# Normalize Notion IDs before comparing them or using them in URLs.
def page_id(value):
    try:
        return str(UUID(str(value)))
    except ValueError:
        raise NotionError("Invalid Notion page identifier.") from None


# Validate the configuration before making any requests.
def configuration():
    token = setting("NOTION_API_KEY")
    try:
        parent = page_id(setting("NOTION_PARENT_PAGE_ID"))
    except NotionError:
        raise NotionError("Missing or invalid NOTION_PARENT_PAGE_ID") from None
    headers = {"Authorization": "Bearer " + token, "Notion-Version": "2026-03-11"}
    return headers, parent


# Retry transient reads and explicit rate limits. Never replay an uncertain write.
def request(headers, method, route, **kwargs):
    for attempt in range(3):
        delay = 2 ** attempt
        try:
            reply = requests.request(method, API + route, headers=headers,
                                     timeout=15, allow_redirects=False, **kwargs)
        except requests.RequestException:
            if method == "POST":
                raise NotionError("Delivery uncertain. Check Notion before retrying.") from None
            failure = "Notion connection failed."
        else:
            status = reply.status_code
            if 200 <= status < 300:
                try:
                    data = reply.json()
                except ValueError:
                    data = None
                if not isinstance(data, dict):
                    raise NotionError("Invalid Notion response. Check the page before retrying.")
                return data
            failure = f"Notion returned HTTP {status}."
            if status == 429:
                wait = reply.headers.get("Retry-After", "")
                if wait.isdigit():
                    delay = max(delay, int(wait))
            elif method == "POST" and status >= 500:
                raise NotionError(failure + " Delivery uncertain. Check Notion before retrying.")
            elif status not in (500, 502, 503, 504):
                raise NotionError(failure + " Check credentials and page permissions.")
        if attempt < 2:
            sleep(delay)
    raise NotionError(failure + " Retry limit reached.")


# Search every page of child blocks before deciding whether to create a page.
def find_test_page(headers, parent, title=TITLE):
    params = {}
    found = None
    while True:
        data = request(headers, "GET", f"blocks/{parent}/children", params=params)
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
                    if found:
                        raise NotionError("Multiple matching pages found. Please review them.")
                    found = page_id(block.get("id"))
        if not data["has_more"]:
            return found
        cursor = data.get("next_cursor")
        if not cursor or cursor == params.get("start_cursor"):
            raise NotionError("Incomplete Notion pagination. Creation stopped.")
        params = {"start_cursor": cursor}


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
    request(headers, "GET", f"pages/{parent}")
    child = find_test_page(headers, parent)
    action = "Existing"
    if not child:
        if not create:
            return "Parent accessible. Test page absent. Use --create-test-page to create it."
        child = create_test_page(headers, parent)
        action = "Created"
    page = request(headers, "GET", f"pages/{child}")
    if page_id(page.get("parent", {}).get("page_id")) != parent:
        raise NotionError("Test page belongs to a different parent.")
    return f"{action} test page verified under the configured parent."


# Verify the demo marker and all visible text before accepting an existing page.
def verify_sample(headers, child, parent, blocks):
    page = request(headers, "GET", f"pages/{child}")
    if page_id(page.get("parent", {}).get("page_id")) != parent:
        raise NotionError("Unexpected report parent.")
    content = request(headers, "GET", f"blocks/{child}/children", params={"page_size": 100})
    actual = content.get("results", [])
    if content.get("has_more", True) or len(actual) != len(blocks):
        raise NotionError("Report length differs. Review in Notion before retrying.")
    for received, expected in zip(actual, blocks):
        kind = expected["type"]
        text = "".join(t["plain_text"] for t in received.get(kind, {}).get("rich_text", []))
        if text != expected[kind]["rich_text"][0]["text"]["content"]:
            raise NotionError("Same title but different content. Review in Notion.")


def evidence_folder(student_id, folder=EVIDENCE):
    safe = re.sub(r"[^A-Za-z0-9_.-]", "_", student_id) or "student"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    path = Path(folder) / f"{safe}_{stamp}"
    path.mkdir(parents=True, exist_ok=False)
    return path


def write_json(path, data):
    Path(path).write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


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
    args = parser.parse_args()
    load_dotenv(Path(__file__).resolve().parents[1] / ".env")
    try:
        if args.sample or args.publish_sample:
            print(run_sample(args.publish_sample))
        elif args.live_student is not None:
            report, run_dir, diagnostics = run_live_student(args.live_student)
            print(live_summary(report, run_dir, diagnostics, args.live_student))
        else:
            print(check_notion(args.create_test_page))
    except LLMError as exc:
        if not exc.reported:
            print(str(exc), file=sys.stderr)
        return exc.exit_code
    except NotionError as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_DELIVERY
    except (ValueError, OSError, KeyError) as exc:
        print(str(exc), file=sys.stderr)
        return EXIT_INPUT
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
