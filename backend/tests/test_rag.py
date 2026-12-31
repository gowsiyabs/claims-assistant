"""Policy search (RAG), offline: real policy_docs/, a fake embedder, the in-memory index."""

import hashlib
import json
import math
import typing
from datetime import date

import pytest
from pypdf import PdfReader, PdfWriter

from claims_assistant.catalog import get_catalog
from claims_assistant.config import get_policy_docs_dir
from claims_assistant.rag import embeddings, index
from claims_assistant.rag.chunking import MAX_TOKENS, chunk_document
from claims_assistant.rag.corpus import corpus_chunks
from claims_assistant.rag.declarations import build_declarations
from claims_assistant.rag.documents import Document, load_documents, load_manifest, read_document
from claims_assistant.rag.evaluate import expected_for, policy_for
from claims_assistant.rag.pdf import read_pdf
from claims_assistant.rag.index import (
    MemoryIndex,
    build_memory_index,
    policy_document_keys,
    rrf_merge,
    search,
)
from claims_assistant.store import load_sample_data, reset_store
from claims_assistant.tools import LossType, search_policy_wording


class FakeEmbedder:
    """Hashes words into 256 buckets: texts that share words point the same way.
    Enough to test the plumbing without loading the real model."""

    model_name = "fake-hash-embedder"
    dim = 256

    def _vector(self, text):
        v = [0.0] * self.dim
        for word in index.keyword_terms(text):
            v[int(hashlib.md5(word.encode()).hexdigest(), 16) % self.dim] += 1.0
        norm = math.sqrt(sum(x * x for x in v)) or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts):
        return [self._vector(t) for t in texts]

    def embed_query(self, text):
        return self._vector(text)

    def count_tokens(self, text):
        from claims_assistant.rag.chunking import estimate_tokens

        return estimate_tokens(text)


@pytest.fixture(scope="module")
def fake_index():
    store = reset_store()
    embeddings.set_embedder(FakeEmbedder())
    built = build_memory_index(store.list_all_policies())
    index.set_index(built)
    yield built
    index.set_index(None)
    embeddings.set_embedder(None)


@pytest.fixture
def store(fake_index):
    return reset_store()


def doc(body, code="CA-XX1", edition="01-26", doc_type="endorsement", name="Test Endorsement"):
    return Document(code, edition, doc_type, name, body, "test")


# --- Catalog and policies ---------------------------------------------------

def test_catalog_has_the_ca_codes_and_both_ho5_editions():
    catalog = get_catalog()
    assert set(catalog.forms) == {"CA-HO3", "CA-HO5"}
    assert set(catalog.endorsements) == {"CA-EQ1", "CA-SP1", "CA-WB1", "CA-WB2", "CA-MV1", "CA-IL1"}
    assert [e.edition for e in catalog.forms["CA-HO5"].editions] == ["01-26", "07-26"]


@pytest.mark.parametrize("start, edition", [
    ("2026-06-30", "01-26"), ("2026-07-01", "07-26"), ("2027-01-01", "07-26"), ("2025-06-01", "01-26"),
])
def test_edition_follows_the_policy_period_start(start, edition):
    assert get_catalog().forms["CA-HO5"].edition_for(date.fromisoformat(start)).edition == edition


def test_old_codes_are_expanded_to_ca_codes():
    expand = get_catalog().expand_old_codes
    assert expand("Do I have HO 04 54?") == "Do I have HO 04 54 CA-EQ1?"
    assert "CA-HO5" in expand("my ho-5 policy")
    assert "CA-HO3" not in expand("form HO-30")  # not a code we know


def test_every_catalog_peril_is_a_loss_type():
    catalog = get_catalog()
    perils = {p for f in catalog.forms.values() for p in f.covered_perils}
    perils |= {p for e in catalog.endorsements.values() for p in e.adds_perils}
    assert perils <= set(typing.get_args(LossType))


def test_policies_get_edition_and_state_endorsement(store):
    dana = store.get_policy("HOME-3001")
    assert (dana.form_code, dana.form_edition) == ("CA-HO5", "07-26")
    priya_il = store.get_policy("HOME-2001")
    assert priya_il.state == "IL" and "CA-IL1" in priya_il.endorsement_codes
    assert "CA-IL1" not in store.get_policy("HOME-2002").endorsement_codes  # Wisconsin


def _write_sample(tmp_path, change):
    data = json.loads((get_policy_docs_dir().parent / "backend/tests/sample_data.json").read_text())
    change(data)
    path = tmp_path / "data.json"
    path.write_text(json.dumps(data))
    return path


def test_illinois_endorsement_is_added_even_if_left_out(tmp_path):
    def drop_il1(d):
        d["policies"][0]["endorsements"] = []
    data = load_sample_data(_write_sample(tmp_path, drop_il1))
    assert data["policies"][0]["endorsements"] == ["CA-IL1"]


def test_wb1_and_wb2_together_is_rejected(tmp_path):
    def both(d):
        d["policies"][1]["endorsements"] = ["CA-WB1", "CA-WB2"]
    with pytest.raises(ValueError, match="only one"):
        load_sample_data(_write_sample(tmp_path, both))


def test_unknown_edition_is_rejected(tmp_path):
    def bad(d):
        d["policies"][3]["form_edition"] = "13-99"
    with pytest.raises(ValueError, match="form_edition"):
        load_sample_data(_write_sample(tmp_path, bad))


# --- Reading documents --------------------------------------------------------

def test_every_catalog_document_loads_and_the_changelog_is_skipped():
    docs = load_documents(get_policy_docs_dir(), get_catalog())
    keys = {d.key for d in docs}
    assert {"CA-HO5@01-26", "CA-HO5@07-26", "CA-WB2@01-26", "CA-CHG1@07-26"} <= keys
    assert not any("CHANGELOG" in d.source for d in docs)


def _pdf_body(name):
    return read_pdf(get_policy_docs_dir() / name).body


def test_pdf_headings_and_wrapped_lines():
    pdf = read_pdf(get_policy_docs_dir() / "CA-EQ1_earthquake_endorsement.pdf")
    assert (pdf.code, pdf.edition, pdf.pages) == ("CA-EQ1", "01-26", 1)
    headings = [line for line in pdf.body.splitlines() if line.startswith("#")]
    assert headings == [
        "## 1. What this endorsement does", "## 2. What is covered", "## 3. One earthquake",
        "## 4. Earthquake deductible", "## 5. What is still not covered", "## 6. Earthquake claims",
    ]
    # One item, wrapped over two lines on the page.
    assert ("3. Exterior masonry veneer, such as brick or stone facing that covers an outside wall, unless the "
            "Declarations show that masonry veneer coverage was added. A chimney is not masonry veneer.") in pdf.body


def test_pdf_page_furniture_is_not_policy_wording():
    for doc in load_documents(get_policy_docs_dir(), get_catalog()):
        for junk in ("LAKESIDE DEMO", "(fictional)", "SAMPLE DOCUMENT", "Page 1 of"):
            assert junk not in doc.body, (doc.key, junk)


def test_pdf_table_over_two_pages_is_one_table():
    body = _pdf_body("CA-CHG1_claims_handling_guide.pdf")
    assert body.count("| Situation | Deductible that applies | Where it comes from | Notes |") == 1
    # From the second page, with "CA-MV1" broken over two lines in its cell.
    assert ("| Masonry veneer damaged by earthquake, with CA-EQ1 and CA-MV1 | The earthquake deductible "
            "| CA-MV1 Section 4 | No second deductible; veneer is part of the same earthquake |") in body


def test_pdf_bullets_and_sub_items():
    assert '\n- "Edition" means the version of a form' in _pdf_body("CA-CHG1_claims_handling_guide.pdf")
    assert "1. Who is reporting.\n   a. The policyholder's name" in _pdf_body("CA-CHG1_claims_handling_guide.pdf")


def test_pdf_sentence_goes_on_over_a_page_break():
    # Page 1 ends at: "surface water",  and page 2 starts at: value".
    assert '"surface water", ' in _pdf_body("CA-CHG1_claims_handling_guide.pdf").split("### 2.1")[1].split("\n\n")[1]


def test_pdf_edition_numbers_survive():
    old, new = _pdf_body("CA-HO5_comprehensive_form.pdf"), _pdf_body("CA-HO5_comprehensive_form_07-26.pdf")
    assert "over a period of 30 days or more" in old and "over a period of 14 days or more" in new
    assert "## 13. Section II: Liability coverages" in new


def test_pdf_that_is_not_what_the_catalog_says_is_an_error(tmp_path):
    folder = get_policy_docs_dir()
    # CA-WB2 saved under CA-WB1's file name.
    path = tmp_path / "CA-WB1_water_backup_endorsement.pdf"
    path.write_bytes((folder / "CA-WB2_water_backup_higher_limit_endorsement.pdf").read_bytes())
    with pytest.raises(ValueError, match=r"the pages say CA-WB2 \(01-26\), the catalog says CA-WB1"):
        read_document(path, "CA-WB1", "01-26", "endorsement", load_manifest(folder))


def _write_pdf(path, pages):
    writer = PdfWriter()
    for page in pages:
        writer.add_page(page) if page is not None else writer.add_blank_page(612, 792)
    writer.write(path)
    return path


def test_scanned_pdf_and_missing_pages_are_errors(tmp_path):
    with pytest.raises(ValueError, match="run OCR"):
        read_pdf(_write_pdf(tmp_path / "scan.pdf", [None]))
    pages = PdfReader(get_policy_docs_dir() / "CA-HO3_special_form.pdf").pages
    with pytest.raises(ValueError, match="missing or out of order"):
        read_pdf(_write_pdf(tmp_path / "short.pdf", [pages[0], *pages[2:]]))


# --- Cutting documents -----------------------------------------------------------

BODY = """# Test Endorsement (CA-XX1)

SAMPLE DOCUMENT. Not part of any section.

## 1. What this does
It does a thing.

## 2. Water
Intro to water.

### 2.1 Burst pipes
Burst pipes are covered.

### 2.2 Slow leaks
Slow leaks are not covered.
"""


def test_one_chunk_per_section_with_a_breadcrumb():
    chunks = chunk_document(doc(BODY))
    assert [(c.section, c.heading) for c in chunks] == [
        ("1", "What this does"), ("2", "Water"), ("2.1", "Burst pipes"), ("2.2", "Slow leaks"),
    ]
    leak = chunks[3]
    assert leak.breadcrumb == "Test Endorsement (CA-XX1, edition 01-26) > 2. Water > 2.2 Slow leaks"
    assert leak.text.startswith(leak.breadcrumb) and leak.body == "Slow leaks are not covered."
    assert leak.citation == "CA-XX1 edition 01-26, Section 2.2 Slow leaks"
    assert not any("SAMPLE DOCUMENT" in c.text for c in chunks)


def test_long_section_is_split_at_paragraphs_and_keeps_its_breadcrumb():
    paragraphs = [f"Paragraph {i} " + "word " * 60 for i in range(8)]
    body = "## 3. Long\n" + "\n\n".join(paragraphs)
    chunks = chunk_document(doc(body), max_tokens=150)
    assert len(chunks) > 1
    assert all(c.token_count <= 150 for c in chunks)
    assert [c.part for c in chunks] == list(range(1, len(chunks) + 1))
    assert all(c.breadcrumb.endswith(f"(part {c.part} of {len(chunks)})") for c in chunks)
    # Nothing lost, nothing cut mid-paragraph.
    assert [p.strip() for c in chunks for p in c.body.split("\n\n")] == [p.strip() for p in paragraphs]


def test_long_table_is_split_by_rows_and_repeats_its_header():
    rows = "\n".join(f"| Item {i} | {i}% | note " + "x " * 10 + "|" for i in range(30))
    body = "## 8. Table\n| Item | Rate | Note |\n|---|---|---|\n" + rows
    chunks = chunk_document(doc(body), max_tokens=120)
    assert len(chunks) > 1
    for c in chunks:
        assert c.body.startswith("| Item | Rate | Note |\n|---|---|---|")
    assert sum(c.body.count("| Item ") for c in chunks) - len(chunks) == 30


def test_a_lead_in_stays_with_its_list():
    lead = "Filler " + "word " * 60
    items = "\n".join(f"{i}. Step {i} " + "word " * 15 for i in range(1, 5))
    body = f"## 4. Steps\n{lead}\n\nTo decide, do this:\n\n{items}"
    chunks = chunk_document(doc(body), max_tokens=110)
    holder = next(c for c in chunks if "To decide, do this:" in c.body)
    assert "1. Step 1" in holder.body


def test_content_hash_changes_only_for_the_edited_section():
    before = {c.section: c.content_hash for c in chunk_document(doc(BODY))}
    after = {c.section: c.content_hash for c in chunk_document(doc(BODY.replace("not covered", "excluded")))}
    assert [s for s in before if before[s] != after[s]] == ["2.2"]


def test_real_corpus_fits_the_model(fake_index):
    chunks = corpus_chunks(get_catalog(), reset_store().list_all_policies())
    assert max(c.token_count for c in chunks) <= MAX_TOKENS
    assert {c.doc_type for c in chunks} == {"policy_form", "endorsement", "guide", "declarations"}


# --- Declarations ---------------------------------------------------------------

def test_declarations_show_this_policys_numbers(store):
    dec = build_declarations(store.get_policy("HOME-3001"), get_catalog())
    assert dec.key == "DEC-HOME-3001@2026-07-01"
    assert "CA-HO5 Comprehensive Form, edition 07-26" in dec.body
    assert "Policy deductible: $1,500" in dec.body
    assert "Earthquake deductible (CA-EQ1): 10% of the Coverage A limit ($40,000)" in dec.body
    il = build_declarations(store.get_policy("HOME-2001"), get_catalog())
    assert "Applies because the residence premises is in IL" in il.body


# --- The per-policy filter -----------------------------------------------------------

def test_each_policy_searches_only_its_own_documents(store):
    catalog = get_catalog()
    dana = policy_document_keys(store.get_policy("HOME-3001"), catalog)
    assert dana == ["CA-HO5@07-26", "CA-EQ1@01-26", "CA-SP1@01-26", "CA-CHG1@07-26", "DEC-HOME-3001@2026-07-01"]
    priya = policy_document_keys(store.get_policy("HOME-2001"), catalog)
    assert "CA-HO3@01-26" in priya and "CA-IL1@01-26" in priya and "CA-EQ1@01-26" not in priya


def test_search_never_leaves_the_policy(store, fake_index):
    dana = store.get_policy("HOME-3001")
    keys = set(policy_document_keys(dana, get_catalog()))
    for question in ["water back-up CA-WB1 sump", "Illinois cancellation notice CA-IL1",
                     "Priya Raman HOME-2001 deductible", "named perils only special form"]:
        hits = search(question, list(keys))
        assert hits and all(h.chunk.doc_key in keys for h in hits)


def test_guide_is_ranked_apart_from_the_contract(store, fake_index):
    keys = policy_document_keys(store.get_policy("HOME-3001"), get_catalog())
    hits = search("how is depreciation worked out for a laptop", keys)
    kinds = [h.chunk.doc_type for h in hits]
    assert kinds.count("guide") == 2 and kinds[-2:] == ["guide", "guide"]
    assert len(hits) == 7


def test_one_part_per_section(store, fake_index):
    keys = policy_document_keys(store.get_policy("HOME-3001"), get_catalog())
    hits = search("leak ran for weeks staining rot evidence", keys, guide_k=2)
    sections = [(h.chunk.doc_key, h.chunk.section) for h in hits]
    assert len(sections) == len(set(sections))


def test_exact_code_wins_on_keywords(store, fake_index):
    every = ["CA-HO5@07-26"] + [f"{c}@01-26" for c in get_catalog().endorsements]
    hits = search("What does CA-WB2 cover?", every, mode="keyword", guide_k=0)
    assert hits[0].chunk.doc_code == "CA-WB2"


def test_rrf_rewards_being_high_in_both_lists():
    scores = rrf_merge([["a", "b", "c"], ["b", "d", "a"]])
    assert max(scores, key=scores.get) == "b"
    assert scores["b"] == pytest.approx(1 / 62 + 1 / 61)


def test_memory_keyword_terms_keep_codes():
    assert index.keyword_terms("CA-WB2 covers sump overflows") == ["ca-wb2", "wb2", "cover", "sump", "overflow"]


# --- The tool -----------------------------------------------------------------------

def test_tool_returns_cited_passages_for_own_policy(store, fake_index):
    result = search_policy_wording.invoke(
        {"question": "earthquake chimney deductible", "policy_number": "HOME-3001", "policyholder_id": "PH-003"}
    )
    assert result["found"] is True and result["form"] == "CA-HO5 edition 07-26"
    sources = [p["source"] for p in result["passages"]]
    assert any(s.startswith("CA-EQ1 edition 01-26, Section") for s in sources)
    assert "Never decide" in result["message"]


def test_tool_refuses_someone_elses_policy(store, fake_index):
    result = search_policy_wording.invoke(
        {"question": "deductible", "policy_number": "HOME-2001", "policyholder_id": "PH-003"}
    )
    assert result["found"] is False and "passages" not in result


def test_tool_says_so_when_search_is_down(store, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("database unreachable")
    monkeypatch.setattr(index, "search_policy", broken)
    result = search_policy_wording.invoke(
        {"question": "deductible", "policy_number": "HOME-3001", "policyholder_id": "PH-003"}
    )
    assert result["found"] is False and "Do not answer from memory" in result["message"]


def test_model_cannot_choose_the_documents():
    props = search_policy_wording.tool_call_schema.model_json_schema()["properties"]
    assert set(props) == {"question", "policy_number"}


# --- Reading the test questions ----------------------------------------------------

def test_test_question_policies_are_read_correctly():
    catalog = get_catalog()
    assert policy_for("has CA-WB1, no CA-WB2", catalog) == ("CA-HO5", "07-26", ["CA-WB1"])
    assert policy_for("CA-HO5 edition 01-26", catalog) == ("CA-HO5", "01-26", [])
    assert policy_for("has CA-EQ1 and CA-MV1", catalog)[2] == ["CA-EQ1", "CA-MV1"]
    assert policy_for("any", catalog)[2] == list(catalog.endorsements)
    assert expected_for("Form 6; CA-MV1 1", catalog) == [("form", "6"), ("CA-MV1", "1")]
    assert expected_for("CA-CHG1 8.2 (table), 8.3", catalog) == [("CA-CHG1", "8.2"), ("CA-CHG1", "8.3")]
    assert expected_for("CA-HO3/HO5 5.1", catalog) == [("form", "5.1")]


def test_memory_index_filters_before_scoring():
    idx = MemoryIndex()
    chunks = chunk_document(doc(BODY)) + chunk_document(doc(BODY, code="CA-YY1"))
    idx.add(chunks, FakeEmbedder().embed_documents([c.text for c in chunks]))
    hits = idx.vector_search(FakeEmbedder().embed_query("slow leaks"), ["CA-YY1@01-26"], 10)
    assert hits and {c.doc_code for c in hits} == {"CA-YY1"}
