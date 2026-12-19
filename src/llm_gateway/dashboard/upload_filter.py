"""One-shot remote attachment filter. Input and output use pipes, never file paths."""
import io
import os
import sys
import unicodedata
import zipfile

IMAGE_FORMATS = {".png": "PNG", ".jpg": "JPEG", ".jpeg": "JPEG", ".webp": "WEBP"}
MAX_UPLOAD_BYTES = 8 * 1024 * 1024
MAX_TEXT = 1024 * 1024


class TooLarge(ValueError):
    pass


class NoText(ValueError):
    pass


def clean_text(text: str) -> bytes:
    if len(text) > MAX_TEXT:
        raise TooLarge()
    if "\x00" in text:
        raise ValueError("Binary data")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    cleaned = "".join(c for c in text if c in "\n\t" or unicodedata.category(c) not in {"Cc", "Cf"})
    if not cleaned.strip():
        raise NoText()
    result = cleaned.encode("utf-8")
    if len(result) > MAX_TEXT:
        raise TooLarge()
    return result


def clean_image(data: bytes, suffix: str, *, preview: bool = False) -> bytes:
    """Decode one bounded raster and discard metadata and trailing content."""
    from PIL import Image, ImageOps

    fmt = IMAGE_FORMATS[suffix]
    if len(data) > MAX_UPLOAD_BYTES:
        raise TooLarge()
    output = io.BytesIO()
    try:
        with Image.open(io.BytesIO(data), formats=[fmt]) as image:
            if image.width * image.height > 25_000_000 or getattr(image, "is_animated", False):
                raise TooLarge()
            clean = ImageOps.exif_transpose(image).convert(
                "RGBA" if fmt != "JPEG" and ("A" in image.getbands() or "transparency" in image.info) else "RGB")
            clean.info.clear()
            if preview:
                clean.thumbnail((440, 360), Image.Resampling.LANCZOS)
                clean.save(output, format="WEBP", quality=80)
            else:
                clean.save(output, format=fmt, quality=95)
    except TooLarge:
        raise
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid image") from exc
    if output.tell() > MAX_UPLOAD_BYTES:
        raise TooLarge()
    return output.getvalue()


def docx_text(data: bytes) -> str:
    from defusedxml.ElementTree import fromstring

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        entries = archive.infolist()
        if len(entries) > 1024 or sum(i.file_size for i in entries) > 64 * 1024 * 1024:
            raise TooLarge()
        names = {i.filename.casefold() for i in entries}
        if (len(names) != len(entries) or any(i.flag_bits & 1 for i in entries)
                or any(name.endswith("vbaproject.bin") for name in names)):
            raise ValueError("Unsupported Word archive")

        def xml(part):
            # Do not unpack media, embedded files or follow relationships.
            with archive.open(part) as source:
                payload = source.read(8 * 1024 * 1024 + 1)
            if len(payload) > 8 * 1024 * 1024:
                raise TooLarge()
            return fromstring(payload, forbid_dtd=True)

        types = xml("[Content_Types].xml")
        main_type = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
        if not any(entry.get("PartName") == "/word/document.xml" and
                   entry.get("ContentType") == main_type for entry in types):
            raise ValueError("Not a standard DOCX")
        document = xml("word/document.xml")
    w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    if document.tag != w + "document":
        raise ValueError("Invalid Word document")
    parts = []
    for node in document.iter():
        if node.tag == w + "t":
            parts.append(node.text or "")
        elif node.tag in (w + "br", w + "p"):
            parts.append("\n")
        elif node.tag == w + "tab":
            parts.append("\t")
    return "".join(parts).strip()


def pdf_text(data: bytes) -> str:
    import pypdfium2 as pdf

    if not data.startswith(b"%PDF-"):
        raise ValueError("Invalid PDF")
    parts = []
    remaining = MAX_TEXT
    with pdf.PdfDocument(data) as document:
        if len(document) > 100:
            raise TooLarge()
        for page in document:
            try:
                text = page.get_textpage()
                remaining -= text.count_chars()
                if remaining < 0:
                    raise TooLarge()
                parts.append(text.get_text_bounded())
            finally:
                page.close()
    return "\n".join(parts)


def limit_memory():
    limit = 512 * 1024 * 1024
    if os.name == "nt":
        import win32api
        import win32job

        job = win32job.CreateJobObject(None, "GatewayFilter-" + os.urandom(16).hex())
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, kind)
        info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_PROCESS_MEMORY
        info["ProcessMemoryLimit"] = limit
        win32job.SetInformationJobObject(job, kind, info)
        win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
        return job
    import resource
    resource.setrlimit(resource.RLIMIT_AS, (limit, limit))


if __name__ == "__main__":
    job_handle = limit_memory()
    suffix = sys.argv[1]
    data = sys.stdin.buffer.read(MAX_UPLOAD_BYTES + 1)
    try:
        if suffix in IMAGE_FORMATS:
            result = clean_image(data, suffix, preview="--preview" in sys.argv[2:])
        else:
            result = clean_text({".docx": docx_text, ".pdf": pdf_text}[suffix](data))
    except NoText:
        sys.exit(2)
    except TooLarge:
        sys.exit(3)
    sys.stdout.buffer.write(result)
