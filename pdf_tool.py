import argparse
from pathlib import Path
import sys
import fitz  # PyMuPDF

# Formats handled natively by MuPDF's C engine (fast, zero extra dependencies)
NATIVE_FORMATS = {"png", "jpg", "jpeg", "ppm", "tga", "psd"}

# Formats routed through PyMuPDF's Pillow bridge (requires `pip install pillow`)
PILLOW_FORMATS = {"webp", "tif", "tiff"}

SUPPORTED_FORMATS = NATIVE_FORMATS | PILLOW_FORMATS


def parse_page_selection(page_str: str, max_pages: int) -> list[int]:
    """Parses a human-readable page string (e.g., '1,3,5-8') into a sorted

    list of unique 0-based page indices for PyMuPDF.
    """
    if page_str.lower() == "all":
        return list(range(max_pages))

    selected_pages = set()
    for part in page_str.split(","):
        part = part.strip()
        if not part:
            continue

        if "-" in part:
            try:
                start_str, end_str = part.split("-", 1)
                start, end = int(start_str), int(end_str)
            except ValueError:
                raise ValueError(f"Invalid page range format: '{part}'")

            if start < 1 or end > max_pages or start > end:
                raise ValueError(
                    f"Page range '{part}' is out of bounds (Document has"
                    f" {max_pages} pages)."
                )
            selected_pages.update(range(start - 1, end))
        else:
            try:
                page_num = int(part)
            except ValueError:
                raise ValueError(f"Invalid page number: '{part}'")

            if page_num < 1 or page_num > max_pages:
                raise ValueError(
                    f"Page {page_num} is out of bounds (Document has"
                    f" {max_pages} pages)."
                )
            selected_pages.add(page_num - 1)

    return sorted(selected_pages)


def check_pillow_available() -> bool:
    """Checks whether Pillow is installed without crashing if it is missing."""
    try:
        import PIL  # noqa: F401

        return True
    except ImportError:
        return False


def render_pages_to_images(
    pdf_path: Path,
    output_dir: Path,
    pages_arg: str,
    img_format: str,
    dpi: int,
    quality: int,
) -> None:
    """Extracts specified pages from a PDF and saves them as raster images."""
    if not pdf_path.is_file():
        print(f"Error: Input file '{pdf_path}' not found.", file=sys.stderr)
        sys.exit(1)

    if dpi <= 0:
        print("Error: DPI must be a positive integer.", file=sys.stderr)
        sys.exit(1)

    if not (1 <= quality <= 100):
        print("Error: Quality must be between 1 and 100.", file=sys.stderr)
        sys.exit(1)

    # Fail fast if a Pillow-backed format is requested without Pillow installed
    requires_pillow = img_format in PILLOW_FORMATS
    if requires_pillow and not check_pillow_available():
        print(
            f"Error: Format '{img_format}' requires Pillow. "
            "Install it via: pip install pillow",
            file=sys.stderr,
        )
        sys.exit(1)

    output_dir.mkdir(parents=True, exist_ok=True)

    # JPEG does not support an alpha (transparency) channel
    use_alpha = img_format not in {"jpg", "jpeg"}

    with fitz.open(pdf_path) as doc:
        total_pages = len(doc)

        try:
            page_indices = parse_page_selection(pages_arg, total_pages)
        except ValueError as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

        if not page_indices:
            print("Warning: No valid pages selected.", file=sys.stderr)
            return

        pad_width = len(str(total_pages))
        base_name = pdf_path.stem

        print(
            f"Extracting {len(page_indices)} page(s) from '{pdf_path.name}' at"
            f" {dpi} DPI..."
        )

        for idx in page_indices:
            page = doc.load_page(idx)

            # Check MuPDF's 65,536-pixel hard dimension cap before allocating memory
            scale = dpi / 72.0
            est_w = int(page.rect.width * scale)
            est_h = int(page.rect.height * scale)
            if max(est_w, est_h) > 65536:
                max_safe_dpi = int(
                    65536 / (max(page.rect.width, page.rect.height) / 72.0)
                )
                print(
                    f"Error: Page {idx + 1} at {dpi} DPI would be"
                    f" {est_w}x{est_h}px, exceeding MuPDF's 65,536px limit (Max"
                    f" DPI for this page: {max_safe_dpi}).",
                    file=sys.stderr,
                )
                sys.exit(1)

            # Using `dpi=dpi` scales the page AND embeds DPI metadata into the Pixmap
            pix = page.get_pixmap(dpi=dpi, alpha=use_alpha)

            page_label = str(idx + 1).zfill(pad_width)
            out_filename = f"{base_name}_page_{page_label}.{img_format}"
            out_path = output_dir / out_filename

            # Route saving based on format capabilities
            if img_format in {"jpg", "jpeg"}:
                # PyMuPDF natively supports `jpg_quality` (1-100; >98 yields minimal gain)
                pix.save(str(out_path), jpg_quality=quality)
            elif img_format == "webp":
                # Bridge to Pillow; `method=4` balances compression speed and file size
                pix.pil_save(str(out_path), format="WEBP", quality=quality)
            elif img_format in {"tif", "tiff"}:
                # LZW provides fast, lossless compression standard for archival TIFFs
                pix.pil_save(str(out_path), format="TIFF", compression="tiff_lzw")
            else:
                # Native lossless formats (PNG, PPM, TGA, PSD)
                pix.save(str(out_path))

            # Explicitly dereference pixmap to free C-level memory immediately
            pix = None

    print(f"Done! Saved images to '{output_dir.resolve()}'.")


def build_cli() -> argparse.ArgumentParser:
    """Configures the command-line argument parser and subcommands."""
    parser = argparse.ArgumentParser(
        prog="pdf_tool",
        description="A fast, modular CLI utility for manipulating PDF files.",
    )

    subparsers = parser.add_subparsers(
        dest="command", required=True, help="Available PDF operations"
    )

    # --- Subcommand: to-image ---
    img_parser = subparsers.add_parser(
        "to-image", help="Extract PDF pages and convert them to image files."
    )
    img_parser.add_argument(
        "input", type=Path, help="Path to the source PDF file."
    )
    img_parser.add_argument(
        "-p",
        "--pages",
        type=str,
        default="all",
        help=(
            "Pages to extract: 'all', single ('3'), comma-separated ('1,4'), "
            "or ranges ('2-5'). Default: 'all'."
        ),
    )
    img_parser.add_argument(
        "-f",
        "--format",
        type=str.lower,
        default="png",
        choices=sorted(SUPPORTED_FORMATS),
        help="Output image format. Default: 'png'.",
    )
    img_parser.add_argument(
        "-r",
        "--dpi",
        type=int,
        default=150,
        help=(
            "Resolution in Dots Per Inch (72=screen, 150=standard, 300=print)."
            " Default: 150."
        ),
    )
    img_parser.add_argument(
        "-q",
        "--quality",
        type=int,
        default=90,
        help=(
            "Compression quality (1-100) for lossy formats (jpg, jpeg, webp). "
            "Ignored for lossless formats. Default: 90."
        ),
    )
    img_parser.add_argument(
        "-o",
        "--output-dir",
        type=Path,
        default=Path("./output_images"),
        help="Directory to save extracted images. Default: './output_images'.",
    )

    return parser


def main() -> None:
    parser = build_cli()
    args = parser.parse_args()

    if args.command == "to-image":
        render_pages_to_images(
            pdf_path=args.input,
            output_dir=args.output_dir,
            pages_arg=args.pages,
            img_format=args.format,
            dpi=args.dpi,
            quality=args.quality,
        )


if __name__ == "__main__":
    main()