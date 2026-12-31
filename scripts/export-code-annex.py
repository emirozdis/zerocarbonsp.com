#!/usr/bin/env python3
"""Refresh an EK1 code annex from source while preserving its DOCX package.

Run with the bundled document Python runtime (requires lxml). The reference
document remains unchanged. The JSON manifest records coverage and integrity.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
from zipfile import ZipFile

from lxml import etree


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
NS = {"w": W[1:-1]}
TOKEN = re.compile(
    r"(?P<comment>//[^\n]*|/\*[\s\S]*?\*/)"
    r"|(?P<string>\"(?:\\[\s\S]|[^\"\\])*\"|'(?:\\[\s\S]|[^'\\])*'|`(?:\\[\s\S]|[^`\\])*`)"
    r"|(?P<number>\b(?:0[xX][0-9a-fA-F]+|\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)\b)"
    r"|(?P<identifier>[A-Za-z_$][\w$]*)"
    r"|(?P<plain>[^A-Za-z_$\d\"'`/]+|.)"
)
KEYWORDS = set("const let var function class interface type enum export import from default return if else for while switch case break continue try catch finally throw new async await extends implements readonly public private protected static typeof instanceof as in of void null undefined true false yield delete this super".split())
TYPES = set("string number boolean unknown never any object Record Array Map Set Promise Date Error Math Number String Boolean JSON".split())
PURPLE = set("import from export default return if else for while switch case break continue try catch finally throw await yield".split())
BACKEND = [
    "src/app/api/records/route.ts",
    "src/app/api/users/route.ts",
    "src/app/api/session/route.ts",
    "src/app/api/forest/route.ts",
    "src/server/db.ts",
    "src/server/auth.ts",
    "src/lib/forest/impact.ts",
    "src/lib/forest/model.ts",
    "src/lib/waste-ratio.ts",
    "src/lib/leaderboard.ts",
    "src/lib/types.ts",
    "src/lib/forest/student-label.ts",
    "src/lib/kazan/model.ts",
]
FRONTEND_FIRST = [
    "src/app/page.tsx", "src/app/layout.tsx",
    "src/app/my-plant/page.tsx", "src/app/forest/page.tsx",
    "src/app/paylasim-kazani/page.tsx", "src/app/leaderboard/page.tsx",
    "src/app/progress/page.tsx", "src/app/school/page.tsx",
    "src/app/about/page.tsx", "src/components/navigation.tsx",
]
LABELS = {
    "src/app/api/records/route.ts": "RECORDS API (Kayıtların oluşturulması ve istendiğinde erişilmesi için)",
    "src/app/api/users/route.ts": "USERS API (Yeni kullanıcı kaydı ve kullanıcılara erişim)",
    "src/app/api/session/route.ts": "SESSION API (Kartla giriş ve oturum yönetimi)",
    "src/app/api/forest/route.ts": "FOREST API (Kişisel ağaç ve okul ormanı verileri)",
}


def text_of(element):
    return "".join(element.itertext()) if element.tag == W + "t" else "".join(element.xpath(".//w:t/text()", namespaces=NS))


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def clone_paragraph_style(template):
    paragraph = etree.Element(W + "p")
    props = template.find(W + "pPr")
    if props is not None:
        paragraph.append(deepcopy(props))
    return paragraph


def set_property(parent, name, **attributes):
    node = parent.find(W + name)
    if node is None:
        node = etree.SubElement(parent, W + name)
    for key, value in attributes.items():
        node.set(W + key, str(value))
    return node


class AnnexWriter:
    def __init__(self, body, heading_template, code_template):
        self.body = body
        self.heading_template = heading_template
        self.code_template = code_template
        self.code_run = deepcopy(code_template.find(W + "r/" + W + "rPr"))
        self.heading_run = deepcopy(heading_template.find(W + "r/" + W + "rPr"))

    def heading(self, title):
        paragraph = clone_paragraph_style(self.heading_template)
        props = paragraph.find(W + "pPr")
        if props is None:
            props = etree.SubElement(paragraph, W + "pPr")
        set_property(props, "keepNext")
        run = etree.SubElement(paragraph, W + "r")
        run.append(deepcopy(self.heading_run))
        etree.SubElement(run, W + "t").text = title
        self.body.append(paragraph)

    def note(self, text):
        paragraph = clone_paragraph_style(self.heading_template)
        run = etree.SubElement(paragraph, W + "r")
        props = deepcopy(self.heading_run)
        for tag in ("b", "bCs"):
            for child in props.findall(W + tag):
                props.remove(child)
        set_property(props, "color", val="000000")
        run.append(props)
        etree.SubElement(run, W + "t").text = text
        self.body.append(paragraph)

    def blank(self):
        self.body.append(etree.Element(W + "p"))

    def code_paragraph(self):
        paragraph = clone_paragraph_style(self.code_template)
        props = paragraph.find(W + "pPr")
        # Explicitly retain source rhythm without inherited paragraph gaps.
        set_property(props, "spacing", before="0", after="0", line="360", lineRule="auto")
        set_property(props, "widowControl", val="0")
        run_props = props.find(W + "rPr")
        if run_props is not None:
            set_property(run_props, "color", val="CCCCCC")
        self.body.append(paragraph)
        return paragraph

    def colored_run(self, paragraph, text, color):
        if not text:
            return
        run = etree.SubElement(paragraph, W + "r")
        props = deepcopy(self.code_run)
        set_property(props, "color", val=color)
        run.append(props)
        # Text and tabs are kept exactly; wrapping is performed by Word.
        for index, part in enumerate(text.split("\t")):
            if index:
                etree.SubElement(run, W + "tab")
            if part:
                node = etree.SubElement(run, W + "t")
                node.set(XML_SPACE, "preserve")
                node.text = part

    def listing(self, relative_path, source):
        self.heading(LABELS.get(relative_path, relative_path))
        if relative_path in LABELS:
            self.heading(relative_path)
        # Exclude only the file's terminating newline, not blank source lines.
        code = source[:-1] if source.endswith("\n") else source
        first = len(self.body)
        paragraph = self.code_paragraph()
        for match in TOKEN.finditer(code):
            value, kind = match.group(), match.lastgroup
            color = "CCCCCC"
            if kind == "comment":
                color = "6A9955"
            elif kind == "string":
                color = "CE9178"
            elif kind == "number":
                color = "B5CEA8"
            elif kind == "identifier":
                if value in PURPLE:
                    color = "C586C0"
                elif value in KEYWORDS:
                    color = "569CD6"
                elif value in TYPES or value[0].isupper():
                    color = "4EC9B0"
                elif code[match.end():].lstrip().startswith("("):
                    color = "DCDCAA"
                else:
                    color = "9CDCFE"
            for index, part in enumerate(value.split("\n")):
                if index:
                    paragraph = self.code_paragraph()
                self.colored_run(paragraph, part, color)
        last = len(self.body)
        expected = code.split("\n")
        actual = []
        for p in list(self.body)[first:last]:
            chunks = []
            for node in p.iter():
                if node.tag == W + "t":
                    chunks.append(node.text or "")
                elif node.tag == W + "tab":
                    chunks.append("\t")
            actual.append("".join(chunks))
        if actual != expected:
            raise ValueError(f"Source round-trip failed: {relative_path}")
        self.blank()
        return {"path": relative_path, "sha256": sha256(source.encode()), "lines": len(expected), "first_body_index": first, "end_body_index": last}


def export(reference, source_root, output, manifest_path):
    original_bytes = reference.read_bytes()
    with ZipFile(reference) as archive:
        document = etree.fromstring(archive.read("word/document.xml"))
        body = document.find(W + "body")
        original = list(body)
        paragraphs = [element for element in original if element.tag == W + "p"]
        heading = next(p for p in paragraphs if text_of(p).startswith("RECORDS API"))
        code = next(p for p in paragraphs if text_of(p) == "// src/app/api/records/route.ts")
        frontend = next(p for p in paragraphs if text_of(p).startswith("EK.1.2."))
        arduino = next(p for p in paragraphs if text_of(p).startswith("EK.1.3."))
        hardware_start = original.index(arduino)
        hardware = original[hardware_start:]
        source_files = sorted(p.relative_to(source_root).as_posix() for p in (source_root / "src").rglob("*") if p.is_file())
        allowed = {".ts", ".tsx", ".css", ".js", ".jsx", ".json"}
        unsupported = [path for path in source_files if Path(path).suffix not in allowed]
        if unsupported:
            raise ValueError(f"Source files need an explicit rendering rule: {unsupported}")
        missing = [path for path in BACKEND + FRONTEND_FIRST if path not in source_files]
        if missing:
            raise ValueError(f"Expected source modules are missing: {missing}")
        ordered = BACKEND + FRONTEND_FIRST + [p for p in source_files if p not in BACKEND + FRONTEND_FIRST]
        if len(ordered) != len(set(ordered)) or set(ordered) != set(source_files):
            raise ValueError("Source coverage must be complete and unique")
        for child in list(body):
            body.remove(child)
        writer = AnnexWriter(body, heading, code)
        body.append(deepcopy(paragraphs[0]))
        writer.blank()
        manifests = []
        for path in BACKEND:
            manifests.append(writer.listing(path, (source_root / path).read_text()))
        body.append(deepcopy(frontend))
        writer.blank()
        for path in ordered[len(BACKEND):]:
            manifests.append(writer.listing(path, (source_root / path).read_text()))
        hardware_paragraphs = []
        for element in hardware:
            copied = deepcopy(element)
            body.append(copied)
            if element.tag == W + "p":
                hardware_paragraphs.append(text_of(element))
            text = text_of(element)
            if text.startswith("EK.1.3."):
                writer.note("Arduino UNO kodu, sensör ve kart okuma bağlantıları için mevcut donanım sürümünü gösterir. Güncel sistemde her tamamlanan öğün kaydedilmelidir; atık yoksa sıfır gramlık kayıt gönderilmelidir.")
            elif text.startswith("EK.1.4."):
                writer.note("Cihazdaki apiKey değeri, sunucunun API_KEYS ortam değişkenindeki anahtarlardan biriyle eşleşmelidir; sunucu varsayılan anahtar kabul etmez. Wi-Fi bilgileri ve HTTPS sertifika parmak izi kurulumdaki güncel değerlerle ayarlanır. eventId alanı isteğe bağlıdır; aşağıdaki mevcut cihaz sürümü bu alanı göndermediğinden otomatik yinelenen kayıt denetiminden yararlanmaz.")
        updated = etree.tostring(document, xml_declaration=True, encoding="UTF-8", standalone=True)
        output.parent.mkdir(parents=True, exist_ok=True)
        with ZipFile(output, "w") as result:
            for info in archive.infolist():
                # ZipFile mutates ZipInfo offsets while writing; never reuse
                # the reference archive's live metadata objects.
                result.writestr(deepcopy(info), updated if info.filename == "word/document.xml" else archive.read(info.filename))
        with ZipFile(output) as result:
            preserved = [name for name in archive.namelist() if name != "word/document.xml"]
            if any(archive.read(name) != result.read(name) for name in preserved):
                raise ValueError("A preserve-only package part changed")
            new_body = etree.fromstring(result.read("word/document.xml")).find(W + "body")
            old_section = original[-1]
            if etree.tostring(old_section, method="c14n", exclusive=True) != etree.tostring(new_body[-1], method="c14n", exclusive=True):
                raise ValueError("Page or section properties changed")
        # Ensure the read-only reference and source listing snapshot remain valid.
        if reference.read_bytes() != original_bytes:
            raise ValueError("Reference changed during export")
        for item in manifests:
            if sha256((source_root / item["path"]).read_text().encode()) != item["sha256"]:
                raise ValueError(f"Source changed during export: {item['path']}")
    manifest = {
        "reference": str(reference), "reference_sha256": sha256(original_bytes),
        "output": str(output), "output_sha256": sha256(output.read_bytes()),
        "source_root": str(source_root), "source_file_count": len(manifests),
        "source_line_count": sum(item["lines"] for item in manifests),
        "preserved_package_parts": len(preserved),
        "hardware_code": "Original reference code and formatting preserved; current integration configuration notes added.",
        "source_round_trip": "passed", "visual_qa": "pending",
        "files": manifests,
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n")
    print(json.dumps({k: v for k, v in manifest.items() if k != "files"}, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--source-root", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    args = parser.parse_args()
    reference, root, output = args.reference.resolve(), args.source_root.resolve(), args.output.resolve()
    if output == reference:
        parser.error("Output must differ from the reference document")
    export(reference, root, output, args.manifest.resolve())


if __name__ == "__main__":
    main()
