from types import SimpleNamespace

from infra.source.mapping.block_artifacts import collect_pdf_text_items


class FakeBBox:
    def __init__(self, left: float, top: float, right: float, bottom: float) -> None:
        self.l = left
        self.t = top
        self.r = right
        self.b = bottom


class FakeTextItem:
    def __init__(self, text: str, label: str, bbox: FakeBBox) -> None:
        self.text = text
        self.label = label
        self.prov = [SimpleNamespace(page_no=1, bbox=bbox)]


class FakeCaptionRef:
    def __init__(self, cref: str) -> None:
        self.cref = cref


def test_collect_pdf_text_items_removes_page_furniture_and_preserves_caption():
    document = SimpleNamespace(
        texts=[
            FakeTextItem("Journal title", "page_header", FakeBBox(10, 100, 100, 90)),
            FakeTextItem(
                "17 mA produced the lowest porosity.",
                "text",
                FakeBBox(10, 80, 100, 70),
            ),
            FakeTextItem("1", "page_footer", FakeBBox(10, 20, 100, 10)),
            FakeTextItem(
                "Figure 1. Sample layout.",
                "page_footer",
                FakeBBox(10, 60, 100, 50),
            ),
        ],
        pictures=[
            SimpleNamespace(
                prov=[],
                captions=[FakeCaptionRef("#/texts/3")],
            )
        ],
        tables=[],
    )

    items = collect_pdf_text_items(document)

    assert [item["text"] for item in items] == [
        "17 mA produced the lowest porosity.",
        "Figure 1. Sample layout.",
    ]


def test_collect_pdf_text_items_splits_table_overlapping_heading_and_body():
    document = SimpleNamespace(
        texts=[
            FakeTextItem(
                "Journal Pre-proof Grade 23 Grade 5 3.2. Microstructure "
                "The microstructure of the four conditions is presented in Fig. 3.",
                "text",
                FakeBBox(100, 760, 870, 350),
            )
        ],
        tables=[
            SimpleNamespace(
                prov=[SimpleNamespace(page_no=1, bbox=FakeBBox(100, 700, 800, 400))],
                captions=[],
            )
        ],
        pictures=[],
    )

    items = collect_pdf_text_items(document)

    assert [item["label"] for item in items] == ["section_header", "text"]
    assert items[0]["text"] == "3.2. Microstructure"
    assert items[1]["text"].startswith("The microstructure")
    assert items[0]["source_ref"] == "#/texts/0"
    assert items[1]["source_ref"] == "#/texts/0"


def test_collect_pdf_text_items_preserves_heading_like_text_without_table_region():
    document = SimpleNamespace(
        texts=[
            FakeTextItem(
                "3.2. Microstructure The microstructure remains unchanged.",
                "text",
                FakeBBox(100, 760, 870, 350),
            )
        ],
        tables=[],
        pictures=[],
    )

    items = collect_pdf_text_items(document)

    assert len(items) == 1
    assert items[0]["text"] == document.texts[0].text
    assert "source_ref" not in items[0]
