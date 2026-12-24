"""Durable, versioned extraction artifacts for resumable PDF jobs."""

from __future__ import annotations

from dataclasses import dataclass
import io
import json
from typing import Any
import zipfile

ARTIFACT_VERSION = 1
RAW_EXTRACTION_VERSION = 1


@dataclass(frozen=True)
class PersistedPdfExtraction:
    """Durable OCR/text and TOC output saved before any metadata AI request."""

    job_id: str
    source_sha256: str
    raw_markdown: str
    toc_result: dict[str, Any]
    page_count: int
    is_scanned: bool
    pdf_meta: dict[str, Any]
    cover_webp: bytes | None
    images: tuple[tuple[str, bytes, str], ...]
    filename_map: dict[str, str]
    pdf_toc: tuple[tuple[int, str, int], ...]
    text_only_scanned_pdf: bool = False
    metadata: dict[str, Any] | None = None
    translated_toc_titles: dict[int, str] | None = None


@dataclass(frozen=True)
class PersistedPdfArtifacts:
    """Inputs needed to resume text structuring without running OCR again."""

    source_sha256: str
    cleaned_markdown: str
    chunks: tuple[str, ...]
    toc_result: dict[str, Any]
    metadata: dict[str, Any]
    page_count: int
    is_scanned: bool
    pdf_meta: dict[str, Any]
    cover_webp: bytes | None
    images: tuple[tuple[str, bytes, str], ...]
    filename_map: dict[str, str]
    pdf_toc: tuple[tuple[int, str, int], ...]
    text_only_scanned_pdf: bool = False
    language_mode: str | None = None
    translated_toc_titles: dict[int, str] | None = None


def build_extraction_archive(artifacts: PersistedPdfExtraction) -> bytes:
    """Serialize OCR output and the detected TOC for resumable preparation."""
    manifest = {
        "kind": "raw_extraction",
        "version": RAW_EXTRACTION_VERSION,
        "job_id": artifacts.job_id,
        "source_sha256": artifacts.source_sha256,
        "toc_result": artifacts.toc_result,
        "page_count": artifacts.page_count,
        "is_scanned": artifacts.is_scanned,
        "text_only_scanned_pdf": artifacts.text_only_scanned_pdf,
        "pdf_meta": artifacts.pdf_meta,
        "cover_present": artifacts.cover_webp is not None,
        "images": [
            {"filename": name, "content_type": content_type}
            for name, _data, content_type in artifacts.images
        ],
        "filename_map": artifacts.filename_map,
        "pdf_toc": [list(entry) for entry in artifacts.pdf_toc],
        "metadata": artifacts.metadata,
        "translated_toc_titles": (
            {str(key): value for key, value in artifacts.translated_toc_titles.items()}
            if artifacts.translated_toc_titles is not None
            else None
        ),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("raw_markdown.md", artifacts.raw_markdown)
        if artifacts.cover_webp is not None:
            archive.writestr("cover.webp", artifacts.cover_webp)
        for filename, data, _content_type in artifacts.images:
            archive.writestr(f"images/{filename}", data)
    return buffer.getvalue()


def read_extraction_archive(
    data: bytes,
    expected_job_id: str,
    expected_source_sha256: str | None = None,
) -> PersistedPdfExtraction:
    """Load and validate a durable extraction against its job and source PDF."""
    with zipfile.ZipFile(io.BytesIO(data), mode="r") as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if (
            not isinstance(manifest, dict)
            or manifest.get("kind") != "raw_extraction"
            or manifest.get("version") != RAW_EXTRACTION_VERSION
        ):
            raise ValueError("Stored raw PDF extraction has an unsupported or invalid version.")
        job_id = manifest.get("job_id")
        source_sha256 = manifest.get("source_sha256")
        if not isinstance(job_id, str) or job_id != expected_job_id:
            raise ValueError("Stored raw PDF extraction belongs to another job.")
        if (
            not isinstance(source_sha256, str)
            or len(source_sha256) != 64
            or any(char not in "0123456789abcdef" for char in source_sha256.lower())
        ):
            raise ValueError("Stored raw PDF extraction has an invalid source checksum.")
        if expected_source_sha256 and source_sha256 != expected_source_sha256:
            raise ValueError("Stored raw PDF extraction does not match the uploaded PDF.")

        raw_markdown = archive.read("raw_markdown.md").decode("utf-8")
        toc_result = manifest.get("toc_result")
        page_count = manifest.get("page_count")
        is_scanned = manifest.get("is_scanned")
        text_only_scanned_pdf = manifest.get("text_only_scanned_pdf", False)
        pdf_meta = manifest.get("pdf_meta")
        image_records = manifest.get("images")
        filename_map = manifest.get("filename_map")
        pdf_toc = manifest.get("pdf_toc")
        metadata = manifest.get("metadata")
        translated_toc_titles = manifest.get("translated_toc_titles")
        if not isinstance(toc_result, dict):
            raise ValueError("Stored raw PDF extraction has invalid TOC data.")
        if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count <= 0:
            raise ValueError("Stored raw PDF extraction has an invalid page count.")
        if not isinstance(is_scanned, bool) or not isinstance(text_only_scanned_pdf, bool):
            raise ValueError("Stored raw PDF extraction has invalid scan flags.")
        if not isinstance(pdf_meta, dict) or not isinstance(image_records, list):
            raise ValueError("Stored raw PDF extraction has invalid PDF metadata or images.")
        if not isinstance(filename_map, dict) or not isinstance(pdf_toc, list):
            raise ValueError("Stored raw PDF extraction has invalid asset or PDF TOC data.")
        if metadata is not None and not isinstance(metadata, dict):
            raise ValueError("Stored raw PDF extraction has invalid metadata checkpoint data.")
        if translated_toc_titles is not None and not isinstance(translated_toc_titles, dict):
            raise ValueError("Stored raw PDF extraction has invalid translated TOC checkpoint data.")
        translated_title_rows: dict[int, str] | None = None
        if translated_toc_titles is not None:
            translated_title_rows = {}
            for key, value in translated_toc_titles.items():
                try:
                    title_index = int(key)
                except (TypeError, ValueError):
                    raise ValueError("Stored raw PDF extraction has invalid translated TOC indices.") from None
                if not isinstance(value, str):
                    raise ValueError("Stored raw PDF extraction has invalid translated TOC titles.")
                translated_title_rows[title_index] = value

        images: list[tuple[str, bytes, str]] = []
        for item in image_records:
            if not isinstance(item, dict):
                raise ValueError("Stored raw PDF extraction contains an invalid image record.")
            filename = item.get("filename")
            content_type = item.get("content_type")
            if (
                not isinstance(filename, str)
                or not filename
                or "/" in filename
                or "\\" in filename
                or not isinstance(content_type, str)
                or not content_type
            ):
                raise ValueError("Stored raw PDF extraction contains an invalid image filename or type.")
            images.append((filename, archive.read(f"images/{filename}"), content_type))

        pdf_toc_rows: list[tuple[int, str, int]] = []
        for entry in pdf_toc:
            if (
                not isinstance(entry, list)
                or len(entry) != 3
                or isinstance(entry[0], bool)
                or not isinstance(entry[0], int)
                or not isinstance(entry[1], str)
                or isinstance(entry[2], bool)
                or not isinstance(entry[2], int)
            ):
                raise ValueError("Stored raw PDF extraction contains an invalid PDF TOC entry.")
            pdf_toc_rows.append((entry[0], entry[1], entry[2]))

        return PersistedPdfExtraction(
            job_id=job_id,
            source_sha256=source_sha256,
            raw_markdown=raw_markdown,
            toc_result=toc_result,
            page_count=page_count,
            is_scanned=is_scanned,
            pdf_meta=pdf_meta,
            cover_webp=archive.read("cover.webp") if manifest.get("cover_present") else None,
            images=tuple(images),
            filename_map={str(key): str(value) for key, value in filename_map.items()},
            pdf_toc=tuple(pdf_toc_rows),
            text_only_scanned_pdf=text_only_scanned_pdf,
            metadata=metadata,
            translated_toc_titles=translated_title_rows,
        )


def build_archive(artifacts: PersistedPdfArtifacts) -> bytes:
    """Serialize a complete extraction result and exact chunk boundaries to ZIP."""
    manifest = {
        "version": ARTIFACT_VERSION,
        "source_sha256": artifacts.source_sha256,
        "chunks": list(artifacts.chunks),
        "toc_result": artifacts.toc_result,
        "metadata": artifacts.metadata,
        "page_count": artifacts.page_count,
        "is_scanned": artifacts.is_scanned,
        "text_only_scanned_pdf": artifacts.text_only_scanned_pdf,
        "language_mode": artifacts.language_mode,
        "translated_toc_titles": (
            {str(k): v for k, v in artifacts.translated_toc_titles.items()}
            if artifacts.translated_toc_titles is not None
            else None
        ),
        "pdf_meta": artifacts.pdf_meta,
        "cover_present": artifacts.cover_webp is not None,
        "images": [
            {"filename": name, "content_type": content_type}
            for name, _data, content_type in artifacts.images
        ],
        "filename_map": artifacts.filename_map,
        "pdf_toc": [list(entry) for entry in artifacts.pdf_toc],
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False))
        archive.writestr("cleaned_markdown.md", artifacts.cleaned_markdown)
        if artifacts.cover_webp is not None:
            archive.writestr("cover.webp", artifacts.cover_webp)
        for filename, data, _content_type in artifacts.images:
            archive.writestr(f"images/{filename}", data)
    return buffer.getvalue()


def read_archive(data: bytes, expected_source_sha256: str) -> PersistedPdfArtifacts:
    """Validate and deserialize extraction artifacts from object storage."""
    with zipfile.ZipFile(io.BytesIO(data), mode="r") as archive:
        manifest = json.loads(archive.read("manifest.json"))
        if not isinstance(manifest, dict) or manifest.get("version") != ARTIFACT_VERSION:
            raise ValueError("Stored PDF artifact has an unsupported or invalid version.")
        source_sha256 = manifest.get("source_sha256")
        if not isinstance(source_sha256, str) or source_sha256 != expected_source_sha256:
            raise ValueError("Stored PDF artifact does not match the uploaded PDF.")
        cleaned_markdown = archive.read("cleaned_markdown.md").decode("utf-8")
        chunks = manifest.get("chunks")
        image_records = manifest.get("images")
        toc_result = manifest.get("toc_result")
        metadata = manifest.get("metadata")
        filename_map = manifest.get("filename_map")
        pdf_meta = manifest.get("pdf_meta")
        pdf_toc = manifest.get("pdf_toc")
        page_count = manifest.get("page_count")
        is_scanned = manifest.get("is_scanned")
        text_only_scanned_pdf = manifest.get("text_only_scanned_pdf", False)
        language_mode = manifest.get("language_mode")
        raw_translated_titles = manifest.get("translated_toc_titles")

        if not isinstance(chunks, list) or not chunks or any(not isinstance(item, str) for item in chunks):
            raise ValueError("Stored PDF artifact has invalid chunks.")
        if not isinstance(toc_result, dict) or not isinstance(metadata, dict):
            raise ValueError("Stored PDF artifact is missing TOC or metadata.")
        if not isinstance(image_records, list) or not isinstance(filename_map, dict):
            raise ValueError("Stored PDF artifact has invalid image data.")
        if not isinstance(pdf_meta, dict) or not isinstance(pdf_toc, list):
            raise ValueError("Stored PDF artifact has invalid PDF metadata.")
        if isinstance(page_count, bool) or not isinstance(page_count, int) or page_count <= 0:
            raise ValueError("Stored PDF artifact has an invalid page count.")
        if not isinstance(is_scanned, bool):
            raise ValueError("Stored PDF artifact has an invalid scan flag.")
        if not isinstance(text_only_scanned_pdf, bool):
            raise ValueError("Stored PDF artifact has an invalid scanned-PDF content mode.")
        if language_mode is not None and (
            not isinstance(language_mode, str)
            or language_mode not in {"amharic", "english", "mixed"}
        ):
            raise ValueError("Stored PDF artifact has an invalid prompt language mode.")

        translated_toc_titles: dict[int, str] | None = None
        if raw_translated_titles is not None:
            if not isinstance(raw_translated_titles, dict):
                raise ValueError("Stored PDF artifact has invalid translated TOC titles.")
            translated_toc_titles = {}
            for k, v in raw_translated_titles.items():
                if not isinstance(v, str) or not v.strip():
                    raise ValueError("Stored PDF artifact has an invalid translated TOC title.")
                translated_toc_titles[int(k)] = v.strip()

        cover_webp = archive.read("cover.webp") if manifest.get("cover_present") else None
        images: list[tuple[str, bytes, str]] = []
        for item in image_records:
            if not isinstance(item, dict):
                raise ValueError("Stored PDF artifact contains an invalid image record.")
            filename = item.get("filename")
            content_type = item.get("content_type")
            if (
                not isinstance(filename, str)
                or not filename
                or "/" in filename
                or "\\" in filename
                or not isinstance(content_type, str)
                or not content_type
            ):
                raise ValueError("Stored PDF artifact contains an invalid image filename or type.")
            images.append((filename, archive.read(f"images/{filename}"), content_type))

        pdf_toc_rows: list[tuple[int, str, int]] = []
        for entry in pdf_toc:
            if (
                not isinstance(entry, list)
                or len(entry) != 3
                or isinstance(entry[0], bool)
                or not isinstance(entry[0], int)
                or not isinstance(entry[1], str)
                or isinstance(entry[2], bool)
                or not isinstance(entry[2], int)
            ):
                raise ValueError("Stored PDF artifact contains an invalid PDF TOC entry.")
            pdf_toc_rows.append((entry[0], entry[1], entry[2]))

        return PersistedPdfArtifacts(
            source_sha256=source_sha256,
            cleaned_markdown=cleaned_markdown,
            chunks=tuple(chunks),
            toc_result=toc_result,
            metadata=metadata,
            page_count=page_count,
            is_scanned=is_scanned,
            pdf_meta=pdf_meta,
            cover_webp=cover_webp,
            images=tuple(images),
            filename_map={str(key): str(value) for key, value in filename_map.items()},
            pdf_toc=tuple(pdf_toc_rows),
            text_only_scanned_pdf=text_only_scanned_pdf,
            language_mode=language_mode,
            translated_toc_titles=translated_toc_titles,
        )
