"""Local PDF text extraction with image-only page fallback."""
from functools import lru_cache
import time


@lru_cache(maxsize=1)
def _engine():
    from rapidocr_onnxruntime import RapidOCR
    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1)


def pdf_text(path, renew=None):
    import pypdfium2 as pdf
    result = []
    fallback = None
    next_check = time.monotonic() + 25
    with pdf.PdfDocument(str(path)) as doc:
        if not 0 < len(doc) <= 200:
            raise ValueError('INVALID_DOCUMENT')
        for page_index, page in enumerate(doc):
            try:
                if renew and time.monotonic() > next_check:
                    if not renew():
                        raise ValueError('LEASE_EXPIRED')
                    next_check = time.monotonic() + 25
                layer = page.get_textpage()
                try:
                    text = layer.get_text_bounded().strip()
                finally:
                    layer.close()
                if not text:
                    # Some PDFs expose text operators but lack usable glyph mapping in PDFium.
                    from pypdf import PdfReader
                    if fallback is None:
                        fallback = PdfReader(path)
                    text = (fallback.pages[page_index].extract_text() or '').strip()
                # Some scanners add a page number but no searchable body.
                width, height = page.get_size()
                if len(text) < 40 and (not text or any(
                        (box[2]-box[0])*(box[3]-box[1]) > width*height*0.4
                        for obj in page.get_objects(filter=[pdf.raw.FPDF_PAGEOBJ_IMAGE])
                        for box in [obj.get_bounds()])):
                    bitmap = page.render(scale=min(3, 2200/max(width, height)))
                    try:
                        lines, _ = _engine()(bitmap.to_numpy())
                        if lines:
                            text = '\n'.join(line[1] for line in lines) or text
                    finally:
                        bitmap.close()
                if text:
                    result.append(text)
            finally:
                page.close()
    if not result:
        raise ValueError('EMPTY_DOCUMENT')
    return '\n'.join(result)
