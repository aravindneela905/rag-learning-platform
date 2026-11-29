"""Extract searchable page text from a PDF without performing OCR."""

import pymupdf


class PdfExtractionError(ValueError):
    """Raised when a PDF cannot provide usable text for indexing."""


def extract_pdf_pages(pdf_bytes: bytes, max_pages: int) -> list[tuple[int, str]]:
    """Return (1-based page number, extracted text) for pages containing text."""
    try:
        with pymupdf.open(stream=pdf_bytes, filetype="pdf") as pdf:
            if pdf.needs_pass:
                raise PdfExtractionError("Password-protected PDFs are not supported.")
            if pdf.page_count > max_pages:
                raise PdfExtractionError(f"PDF exceeds the {max_pages}-page limit.")

            pages = []
            for page_number, page in enumerate(pdf, start=1):
                text = page.get_text("text").strip()
                if text:
                    pages.append((page_number, text))
    except PdfExtractionError:
        raise
    except (pymupdf.FileDataError, RuntimeError, ValueError) as exc:
        raise PdfExtractionError("The file could not be opened as a valid PDF.") from exc

    if not pages:
        raise PdfExtractionError(
            "No selectable text was found. This may be a scanned PDF; OCR is not implemented yet."
        )
    return pages
