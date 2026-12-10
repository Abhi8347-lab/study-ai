import os
import re
import uuid
from pathlib import Path
from flask import current_app
from pypdf import PdfReader
from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename


class FileValidationError(ValueError):
    """Raised when an uploaded file fails security validation."""


def slugify_segment(value: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "_", (value or "").strip().lower()).strip("_")
    return cleaned or "general"


def validate_pdf_upload(file_storage: FileStorage | None) -> tuple[str, int, str]:
    """Validates PDF extension, MIME type, magic bytes, and size."""
    if not file_storage or not file_storage.filename:
        raise FileValidationError("Please choose a PDF file to upload.")

    original_name = secure_filename(file_storage.filename)
    if not original_name or "." not in original_name:
        raise FileValidationError("Invalid filename.")

    ext = original_name.rsplit(".", 1)[1].lower()
    if ext not in current_app.config.get("ALLOWED_EXTENSIONS", {"pdf"}):
        raise FileValidationError("Only PDF (.pdf) files are allowed.")

    mimetype = (file_storage.mimetype or "").lower()
    allowed_mimes = current_app.config.get("ALLOWED_MIME_TYPES", {"application/pdf", "application/x-pdf"})
    if mimetype and mimetype not in allowed_mimes and mimetype != "application/octet-stream":
        raise FileValidationError(f"Invalid file MIME type ({mimetype}). Only PDF documents are permitted.")

    stream = file_storage.stream
    stream.seek(0, os.SEEK_END)
    size_bytes = stream.tell()
    stream.seek(0)

    max_bytes = int(current_app.config.get("MAX_CONTENT_LENGTH", 25 * 1024 * 1024))
    if size_bytes <= 0:
        raise FileValidationError("Uploaded PDF file is empty.")
    if size_bytes > max_bytes:
        max_mb = max_bytes // (1024 * 1024)
        raise FileValidationError(f"File exceeds the maximum allowed size of {max_mb} MB.")

    header = stream.read(5)
    stream.seek(0)
    if header != b"%PDF-":
        raise FileValidationError("File content is not a valid PDF document (invalid PDF signature).")

    return original_name, size_bytes, "application/pdf"


def resolve_upload_root() -> Path:
    root = Path(current_app.config["UPLOAD_FOLDER"]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    return root


def build_relative_storage_path(
    subject_slug: str,
    subject_type: str,
    category: str,
    unit_number: int | None,
    original_filename: str,
) -> str:
    """
    Constructs structured storage paths under /uploads:
      /uploads/subjects/<subject_slug>/unit_<n>/...
      /uploads/practicals/<lab_slug>/...
      /uploads/practice_questions/...
      /uploads/previous_papers/...
    """
    safe_slug = slugify_segment(subject_slug)
    unique_prefix = uuid.uuid4().hex[:12]
    safe_name = f"{unique_prefix}_{secure_filename(original_filename)}"

    if subject_type == "practical" or category.startswith("lab_"):
        # Keep external practicals strictly separated from theory notes
        lab_folder = "fwe" if "fwe" in safe_slug else safe_slug
        return os.path.join("practicals", lab_folder, safe_name).replace("\\", "/")

    if category == "practice_questions":
        sub_dir = os.path.join("practice_questions", safe_slug)
        if unit_number:
            sub_dir = os.path.join(sub_dir, f"unit_{unit_number}")
        return os.path.join(sub_dir, safe_name).replace("\\", "/")

    if category == "previous_papers":
        sub_dir = os.path.join("previous_papers", safe_slug)
        if unit_number:
            sub_dir = os.path.join(sub_dir, f"unit_{unit_number}")
        return os.path.join(sub_dir, safe_name).replace("\\", "/")

    unit_dir = f"unit_{unit_number}" if unit_number else "general"
    return os.path.join("subjects", safe_slug, unit_dir, safe_name).replace("\\", "/")


def safe_abs_path(stored_rel_path: str) -> Path:
    """Resolves stored relative path inside UPLOAD_FOLDER and blocks path traversal."""
    root = resolve_upload_root()
    candidate = (root / stored_rel_path).resolve()
    if root != candidate and root not in candidate.parents:
        raise FileValidationError("Invalid storage path.")
    return candidate


def save_pdf_file(
    file_storage: FileStorage,
    subject_slug: str,
    subject_type: str,
    category: str,
    unit_number: int | None = None,
) -> dict:
    original_name, size_bytes, mime_type = validate_pdf_upload(file_storage)
    rel_path = build_relative_storage_path(
        subject_slug=subject_slug,
        subject_type=subject_type,
        category=category,
        unit_number=unit_number,
        original_filename=original_name,
    )
    abs_path = safe_abs_path(rel_path)
    abs_path.parent.mkdir(parents=True, exist_ok=True)
    file_storage.save(str(abs_path))

    raw_bytes = abs_path.read_bytes() if current_app.config.get("STORE_PDF_IN_DB") else None
    extracted_text = extract_pdf_text(abs_path, max_chars=25000)
    return {
        "original_filename": original_name,
        "stored_rel_path": rel_path,
        "mime_type": mime_type,
        "file_size_bytes": size_bytes,
        "extracted_text": extracted_text,
        "raw_bytes": raw_bytes,
    }


def delete_pdf_file(stored_rel_path: str | None) -> None:
    if not stored_rel_path:
        return
    try:
        abs_path = safe_abs_path(stored_rel_path)
        if abs_path.exists() and abs_path.is_file():
            abs_path.unlink()
    except Exception:
        pass


def extract_pdf_text(abs_path: Path | str, max_chars: int = 12000) -> str:
    """Extracts readable text from a PDF for ChatGPT prefilled prompts and search."""
    try:
        reader = PdfReader(str(abs_path))
        chunks = []
        total = 0
        for page in reader.pages[:25]:
            text = (page.extract_text() or "").strip()
            if not text:
                continue
            remaining = max_chars - total
            if remaining <= 0:
                break
            snippet = text[:remaining]
            chunks.append(snippet)
            total += len(snippet)
        return "\n\n".join(chunks).strip()
    except Exception:
        return ""
