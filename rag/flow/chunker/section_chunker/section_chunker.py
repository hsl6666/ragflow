#
#  Copyright 2025 The InfiniFlow Authors. All Rights Reserved.
#
#  Licensed under the Apache License, Version 2.0 (the "License");
#  you may not use this file except in compliance with the License.
#  You may obtain a copy of the License at
#
#      http://www.apache.org/licenses/LICENSE-2.0
#
#  Unless required by applicable law or agreed to in writing, software
#  distributed under the License is distributed on an "AS IS" BASIS,
#  WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
#  See the License for the specific language governing permissions and
#  limitations under the License.
import random
import re
from copy import deepcopy

from rag.flow.base import ProcessBase, ProcessParamBase
from rag.flow.chunker.section_chunker.schema import SectionChunkerFromUpstream
from rag.flow.parser.pdf_chunk_metadata import (
    PDF_POSITIONS_KEY,
    extract_pdf_positions,
    finalize_pdf_chunk,
    merge_pdf_positions,
    restore_pdf_text_previews,
)

DEFAULT_PARENT_LEVEL = 3
MAX_HEADING_LEVEL = 4
TEXT_TYPES = {"", "text"}
MEDIA_TYPES = {"table", "image"}
CHINESE_NUMBER = "零〇一二三四五六七八九十百千万两壹贰叁肆伍陆柒捌玖拾佰仟0123456789"


class SectionChunkerParam(ProcessParamBase):
    def __init__(self):
        super().__init__()
        self.parent_level = DEFAULT_PARENT_LEVEL
        self.min_fragment_chars = 16

    def check(self):
        self.check_positive_integer(self.parent_level, "Parent section level.")
        if self.parent_level > MAX_HEADING_LEVEL:
            raise ValueError(f"Parent section level {self.parent_level} should be <= {MAX_HEADING_LEVEL}.")
        self.check_positive_integer(self.min_fragment_chars, "Minimum fragment characters.")

    def get_input_form(self) -> dict[str, dict]:
        return {}


class _SectionNode:
    def __init__(self, level=0, record=None, parent=None):
        self.level = level
        self.record = record
        self.parent = parent
        self.body_records = []
        self.children = []

    def add_child(self, child):
        self.children.append(child)

    def add_body_record(self, record):
        self.body_records.append(record)


def _doc_type(value):
    doc_type = str(value or "text").strip().lower()
    return doc_type or "text"


def _normalize_text(value):
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(str(item) for item in value if item is not None)
    if value is None:
        return ""
    return str(value)


def _make_record(text, doc_type="text", source=None):
    source = source or {}
    return {
        "text": _normalize_text(text),
        "doc_type_kwd": _doc_type(doc_type),
        "img_id": source.get("img_id"),
        PDF_POSITIONS_KEY: extract_pdf_positions(source),
    }


def _is_markdown_table_line(line):
    stripped = line.strip()
    if not stripped or "|" not in stripped:
        return False
    return stripped.startswith("|") or stripped.endswith("|")


def _records_from_text_payload(payload):
    records = []
    lines = _normalize_text(payload).splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].rstrip()
        if not line.strip():
            i += 1
            continue

        if _is_markdown_table_line(line):
            table_lines = [line]
            i += 1
            while i < len(lines) and _is_markdown_table_line(lines[i]):
                table_lines.append(lines[i].rstrip())
                i += 1
            records.append(_make_record("\n".join(table_lines), "table"))
            continue

        records.append(_make_record(line, "text"))
        i += 1
    return records


def _records_from_items(items):
    records = []
    for item in items or []:
        if not isinstance(item, dict):
            continue
        text = item.get("text")
        if text is None:
            text = item.get("content_with_weight")
        doc_type = item.get("doc_type_kwd") or item.get("ck_type") or "text"
        records.append(_make_record(text, doc_type, item))
    return records


def _extract_records(from_upstream):
    if from_upstream.output_format in {"markdown", "text", "html"}:
        payload = getattr(from_upstream, f"{from_upstream.output_format}_result") or ""
        return _records_from_text_payload(payload)
    if from_upstream.output_format == "chunks":
        return _records_from_items(from_upstream.chunks)
    return _records_from_items(from_upstream.json_result)


def _is_meaningful_title_tail(tail):
    tail = (tail or "").strip()
    return len(tail) >= 2


def _match_heading(text):
    stripped = text.strip()
    if not stripped:
        return None

    markdown = re.match(r"^(#{1,4})\s*(\S.*)?$", stripped)
    if markdown and _is_meaningful_title_tail(markdown.group(2)):
        return len(markdown.group(1)), "markdown"

    if re.match(rf"^第[{CHINESE_NUMBER}]+章(?:\s|[、:：.．-]|$)", stripped):
        return 1, "chinese"
    if re.match(rf"^第[{CHINESE_NUMBER}]+节(?:\s|[、:：.．-]|$)", stripped):
        return 2, "chinese"

    numbered = re.match(r"^(\d+(?:[.．]\d+){0,3})(?:[.．、:：)\s-]+)(\S.*)?$", stripped)
    if numbered and _is_meaningful_title_tail(numbered.group(2)):
        parts = [part for part in re.split(r"[.．]", numbered.group(1)) if part]
        return min(len(parts), MAX_HEADING_LEVEL), "numbered"

    bracketed = re.match(rf"^[（(][{CHINESE_NUMBER}]+[）)](?:\s*|[、:：.．-]+)(\S.*)?$", stripped)
    if bracketed and _is_meaningful_title_tail(bracketed.group(1)):
        return MAX_HEADING_LEVEL, "bracketed"

    return None


def _match_heading_level(text):
    heading = _match_heading(text)
    return heading[0] if heading else None


def _build_section_tree(records, parent_level):
    root = _SectionNode()
    stack = [root]

    for record in records:
        text = record["text"]
        doc_type = record["doc_type_kwd"]
        heading = _match_heading(text) if doc_type in TEXT_TYPES else None
        if heading and heading[1] == "numbered" and heading[0] == 1 and stack[-1].level >= parent_level:
            heading = None
        level = heading[0] if heading else None
        if level is None:
            record["_section_heading"] = False
            stack[-1].add_body_record(record)
            continue

        record["_section_heading"] = True
        while len(stack) > 1 and level <= stack[-1].level:
            stack.pop()

        node = _SectionNode(level=level, record=record, parent=stack[-1])
        stack[-1].add_child(node)
        stack.append(node)

    return root


def _node_has_target_descendant(node, target_level):
    for child in node.children:
        if child.level == target_level or _node_has_target_descendant(child, target_level):
            return True
    return False


def _node_has_content(node):
    if node.body_records:
        return True
    return any(_node_has_content(child) for child in node.children)


def _collect_parent_nodes(node, target_level):
    parents = []
    if node.level == target_level:
        return [node] if _node_has_content(node) else []

    for child in node.children:
        parents.extend(_collect_parent_nodes(child, target_level))

    if node.level > 0 and node.level < target_level and node.body_records:
        parents.insert(0, node)
    elif node.level > 0 and node.level < target_level and not _node_has_target_descendant(node, target_level) and _node_has_content(node):
        parents.insert(0, node)

    if node.level == 0 and node.body_records:
        parents.insert(0, node)
    return parents


def _collect_path_titles(node):
    titles = []
    cur = node
    while cur and cur.level > 0:
        if cur.record and cur.record.get("text"):
            titles.append(cur.record["text"].strip())
        cur = cur.parent
    return list(reversed(titles))


def _collect_subtree_records(node):
    records = []
    if node.record:
        records.append(node.record)
    records.extend(node.body_records)
    for child in node.children:
        records.extend(_collect_subtree_records(child))
    return records


def _record_to_text(record):
    return (record.get("text") or "").strip()


def _section_mom(node):
    path_titles = _collect_path_titles(node)
    body_records = _collect_subtree_records(node)
    body_lines = []
    for record in body_records:
        text = _record_to_text(record)
        if text:
            body_lines.append(text)

    prefix = path_titles
    if body_lines and path_titles and body_lines[0] == path_titles[-1]:
        prefix = path_titles[:-1]
    return "\n".join(prefix + body_lines).strip()


def _is_heading_record(record):
    if "_section_heading" in record:
        return bool(record["_section_heading"])
    return record["doc_type_kwd"] in TEXT_TYPES and _match_heading_level(record["text"]) is not None


def _short_check_text(text):
    lines = [line.strip() for line in (text or "").splitlines() if line.strip()]
    while lines and _match_heading_level(lines[0]) is not None:
        lines.pop(0)
    return "\n".join(lines) if lines else text


def _is_short_fragment(text, min_chars):
    stripped = _short_check_text(text).strip()
    if not stripped:
        return True
    compact = re.sub(r"\s+", "", stripped)
    if len(compact) < min_chars:
        return True
    if re.fullmatch(r"[\dA-Za-z一二三四五六七八九十百千万零〇两壹贰叁肆伍陆柒捌玖拾佰仟（）().．、:：-]+", compact):
        return True
    if re.fullmatch(r"\d{4}[-年./]\d{1,2}([-月./]\d{1,2}日?)?", compact):
        return True
    return False


def _merge_records(records):
    merged = deepcopy(records[0])
    merged["text"] = "\n".join(_record_to_text(record) for record in records if _record_to_text(record))
    merged[PDF_POSITIONS_KEY] = merge_pdf_positions(records)
    return merged


def _split_text_record(record):
    text = _record_to_text(record)
    if not text:
        return []

    paragraphs = [part.strip() for part in re.split(r"\n\s*\n", text) if part.strip()]
    if not paragraphs:
        return []

    records = []
    for paragraph in paragraphs:
        child = deepcopy(record)
        child["text"] = paragraph
        records.append(child)
    return records


def _build_raw_segments(parent_node):
    segments = []
    pending_headings = []

    for record in _collect_subtree_records(parent_node):
        text = _record_to_text(record)
        if not text:
            continue

        if _is_heading_record(record):
            pending_headings.append(record)
            continue

        records_to_merge = pending_headings + [record]
        pending_headings = []
        if record["doc_type_kwd"] in MEDIA_TYPES:
            media_segment = _merge_records(records_to_merge)
            media_segment["doc_type_kwd"] = record["doc_type_kwd"]
            if record.get("img_id"):
                media_segment["img_id"] = record["img_id"]
            segments.append(media_segment)
            continue

        for child in _split_text_record(_merge_records(records_to_merge)):
            segments.append(child)

    if pending_headings:
        segments.append(_merge_records(pending_headings))

    return segments


def _merge_short_segments(segments, min_chars):
    chunks = []
    pending = []

    def flush_pending(force=False):
        nonlocal pending
        if not pending:
            return
        merged = _merge_records(pending)
        if not force and _is_short_fragment(merged["text"], min_chars):
            return
        chunks.append(merged)
        pending = []

    for segment in segments:
        doc_type = segment["doc_type_kwd"]
        if doc_type in MEDIA_TYPES:
            if pending:
                segment = _merge_records(pending + [segment])
                segment["doc_type_kwd"] = doc_type
                pending = []
            chunks.append(segment)
            continue

        pending.append(segment)
        merged_text = "\n".join(_record_to_text(record) for record in pending if _record_to_text(record))
        if not _is_short_fragment(merged_text, min_chars):
            flush_pending(force=True)

    if pending and chunks:
        trailing = _merge_records(pending)
        if _is_short_fragment(trailing["text"], min_chars):
            previous = chunks[-1]
            chunks[-1] = _merge_records([previous, trailing])
            chunks[-1]["doc_type_kwd"] = previous["doc_type_kwd"]
        else:
            chunks.append(trailing)
    elif pending:
        flush_pending(force=True)

    return chunks


def _build_chunks(root, parent_level, min_fragment_chars):
    chunks = []
    parent_nodes = _collect_parent_nodes(root, parent_level)
    for node in parent_nodes:
        mom = _section_mom(node)
        if not mom:
            continue

        raw_segments = _build_raw_segments(node)
        for segment in _merge_short_segments(raw_segments, min_fragment_chars):
            text = _record_to_text(segment)
            if not text and not segment.get("img_id"):
                continue

            chunk = {
                "text": text,
                "mom": mom,
                "doc_type_kwd": segment.get("doc_type_kwd", "text"),
            }
            if segment.get("img_id"):
                chunk["img_id"] = segment["img_id"]
            if segment.get(PDF_POSITIONS_KEY):
                chunk[PDF_POSITIONS_KEY] = deepcopy(segment[PDF_POSITIONS_KEY])
            chunks.append(chunk)
    return chunks


class SectionChunker(ProcessBase):
    component_name = "SectionChunker"

    async def _invoke(self, **kwargs):
        try:
            from_upstream = SectionChunkerFromUpstream.model_validate(kwargs)
        except Exception as e:
            self.set_output("_ERROR", f"Input error: {str(e)}")
            return

        self.set_output("output_format", "chunks")
        self.callback(random.randint(1, 5) / 100.0, "Start to chunk by sections.")

        records = _extract_records(from_upstream)
        root = _build_section_tree(records, self._param.parent_level)
        chunks = _build_chunks(root, self._param.parent_level, self._param.min_fragment_chars)

        await restore_pdf_text_previews(chunks, from_upstream, self._canvas)
        self.set_output("chunks", [finalize_pdf_chunk(deepcopy(chunk)) for chunk in chunks])
        self.callback(1, "Done.")
