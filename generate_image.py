"""Generate a LinkedIn hero image via Bing Image Generation API with Gemini policy-aware prompt rewriting."""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request
from urllib.parse import urlencode

from google import genai
from google.genai import types

from common import config
from common.browser import (
    capture_and_upload_error,
    custom_random_wait,
    read_json,
    write_json,
)

# --------------------------------------------------------------------------
# Constants
# --------------------------------------------------------------------------
MAX_PROMPT_CHARS = 1800
GEMINI_TARGET_CHARS = 1500
CHAR_BUFFER = 300
MAX_POLICY_RETRIES = 5
BING_API_URL = "https://bing-works.onrender.com/generate"


def load_env(path=".env"):
    """Load environment variables from .env file."""
    if not os.path.exists(path):
        return
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip())


def count_chars(text: str) -> int:
    """Strict character count formula for prompt length validation."""
    return len(text)


def is_within_char_limit(text: str, limit: int = MAX_PROMPT_CHARS) -> bool:
    """Check if text is within the character limit."""
    return count_chars(text) <= limit


def _call_bing_api(prompt: str, aspect: str, api_key: str) -> tuple:
    """Call Bing image generation API and return (status_code, response_text)."""
    params = {"prompt": prompt, "aspect": aspect, "x_api_key": api_key}
    url = BING_API_URL + "?" + urlencode(params)
    req = urllib.request.Request(url)
    try:
        with urllib.request.urlopen(req, timeout=180) as resp:
            body = resp.read().decode("utf-8")
            return resp.status, body
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        return e.code, body
    except urllib.error.URLError as e:
        print(f"[ERROR] URL error: {e}", flush=True)
        return None, str(e)


def _rewrite_prompt_for_policy(
    original_prompt: str,
    failed_prompts: list,
    gemini_client,
) -> str:
    """Ask Gemini 3.5 Flash Lite to rewrite a prompt to be Bing policy compliant."""
    failed_context = ""
    if failed_prompts:
        failed_list = "\n".join(f"- {p}" for p in failed_prompts)
        failed_context = (
            f"\n\nThese prompts were already tried and FAILED due to policy issues:\n{failed_list}\n"
            "Do NOT generate any of these or similar prompts. Create a new prompt that avoids these policy issues."
        )

    rewrite_instruction = (
        f'Rewrite the following image generation prompt to make it compliant with Bing image generation policy. '
        f'The prompt was rejected for content policy. Return ONLY the rewritten prompt, nothing else.\n\n'
        f'Original prompt: "{original_prompt}"'
        f'{failed_context}'
    )

    try:
        response = gemini_client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=rewrite_instruction,
            config=types.GenerateContentConfig(temperature=0.7),
        )
        text = (getattr(response, "text", "") or "").strip()
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1]
        return text
    except Exception as exc:
        print(f"[WARNING] Gemini prompt rewrite failed: {exc}", flush=True)
        return original_prompt


def _rewrite_prompt_for_char_limit(
    prompt: str,
    gemini_client,
) -> str:
    """Ask Gemini 3.5 Flash Lite to rewrite a prompt to fit within 1800 characters."""
    instruction = (
        f'Rewrite the following image generation prompt to be under {MAX_PROMPT_CHARS} characters. '
        f'Aim for approximately {GEMINI_TARGET_CHARS} characters to leave a {CHAR_BUFFER} character buffer. '
        f'Keep the core meaning and intent intact. Return ONLY the rewritten prompt, nothing else.\n\n'
        f'Prompt: "{prompt}"\n'
        f'Current length: {count_chars(prompt)} characters (max allowed: {MAX_PROMPT_CHARS})'
    )

    try:
        response = gemini_client.models.generate_content(
            model=config.GEMINI_MODEL,
            contents=instruction,
            config=types.GenerateContentConfig(temperature=0.7),
        )
        text = (getattr(response, "text", "") or "").strip()
        if text.startswith('"') and text.endswith('"'):
            text = text[1:-1]
        return text
    except Exception as exc:
        print(f"[WARNING] Gemini char limit rewrite failed: {exc}", flush=True)
        return prompt


def _ensure_char_limit(prompt: str, gemini_client) -> str:
    """Ensure prompt is within 1800 character limit. Retry until it fits (no retry cap)."""
    attempt = 0
    while not is_within_char_limit(prompt, MAX_PROMPT_CHARS):
        attempt += 1
        current_len = count_chars(prompt)
        print(f"[STEP] Prompt exceeds {MAX_PROMPT_CHARS} chars ({current_len}). Asking Gemini to rewrite... (attempt {attempt})", flush=True)
        prompt = _rewrite_prompt_for_char_limit(prompt, gemini_client)
        new_len = count_chars(prompt)
        print(f"[STEP] Rewritten prompt length: {new_len} characters", flush=True)
        if new_len >= current_len:
            print("[WARNING] Gemini did not reduce prompt length. Truncating to fit limit.", flush=True)
            prompt = prompt[:MAX_PROMPT_CHARS - 1]
            break
    return prompt


def _generate_image_with_policy_retry(
    initial_prompt: str,
    aspect: str,
    api_key: str,
    gemini_client,
) -> tuple:
    """Generate image with Bing API, handling policy rejections via Gemini rewrites.

    Returns (success: bool, response_data: dict|None, final_prompt: str)
    """
    prompt = initial_prompt
    failed_prompts = []

    prompt = _ensure_char_limit(prompt, gemini_client)

    for policy_attempt in range(1, MAX_POLICY_RETRIES + 1):
        print(f"[STEP] Calling Bing image generation API (policy attempt {policy_attempt}/{MAX_POLICY_RETRIES})...", flush=True)
        print(f"[STEP] Prompt: '{prompt}' ({count_chars(prompt)} chars)", flush=True)

        status_code, response_text = _call_bing_api(prompt, aspect, api_key)

        if status_code == 200:
            print(f"[OK] Bing API returned 200.", flush=True)
            try:
                data = json.loads(response_text)
                return True, data, prompt
            except json.JSONDecodeError:
                print(f"[WARNING] Non-JSON response from Bing API: {response_text[:200]}", flush=True)
                return True, {"raw": response_text}, prompt

        if status_code == 400:
            try:
                error_data = json.loads(response_text)
                detail = error_data.get("detail", "")
                if "content policy" in detail.lower():
                    print(f"[WARNING] Prompt rejected for content policy: {detail}", flush=True)
                    failed_prompts.append(prompt)
                    print(f"[STEP] Failed prompts so far: {len(failed_prompts)}", flush=True)

                    if policy_attempt >= MAX_POLICY_RETRIES:
                        print(f"[ERROR] Max policy retries ({MAX_POLICY_RETRIES}) reached. Giving up.", flush=True)
                        return False, {"error": detail, "failed_prompts": failed_prompts}, prompt

                    print(f"[STEP] Asking Gemini to rewrite prompt for policy compliance...", flush=True)
                    new_prompt = _rewrite_prompt_for_policy(prompt, failed_prompts, gemini_client)
                    print(f"[STEP] Rewritten prompt: '{new_prompt}'", flush=True)

                    new_prompt = _ensure_char_limit(new_prompt, gemini_client)
                    prompt = new_prompt
                    continue
                else:
                    print(f"[ERROR] Bing API returned 400: {detail}", flush=True)
                    return False, {"error": detail}, prompt
            except json.JSONDecodeError:
                print(f"[ERROR] Bing API returned 400 with non-JSON response: {response_text[:200]}", flush=True)
                return False, {"error": response_text[:200]}, prompt

        print(f"[ERROR] Bing API returned status {status_code}: {response_text[:200]}", flush=True)
        return False, {"error": f"status_{status_code}"}, prompt

    return False, {"error": "max_policy_retries_exceeded", "failed_prompts": failed_prompts}, prompt


def can_run_image_script() -> tuple:
    """Return ``(should_run, topic)`` based on the last processed topic."""
    print(f"[STEP] Checking status in {config.TOPICS_FILE.name}...", flush=True)

    if not config.TOPICS_FILE.exists():
        print(f"[INFO] '{config.TOPICS_FILE.name}' not found. Execution stopped.", flush=True)
        return False, None

    try:
        topics = read_json(config.TOPICS_FILE, default=[]) or []
    except Exception as exc:
        print(f"[ERROR] Could not read the topics file: {exc}.", flush=True)
        return False, None

    if not topics or not isinstance(topics, list):
        print("[INFO] Topics list is empty.", flush=True)
        return False, None

    last_processed_item = None
    for item in topics:
        if isinstance(item, dict) and "content_generated" in item:
            last_processed_item = item

    if last_processed_item is None:
        print("[INFO] No processed entry found.", flush=True)
        return False, None

    content_generated = last_processed_item.get("content_generated") is True
    image_generated = last_processed_item.get("image_generated") is True

    if content_generated and not image_generated:
        print(
            f"[OK] Last post '{last_processed_item.get('topic')}' passed validation. "
            f"Running image generation.",
            flush=True,
        )
        return True, last_processed_item.get("topic")

    print(
        f"[INFO] Script halted! Condition not met: "
        f"content_generated={content_generated}, image_generated={image_generated}.",
        flush=True,
    )
    return False, None


def update_image_status_in_json(topic_text: str) -> None:
    """Mark a topic as image-generated."""
    print(f"[STEP] Updating image status in {config.TOPICS_FILE.name}...", flush=True)
    if not config.TOPICS_FILE.exists():
        return

    topics = read_json(config.TOPICS_FILE, default=[]) or []
    for item in topics:
        if item.get("topic") == topic_text:
            item["image_generated"] = True
            break

    write_json(config.TOPICS_FILE, topics)
    print(
        f"[OK] Image status updated (image_generated=True) in {config.TOPICS_FILE.name}",
        flush=True,
    )


def save_images(image_urls: list, prefix: str = "image") -> None:
    """Download and save images from URLs."""
    config.IMAGE_DIR.mkdir(parents=True, exist_ok=True)
    for idx, img_info in enumerate(image_urls):
        url = img_info.get("url", "") if isinstance(img_info, dict) else str(img_info)
        if not url:
            continue
        try:
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=120) as resp:
                img_data = resp.read()
            out_path = config.IMAGE_DIR / f"{prefix}_{idx + 1}.png"
            with open(out_path, "wb") as f:
                f.write(img_data)
            print(f"[OK] Saved image {idx + 1} to {out_path}", flush=True)
        except Exception as exc:
            print(f"[WARNING] Failed to download image {idx + 1}: {exc}", flush=True)

    if image_urls:
        first_url = image_urls[0].get("url", "") if isinstance(image_urls[0], dict) else str(image_urls[0])
        if first_url:
            try:
                req = urllib.request.Request(first_url)
                with urllib.request.urlopen(req, timeout=120) as resp:
                    img_data = resp.read()
                with open(config.IMAGE_FILE, "wb") as f:
                    f.write(img_data)
                print(f"[OK] Saved primary image to {config.IMAGE_FILE}", flush=True)
            except Exception as exc:
                print(f"[WARNING] Failed to save primary image: {exc}", flush=True)


def run() -> None:
    load_env()
    print("[START] Script started", flush=True)

    api_key = os.getenv("API_KEY")
    if not api_key:
        print("[ERROR] API_KEY not found in .env or environment.", flush=True)
        sys.exit(1)

    can_run, topic = can_run_image_script()
    if not can_run:
        print("[INFO] Pre-conditions not met. Exiting gracefully...", flush=True)
        sys.exit(0)

    print(f"[STEP] Loading {config.POST_FILE.name}...", flush=True)
    if not config.POST_FILE.exists():
        print(f"[ERROR] '{config.POST_FILE.name}' not found.", flush=True)
        sys.exit(1)

    post_data = read_json(config.POST_FILE, default={}) or {}
    post_title = post_data.get("title", topic)
    post_keywords = post_data.get("keywords", []) or []
    print(f"[OK] Post title: {post_title}", flush=True)

    keywords_str = ", ".join(post_keywords) if post_keywords else ""
    initial_prompt = (
        f"Create image for a LinkedIn post with title: '{post_title}'. "
        f"Image must be in 1:1 ratio. Hero image for this LinkedIn post. "
        f"Engaging image. Core idea revolves around: {keywords_str}. "
        f"Output only the final image directly."
    )

    if not config.GEMINI_API_KEY:
        print("[ERROR] GEMINI_API_KEY is not set.", flush=True)
        sys.exit(1)

    gemini_client = genai.Client(api_key=config.GEMINI_API_KEY)

    try:
        success, response_data, final_prompt = _generate_image_with_policy_retry(
            initial_prompt, "square", api_key, gemini_client
        )

        if not success:
            error = response_data.get("error", "unknown error") if isinstance(response_data, dict) else str(response_data)
            print(f"[ERROR] Image generation failed: {error}", flush=True)
            failed_prompts = response_data.get("failed_prompts", []) if isinstance(response_data, dict) else []
            if failed_prompts:
                print(f"[INFO] Failed prompts ({len(failed_prompts)}):", flush=True)
                for fp in failed_prompts:
                    print(f"  - '{fp}' ({count_chars(fp)} chars)", flush=True)
            sys.exit(1)

        images = response_data.get("images", []) if isinstance(response_data, dict) else []
        if not images:
            print("[ERROR] No images in Bing API response.", flush=True)
            sys.exit(1)

        print(f"[OK] Received {len(images)} image(s) from Bing API.", flush=True)
        save_images(images)

        update_image_status_in_json(topic)
        custom_random_wait(30, 60)
        print("[DONE] Image generation successfully processed.", flush=True)

    except SystemExit:
        raise
    except Exception as exc:
        print(f"[ERROR] {exc}", flush=True)
        sys.exit(1)


if __name__ == "__main__":
    run()
