import urllib.parse
from flask import current_app
from app.models import StudyResource


def build_chatgpt_summary_payload(resource: StudyResource) -> dict:
    """
    Constructs a ChatGPT redirect URL and copy-fallback prompt for summarizing an uploaded PDF.
    Explicitly avoids claiming automatic PDF attachment via URL redirect.
    """
    subject_name = resource.subject.name if resource.subject else "General Subject"
    unit_name = (
        f"Unit {resource.unit.unit_number} - {resource.unit.title}"
        if resource.unit
        else "General / Full Subject"
    )
    max_chars = int(current_app.config.get("CHATGPT_PROMPT_MAX_CHARS", 4500))
    extracted = (resource.extracted_text or "").strip()

    header = (
        "Create a comprehensive but easy-to-understand summary of the following B.Tech engineering study material.\n\n"
        f"Subject: {subject_name}\n"
        f"Unit: {unit_name}\n"
        f"Topic: {resource.title}\n\n"
        "Instructions:\n"
        "- Use simple language.\n"
        "- Preserve important definitions and concepts.\n"
        "- Organise the summary using headings.\n"
        "- Include relevant formulas and explanations.\n"
        "- Make it suitable for university examination preparation.\n"
        "- Do not introduce unsupported information.\n"
        "- Include a concise revision section at the end."
    )

    if extracted:
        available_for_text = max(500, max_chars - len(header) - 40)
        excerpt = extracted[:available_for_text]
        if len(extracted) > available_for_text:
            excerpt += "\n\n[Excerpt truncated for URL length. Download and upload the PDF in ChatGPT for the full document.]"
        full_prompt = f"{header}\n\nStudy material:\n{excerpt}"
    else:
        full_prompt = (
            f"{header}\n\n"
            "Study material:\n"
            "[PDF text could not be extracted automatically. Please upload the downloaded PDF file directly into this ChatGPT chat.]"
        )

    base_url = current_app.config.get("CHATGPT_WEB_URL", "https://chatgpt.com/").strip()
    sep = "&" if "?" in base_url else "?"
    encoded_prompt = urllib.parse.quote(full_prompt, safe="")
    redirect_url = f"{base_url}{sep}q={encoded_prompt}"

    return {
        "mode": "summary",
        "resource_id": resource.id,
        "resource_title": resource.title,
        "subject_name": subject_name,
        "unit_name": unit_name,
        "has_extracted_text": bool(extracted),
        "prompt": full_prompt,
        "chatgpt_url": redirect_url,
        "limitation_notice": (
            "Browser links pass text prompts to ChatGPT, not private PDF files. "
            "If you want ChatGPT to read diagrams or pages omitted from the text excerpt, "
            "download the PDF and upload it directly in the opened ChatGPT tab."
        ),
    }


def build_chatgpt_revision_payload(resource: StudyResource) -> dict:
    """Constructs a ChatGPT redirect URL and copy-fallback prompt for Revision Material."""
    subject_name = resource.subject.name if resource.subject else "General Subject"
    unit_name = (
        f"Unit {resource.unit.unit_number} - {resource.unit.title}"
        if resource.unit
        else "General / Full Subject"
    )
    max_chars = int(current_app.config.get("CHATGPT_PROMPT_MAX_CHARS", 4500))
    extracted = (resource.extracted_text or "").strip()

    header = (
        "Create concise university-exam revision material based ONLY on the supplied study material.\n\n"
        f"Subject: {subject_name}\n"
        f"Unit: {unit_name}\n"
        f"Resource: {resource.title}\n\n"
        "Include:\n"
        "- Simple explanations\n"
        "- Short revision notes\n"
        "- Important definitions from the supplied material\n"
        "- Formulas, where applicable\n"
        "- Concept summaries\n"
        "- Quick revision points\n"
        "- Self-testing questions based ONLY on the supplied material (do not invent unsupported facts)"
    )

    if extracted:
        available_for_text = max(500, max_chars - len(header) - 40)
        excerpt = extracted[:available_for_text]
        if len(extracted) > available_for_text:
            excerpt += "\n\n[Excerpt truncated for URL length. Download and upload the PDF in ChatGPT for full coverage.]"
        full_prompt = f"{header}\n\nSupplied study material:\n{excerpt}"
    else:
        full_prompt = (
            f"{header}\n\n"
            "Supplied study material:\n"
            "[PDF text unavailable. Please upload the downloaded PDF directly into ChatGPT before generating revision notes.]"
        )

    base_url = current_app.config.get("CHATGPT_WEB_URL", "https://chatgpt.com/").strip()
    sep = "&" if "?" in base_url else "?"
    encoded_prompt = urllib.parse.quote(full_prompt, safe="")
    redirect_url = f"{base_url}{sep}q={encoded_prompt}"

    return {
        "mode": "revision",
        "resource_id": resource.id,
        "resource_title": resource.title,
        "subject_name": subject_name,
        "unit_name": unit_name,
        "has_extracted_text": bool(extracted),
        "prompt": full_prompt,
        "chatgpt_url": redirect_url,
        "limitation_notice": (
            "Browser links transfer text prompts only and cannot automatically attach PDFs. "
            "Keep the downloaded PDF handy to upload into ChatGPT if needed."
        ),
    }


def generate_ai_planner_advice(student_name: str, priorities: list[dict], daily_hours: float) -> str:
    """
    Uses OpenAI API from server-side environment variables if OPENAI_API_KEY is configured.
    Falls back to a deterministic GRIET credit-aware strategy summary when no API key is present.
    """
    api_key = current_app.config.get("OPENAI_API_KEY", "")
    top_lines = [
        f"- {p['subject_name']} ({p['subject_code']}): {p['priority_level']} priority | "
        f"{p['credits']} credits | {p['completion_pct']}% done | "
        f"{'Exam in ' + str(p['days_remaining']) + 'd' if p['days_remaining'] is not None else 'No exam date'}"
        for p in priorities[:6]
    ]

    if api_key:
        try:
            from openai import OpenAI

            client = OpenAI(api_key=api_key)
            model = current_app.config.get("OPENAI_MODEL", "gpt-4o-mini")
            response = client.chat.completions.create(
                model=model,
                messages=[
                    {
                        "role": "system",
                        "content": (
                            "You are an academic study advisor for GRIET B.Tech students. "
                            "Give concise, practical 3-bullet study guidance grounded strictly in the provided priority data. "
                            "Do not invent syllabus topics or exam questions."
                        ),
                    },
                    {
                        "role": "user",
                        "content": (
                            f"Student: {student_name}\n"
                            f"Daily Study Budget: {daily_hours} hours\n"
                            "Subject Priorities:\n" + "\n".join(top_lines)
                        ),
                    },
                ],
                max_tokens=240,
                temperature=0.3,
            )
            text = (response.choices[0].message.content or "").strip()
            if text:
                return text
        except Exception:
            pass

    # Deterministic fallback
    high = [p["subject_name"] for p in priorities if p["priority_level"] == "High"]
    next_exam = next(
        (p for p in priorities if p["days_remaining"] is not None and p["days_remaining"] >= 0),
        None,
    )
    parts = []
    if high:
        parts.append(f"Focus primary blocks on High-priority subjects: {', '.join(high[:3])}.")
    if next_exam:
        parts.append(
            f"Nearest examination is {next_exam['subject_name']} in {next_exam['days_remaining']} day(s) — "
            f"keep daily revision & practice active."
        )
    parts.append(
        f"Your {daily_hours:g}h/day schedule balances high-credit theory units, uploaded practice sets, external practical prep, and buffer time."
    )
    return " ".join(parts)
