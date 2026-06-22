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
import asyncio
import os
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import xxhash

REPO_ROOT = Path(__file__).resolve().parents[5]
TIKTOKEN_CACHE_DIR = REPO_ROOT / ".venv" / "Lib" / "site-packages" / "litellm" / "litellm_core_utils" / "tokenizers"
if TIKTOKEN_CACHE_DIR.exists():
    os.environ.setdefault("TIKTOKEN_CACHE_DIR", str(TIKTOKEN_CACHE_DIR))

agent_component = types.ModuleType("agent.component")
agent_component.__path__ = [str(REPO_ROOT / "agent" / "component")]
sys.modules.setdefault("agent.component", agent_component)

for module_name in (
    "rag.flow.extractor.extractor",
    "rag.flow.parser.parser",
    "rag.flow.parser.utils",
    "rag.flow.pipeline",
    "rag.flow.tokenizer.tokenizer",
):
    sys.modules.setdefault(module_name, types.ModuleType(module_name))

import rag.flow as flow
from rag.flow.chunker.section_chunker import SectionChunker, SectionChunkerParam
from rag.flow.chunker.section_chunker.schema import SectionChunkerFromUpstream
from rag.flow.chunker.section_chunker.section_chunker import (
    DEFAULT_PARENT_LEVEL,
    _build_chunks,
    _build_section_tree,
    _extract_records,
)
from rag.flow.chunker.token_chunker import TokenChunker, TokenChunkerParam


def _chunk_payload(payload, output_format="markdown"):
    data = {
        "name": "bid.md",
        "output_format": output_format,
        output_format: payload,
    }
    from_upstream = SectionChunkerFromUpstream.model_validate(data)
    records = _extract_records(from_upstream)
    root = _build_section_tree(records, DEFAULT_PARENT_LEVEL)
    return _build_chunks(root, DEFAULT_PARENT_LEVEL, SectionChunkerParam().min_fragment_chars)


def _section_process():
    process = object.__new__(SectionChunker)
    process._param = SectionChunkerParam()
    process._canvas = SimpleNamespace(_doc_id=None)
    process.callback = lambda *args, **kwargs: None
    return process


def _token_process():
    process = object.__new__(TokenChunker)
    process._param = TokenChunkerParam()
    process._canvas = SimpleNamespace(_doc_id=None)
    process.callback = lambda *args, **kwargs: None
    return process



def test_section_chunker_invoke_outputs_chunks_contract():
    process = _section_process()

    asyncio.run(
        process._invoke(
            name="bid.md",
            output_format="markdown",
            markdown="\n".join(["### 1.1 项目概况", "本项目包括网络建设。"]),
        )
    )
    output = process.output()

    assert output["output_format"] == "chunks"
    assert output["chunks"]
    assert {"text", "mom", "doc_type_kwd"}.issubset(output["chunks"][0])


def test_section_chunker_chunks_flow_through_token_chunker_with_mom():
    section = _section_process()
    asyncio.run(
        section._invoke(
            name="bid.md",
            output_format="markdown",
            markdown="\n".join(
                [
                    "### 1.1 项目概况",
                    "本项目包括网络建设和系统集成服务，投标人应提供完整实施方案。",
                    "### 1.2 服务范围",
                    "服务范围包括驻场运维、故障响应和系统培训，投标人应明确服务边界。",
                ]
            ),
        )
    )

    token = _token_process()
    asyncio.run(token._invoke(name="bid.md", **section.output()))
    output = token.output()

    assert output["output_format"] == "chunks"
    assert output["chunks"]
    moms = {chunk["mom"] for chunk in output["chunks"]}
    assert len(moms) == 2
    assert any("1.1 项目概况" in chunk["mom"] and "网络建设" in chunk["text"] for chunk in output["chunks"])
    assert any("1.2 服务范围" in chunk["mom"] and "驻场运维" in chunk["text"] for chunk in output["chunks"])


def test_section_chunker_is_registered_by_rag_flow_recursive_import():
    assert flow.__all_classes["SectionChunker"] is SectionChunker
    assert flow.__all_classes["SectionChunkerParam"] is SectionChunkerParam
    assert SectionChunker.component_name == "SectionChunker"


def test_markdown_subsection_children_share_complete_mom():
    chunks = _chunk_payload(
        "\n".join(
            [
                "# 招标文件",
                "## 第三章 评标办法",
                "### 3.1 资格审查",
                "供应商应提供营业执照、税务登记证明以及近三年类似业绩材料。",
                "投标人须具备有效资质并提供项目负责人、安全负责人等人员证明。",
                "### 3.2 报价要求",
                "报价应完整。",
            ]
        )
    )

    section_chunks = [ck for ck in chunks if "3.1 资格审查" in ck["mom"]]
    assert len(section_chunks) >= 2
    moms = {ck["mom"] for ck in section_chunks}
    assert len(moms) == 1
    mom = next(iter(moms))
    assert "供应商应提供营业执照、税务登记证明以及近三年类似业绩材料。" in mom
    assert "投标人须具备有效资质并提供项目负责人、安全负责人等人员证明。" in mom
    assert all(ck["doc_type_kwd"] == "text" for ck in section_chunks)


def test_tender_numbered_headings_attach_to_nearest_subsection():
    chunks = _chunk_payload(
        "\n".join(
            [
                "第三章 采购需求",
                "3.1 技术要求",
                "3.1.2 供货范围",
                "（1）设备清单",
                "包括服务器、交换机和安全设备。",
            ]
        )
    )

    assert len(chunks) == 1
    assert "第三章 采购需求" in chunks[0]["mom"]
    assert "3.1 技术要求" in chunks[0]["mom"]
    assert "3.1.2 供货范围" in chunks[0]["mom"]
    assert "（1）设备清单" in chunks[0]["mom"]
    assert "包括服务器、交换机和安全设备。" in chunks[0]["text"]


def test_short_fragments_are_merged_instead_of_standalone_chunks():
    chunks = _chunk_payload(
        "\n".join(
            [
                "### 1.1 项目概况",
                "1.",
                "A",
                "2026-06-21",
                "本项目为园区智能化建设，包含网络、安防和机房工程。",
            ]
        )
    )

    texts = [ck["text"].strip() for ck in chunks]
    assert "1." not in texts
    assert "A" not in texts
    assert "2026-06-21" not in texts
    assert any("1." in text and "A" in text and "2026-06-21" in text and "园区智能化" in text for text in texts)


def test_markdown_table_is_preserved_as_one_table_chunk():
    chunks = _chunk_payload(
        "\n".join(
            [
                "### 2.1 报价表",
                "| 序号 | 名称 |",
                "| --- | --- |",
                "| 1 | 服务器 |",
                "表后说明应仍在同一小节母块中。",
            ]
        )
    )

    table_chunks = [ck for ck in chunks if ck["doc_type_kwd"] == "table"]
    assert len(table_chunks) == 1
    assert "| 序号 | 名称 |" in table_chunks[0]["text"]
    assert "| 1 | 服务器 |" in table_chunks[0]["text"]
    assert "表后说明应仍在同一小节母块中。" in table_chunks[0]["mom"]


def test_structured_table_record_keeps_doc_type_and_mom():
    chunks = _chunk_payload(
        [
            {"text": "第三章 采购需求", "doc_type_kwd": "text"},
            {"text": "3.1 技术要求", "doc_type_kwd": "text"},
            {"text": "3.1.2 设备清单", "doc_type_kwd": "text"},
            {"text": "| 名称 | 数量 |\n| --- | --- |\n| 服务器 | 2 |", "doc_type_kwd": "table"},
        ],
        output_format="json",
    )

    assert len(chunks) == 1
    assert chunks[0]["doc_type_kwd"] == "table"
    assert "| 服务器 | 2 |" in chunks[0]["text"]
    assert "3.1.2 设备清单" in chunks[0]["mom"]


def test_section_chunker_mom_can_generate_existing_mother_chunk_id():
    chunks = _chunk_payload(
        "\n".join(
            [
                "### 1.1 项目概况",
                "本项目包括网络建设。",
                "本项目包括安防建设。",
            ]
        )
    )

    mom_id = xxhash.xxh64(chunks[0]["mom"].encode("utf-8")).hexdigest()

    assert mom_id
    assert all(chunk["mom"] == chunks[0]["mom"] for chunk in chunks)
