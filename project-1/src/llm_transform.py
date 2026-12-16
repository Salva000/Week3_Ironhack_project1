"""Build and send the narrow LLM request from graded quiz data."""
import json
import os
import re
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
REASONING_EFFORTS = ("none", "minimal", "low", "medium", "high", "xhigh")
REQUEST_FIELDS = ("model", "input", "temperature", "max_output_tokens", "store", "text",
                  "reasoning", "reasoning.effort")


class LLMError(Exception):
    """Safe to display without exposing credentials."""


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
        raise LLMError("Missing OPENAI_API_KEY")
    if not model:
        raise LLMError("Missing OPENAI_MODEL")
    raw_limit = os.getenv("OPENAI_MAX_OUTPUT_TOKENS", "").strip()
    try:
        limit = int(raw_limit) if raw_limit else DEFAULT_MAX_OUTPUT_TOKENS
    except ValueError:
        raise LLMError("Invalid OPENAI_MAX_OUTPUT_TOKENS") from None
    if limit < 16:
        raise LLMError("OPENAI_MAX_OUTPUT_TOKENS must be at least 16")
    use_temperature = os.getenv("OPENAI_USE_TEMPERATURE", "").strip().lower() == "true"
    return key, model, limit, use_temperature


def reasoning_effort():
    effort = os.getenv("OPENAI_REASONING_EFFORT", "").strip().lower()
    if not effort:
        return None
    if effort not in REASONING_EFFORTS:
        raise LLMError("Invalid OPENAI_REASONING_EFFORT")
    return effort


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
                                     "explanation", "practice_questions"],
                        "properties": {
                            "question_id": {"type": "string"},
                            "answer_type": {"type": "string",
                                            "enum": ["incorrect", "missing"]},
                            "skill": {"type": "string", "enum": sorted(SKILLS)},
                            "difficulty": {"type": "string", "enum": list(POINTS)},
                            "explanation": {"type": "string"},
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
        raise LLMError("OpenAI response incomplete or failed.")
    output = data.get("output")
    if not isinstance(output, list):
        raise LLMError("Invalid OpenAI response.")
    texts = []
    for item in output:
        if not isinstance(item, dict):
            raise LLMError("Invalid OpenAI response.")
        if item.get("type") != "message":
            continue
        content = item.get("content")
        if not isinstance(content, list):
            raise LLMError("Invalid OpenAI response.")
        for part in content:
            if not isinstance(part, dict):
                raise LLMError("Invalid OpenAI response.")
            if part.get("type") == "refusal":
                raise LLMError("OpenAI refused the request.")
            if part.get("type") == "output_text":
                text = part.get("text")
                if not isinstance(text, str):
                    raise LLMError("Invalid OpenAI response.")
                texts.append(text)
    if len(texts) != 1:
        raise LLMError("OpenAI response did not contain one text reply.")
    return texts[0]


# Send one prompt with bounded retries and return the raw reply text unchanged.
def call_llm(payload, post=None, pause=None, diagnostics=None):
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
    failure = "OpenAI request failed."
    for attempt in range(ATTEMPTS):
        if diagnostics is not None:
            diagnostics["retries"] = attempt
        try:
            reply = send(API, headers=headers, json=body, timeout=TIMEOUT)
        except requests.Timeout:
            failure = "OpenAI request timed out."
        except requests.RequestException:
            raise LLMError("OpenAI connection failed.") from None
        else:
            status = getattr(reply, "status_code", None)
            if not isinstance(status, int):
                raise LLMError("Invalid OpenAI response.")
            if 200 <= status < 300:
                try:
                    data = reply.json()
                except ValueError:
                    raise LLMError("Invalid OpenAI response.") from None
                if diagnostics is not None and isinstance(data, dict):
                    diagnostics["usage"] = data.get("usage")
                return reply_text(data)
            if status == 400:
                param = rejected_parameter(reply)
                if param:
                    raise LLMError(f"OpenAI rejected parameter {param} (HTTP 400).")
                raise LLMError("OpenAI rejected the request (HTTP 400).")
            failure = f"OpenAI returned HTTP {status}."
            if status != 429 and not 500 <= status < 600:
                raise LLMError(failure)
        if attempt < ATTEMPTS - 1:
            wait(2 ** attempt)
    raise LLMError(failure + " Retry limit reached.")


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
        raise LLMError(f"LLM reply rejected: {exc}") from None
