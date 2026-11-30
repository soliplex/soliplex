"""Tests for the routes serving a RAG document of a room"""

import io
import json
from unittest import mock

import fastapi
import pypdfium2
import pytest
from docling_core.types.doc import base as docling_base
from docling_core.types.doc import document as docling_document
from docling_core.types.doc import labels as docling_labels
from haiku.rag.store.models import chunk as hr_chunk
from haiku.rag.store.models import document as hr_document

from soliplex import authz
from soliplex import installation
from soliplex import loggers
from soliplex import models
from soliplex.config import rooms as config_rooms
from soliplex.views import room_documents as room_documents_views

ROOM_ID = "pdf_notes"
DOCUMENT_ID = "doc-1"
DATABASE = "field_notes"
THE_USER_CLAIMS = {"preferred_username": "phreddy"}
PDF_BYTES = b"%PDF-1.7\n" + b"x" * 100
PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"x" * 100


def _rag_records(audit_records):
    return [
        record
        for record in audit_records
        if record.__dict__.get(loggers.SOLIPLEX_AUDIT_LOGGER_SCOPE_EXTRA)
        == loggers.AuditLogScopes.RAG_ACCESS
    ]


def _deps(*, w_room=True, rags=()):
    """Return the view's dependencies, over 'rags' as its databases' clients"""
    the_installation = mock.create_autospec(installation.Installation)
    room_config = mock.create_autospec(config_rooms.RoomConfig)
    room_config.list_haiku_rag_client_kw.side_effect = lambda **_: [
        {"source": "agent", "audit_db_path": f"/db/{index}", "config": None}
        for index in range(len(rags))
    ]

    if w_room:
        the_installation.get_room_config.return_value = room_config
    else:
        the_installation.get_room_config.side_effect = KeyError("testing")

    return {
        "the_installation": the_installation,
        "the_room_authz": mock.create_autospec(authz.RoomAuthorizationPolicy),
        "the_user_claims": THE_USER_CLAIMS,
        "the_logger": mock.create_autospec(loggers.LogWrapper),
    }


def _rag(*, names=(DATABASE,), documents=None, chunks=None):
    rag = mock.AsyncMock()
    rag.source_names = names
    documents = documents or {}
    chunks = chunks or {}
    rag.get_document_by_id.side_effect = lambda doc_id, source: documents.get(
        (source, doc_id)
    )
    rag.get_chunk_by_id.side_effect = lambda chunk_id, source: chunks.get(
        (source, chunk_id)
    )
    return rag


@pytest.fixture
def hr_klass():
    with mock.patch("haiku.rag.client.HaikuRAG") as klass:
        yield klass


def _use(hr_klass, rags):
    instances = [mock.AsyncMock() for _ in rags]

    for instance, rag in zip(instances, rags, strict=True):
        instance.__aenter__.return_value = rag

    hr_klass.side_effect = instances


def _document(uri):
    return hr_document.Document(id=DOCUMENT_ID, content="", uri=uri)


def _file_rag(original, *, names=(DATABASE,), uri="file:///docs/notes.pdf"):
    """Return a client holding the document, its original 'original'"""
    rag = _rag(
        names=names,
        documents={(DATABASE, DOCUMENT_ID): _document(uri)},
    )
    owner = mock.Mock()
    owner.document_repository.get_original = mock.AsyncMock(
        return_value=original
    )
    rag.clients_covering.return_value = [owner]
    return rag, owner


async def _get_file(rags, **kwargs):
    return await room_documents_views.get_room_document_file(
        room_id=ROOM_ID,
        document_id=DOCUMENT_ID,
        **({"database": None} | kwargs),
        **_deps(rags=rags),
    )


# ----------------------------------------------------------------------------
#   GET /v1/rooms/{room_id}/documents/{document_id}/file
# ----------------------------------------------------------------------------


@pytest.mark.anyio
@pytest.mark.parametrize(
    "database, held_in, exp_asked",
    [
        (None, "other", ["other"]),
        (None, DATABASE, ["other", DATABASE]),
        (DATABASE, DATABASE, [DATABASE]),
    ],
)
async def test__find_document(database, held_in, exp_asked):
    document = _document("file:///notes.pdf")
    rag = _rag(
        names=("other", DATABASE),
        documents={(held_in, DOCUMENT_ID): document},
    )

    found, covered = await room_documents_views._find_document(
        rag, DOCUMENT_ID, database
    )

    assert found is document
    assert covered == held_in
    assert [
        call.kwargs["source"]
        for call in rag.get_document_by_id.await_args_list
    ] == exp_asked


@pytest.mark.anyio
@pytest.mark.parametrize(
    "database, held_in, exp_asked",
    [
        (None, "elsewhere", ["other", DATABASE]),
        ("other", DATABASE, ["other"]),
        ("elsewhere", DATABASE, []),
    ],
)
async def test__find_document_miss(database, held_in, exp_asked):
    rag = _rag(
        names=("other", DATABASE),
        documents={(held_in, DOCUMENT_ID): _document("file:///notes.pdf")},
    )

    found = await room_documents_views._find_document(
        rag, DOCUMENT_ID, database
    )

    assert found == (None, None)
    assert [
        call.kwargs["source"]
        for call in rag.get_document_by_id.await_args_list
    ] == exp_asked


@pytest.mark.parametrize(
    "uri, expected",
    [
        ("https://example.com/reports/q3%20notes.pdf?v=2", "q3 notes.pdf"),
        ("s3://bucket/scans/notes.pdf", "notes.pdf"),
        ("https://example.com/", f"{DOCUMENT_ID}.pdf"),
        ("", f"{DOCUMENT_ID}.pdf"),
        (None, f"{DOCUMENT_ID}.pdf"),
    ],
)
def test__download_name(uri, expected):
    document = _document(uri)

    name = room_documents_views._download_name(document)

    assert name == expected


@pytest.mark.anyio
async def test_get_room_document_file_unknown_room(hr_klass, audit_records):
    deps = _deps(w_room=False)

    with pytest.raises(fastapi.HTTPException) as exc:
        await room_documents_views.get_room_document_file(
            room_id=ROOM_ID, document_id=DOCUMENT_ID, **deps
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == f"{loggers.ROOM_UNKNOWN_ROOM_ID}: {ROOM_ID}"
    assert _rag_records(audit_records) == []


@pytest.mark.anyio
@pytest.mark.parametrize("w_database", [None, "other"])
async def test_get_room_document_file_unknown_document(
    hr_klass, audit_records, w_database
):
    rags = [
        _rag(),
        _rag(
            names=(DATABASE,),
            documents={
                (DATABASE, "elsewhere"): _document("file:///notes.pdf")
            },
        ),
    ]
    _use(hr_klass, rags)

    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_file(rags, database=w_database)

    assert exc.value.status_code == 404
    assert exc.value.detail == (
        f"{loggers.ROOM_UNKNOWN_DOCUMENT_ID}: {DOCUMENT_ID}"
    )
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_FILE
    assert record.db_path is None
    assert record.reason == loggers.ROOM_UNKNOWN_DOCUMENT_ID


@pytest.mark.anyio
@pytest.mark.parametrize("w_federated", [False, True])
async def test_get_room_document_file(hr_klass, audit_records, w_federated):
    names = ("other", DATABASE) if w_federated else (DATABASE,)
    uri = "file:///docs/field%20notes.pdf"
    rag, owner = _file_rag(PDF_BYTES, names=names, uri=uri)
    _use(hr_klass, [rag])
    deps = _deps(rags=[rag])

    response = await room_documents_views.get_room_document_file(
        room_id=ROOM_ID,
        document_id=DOCUMENT_ID,
        database=DATABASE,
        **deps,
    )

    assert response.media_type == "application/pdf"
    assert response.headers["content-length"] == str(len(PDF_BYTES))
    assert response.headers["content-disposition"] == (
        "inline; filename*=UTF-8''field%20notes.pdf"
    )
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.body == PDF_BYTES
    rag.clients_covering.assert_awaited_once_with([DATABASE])
    owner.document_repository.get_original.assert_awaited_once_with(
        DOCUMENT_ID
    )
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_FILE
    assert record.db_path == "/db/0"
    assert record.selector == DOCUMENT_ID
    assert record.result_refs == [uri]
    deps["the_logger"].debug.assert_called_once_with(
        loggers.ROOM_GET_DOCUMENT_FILE
    )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "original, reason",
    [
        (None, loggers.ROOM_DOCUMENT_ORIGINAL_NOT_STORED),
        (PNG_BYTES, loggers.ROOM_DOCUMENT_NOT_PDF),
    ],
)
async def test_get_room_document_file_unavailable(
    hr_klass, audit_records, original, reason
):
    rag, _ = _file_rag(original)
    _use(hr_klass, [rag])

    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_file([rag])

    assert exc.value.status_code == 404
    assert exc.value.detail == f"{reason}: {DOCUMENT_ID}"
    (record,) = _rag_records(audit_records)
    assert record.db_path == "/db/0"
    assert record.reason == reason


# ----------------------------------------------------------------------------
#   GET /v1/rooms/{room_id}/documents/{document_id}/boxes
# ----------------------------------------------------------------------------


def _bbox(
    left, top, right, bottom, origin=docling_base.CoordOrigin.BOTTOMLEFT
):
    return docling_base.BoundingBox(
        l=left, t=top, r=right, b=bottom, coord_origin=origin
    )


def _docling(*items):
    """Return a document of one text item per (page, bbox) in 'items'"""
    doc = docling_document.DoclingDocument(name="notes")

    for page_no, bbox in items:
        doc.add_text(
            label=docling_labels.DocItemLabel.TEXT,
            text="text",
            prov=docling_document.ProvenanceItem(
                page_no=page_no, bbox=bbox, charspan=(0, 4)
            ),
        )

    doc.add_text(label=docling_labels.DocItemLabel.TEXT, text="no prov")
    return doc


def _chunk(chunk_id, refs, document_id=DOCUMENT_ID):
    return hr_chunk.Chunk(
        id=chunk_id,
        document_id=document_id,
        content="text",
        metadata={"doc_item_refs": refs},
    )


def _owner(docling_doc, original=None):
    owner = mock.Mock()
    stored = mock.Mock()
    stored.get_docling_document.return_value = docling_doc
    repository = owner.document_repository
    repository.get_docling_data = mock.AsyncMock(
        return_value=None if docling_doc is None else stored
    )
    repository.get_original = mock.AsyncMock(return_value=original)
    return owner


def _pdf(*heights):
    """Return a PDF of one 600 pt wide page per height in 'heights'"""
    pdf = pypdfium2.PdfDocument.new()

    for height in heights:
        pdf.new_page(600, height)

    out = io.BytesIO()
    pdf.save(out)
    pdf.close()
    return out.getvalue()


def _size_pages(docling_doc, heights):
    """Size 'docling_doc's pages, as haiku.rag 0.113 keeps them"""
    for page_no, height in heights.items():
        docling_doc.add_page(
            page_no=page_no,
            size=docling_document.Size(width=600, height=height),
        )


TOP_LEFT_BOXES = {
    "structure": [
        models.PassageBox(page=1, left=10, top=700, right=300, bottom=650),
        models.PassageBox(page=2, left=10, top=500, right=300, bottom=450),
    ],
    # The original has one page: page 2's height is unknown.
    "original": [
        models.PassageBox(page=1, left=10, top=700, right=300, bottom=650),
    ],
    "none": [],
}


def _top_left_owner(docling_doc, sizes_from):
    """Return an owner whose pages are sized as 'sizes_from' says

    'structure' sizes both pages in the docling structure; 'original' leaves
    the structure unsized, as a migrated one is, and stores a one-page PDF
    800 pt high; 'none' has neither.
    """
    if sizes_from == "structure":
        _size_pages(docling_doc, {1: 800, 2: 600})

    original = _pdf(800) if sizes_from == "original" else None
    return _owner(docling_doc, original=original)


def _assert_original_loaded(owner, sizes_from):
    get_original = owner.document_repository.get_original

    if sizes_from == "structure":
        get_original.assert_not_awaited()
    else:
        get_original.assert_awaited_once_with(DOCUMENT_ID)


def _boxes_rag(chunks, owner, names=(DATABASE,)):
    rag = _rag(
        names=names,
        chunks={(DATABASE, chunk.id): chunk for chunk in chunks},
    )
    rag.clients_covering.return_value = [owner]
    return rag


async def _get_boxes(rags, **kwargs):
    return await room_documents_views.get_room_document_boxes(
        room_id=ROOM_ID,
        document_id=DOCUMENT_ID,
        **({"context_refs": None, "database": None} | kwargs),
        **_deps(rags=rags),
    )


@pytest.mark.parametrize(
    "refs, exp_provs",
    [
        (["#/texts/1", "#/texts/0"], [(1, 0), (0, 0), (0, 1)]),
        (["#/texts/99"], []),
        (["#/texts/2"], []),
        (["#/body"], []),
    ],
)
def test__provenances(refs, exp_provs):
    docling_doc = _docling(
        (1, _bbox(10, 700, 300, 650)),
        (2, _bbox(10, 500, 300, 450)),
    )
    docling_doc.texts[0].prov.append(
        docling_document.ProvenanceItem(
            page_no=3, bbox=_bbox(10, 300, 300, 250), charspan=(0, 4)
        )
    )
    expected = [docling_doc.texts[i].prov[j] for i, j in exp_provs]

    provs = list(room_documents_views._provenances(docling_doc, refs))

    assert provs == expected


@pytest.mark.parametrize(
    "refs, expected",
    [
        (["#/texts/0"], set()),
        (["#/texts/0", "#/texts/1"], {2}),
        (["#/texts/0", "#/texts/1", "#/texts/2", "#/texts/3"], {2, 3}),
    ],
)
def test__top_left_pages(refs, expected):
    top_left = docling_base.CoordOrigin.TOPLEFT
    docling_doc = _docling(
        (1, _bbox(10, 700, 300, 650)),
        (2, _bbox(10, 100, 300, 150, top_left)),
        (3, _bbox(10, 100, 300, 150, top_left)),
        (2, _bbox(10, 200, 300, 250, top_left)),
    )

    pages = room_documents_views._top_left_pages(docling_doc, refs)

    assert pages == expected


def test__item_boxes():
    top_left = docling_base.CoordOrigin.TOPLEFT
    docling_doc = _docling(
        (1, _bbox(10, 700, 300, 650)),
        (2, _bbox(10, 100, 300, 150, top_left)),
        (3, _bbox(10, 100, 300, 150, top_left)),  # page height unknown
    )
    refs = ["#/texts/2", "#/texts/1", "#/texts/0"]

    boxes = room_documents_views._item_boxes(docling_doc, refs, {2: 800})

    assert boxes == [
        models.PassageBox(page=2, left=10, top=700, right=300, bottom=650),
        models.PassageBox(page=1, left=10, top=700, right=300, bottom=650),
    ]


@pytest.mark.parametrize(
    "bbox, page_heights, expected",
    [
        (
            _bbox(10, 700, 300, 650),
            {},
            {"page": 2, "left": 10, "top": 700, "right": 300, "bottom": 650},
        ),
        (
            _bbox(10, 100, 300, 150, docling_base.CoordOrigin.TOPLEFT),
            {1: 600, 2: 800},
            {"page": 2, "left": 10, "top": 700, "right": 300, "bottom": 650},
        ),
        (
            _bbox(10, 100, 300, 150, docling_base.CoordOrigin.TOPLEFT),
            {1: 600},
            None,
        ),
    ],
)
def test__prov_box(bbox, page_heights, expected):
    prov = docling_document.ProvenanceItem(
        page_no=2, bbox=bbox, charspan=(0, 4)
    )

    box = room_documents_views._prov_box(prov, page_heights)

    assert box == expected


@pytest.mark.anyio
@pytest.mark.parametrize(
    "structure, original, expected, exp_loaded",
    [
        ({1: 800, 2: 600, 3: 400}, None, {1: 800, 2: 600, 3: 400}, 0),
        ({}, None, {}, 1),
        ({1: 700}, _pdf(800, 600), {1: 700, 2: 600}, 1),
    ],
    # Each '_pdf' carries a random file ID: name the cases, so that every
    # xdist worker collects the same test IDs
    ids=["from_structure", "from_neither", "from_both"],
)
async def test__page_heights(structure, original, expected, exp_loaded):
    docling_doc = docling_document.DoclingDocument(name="notes")
    _size_pages(docling_doc, structure)
    owner = _owner(docling_doc, original=original)

    heights = await room_documents_views._page_heights(
        owner, DOCUMENT_ID, docling_doc, {1, 2, 3}
    )

    assert heights == expected
    get_original = owner.document_repository.get_original
    assert get_original.await_count == exp_loaded


@pytest.mark.parametrize(
    "context_refs, expected",
    [
        (None, []),
        ("", []),
        ("[]", []),
        (
            '["#/texts/1", "#/tables/0", "#/texts/1"]',
            ["#/texts/1", "#/tables/0"],
        ),
        (
            '["#/pictures/0", "#/key_value_items/1", "#/form_items/2",'
            ' "#/field_regions/3", "#/field_items/4"]',
            [
                "#/pictures/0",
                "#/key_value_items/1",
                "#/form_items/2",
                "#/field_regions/3",
                "#/field_items/4",
            ],
        ),
    ],
)
def test__parse_context_refs(context_refs, expected):
    refs = room_documents_views._parse_context_refs(context_refs)

    assert refs == expected


@pytest.mark.parametrize(
    "context_refs",
    [
        "not json",
        "null",
        "#/texts/0",
        "[1]",
        '{"a": 1}',
        '["#/body"]',
        '["#/groups/0"]',
        '["#/pages/9"]',
        '["#/bogus/9"]',
        '["#"]',
        '["not-a-ref"]',
        '["#/origin/0"]',
        '["#/texts/0", "#/body"]',
    ],
)
def test__parse_context_refs_invalid(context_refs):
    with pytest.raises(fastapi.HTTPException) as exc:
        room_documents_views._parse_context_refs(context_refs)

    assert exc.value.status_code == 422
    assert exc.value.detail == loggers.ROOM_INVALID_CONTEXT_REFS


@pytest.mark.anyio
async def test__cited_chunks():
    chunks = [_chunk("c1", []), _chunk("c2", [])]
    rag = _rag(
        names=("other", DATABASE),
        chunks={(DATABASE, chunk.id): chunk for chunk in chunks},
    )

    found = await room_documents_views._cited_chunks(
        rag, DOCUMENT_ID, ["c1", "c2"], None
    )

    assert found == (chunks, DATABASE)


@pytest.mark.anyio
@pytest.mark.parametrize(
    "chunks",
    [
        {},  # the first chunk is unknown
        {(DATABASE, "c1"): _chunk("c1", [])},  # the second is unknown
        {  # the second is in another database than the first
            (DATABASE, "c1"): _chunk("c1", []),
            ("other", "c2"): _chunk("c2", []),
        },
        {  # the second belongs to another document
            (DATABASE, "c1"): _chunk("c1", []),
            (DATABASE, "c2"): _chunk("c2", [], document_id="doc-2"),
        },
    ],
)
async def test__cited_chunks_miss(chunks):
    rag = _rag(names=("other", DATABASE), chunks=chunks)

    found = await room_documents_views._cited_chunks(
        rag, DOCUMENT_ID, ["c1", "c2"], None
    )

    assert found == (None, None)


@pytest.mark.anyio
@pytest.mark.parametrize("chunk_ids", [[], [f"c{i}" for i in range(51)]])
async def test_get_room_document_boxes_bad_chunk_ids(hr_klass, chunk_ids):
    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_boxes([], chunk_ids=chunk_ids)

    assert exc.value.status_code == 422
    assert exc.value.detail == loggers.ROOM_INVALID_CHUNK_IDS


@pytest.mark.anyio
async def test_get_room_document_boxes_bad_context_refs(hr_klass):
    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_boxes([], chunk_ids=["c1"], context_refs="not json")

    assert exc.value.status_code == 422
    assert exc.value.detail == loggers.ROOM_INVALID_CONTEXT_REFS


@pytest.mark.anyio
async def test_get_room_document_boxes_unknown_room(hr_klass):
    deps = _deps(w_room=False)

    with pytest.raises(fastapi.HTTPException) as exc:
        await room_documents_views.get_room_document_boxes(
            room_id=ROOM_ID,
            document_id=DOCUMENT_ID,
            chunk_ids=["c1"],
            context_refs=None,
            database=None,
            **deps,
        )

    assert exc.value.status_code == 404


@pytest.mark.anyio
async def test_get_room_document_boxes_unknown_chunks(hr_klass, audit_records):
    rag = _boxes_rag([_chunk("c1", [])], _owner(None))
    _use(hr_klass, [rag])

    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_boxes([rag], chunk_ids=["c1", "c2"])

    assert exc.value.status_code == 404
    assert exc.value.detail == f"{loggers.ROOM_UNKNOWN_CHUNK_ID}: c1, c2"
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_BOXES
    assert record.reason == loggers.ROOM_UNKNOWN_CHUNK_ID


@pytest.mark.anyio
@pytest.mark.parametrize("w_stored", [False, True])
async def test_get_room_document_boxes_no_docling(
    hr_klass, audit_records, w_stored
):
    owner = _owner(None)

    if w_stored:
        stored = mock.Mock()
        stored.get_docling_document.return_value = None
        owner.document_repository.get_docling_data.return_value = stored

    rag = _boxes_rag([_chunk("c1", ["#/texts/0"])], owner)
    _use(hr_klass, [rag])

    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_boxes([rag], chunk_ids=["c1"])

    assert exc.value.status_code == 404
    assert exc.value.detail == (
        f"{loggers.ROOM_DOCUMENT_BOXES_NOT_AVAILABLE}: {DOCUMENT_ID}"
    )
    (record,) = _rag_records(audit_records)
    assert record.db_path == "/db/0"


@pytest.mark.anyio
async def test_get_room_document_boxes(hr_klass, audit_records):
    docling_doc = _docling(
        (1, _bbox(10, 700, 300, 650)),  # texts/0: chunk c1
        (1, _bbox(10, 640, 300, 600)),  # texts/1: chunk c2 (merged hit)
        (2, _bbox(20, 500, 200, 450)),  # texts/2: context only
    )
    owner = _owner(docling_doc)
    chunks = [_chunk("c1", ["#/texts/0"]), _chunk("c2", ["#/texts/1"])]
    rag = _boxes_rag(chunks, owner, names=("other", DATABASE))
    _use(hr_klass, [_rag(names=()), rag])

    result = await _get_boxes(
        [None, rag],
        chunk_ids=["c1", "c2", "c1"],
        context_refs=json.dumps(
            [
                "#/texts/0",
                "#/texts/1",
                "#/texts/2",
                "#/texts/3",
                "#/texts/99",
            ]
        ),
        database=DATABASE,
    )

    assert result == models.DocumentBoxes(
        source=models.RAGSource(source_type="agent", name=None),
        database=DATABASE,
        document_id=DOCUMENT_ID,
        anchor=[
            models.PassageBox(page=1, left=10, top=700, right=300, bottom=650),
            models.PassageBox(page=1, left=10, top=640, right=300, bottom=600),
        ],
        context=[
            models.PassageBox(page=2, left=20, top=500, right=200, bottom=450),
        ],
    )
    rag.clients_covering.assert_awaited_once_with([DATABASE])
    # Every box is bottom-left already: no original is loaded.
    owner.document_repository.get_original.assert_not_awaited()
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_BOXES
    assert record.db_path == "/db/1"
    assert record.selector == ["c1", "c2"]
    assert record.result_refs == [DOCUMENT_ID]


@pytest.mark.anyio
@pytest.mark.parametrize("sizes_from", ["structure", "original", "none"])
async def test_get_room_document_boxes_top_left(hr_klass, sizes_from):
    top_left = docling_base.CoordOrigin.TOPLEFT
    docling_doc = _docling(
        (1, _bbox(10, 100, 300, 150, top_left)),
        (2, _bbox(10, 100, 300, 150, top_left)),
    )
    owner = _top_left_owner(docling_doc, sizes_from)
    rag = _boxes_rag([_chunk("c1", ["#/texts/0", "#/texts/1"])], owner)
    _use(hr_klass, [rag])

    result = await _get_boxes([rag], chunk_ids=["c1"])

    assert result.anchor == TOP_LEFT_BOXES[sizes_from]
    assert result.context == []
    _assert_original_loaded(owner, sizes_from)


# ----------------------------------------------------------------------------
#   GET /v1/rooms/{room_id}/documents/{document_id}/text
# ----------------------------------------------------------------------------


def _prov(page_no, bbox, charspan=(0, 0)):
    return docling_document.ProvenanceItem(
        page_no=page_no, bbox=bbox, charspan=charspan
    )


def _table_data():
    return docling_document.TableData(
        num_rows=1,
        num_cols=1,
        table_cells=[
            docling_document.TableCell(
                text="cell",
                start_row_offset_idx=0,
                end_row_offset_idx=1,
                start_col_offset_idx=0,
                end_col_offset_idx=1,
            )
        ],
    )


def test__text_parts():
    doc = docling_document.DoclingDocument(name="notes")
    labels = docling_labels.DocItemLabel
    header = doc.add_text(
        label=labels.PAGE_HEADER,
        text="Field notes",
        prov=_prov(1, _bbox(10, 790, 100, 780)),
        content_layer=docling_document.ContentLayer.FURNITURE,
    )
    heading = doc.add_heading(
        text="Chunking", prov=_prov(1, _bbox(10, 760, 200, 740))
    )
    # One page: its 'text', not its 'orig'
    body = doc.add_text(
        label=labels.TEXT,
        text="cleaned",
        orig="clean-\ned",
        prov=_prov(1, _bbox(10, 700, 300, 650), (0, 9)),
    )

    parts = list(room_documents_views._text_parts(doc))

    assert parts == [
        (header.prov[0], "page_header", "Field notes"),
        (heading.prov[0], "section_header", "Chunking"),
        (body.prov[0], "text", "cleaned"),
    ]


def test__text_parts_nothing_to_show():
    doc = docling_document.DoclingDocument(name="notes")
    labels = docling_labels.DocItemLabel
    doc.add_text(label=labels.TEXT, text="no prov")
    doc.add_text(
        label=labels.TEXT,
        text="   ",
        prov=_prov(1, _bbox(10, 640, 300, 600)),
    )
    doc.add_picture(prov=_prov(1, _bbox(10, 590, 300, 400)))

    parts = list(room_documents_views._text_parts(doc))

    assert parts == []


def test__text_parts_table():
    doc = docling_document.DoclingDocument(name="notes")
    table = doc.add_table(
        data=_table_data(), prov=_prov(2, _bbox(10, 390, 300, 300))
    )
    table.prov.append(_prov(3, _bbox(10, 790, 300, 700)))

    parts = list(room_documents_views._text_parts(doc))

    assert parts == [(table.prov[0], "table", "| cell   |\n|--------|")]


@pytest.mark.parametrize(
    "text, orig, spans, exp_parts",
    [
        (  # the spans index 'orig', which 'text' has dehyphenated
            "first half second half",
            "first half sec-\nond half",
            [(0, 11), (11, 24)],
            [(0, "first half "), (1, "sec-\nond half")],
        ),
        (  # no span set: the whole text, once, on its first page
            "whole text",
            "whole text",
            [(0, 0), (0, 0)],
            [(0, "whole text")],
        ),
        (  # one span set: its page only
            "spanned",
            "spanned",
            [(0, 7), (0, 0)],
            [(0, "spanned")],
        ),
        (  # a blank part: nothing on its page
            "first",
            "first\n   ",
            [(0, 5), (5, 9)],
            [(0, "first")],
        ),
    ],
)
def test__text_parts_spanning_pages(text, orig, spans, exp_parts):
    doc = docling_document.DoclingDocument(name="notes")
    provs = [
        _prov(page_no, _bbox(10, 700, 300, 650), span)
        for page_no, span in enumerate(spans, start=1)
    ]
    item = doc.add_text(
        label=docling_labels.DocItemLabel.TEXT,
        text=text,
        orig=orig,
        prov=provs[0],
    )
    item.prov.extend(provs[1:])
    expected = [(item.prov[index], "text", part) for index, part in exp_parts]

    parts = list(room_documents_views._text_parts(doc))

    assert parts == expected


def _ocr_docling():
    """Return a document whose text runs over three pages

    The last page's box has a top-left origin.
    """
    doc = docling_document.DoclingDocument(name="notes")
    labels = docling_labels.DocItemLabel
    doc.add_text(
        label=labels.PAGE_HEADER,
        text="Field notes",
        prov=_prov(1, _bbox(10, 790, 100, 780)),
        content_layer=docling_document.ContentLayer.FURNITURE,
    )
    doc.add_heading(text="Chunking", prov=_prov(1, _bbox(10, 760, 200, 740)))
    spanning = doc.add_text(
        label=labels.TEXT,
        text="first half second half",
        prov=_prov(1, _bbox(10, 100, 300, 50), (0, 11)),
    )
    spanning.prov.append(_prov(2, _bbox(10, 700, 300, 650), (11, 22)))
    doc.add_table(data=_table_data(), prov=_prov(2, _bbox(10, 390, 300, 300)))
    doc.add_text(
        label=labels.TEXT,
        text="top left",
        prov=_prov(
            3,
            _bbox(10, 100, 300, 150, docling_base.CoordOrigin.TOPLEFT),
            (0, 8),
        ),
    )
    return doc


def _text_rag(owner, names=(DATABASE,)):
    rag = _rag(
        names=names,
        documents={(DATABASE, DOCUMENT_ID): _document("file:///notes.pdf")},
    )
    rag.clients_covering.return_value = [owner]
    return rag


async def _get_text(rags, **kwargs):
    deps = _deps(rags=rags)
    result = await room_documents_views.get_room_document_text(
        room_id=ROOM_ID,
        document_id=DOCUMENT_ID,
        **({"database": None} | kwargs),
        **deps,
    )
    return result, deps


@pytest.mark.anyio
async def test_get_room_document_text_unknown_room(hr_klass, audit_records):
    with pytest.raises(fastapi.HTTPException) as exc:
        await room_documents_views.get_room_document_text(
            room_id=ROOM_ID, document_id=DOCUMENT_ID, **_deps(w_room=False)
        )

    assert exc.value.status_code == 404
    assert exc.value.detail == f"{loggers.ROOM_UNKNOWN_ROOM_ID}: {ROOM_ID}"
    assert _rag_records(audit_records) == []


@pytest.mark.anyio
@pytest.mark.parametrize("w_database", [None, "other"])
async def test_get_room_document_text_unknown_document(
    hr_klass, audit_records, w_database
):
    # The document is only in DATABASE: unasked when "other" is named.
    rags = [_rag(), _text_rag(_owner(None), names=("other", DATABASE))]
    if w_database is None:
        rags[1] = _rag(names=("other", DATABASE))
    _use(hr_klass, rags)

    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_text(rags, database=w_database)

    assert exc.value.status_code == 404
    assert exc.value.detail == (
        f"{loggers.ROOM_UNKNOWN_DOCUMENT_ID}: {DOCUMENT_ID}"
    )
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_TEXT
    assert record.db_path is None
    assert record.reason == loggers.ROOM_UNKNOWN_DOCUMENT_ID


@pytest.mark.anyio
@pytest.mark.parametrize("w_stored", [False, True])
async def test_get_room_document_text_no_docling(
    hr_klass, audit_records, w_stored
):
    owner = _owner(None)

    if w_stored:
        stored = mock.Mock()
        stored.get_docling_document.return_value = None
        owner.document_repository.get_docling_data.return_value = stored

    rag = _text_rag(owner)
    _use(hr_klass, [rag])

    with pytest.raises(fastapi.HTTPException) as exc:
        await _get_text([rag])

    assert exc.value.status_code == 404
    assert exc.value.detail == (
        f"{loggers.ROOM_DOCUMENT_TEXT_NOT_AVAILABLE}: {DOCUMENT_ID}"
    )
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_TEXT
    assert record.db_path == "/db/0"
    assert record.reason == loggers.ROOM_DOCUMENT_TEXT_NOT_AVAILABLE


@pytest.mark.anyio
@pytest.mark.parametrize("sizes_from", ["structure", "original", "none"])
async def test_get_room_document_text(hr_klass, audit_records, sizes_from):
    docling_doc = _ocr_docling()

    if sizes_from == "structure":
        _size_pages(docling_doc, {1: 800, 2: 800, 3: 800})

    original = _pdf(800, 800, 800) if sizes_from == "original" else None
    owner = _owner(docling_doc, original=original)
    rag = _text_rag(owner, names=("other", DATABASE))
    _use(hr_klass, [_rag(names=()), rag])

    result, deps = await _get_text([None, rag], database=DATABASE)

    def block(page, box, text, label="text"):
        left, top, right, bottom = box
        return models.TextBlock(
            page=page,
            left=left,
            top=top,
            right=right,
            bottom=bottom,
            text=text,
            label=label,
        )

    expected = [
        block(1, (10, 790, 100, 780), "Field notes", "page_header"),
        block(1, (10, 760, 200, 740), "Chunking", "section_header"),
        block(1, (10, 100, 300, 50), "first half "),
        block(2, (10, 700, 300, 650), "second half"),
        block(2, (10, 390, 300, 300), "| cell   |\n|--------|", "table"),
    ]

    if sizes_from != "none":
        expected.append(block(3, (10, 700, 300, 650), "top left"))

    assert result == models.DocumentText(
        source=models.RAGSource(source_type="agent", name=None),
        database=DATABASE,
        document_id=DOCUMENT_ID,
        blocks=expected,
    )
    rag.clients_covering.assert_awaited_once_with([DATABASE])
    _assert_original_loaded(owner, sizes_from)
    (record,) = _rag_records(audit_records)
    assert record.action == loggers.AUDIT_RAG_ACTION_DOC_TEXT
    assert record.db_path == "/db/1"
    assert record.selector == DOCUMENT_ID
    assert record.result_refs == ["file:///notes.pdf"]
    deps["the_logger"].debug.assert_called_once_with(
        loggers.ROOM_GET_DOCUMENT_TEXT
    )


@pytest.mark.anyio
async def test_get_room_document_text_bottom_left_only(hr_klass):
    owner = _owner(_docling((1, _bbox(10, 700, 300, 650))))
    rag = _text_rag(owner)
    _use(hr_klass, [rag])

    result, _ = await _get_text([rag])

    assert [(b.page, b.text) for b in result.blocks] == [(1, "text")]
    owner.document_repository.get_original.assert_not_awaited()
