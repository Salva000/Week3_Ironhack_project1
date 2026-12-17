"""Build and send the narrow LLM request from graded quiz data."""
import json
import os
import re
import sys
import time
from pathlib import Path
from string import Template

import requests

if __package__:
    from .input_validation import POINTS, SKILLS
    from .output_validation import validate_llm_response
else:
    from input_validation import POINTS, SKILLS
    from output_validation import validate_llm_response

ROOT = Path(__file__).resolve().parents[1]
PROMPT = Path(__file__).resolve().parent / "prompts" / "llm_prompt.md"
EXAMPLE = ROOT / "examples" / "prompt_example.json"
API = "https://api.openai.com/v1/responses"
TIMEOUT = 30
DEFAULT_MAX_OUTPUT_TOKENS = 2000
TEMPERATURE = 0.1
ATTEMPTS = 3
MAX_RETRY_WAIT = 60
MAX_ERROR_MESSAGE = 300
QUOTA_ERRORS = ("insufficient_quota", "billing_hard_limit_reached")
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
REQUEST_FIELDS = ("model", "input", "temperature", "max_output_tokens", "store", "text",
                  "reasoning", "reasoning.effort")
EXIT_OK = 0
EXIT_INPUT = 2
EXIT_LLM = 3
EXIT_DELIVERY = 4
ERROR_CONFIGURATION = "LLM_CONFIGURATION"
ERROR_REQUEST_REJECTED = "LLM_REQUEST_REJECTED"
ERROR_QUOTA_EXHAUSTED = "LLM_QUOTA_EXHAUSTED"
ERROR_RATE_LIMITED = "LLM_RATE_LIMITED"
ERROR_SERVER_ERROR = "LLM_SERVER_ERROR"
ERROR_AUTH_FAILED = "LLM_AUTH_FAILED"
ERROR_MODEL_NOT_FOUND = "LLM_MODEL_NOT_FOUND"
ERROR_REQUEST_FAILED = "LLM_REQUEST_FAILED"
ERROR_UNREACHABLE = "LLM_UNREACHABLE"
ERROR_OUTPUT_INVALID = "LLM_OUTPUT_INVALID"


class LLMError(Exception):
    """Safe to display without exposing credentials."""

    def __init__(self, message, code=None, exit_code=EXIT_LLM, reported=False):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.reported = reported


def print_warning(message):
    print(f"Warning: {message}", file=sys.stderr)


def fail(code, message, exit_code=EXIT_LLM):
    text = f"Error [{code}]: {message}"
    print(text, file=sys.stderr)
    raise LLMError(text, code=code, exit_code=exit_code, reported=True)


# Pack only one student's eligible questions in source answer-key order.
def build_llm_payload(student, questions, answers):
    if not student["needs_learning_support"]:
        return None
    eligible = dict.fromkeys(student["incorrect_question_ids"], "incorrect")
    eligible.update(dict.fromkeys(student["missing_question_ids"], "missing"))
    order = {qid: index for index, qid in enumerate(questions)}
    fields = ("option_a", "option_b", "option_c", "option_d")
    items = []
    for qid in sorted(eligible, key=lambda item: order[item]):
        question = questions[qid]
        answer_type = eligible[qid]
        items.append({
            "question_id": qid,
            "answer_type": answer_type,
            "skill": question["skill"],
            "difficulty": question["difficulty"],
            "question_text": question["question_text"],
            "selected_option": answers[student["student_id"], qid] if answer_type == "incorrect" else None,
            "options": {letter: re.sub(r"^[A-D]\)\s*", "", question[field])
                        for letter, field in zip("ABCD", fields)},
            "correct_option": question["correct_option"],
        })
    return {"student_id": student["student_id"], "items": items}


# Read the prompt text from its own file.
def load_prompt_template():
    return PROMPT.read_text(encoding="utf-8")


# Insert one payload, allowed values and the worked example into the template.
def build_prompt(payload):
    example = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    values = {
        "payload": json.dumps(payload, indent=2, ensure_ascii=False),
        "allowed_skills": ", ".join(f"`{skill}`" for skill in sorted(SKILLS)),
        "allowed_difficulties": ", ".join(f"`{level}`" for level in POINTS),
        "example_input": json.dumps(example["input"], indent=2, ensure_ascii=False),
        "example_output": json.dumps(example["output"], indent=2, ensure_ascii=False),
    }
    return Template(load_prompt_template()).substitute(values)


# Read the API key, model and optional settings without echoing them.
def settings():
    key = os.getenv("OPENAI_API_KEY", "").strip()
    model = os.getenv("OPENAI_MODEL", "").strip()
    if not key:
        fail(ERROR_CONFIGURATION, "Missing OPENAI_API_KEY. Set it in .env and run again.")
    if not model:
        fail(ERROR_CONFIGURATION, "Missing OPENAI_MODEL. Set it in .env and run again.")
    raw_limit = os.getenv("OPENAI_MAX_OUTPUT_TOKENS", "").strip()
    try:
        limit = int(raw_limit) if raw_limit else DEFAULT_MAX_OUTPUT_TOKENS
    except ValueError:
        fail(ERROR_CONFIGURATION,
             "Invalid OPENAI_MAX_OUTPUT_TOKENS. Use a whole number in .env and run again.")
    if limit < 16:
        fail(ERROR_CONFIGURATION,
             "OPENAI_MAX_OUTPUT_TOKENS must be at least 16. Update it in .env and run again.")
    use_temperature = os.getenv("OPENAI_USE_TEMPERATURE", "").strip().lower() == "true"
    return key, model, limit, use_temperature


def reasoning_effort():
    effort = os.getenv("OPENAI_REASONING_EFFORT", "").strip().lower()
    if not effort:
        return None
    if effort not in REASONING_EFFORTS:
        fail(ERROR_CONFIGURATION,
             "Invalid OPENAI_REASONING_EFFORT. Use none, minimal, low, medium, high or "
             "xhigh in .env and run again.")
    return effort


def retry_after(reply):
    headers = getattr(reply, "headers", None) or {}
    try:
        items = headers.items()
    except AttributeError:
        return None
    for name, value in items:
        if str(name).lower() != "retry-after":
            continue
        try:
            seconds = int(str(value).strip())
        except ValueError:
            return None
        return seconds if seconds >= 0 else None
    return None


def api_error(reply, key):
    try:
        data = reply.json()
    except (ValueError, AttributeError):
        return {}
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return {}
    details = {}
    for field in ("type", "code"):
        value = error.get(field)
        if isinstance(value, str) and value:
            details[field] = value
    message = error.get("message")
    if isinstance(message, str) and message:
        if key:
            message = message.replace(key, "[redacted]")
        details["message"] = message[:MAX_ERROR_MESSAGE]
    return details


# Name only a known request parameter rejected by a 400 response.
def rejected_parameter(reply):
    try:
        data = reply.json()
    except (ValueError, AttributeError):
        return None
    error = data.get("error") if isinstance(data, dict) else None
    if not isinstance(error, dict):
        return None
    param = error.get("param")
    if param in REQUEST_FIELDS:
        return param
    message = error.get("message")
    if isinstance(message, str):
        for field in sorted(REQUEST_FIELDS, key=len, reverse=True):
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(field)}(?![A-Za-z0-9_])", message):
                return field
    return None


# Build a strict response schema from the contract constants.
def response_format():
    return {
        "type": "json_schema",
        "name": "quiz_learning_support",
        "strict": True,
        "schema": {
            "type": "object",
            "additionalProperties": False,
            "required": ["student_id", "exercises"],
            "properties": {
                "student_id": {"type": "string"},
                "exercises": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["question_id", "answer_type", "skill", "difficulty",
                                     "explanation", "topic_explanation", "practice_questions"],
                        "properties": {
                            "question_id": {"type": "string"},
                            "answer_type": {"type": "string",
                                            "enum": ["incorrect", "missing"]},
                            "skill": {"type": "string", "enum": sorted(SKILLS)},
                            "difficulty": {"type": "string", "enum": list(POINTS)},
                            "explanation": {"type": "string"},
                            "topic_explanation": {"type": "string"},
                            "practice_questions": {
                                "type": "array",
                                "items": {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["question", "teacher_solution"],
                                    "properties": {
                                        "question": {"type": "string"},
                                        "teacher_solution": {"type": "string"},
                                    },
                                },
                            },
                        },
                    },
                },
            },
        },
    }


# Extract one completed text reply without changing its contents.
def reply_text(data):
    if not isinstance(data, dict) or data.get("status") != "completed":
        fail(ERROR_OUTPUT_INVALID,
             "The model reply failed validation: OpenAI response incomplete or failed.")
    output = data.get("output")
    if not isinstance(output, list):
        fail(ERROR_OUTPUT_INVALID, "The model reply failed validation: invalid OpenAI response.")
    texts = []
    for item in output:
        if not isinstance(item, dict):
            fail(ERROR_OUTPUT_INVALID,
                 "The model reply failed validation: invalid OpenAI response.")
        if item.get("type") != "message":
            continue
        content = item.get("content")
        if not isinstance(content, list):
            fail(ERROR_OUTPUT_INVALID,
                 "The model reply failed validation: invalid OpenAI response.")
        for part in content:
            if not isinstance(part, dict):
                fail(ERROR_OUTPUT_INVALID,
                     "The model reply failed validation: invalid OpenAI response.")
            if part.get("type") == "refusal":
                fail(ERROR_OUTPUT_INVALID,
                     "The model reply failed validation: OpenAI refused the request.")
            if part.get("type") == "output_text":
                text = part.get("text")
                if not isinstance(text, str):
                    fail(ERROR_OUTPUT_INVALID,
                         "The model reply failed validation: invalid OpenAI response.")
                texts.append(text)
    if len(texts) != 1:
        fail(ERROR_OUTPUT_INVALID,
             "The model reply failed validation: OpenAI response did not contain one text reply.")
    return texts[0]


# Send one prompt with bounded retries and return the raw reply text unchanged.
def call_llm(payload, post=None, pause=None, diagnostics=None, activity=None):
    def resume_activity():
        if activity is not None:
            activity.resume()

    def pause_activity():
        if activity is not None:
            activity.pause()

    def warning(message):
        pause_activity()
        print_warning(message)

    def abort(code, message, exit_code=EXIT_LLM):
        pause_activity()
        fail(code, message, exit_code)

    if activity is not None:
        activity.pause()
    key, model, limit, use_temperature = settings()
    effort = reasoning_effort()
    prompt = build_prompt(payload)
    send = post or requests.post
    wait = pause or time.sleep
    headers = {"Authorization": "Bearer " + key, "Content-Type": "application/json"}
    body = {
        "model": model,
        "input": prompt,
        "max_output_tokens": limit,
        "store": False,
        "text": {"format": response_format()},
    }
    if use_temperature:
        body["temperature"] = TEMPERATURE
    if effort:
        body["reasoning"] = {"effort": effort}
    if diagnostics is not None:
        diagnostics.update(model=model, retries=0, usage=None)
    for attempt in range(ATTEMPTS):
        resume_activity()
        if diagnostics is not None:
            diagnostics["retries"] = attempt
        try:
            reply = send(API, headers=headers, json=body, timeout=TIMEOUT)
        except requests.Timeout:
            if attempt < ATTEMPTS - 1:
                delay = 2 ** attempt
                warning(
                    f"Could not reach OpenAI (timeout). Retrying in {delay}s "
                    f"(attempt {attempt + 1} of {ATTEMPTS}).")
                wait(delay)
                continue
            abort(ERROR_UNREACHABLE,
                  f"Could not reach OpenAI after {ATTEMPTS} attempts. "
                  "Check your internet connection and run again.")
        except requests.RequestException:
            abort(ERROR_UNREACHABLE,
                  "Could not reach OpenAI. Check your internet connection and run again.")
        else:
            status = getattr(reply, "status_code", None)
            if not isinstance(status, int):
                abort(ERROR_OUTPUT_INVALID,
                      "The model reply failed validation: invalid OpenAI response.")
            if 200 <= status < 300:
                try:
                    data = reply.json()
                except ValueError:
                    abort(ERROR_OUTPUT_INVALID,
                          "The model reply failed validation: invalid OpenAI response.")
                if diagnostics is not None and isinstance(data, dict):
                    diagnostics["usage"] = data.get("usage")
                pause_activity()
                return reply_text(data)
            details = api_error(reply, key)
            wait_seconds = retry_after(reply) if status == 429 else None
            if diagnostics is not None:
                diagnostics.update(
                    http_status=status,
                    error_code=details.get("code"),
                    error_type=details.get("type"),
                    error_message=details.get("message"),
                    retry_after=wait_seconds,
                )
            if status == 429:
                quota_code = details.get("code")
                if quota_code not in QUOTA_ERRORS:
                    quota_code = details.get("type")
                if quota_code in QUOTA_ERRORS:
                    abort(ERROR_QUOTA_EXHAUSTED,
                          f"OpenAI reports no remaining quota ({quota_code}). "
                          "Retrying won't help. Check billing and credits, then run again.")
                if attempt < ATTEMPTS - 1:
                    if wait_seconds is not None and wait_seconds > MAX_RETRY_WAIT:
                        abort(ERROR_RATE_LIMITED,
                              f"OpenAI asked to wait {wait_seconds} seconds (HTTP 429), "
                              f"above the {MAX_RETRY_WAIT}-second limit. "
                              "Wait a few minutes and run again.")
                    delay = wait_seconds if wait_seconds is not None else 2 ** attempt
                    warning(
                        f"Rate limit hit (HTTP 429). Retrying in {delay}s "
                        f"(attempt {attempt + 1} of {ATTEMPTS}).")
                    wait(delay)
                    continue
                abort(ERROR_RATE_LIMITED,
                      f"Still rate limited after {ATTEMPTS} attempts. "
                      "Wait a few minutes and run again.")
            if status == 400:
                param = rejected_parameter(reply)
                if param == "temperature":
                    abort(ERROR_REQUEST_REJECTED,
                          "OpenAI rejected the parameter 'temperature' (HTTP 400). "
                          "The model may not support it. Set OPENAI_USE_TEMPERATURE=false "
                          "in .env and run again.")
                if param:
                    abort(ERROR_REQUEST_REJECTED,
                          f"OpenAI rejected the parameter '{param}' (HTTP 400). "
                          "Check the request settings in .env and run again.")
                abort(ERROR_REQUEST_REJECTED,
                      "OpenAI rejected the request (HTTP 400). "
                      "Check the request settings in .env and run again.")
            if 500 <= status < 600:
                if attempt < ATTEMPTS - 1:
                    delay = 2 ** attempt
                    warning(
                        f"OpenAI server error (HTTP {status}). Retrying in {delay}s "
                        f"(attempt {attempt + 1} of {ATTEMPTS}).")
                    wait(delay)
                    continue
                abort(ERROR_SERVER_ERROR,
                      f"OpenAI is unavailable after {ATTEMPTS} attempts. "
                      "Nothing was sent to Notion.")
            if status == 401:
                abort(ERROR_AUTH_FAILED,
                      "OpenAI rejected the API key (HTTP 401). Check OPENAI_API_KEY in .env.")
            if status == 404:
                abort(ERROR_MODEL_NOT_FOUND,
                      f"Model '{model}' was not found (HTTP 404). Check OPENAI_MODEL in .env.")
            abort(ERROR_REQUEST_FAILED,
                  f"OpenAI returned HTTP {status}. See the saved evidence for details.")


# Build, call and validate one student's learning support before returning it.
def generate_student_exercises(student, questions, answers, post=None, pause=None,
                               diagnostics=None):
    payload = build_llm_payload(student, questions, answers)
    if payload is None:
        return []
    raw = call_llm(payload, post, pause, diagnostics)
    try:
        return validate_llm_response(raw, student, questions)
    except ValueError as exc:
        fail(ERROR_OUTPUT_INVALID, f"The model reply failed validation: {exc}.")
