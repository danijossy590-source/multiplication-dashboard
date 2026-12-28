import hashlib
import os
import tempfile
from io import BytesIO
from pathlib import Path

from django.conf import settings
from pypdf import PdfReader, PdfWriter
from pypdf.errors import EmptyFileError, FileNotDecryptedError, PdfReadError

from curriculum.documents import DocumentConversionError, convert_word_document


class PodBookDocumentError(Exception):
    pass


_MAX_BOOK_PAGES = 2000
_MAX_READER_PDF_BYTES = 50 * 1024 * 1024
_SECTION_CACHE_MAX_BYTES = 150 * 1024 * 1024


def _section_cache_dir():
    cache_dir = Path(
        getattr(
            settings,
            'POD_BOOK_CACHE_DIR',
            Path(tempfile.gettempdir()) / 'pod_book_cache',
        )
    ) / 'sections'
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def _evict_section_cache_if_needed(cache_dir):
    max_bytes = int(
        getattr(settings, 'POD_BOOK_SECTION_CACHE_MAX_BYTES', _SECTION_CACHE_MAX_BYTES)
    )
    entries = []
    total_bytes = 0
    for path in cache_dir.glob('*.pdf'):
        try:
            stat = path.stat()
        except OSError:
            continue
        entries.append((stat.st_mtime, stat.st_size, path))
        total_bytes += stat.st_size

    if total_bytes <= max_bytes:
        return

    entries.sort(key=lambda item: item[0])
    for _, file_size, path in entries:
        if total_bytes <= max_bytes:
            break
        try:
            path.unlink(missing_ok=True)
            total_bytes -= file_size
        except OSError:
            continue


def get_cached_section_pdf_path(cache_key, start_page, end_page):
    """Return the cached section PDF path if it already exists on disk, else None."""
    digest = hashlib.sha256(f'{cache_key}:{start_page}:{end_page}'.encode('utf-8')).hexdigest()
    target_path = _section_cache_dir() / f'{digest}.pdf'
    try:
        if target_path.is_file() and target_path.stat().st_size > 0:
            try:
                os.utime(target_path, None)
            except OSError:
                pass
            return target_path
    except OSError:
        return None
    return None


def get_or_create_section_pdf_path(source_file, cache_key, start_page, end_page):
    """Extract and cache a single week's page range as a standalone PDF file."""
    existing = get_cached_section_pdf_path(cache_key, start_page, end_page)
    if existing is not None:
        return existing

    cache_dir = _section_cache_dir()
    digest = hashlib.sha256(f'{cache_key}:{start_page}:{end_page}'.encode('utf-8')).hexdigest()
    target_path = cache_dir / f'{digest}.pdf'
    tmp_path = None
    tmp_file = None
    try:
        if hasattr(source_file, 'seek'):
            source_file.seek(0)
        reader = PdfReader(source_file, strict=False)
        if reader.is_encrypted and not reader.decrypt(''):
            return None
        total = len(reader.pages)
        first_idx = max(0, start_page - 1)
        last_idx = min(total, end_page)
        if first_idx >= last_idx:
            return None

        writer = PdfWriter()
        for page_index in range(first_idx, last_idx):
            writer.add_page(reader.pages[page_index])

        tmp_file = tempfile.NamedTemporaryFile(
            dir=cache_dir,
            prefix='sec-',
            suffix='.tmp',
            mode='wb',
            delete=False,
        )
        tmp_path = Path(tmp_file.name)
        writer.write(tmp_file)
        tmp_file.flush()
        tmp_file.close()
        tmp_file = None
        os.replace(tmp_path, target_path)
        tmp_path = None
        _evict_section_cache_if_needed(cache_dir)
        return target_path
    except (EmptyFileError, FileNotDecryptedError, PdfReadError, OSError, ValueError, KeyError, IndexError):
        if tmp_file is not None:
            try:
                tmp_file.close()
            except OSError:
                pass
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        return None


def prepare_book_document(uploaded_file, duration_weeks):
    """Return readable PDF bytes and balanced page sections for the reading schedule."""
    if Path(uploaded_file.name).suffix.lower() == '.pdf':
        uploaded_file.seek(0)
        pdf_content = uploaded_file.read()
        uploaded_file.seek(0)
    else:
        try:
            pdf_content, _ = convert_word_document(uploaded_file)
        except DocumentConversionError as error:
            raise PodBookDocumentError(str(error)) from error

    if len(pdf_content) > _MAX_READER_PDF_BYTES:
        raise PodBookDocumentError('The prepared reader PDF must be 50 MB or smaller.')

    try:
        reader = PdfReader(BytesIO(pdf_content), strict=False)
        if reader.is_encrypted and not reader.decrypt(''):
            raise PodBookDocumentError(
                'Password-protected books are not supported. Upload an unlocked file.'
            )
        page_count = len(reader.pages)
        if not page_count:
            raise PodBookDocumentError('The uploaded book has no readable pages.')
        if page_count > _MAX_BOOK_PAGES:
            raise PodBookDocumentError(
                f'Books must have {_MAX_BOOK_PAGES} pages or fewer.'
            )
    except PodBookDocumentError:
        raise
    except (EmptyFileError, FileNotDecryptedError, PdfReadError, OSError, ValueError) as error:
        raise PodBookDocumentError(
            'The book could not be read as a PDF. Check the file and try again.'
        ) from error

    sections = []
    for week_number in range(1, duration_weeks + 1):
        start_page = ((week_number - 1) * page_count) // duration_weeks + 1
        end_page = (week_number * page_count) // duration_weeks
        start_page = min(start_page, page_count)
        end_page = max(start_page, end_page)
        sections.append({
            'week_number': week_number,
            'title': f'Pages {start_page}-{end_page}',
            'start_page': start_page,
            'end_page': end_page,
        })

    uploaded_file.seek(0)
    return pdf_content, sections
