"""Reads ONE untrusted file and returns its text. Runs as: python -I -X utf8 worker.py (JSON request on stdin).

Parsers for PDF/Office/image files handle untrusted input, so this runs in its own process (never inside the API
server), with a time limit set by the caller and a CPython audit hook that refuses network access, starting
processes and every write or delete. Zip containers are checked for decompression bombs before any library opens them.
"""
import base64
import csv
import io
import json
import os
import sys
import zipfile

MARK = "@@FORGE_EXTRACT@@"
DENY_PREFIX = ("socket.", "subprocess.", "multiprocessing.", "winreg.", "_winapi.", "pty.")
DENY_EXACT = {"os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.startfile", "os.kill",
              "os.remove", "os.rename", "os.replace", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.chown",
              "os.symlink", "os.link", "shutil.rmtree", "shutil.copyfile", "shutil.move", "webbrowser.open"}
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def install_guard():
    def hook(event, args):
        if event in DENY_EXACT or event.startswith(DENY_PREFIX):
            raise PermissionError(f"blocked by the ForgeAI sandbox: {event}")
        if event == "open":
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else None
            if (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & WRITE_FLAGS):
                raise PermissionError("blocked by the ForgeAI sandbox: writing files")
    sys.addaudithook(hook)


def fail(msg):
    return {"ok": False, "error": msg}


def check_zip(path, lim):
    """Refuse decompression bombs before python-docx/openpyxl open the archive."""
    with zipfile.ZipFile(path) as z:
        infos = z.infolist()
        total = sum(i.file_size for i in infos)
        packed = sum(i.compress_size for i in infos) or 1
        if len(infos) > 10000:
            return "The file contains too many parts"
        if total > lim["max_unpacked"] or (total > 10_000_000 and total / packed > 100):
            return "The file expands to an unreasonable size (possible decompression bomb)"
    return None


def clip(text, lim):
    if len(text) > lim["max_chars"]:
        return text[: lim["max_chars"]], True
    return text, False


def cell(v):
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()
    s = str(v).replace("\r", " ").replace("\n", " ")
    return s if len(s) <= 120 else s[:117] + "..."


def guess_type(values):
    vals = [v for v in values if v != ""]
    if not vals:
        return "empty"
    def is_int(s):
        try:
            int(s.replace(",", ""))
            return True
        except ValueError:
            return False
    def is_num(s):
        try:
            float(s.replace(",", ""))
            return True
        except ValueError:
            return False
    if all(is_int(v) for v in vals):
        return "integer"
    if all(is_num(v) for v in vals):
        return "number"
    return "text"


def describe_table(title, header, rows, total_rows, lim, show=25):
    """Readable summary of a table: size, column types, numeric ranges and the first rows."""
    ncols = max([len(header)] + [len(r) for r in rows[:200]] or [0])
    header = (header + [""] * ncols)[:ncols]
    header = [h if h else f"column{i + 1}" for i, h in enumerate(header)]
    cols = [[(r[i] if i < len(r) else "") for r in rows] for i in range(ncols)]
    out = [f"{title}: {total_rows} rows x {ncols} columns"]
    infos, stats = [], []
    for name, vals in zip(header, cols):
        t = guess_type(vals)
        empty = sum(1 for v in vals if v == "")
        infos.append(f"{name} ({t}{f', {empty} empty' if empty else ''})")
        if t in ("integer", "number"):
            nums = [float(v.replace(",", "")) for v in vals if v != ""]
            stats.append(f"{name}: min {min(nums):g}, max {max(nums):g}, mean {sum(nums) / len(nums):.4g} (first {len(nums)} rows)")
    out.append("Columns: " + "; ".join(infos[:60]))
    if stats:
        out.append("Numeric columns: " + "; ".join(stats[:20]))
    out.append(f"First {min(show, len(rows))} rows:")
    out.append(" | ".join(header[:40]))
    for r in rows[:show]:
        out.append(" | ".join((r + [""] * ncols)[:ncols][:40]))   # exactly one cell per column
    return "\n".join(out)


def h_text(path, lim, req):
    with open(path, "rb") as f:
        data = f.read(lim["max_bytes"] + 1)
    if b"\x00" in data[:8192]:
        return fail("This looks like a binary file, not text")
    cut = len(data) > lim["max_bytes"]
    text = data[: lim["max_bytes"]].decode("utf-8", errors="replace")
    text, clipped = clip(text, lim)
    lines = text.count("\n") + 1
    return {"ok": True, "text": text, "truncated": cut or clipped, "meta": {"lines": lines}, "summary": f"Text, {lines}{'+' if cut or clipped else ''} lines"}


def h_json(path, lim, req):
    with open(path, "rb") as f:
        data = f.read(lim["max_bytes"] + 1)
    cut = len(data) > lim["max_bytes"]
    raw = data[: lim["max_bytes"]].decode("utf-8", errors="replace")
    try:
        obj = json.loads(raw)
    except ValueError as e:
        text, clipped = clip(raw, lim)
        return {"ok": True, "text": text, "truncated": cut or clipped, "meta": {"valid": False}, "summary": f"JSON with a syntax problem ({str(e)[:60]})"}
    shape = f"object with {len(obj)} keys" if isinstance(obj, dict) else f"list of {len(obj)} items" if isinstance(obj, list) else type(obj).__name__
    text, clipped = clip(json.dumps(obj, indent=2, ensure_ascii=False), lim)
    return {"ok": True, "text": text, "truncated": clipped, "meta": {"valid": True}, "summary": f"JSON, {shape}"}


def h_csv(path, lim, req):
    csv.field_size_limit(1_000_000)
    with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
        sample = f.read(8192)
        f.seek(0)
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel_tab if path.lower().endswith(".tsv") else csv.excel
        rows, total, header = [], 0, None
        for rec in csv.reader(f, dialect):
            if header is None:
                header = [cell(c) for c in rec]
                continue
            total += 1
            if len(rows) < lim["max_rows_sample"]:
                rows.append([cell(c) for c in rec])
            if total >= 200_000:
                break
    if header is None:
        return fail("The file is empty")
    capped = total >= 200_000
    text, clipped = clip(describe_table("Table", header, rows, f"{total}{'+' if capped else ''}", lim), lim)
    return {"ok": True, "text": text, "truncated": clipped or capped or total > len(rows), "meta": {"rows": total, "columns": len(header)}, "summary": f"CSV, {total}{'+' if capped else ''} rows x {len(header)} columns"}


def h_xlsx(path, lim, req):
    bad = check_zip(path, lim)
    if bad:
        return fail(bad)
    from openpyxl import load_workbook
    wb = load_workbook(path, read_only=True, data_only=True)
    parts, total_rows, sheets = [], 0, wb.sheetnames
    for name in sheets[: lim["max_sheets"]]:
        ws = wb[name]
        rows, count, header = [], 0, None
        for rec in ws.iter_rows(values_only=True):
            vals = [cell(c) for c in rec]
            if not any(vals):
                continue
            if header is None:
                header = vals
                continue
            count += 1
            if len(rows) < lim["max_rows_sample"]:
                rows.append(vals)
            if count >= 50_000:
                break
        total_rows += count
        parts.append(describe_table(f"Sheet '{name}'", header or [], rows, f"{count}{'+' if count >= 50_000 else ''}", lim, show=20) if header else f"Sheet '{name}': empty")
    wb.close()
    text, clipped = clip("\n\n".join(parts), lim)
    extra = f" (first {lim['max_sheets']} shown)" if len(sheets) > lim["max_sheets"] else ""
    return {"ok": True, "text": text, "truncated": clipped, "meta": {"sheets": len(sheets), "rows": total_rows}, "summary": f"Spreadsheet, {len(sheets)} sheet(s){extra}, {total_rows} data rows"}


def h_pdf(path, lim, req):
    from pypdf import PdfReader
    reader = PdfReader(path, strict=False)
    if reader.is_encrypted:
        try:
            if not reader.decrypt(""):
                return fail("The PDF is password-protected")
        except Exception:  # noqa: BLE001
            return fail("The PDF is password-protected")
    pages = len(reader.pages)
    out, used, got_text = [], 0, False
    for i in range(min(pages, lim["max_pages"])):
        t = (reader.pages[i].extract_text() or "").strip()
        if t:
            got_text = True
        chunk = f"[Page {i + 1}]\n{t}"
        out.append(chunk)
        used += len(chunk)
        if used > lim["max_chars"]:
            break
    text, clipped = clip("\n\n".join(out), lim)
    if not got_text:
        return fail("This PDF has no selectable text (it may be a scan). Reading scanned pages needs OCR, which is not available.")
    return {"ok": True, "text": text, "truncated": clipped or pages > lim["max_pages"], "meta": {"pages": pages}, "summary": f"PDF, {pages} page(s)"}


def h_docx(path, lim, req):
    bad = check_zip(path, lim)
    if bad:
        return fail(bad)
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(path)
    out, paras, tables = [], 0, 0
    for child in doc.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, doc)
            t = p.text.strip()
            if not t:
                continue
            paras += 1
            style = (p.style.name if p.style is not None else "") or ""
            if style.startswith("Heading"):
                level = "".join(c for c in style if c.isdigit()) or "1"
                t = "#" * min(int(level), 4) + " " + t
            out.append(t)
        elif tag == "tbl":
            tables += 1
            for row in Table(child, doc).rows:
                out.append(" | ".join(cell(c.text) for c in row.cells))
        if sum(len(x) for x in out) > lim["max_chars"] * 2:
            break
    text, clipped = clip("\n".join(out), lim)
    return {"ok": True, "text": text, "truncated": clipped, "meta": {"paragraphs": paras, "tables": tables}, "summary": f"Word document, {paras} paragraphs, {tables} table(s)"}


def h_image(path, lim, req):
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = 50_000_000
    with Image.open(path) as im:
        im.verify()
    with Image.open(path) as im:
        fmt, size, mode = im.format, im.size, im.mode
        exif = {}
        try:
            names = {271: "camera make", 272: "camera model", 306: "date taken", 305: "software"}   # never GPS
            for k, v in im.getexif().items():
                if k in names:
                    exif[names[k]] = str(v)[:80]
        except Exception:  # noqa: BLE001
            pass
        res = {"ok": True, "truncated": False, "meta": {"format": fmt, "width": size[0], "height": size[1], "mode": mode, **exif},
               "summary": f"Image, {fmt} {size[0]}x{size[1]}",
               "text": f"Image file: {fmt}, {size[0]} x {size[1]} pixels, {mode}." + "".join(f" {k}: {v}." for k, v in exif.items())}
        if req.get("want_image"):
            im.load()
            if im.mode in ("RGBA", "LA", "P"):
                im = im.convert("RGBA")
                bg = Image.new("RGB", im.size, (255, 255, 255))
                bg.paste(im, mask=im.split()[-1])
                im = bg
            else:
                im = im.convert("RGB")
            side, q = 1344, 85
            while True:
                work = im.copy()
                work.thumbnail((side, side))
                buf = io.BytesIO()
                work.save(buf, "JPEG", quality=q)
                if buf.tell() <= 2_500_000 or side <= 320:
                    break
                side, q = int(side * 0.75), max(60, q - 10)
            res["image_b64"] = base64.b64encode(buf.getvalue()).decode("ascii")
    return res


HANDLERS = {"text": h_text, "json": h_json, "csv": h_csv, "xlsx": h_xlsx, "pdf": h_pdf, "docx": h_docx, "image": h_image}


def main():
    req = json.loads(sys.stdin.buffer.read().decode("ascii"))
    install_guard()
    try:
        result = HANDLERS[req["kind"]](req["path"], req["limits"], req)
    except MemoryError:
        result = fail("The file is too large to read safely")
    except ImportError as e:
        result = fail(f"A required library is missing: {e.name}. Run Install ForgeAI.bat again.")
    except Exception as e:  # noqa: BLE001
        result = fail(f"{type(e).__name__}: {e}"[:300])
    sys.__stdout__.write(MARK + json.dumps(result) + "\n")
    sys.__stdout__.flush()


main()
