"""Generate a LinkedIn comment for the target post using Gemini 3.5 Flash Lite."""

from __future__ import annotations

import json
import sys
from typing import Optional

from google import genai
from google.genai import types

from common import config
from common.browser import (
    capture_and_upload_error,
    custom_random_wait,
    read_json,
    write_json,
)


BUILD_PROMPT = (
    "IMPORTANT: Your entire response must be wrapped inside a single ```json code block. "
    "Do not output any text, explanation, markdown, commentary, or notes before or after the code block.\n\n"
    "Read the following LinkedIn post carefully:\n"
    '"""\n{post_content}\n"""\n\n'
    "Your task is to write a thoughtful, professional, and discussion-worthy LinkedIn comment.\n\n"
    "PRIMARY OBJECTIVE:\n"
    "Write the kind of comment that a knowledgeable industry peer would naturally leave after reading the post.\n"
    "The comment should contribute something useful to the conversation rather than merely reacting to it.\n\n"
    "THE GOAL IS NOT TO:\n"
    "- Praise the author\n"
    "- Compliment the post\n"
    "- Summarize the post\n"
    "- Repeat the author's main point\n"
    "- Sound like a corporate chatbot\n"
    "- Sound like an AI assistant\n\n"
    "THE GOAL IS TO:\n"
    "- Advance the discussion\n"
    "- Add a practical real-world consideration\n"
    "- Introduce a nuance, tradeoff, edge case, or second-order implication\n"
    "- Surface an observation that practitioners in the field would recognize\n"
    "- Provide a perspective that was not explicitly stated in the original post\n\n"
    "SILENT ANALYSIS:\n"
    "Before writing the comment:\n"
    "1. Identify the core idea of the post.\n"
    "2. Identify a practical implication, overlooked consideration, edge case, tradeoff, or downstream consequence.\n"
    "3. Build the comment around that insight.\n"
    "4. Prefer practitioner-level observations over theoretical commentary.\n\n"
    "TONE:\n"
    "Write like an experienced professional sharing one useful thought while scrolling LinkedIn.\n"
    "Sound intelligent, observant, practical, conversational, and natural.\n"
    "Write as a reaction, not as a mini-article.\n"
    "If someone got a certification, appraisal, promotion or got hired. Simply praise him/her and nothing more.\n"
    "The comment should feel spontaneous rather than carefully crafted.\n\n"
    "DO NOT SOUND LIKE:\n"
    "- A motivational influencer\n"
    "- A life coach\n"
    "- A marketer\n"
    "- A thought-leadership cliché generator\n"
    "- An academic paper\n\n"
    "HUMANNESS RULE:\n"
    "The comment should feel like it was written by a busy but sharp professional who had one genuinely useful thought while reading the post.\n"
    "No artificial profundity.\n"
    "No exaggerated wisdom.\n"
    "No performative intelligence.\n\n"
    "LENGTH:\n"
    "Preferred range: 80-220 characters including spaces.\n"
    "Be concise.\n\n"
    "FORMAT RULES:\n"
    "- Single continuous line\n"
    "- No newline characters\n"
    "- No emojis\n"
    "- No hashtags\n"
    "- No markdown\n"
    "- No greetings\n"
    "- No sign-offs\n\n"
    "AVOID COMMON AI PHRASES:\n"
    "- This resonates deeply\n"
    "- Insightful share\n"
    "- Thanks for sharing\n"
    "- Spot on\n"
    "- Couldn't agree more\n"
    "- Well said\n"
    "- Great reminder\n"
    "- Valuable perspective\n"
    "- You've captured a crucial point\n"
    "- Or similar generic praise\n\n"
    "QUALITY CHECK:\n"
    "The comment should make an informed reader think:\n"
    "'That's a good point—I hadn't considered that angle.'\n\n"
    "OUTPUT FORMAT — STRICTLY INSIDE A SINGLE JSON CODE BLOCK:\n"
    "{{\n"
    '  "comment": "Your direct single-line LinkedIn comment here"\n'
    "}}\n"
)


def _extract_json_from_response(text: str) -> Optional[dict]:
    """Extract JSON object from Gemini response text."""
    if not text:
        return None

    if "```json" in text:
        start = text.find("```json") + 7
        end = text.find("```", start)
        if end != -1:
            json_str = text[start:end].strip()
        else:
            json_str = text[start:].strip()
    elif "```" in text:
        start = text.find("```") + 3
        end = text.find("```", start)
        if end != -1:
            json_str = text[start:end].strip()
        else:
            json_str = text[start:].strip()
    else:
        start = text.find("{")
        end = text.rfind("}")
        if start != -1 and end != -1 and end > start:
            json_str = text[start:end + 1]
        else:
            return None

    try:
        return json.loads(json_str)
    except (json.JSONDecodeError, ValueError):
        return None


def _generate_with_gemini(prompt: str, max_retries: int = 3) -> Optional[str]:
    """Call Gemini 3.5 Flash Lite API and return the response text."""
    if not config.GEMINI_API_KEY:
        print("[ERROR] GEMINI_API_KEY is not set.", flush=True)
        return None

    client = genai.Client(api_key=config.GEMINI_API_KEY)

    for attempt in range(1, max_retries + 1):
        try:
            print(f"[STEP] Calling Gemini 3.5 Flash Lite (attempt {attempt}/{max_retries})...", flush=True)
            response = client.models.generate_content(
                model=config.GEMINI_MODEL,
                contents=prompt,
                config=types.GenerateContentConfig(
                    temperature=0.7,
                    response_mime_type="application/json",
                ),
            )
            text = getattr(response, "text", "") or ""
            if text.strip():
                print("[OK] Gemini response received.", flush=True)
                return text
            print(f"[WARNING] Empty response from Gemini (attempt {attempt}).", flush=True)
        except Exception as exc:
            print(f"[WARNING] Gemini API call failed (attempt {attempt}): {exc}", flush=True)
            if attempt < max_retries:
                custom_random_wait(5, 10)

    return None


def run() -> None:
    print("[START] Script started", flush=True)

    # 1. Pipeline gate
    if not config.STATUS_FILE.exists():
        print(f"[ERROR] {config.STATUS_FILE.name} not found. Exiting...", flush=True)
        sys.exit(0)

    try:
        status_data = read_json(config.STATUS_FILE, default={}) or {}
    except Exception as exc:
        print(f"[ERROR] Could not parse {config.STATUS_FILE.name}: {exc}. Exiting...", flush=True)
        sys.exit(0)

    if not (
        status_data.get("post_to_comment_found") is True
        and status_data.get("comment_generated") is False
        and status_data.get("comment_posted") is False
    ):
        print(f"[INFO] Status requirements not met ({status_data}). Exiting...", flush=True)
        sys.exit(0)

    # 2. Read the post content
    if not config.POST_DATA_FILE.exists():
        print(f"[ERROR] {config.POST_DATA_FILE.name} not found. Exiting...", flush=True)
        sys.exit(0)

    try:
        post_data = read_json(config.POST_DATA_FILE, default={}) or {}
        post_content = str(post_data.get("content", "")).strip()
    except Exception as exc:
        print(f"[ERROR] Could not read {config.POST_DATA_FILE.name}: {exc}. Exiting...", flush=True)
        sys.exit(0)

    if not post_content:
        print(f"[ERROR] 'content' is empty in {config.POST_DATA_FILE.name}. Exiting...", flush=True)
        sys.exit(0)

    try:
        prompt = BUILD_PROMPT.format(post_content=post_content)
        print(f"[STEP] Generating comment for post...", flush=True)

        response_text = _generate_with_gemini(prompt)
        if not response_text:
            print("[ERROR] No data fetched from Gemini. Exiting...", flush=True)
            sys.exit(1)

        print("[STEP] Parsing the content as JSON...", flush=True)
        parsed_json = _extract_json_from_response(response_text)
        if not parsed_json:
            print("[ERROR] Failed to parse the comment JSON from Gemini response.", flush=True)
            sys.exit(1)

        generated_comment_text = str(parsed_json.get("comment", "")).strip()
        generated_comment_text = generated_comment_text.replace("\n", " ").replace("\r", "")

        print(f"[STEP] Appending the 'comment' key to {config.POST_DATA_FILE.name}...", flush=True)
        post_data["comment"] = generated_comment_text
        write_json(config.POST_DATA_FILE, post_data)
        print(f"[OK] {config.POST_DATA_FILE.name} updated with the comment data.", flush=True)

        print(f"[STEP] Updating {config.STATUS_FILE.name}...", flush=True)
        status_data["comment_generated"] = True
        write_json(config.STATUS_FILE, status_data)
        print(f"[OK] {config.STATUS_FILE.name} updated: comment_generated set to true.", flush=True)

        print("[STEP] Performing a final wait before exit...", flush=True)
        custom_random_wait(15, 30)

    except SystemExit:
        raise
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    run()
