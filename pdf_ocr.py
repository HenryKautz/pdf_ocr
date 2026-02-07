#!/usr/bin/env python3
"""
PDF OCR Tool
============
Processes PDF files by:
1. Converting pages to images
2. Preprocessing (remove colored backgrounds, enhance contrast)
3. Running OCR via Tesseract
4. Outputting a plain .txt file and a searchable -ocr.pdf

Usage:
    python pdf_ocr.py input.pdf
    python pdf_ocr.py file1.pdf file2.pdf /path/to/folder
    python pdf_ocr.py /path/to/folder --dpi 400 --lang eng+fra
"""

import argparse
import os
import sys
import tempfile
from pathlib import Path

import numpy as np
from pdf2image import convert_from_path
from PIL import Image, ImageEnhance, ImageFilter
import pytesseract
from reportlab.lib.pagesizes import letter
from reportlab.lib.units import inch
from reportlab.pdfgen import canvas as rl_canvas


def preprocess_image(img: Image.Image) -> Image.Image:
    """
    Preprocess a page image to enhance OCR accuracy:
    - Convert to grayscale
    - Remove colored backgrounds by thresholding
    - Increase contrast
    - Sharpen
    - Binarize with adaptive-style approach
    """
    # Convert to grayscale
    gray = img.convert("L")

    # Convert to numpy for processing
    arr = np.array(gray, dtype=np.float32)

    # --- Background removal ---
    # Estimate background: anything brighter than the 85th percentile is likely background
    bg_threshold = np.percentile(arr, 85)
    # Push background pixels to pure white
    arr[arr >= bg_threshold] = 255.0

    # --- Contrast enhancement ---
    # Stretch the remaining (non-white) pixel range for maximum contrast
    non_white = arr[arr < 255]
    if len(non_white) > 0:
        lo, hi = np.percentile(non_white, (2, 98))
        if hi > lo:
            # Contrast stretch non-background pixels
            mask = arr < 255
            stretched = np.clip((arr - lo) * 255.0 / (hi - lo), 0, 255)
            arr[mask] = stretched[mask]

    img_out = Image.fromarray(arr.astype(np.uint8), mode="L")

    # Sharpen
    img_out = img_out.filter(ImageFilter.SHARPEN)

    # Additional PIL contrast boost
    enhancer = ImageEnhance.Contrast(img_out)
    img_out = enhancer.enhance(1.5)

    # Binarize with a moderate threshold to clean up noise
    threshold = 180
    img_out = img_out.point(lambda p: 255 if p > threshold else 0, mode="1")

    # Convert back to L mode for Tesseract compatibility
    img_out = img_out.convert("L")

    return img_out


def create_searchable_pdf(page_images, page_texts, output_path, original_sizes):
    """
    Create a searchable PDF by overlaying invisible OCR text on top of
    the original (preprocessed) page images.
    """
    if not page_images:
        return

    # Use the first page to set initial size
    first_w, first_h = original_sizes[0]

    c = rl_canvas.Canvas(str(output_path), pagesize=(first_w, first_h))

    for i, (img, text, (pw, ph)) in enumerate(
        zip(page_images, page_texts, original_sizes)
    ):
        # Save preprocessed image to a temp file
        with tempfile.NamedTemporaryFile(suffix=".png", delete=False) as tmp:
            img.save(tmp.name, "PNG")
            tmp_path = tmp.name

        try:
            # Set page size for this page
            c.setPageSize((pw, ph))

            # Draw the image filling the page
            c.drawImage(tmp_path, 0, 0, width=pw, height=ph)

            # Overlay invisible text for searchability
            c.setFillAlpha(0)  # Fully transparent
            c.setFont("Helvetica", 1)  # Tiny font — just for text layer

            # Simple placement: put text block near bottom
            # (For precise word positioning, one would use hOCR data;
            #  this provides document-level searchability.)
            lines = text.split("\n")
            y = ph - 10
            for line in lines:
                if line.strip():
                    c.drawString(10, y, line.strip())
                    y -= 2
                    if y < 10:
                        break

            c.showPage()
        finally:
            os.unlink(tmp_path)

    c.save()


def process_pdf(pdf_path: str, output_dir: str, dpi: int = 300, lang: str = "eng"):
    """
    Process a single PDF file:
    1. Convert to images
    2. Preprocess each page
    3. Run OCR
    4. Write .txt and -ocr.pdf outputs
    """
    pdf_path = Path(pdf_path)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)

    stem = pdf_path.stem
    txt_path = output_dir / f"{stem}.txt"
    ocr_pdf_path = output_dir / f"{stem}-ocr.pdf"

    print(f"\n{'='*60}")
    print(f"Processing: {pdf_path}")
    print(f"  DPI: {dpi}, Language: {lang}")
    print(f"  Text output:  {txt_path}")
    print(f"  PDF output:   {ocr_pdf_path}")
    print(f"{'='*60}")

    # Step 1: Convert PDF pages to images
    print("  Converting PDF to images...")
    try:
        raw_images = convert_from_path(str(pdf_path), dpi=dpi)
    except Exception as e:
        print(f"  ERROR converting PDF: {e}")
        print("  Make sure poppler-utils is installed (see README).")
        return False

    print(f"  Found {len(raw_images)} page(s)")

    all_text = []
    processed_images = []
    original_sizes = []

    for page_num, raw_img in enumerate(raw_images, 1):
        print(f"  Page {page_num}/{len(raw_images)}: preprocessing...", end=" ")

        # Store original size in points (72 dpi) for PDF reconstruction
        w_pts = raw_img.width * 72.0 / dpi
        h_pts = raw_img.height * 72.0 / dpi
        original_sizes.append((w_pts, h_pts))

        # Step 2: Preprocess
        processed = preprocess_image(raw_img)
        processed_images.append(processed)

        # Step 3: OCR
        print("OCR...", end=" ")
        try:
            text = pytesseract.image_to_string(processed, lang=lang)
        except Exception as e:
            print(f"ERROR: {e}")
            text = ""

        all_text.append(text)
        word_count = len(text.split())
        print(f"done ({word_count} words)")

    # Step 4a: Write plain text
    full_text = "\n\n".join(all_text)
    txt_path.write_text(full_text, encoding="utf-8")
    print(f"\n  Wrote text file: {txt_path} ({len(full_text)} chars)")

    # Step 4b: Create searchable PDF
    print("  Creating searchable PDF...")
    create_searchable_pdf(processed_images, all_text, ocr_pdf_path, original_sizes)
    print(f"  Wrote searchable PDF: {ocr_pdf_path}")

    return True


def collect_pdfs(paths: list[str]) -> list[str]:
    """Collect all PDF files from given paths (files and/or directories)."""
    pdf_files = []
    for p in paths:
        path = Path(p)
        if path.is_file() and path.suffix.lower() == ".pdf":
            pdf_files.append(str(path))
        elif path.is_dir():
            found = sorted(path.glob("**/*.pdf"))
            if not found:
                print(f"Warning: no PDF files found in {path}")
            pdf_files.extend(str(f) for f in found)
        else:
            print(f"Warning: skipping '{p}' (not a PDF file or directory)")
    return pdf_files


def main():
    parser = argparse.ArgumentParser(
        description="OCR PDF files: preprocess, extract text, and create searchable PDFs.",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python pdf_ocr.py scan.pdf
  python pdf_ocr.py scan1.pdf scan2.pdf -o results/
  python pdf_ocr.py /path/to/folder/ --dpi 400
  python pdf_ocr.py docs/ --lang eng+fra
        """,
    )
    parser.add_argument(
        "inputs",
        nargs="+",
        help="PDF files and/or folders containing PDFs",
    )
    parser.add_argument(
        "-o",
        "--output-dir",
        default=None,
        help="Output directory (default: same directory as each input file)",
    )
    parser.add_argument(
        "--dpi",
        type=int,
        default=300,
        help="Resolution for rendering PDF pages (default: 300)",
    )
    parser.add_argument(
        "--lang",
        default="eng",
        help="Tesseract language(s), e.g. 'eng', 'eng+fra' (default: eng)",
    )

    args = parser.parse_args()

    pdf_files = collect_pdfs(args.inputs)
    if not pdf_files:
        print("No PDF files found. Exiting.")
        sys.exit(1)

    print(f"Found {len(pdf_files)} PDF file(s) to process.")

    success = 0
    fail = 0
    for pdf_file in pdf_files:
        out_dir = args.output_dir if args.output_dir else str(Path(pdf_file).parent)
        if process_pdf(pdf_file, out_dir, dpi=args.dpi, lang=args.lang):
            success += 1
        else:
            fail += 1

    print(f"\nDone. {success} succeeded, {fail} failed out of {len(pdf_files)} file(s).")


if __name__ == "__main__":
    main()
