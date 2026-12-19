"""One document per subprocess. Native PDF/OCR crashes cannot terminate the API."""
import json
import sys

import pypdfium2 as pdfium


def pages(data):
    ocr = None
    budget = 9_000_000
    with pdfium.PdfDocument(data) as doc:
        if not 0 < len(doc) <= 500:
            raise ValueError
        for i in range(len(doc)):
            page = doc[i]
            try:
                textpage = page.get_textpage()
                if textpage.count_chars() > 100000:
                    raise ValueError
                text = textpage.get_text_bounded().strip()
                textpage.close()
                images = page.get_objects(filter=[pdfium.raw.FPDF_PAGEOBJ_IMAGE])
                scanned = not text or any(
                    (right-left)*(top-bottom) > page.get_width()*page.get_height()*0.45
                    for left, bottom, right, top in (obj.get_bounds() for obj in images)
                )
                if scanned:
                    if ocr is None:
                        from rapidocr import RapidOCR
                        ocr = RapidOCR()
                    width, height = page.get_size()
                    if not (1 <= width <= 50000 and 1 <= height <= 50000):
                        raise ValueError
                    bitmap = page.render(scale=min(3, 2048 / max(width, height)))
                    result = ocr(bitmap.to_numpy())
                    text = "\n".join(result.txts or ()) or text
                    bitmap.close()
                budget -= len(text)
                if budget < 0:
                    raise ValueError
                yield text, scanned
            finally:
                page.close()


if __name__ == "__main__":
    import contextlib
    import io
    with contextlib.redirect_stdout(io.StringIO()):
        result = list(pages(sys.stdin.buffer.read()))
    sys.stdout.buffer.write(json.dumps(result, ensure_ascii=False).encode("utf8"))
