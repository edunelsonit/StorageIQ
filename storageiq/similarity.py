import hashlib
import re
import unicodedata
import warnings
import zipfile
from pathlib import Path
from xml.etree import ElementTree

from PIL import Image, ImageOps


IMAGE_EXTENSIONS = {
    ".bmp", ".gif", ".jpeg", ".jpg", ".png", ".tif", ".tiff", ".webp",
}
DOCUMENT_EXTENSIONS = {
    ".cfg", ".csv", ".docx", ".htm", ".html", ".ini", ".json", ".log",
    ".md", ".odt", ".pdf", ".rst", ".rtf", ".text", ".tsv", ".txt",
    ".xml", ".yaml", ".yml",
}
AUDIO_EXTENSIONS = {
    ".aac", ".aiff", ".aif", ".flac", ".m4a", ".mp3", ".oga", ".ogg",
    ".opus", ".wav", ".wma",
}
VIDEO_EXTENSIONS = {
    ".3gp", ".avi", ".m4v", ".mkv", ".mov", ".mp4", ".mpeg", ".mpg",
    ".webm", ".wmv",
}
IMAGE_DISTANCE = 8
DOCUMENT_DISTANCE = 8
_MAX_DOCUMENT_BYTES = 8 * 1024 * 1024


def media_type_for_extension(extension):
    extension = extension.lower()
    if extension in AUDIO_EXTENSIONS:
        return "audio"
    if extension in VIDEO_EXTENSIONS:
        return "video"
    return None


def _image_hash(path):
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as source:
            image = ImageOps.exif_transpose(source).convert("L").resize((9, 8))
    pixels = image.tobytes()
    value = 0
    for row in range(8):
        offset = row * 9
        for column in range(8):
            value = (value << 1) | (pixels[offset + column] > pixels[offset + column + 1])
    return f"{value:016x}"


def _document_text(path):
    extension = path.suffix.lower()
    if extension == ".pdf":
        from pypdf import PdfReader, errors

        try:
            reader = PdfReader(str(path), strict=False)
            pages = []
            total = 0
            for page in reader.pages[:50]:
                text = page.extract_text() or ""
                remaining = _MAX_DOCUMENT_BYTES - total
                pages.append(text[:remaining])
                total += min(len(text), remaining)
                if total >= _MAX_DOCUMENT_BYTES:
                    break
            return "\n".join(pages)
        except errors.PdfReadError:
            return ""
    if extension in {".docx", ".odt"}:
        document_xml = "word/document.xml" if extension == ".docx" else "content.xml"
        with zipfile.ZipFile(path) as archive:
            info = archive.getinfo(document_xml)
            if info.file_size > _MAX_DOCUMENT_BYTES:
                return ""
            root = ElementTree.fromstring(archive.read(document_xml))
        return " ".join(text for text in root.itertext() if text.strip())

    with path.open("rb") as source:
        raw = source.read(_MAX_DOCUMENT_BYTES)
    text = raw.decode("utf-8-sig", errors="replace")
    if extension == ".rtf":
        text = re.sub(r"\\'[0-9a-fA-F]{2}|\\[a-zA-Z]+-?\d* ?", " ", text)
        text = re.sub(r"[{}]", " ", text)
    elif extension in {".html", ".htm"}:
        text = re.sub(r"<[^>]*>", " ", text)
    return text


def _document_hash(text):
    normalized = unicodedata.normalize("NFKC", text).casefold()
    words = re.findall(r"\w+", normalized)
    if len(words) < 20:
        return None
    weights = [0] * 64
    shingles = (
        (" ".join(words[index:index + 3]) for index in range(len(words) - 2))
        if len(words) >= 3 else iter(words)
    )
    for shingle in shingles:
        value = int.from_bytes(
            hashlib.blake2b(shingle.encode("utf-8"), digest_size=8).digest(),
            "big",
        )
        for bit in range(64):
            weights[bit] += 1 if value & (1 << bit) else -1
    fingerprint = sum(1 << bit for bit, weight in enumerate(weights) if weight >= 0)
    return f"{fingerprint:016x}"


def fingerprint_file(path):
    """Return perceptual fingerprints and media type without retaining file contents."""
    path = Path(path)
    extension = path.suffix.lower()
    if extension in IMAGE_EXTENSIONS:
        return {"image_hash": _image_hash(path), "document_hash": None, "media_type": None}
    if extension in DOCUMENT_EXTENSIONS:
        return {
            "image_hash": None,
            "document_hash": _document_hash(_document_text(path)),
            "media_type": None,
        }
    return {
        "image_hash": None,
        "document_hash": None,
        "media_type": media_type_for_extension(extension),
    }


def hamming_distance(left, right):
    return (int(left, 16) ^ int(right, 16)).bit_count()


class _BKNode:
    def __init__(self, value, index):
        self.value = value
        self.indices = [index]
        self.children = {}


class _BKTree:
    def __init__(self):
        self.root = None

    def add(self, value, index):
        if self.root is None:
            self.root = _BKNode(value, index)
            return
        node = self.root
        while True:
            distance = hamming_distance(value, node.value)
            if distance == 0:
                node.indices.append(index)
                return
            child = node.children.get(distance)
            if child is None:
                node.children[distance] = _BKNode(value, index)
                return
            node = child

    def search(self, value, max_distance):
        matches = []
        pending = [self.root] if self.root else []
        while pending:
            node = pending.pop()
            distance = hamming_distance(value, node.value)
            if distance <= max_distance:
                matches.extend((index, distance) for index in node.indices)
            lower = distance - max_distance
            upper = distance + max_distance
            pending.extend(
                child for edge, child in node.children.items()
                if lower <= edge <= upper
            )
        return matches


def group_similar(records, fingerprint_key, max_distance):
    """Group records whose 64-bit fingerprints are within the Hamming threshold."""
    records = [dict(record) for record in records]
    tree = _BKTree()
    parents = list(range(len(records)))
    nearest = [max_distance + 1] * len(records)

    def find(index):
        while parents[index] != index:
            parents[index] = parents[parents[index]]
            index = parents[index]
        return index

    for index, record in enumerate(records):
        fingerprint = record[fingerprint_key]
        for other, distance in tree.search(fingerprint, max_distance):
            left, right = find(index), find(other)
            if left != right:
                parents[left] = right
            nearest[index] = min(nearest[index], distance)
            nearest[other] = min(nearest[other], distance)
        tree.add(fingerprint, index)

    components = {}
    for index in range(len(records)):
        components.setdefault(find(index), []).append(index)

    groups = []
    for indices in components.values():
        if len(indices) < 2:
            continue
        group = []
        for index in indices:
            records[index]["hamming_distance"] = (
                0 if nearest[index] > max_distance else nearest[index]
            )
            group.append(records[index])
        groups.append(sorted(group, key=lambda record: record["path"]))
    return sorted(groups, key=lambda group: group[0]["path"])
