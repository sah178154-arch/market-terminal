"""Turns pages of a PDF into text with docling, on this computer. Usage: pdf_run.py file.pdf out.json first last models"""
import json
import sys
import time
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions
from docling.document_converter import DocumentConverter, PdfFormatOption

source, out, first, last, models = sys.argv[1], Path(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4]), sys.argv[5]


def convert(ocr: bool):
    options = PdfPipelineOptions(artifacts_path=models, do_ocr=ocr, do_table_structure=True)
    options.enable_remote_services = False
    options.accelerator_options.num_threads = 3  # leave a core free so the live prices keep moving
    converter = DocumentConverter(allowed_formats=[InputFormat.PDF], format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=options)})
    doc = converter.convert(source, page_range=(first, last)).document
    return [{"page": n, "text": doc.export_to_markdown(page_no=n, image_placeholder="")} for n in sorted(doc.pages)], len(doc.tables)


start = time.time()
pages, tables = convert(False)
scanned = sum(len(p["text"].strip()) for p in pages) < 40 * max(1, len(pages))
if scanned:  # almost no text inside: the pages are pictures, so read them with OCR
    pages, tables = convert(True)
out.write_text(json.dumps({"pages": pages, "tables": tables, "scanned": scanned, "seconds": round(time.time() - start)}), encoding="utf-8")
