from io import BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import EmptyFileError, FileNotDecryptedError, PdfReadError

from curriculum.documents import DocumentConversionError, convert_word_document


class PodBookDocumentError(Exception):
    pass


_MAX_BOOK_PAGES = 2000
_MAX_READER_PDF_BYTES = 50 * 1024 * 1024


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
