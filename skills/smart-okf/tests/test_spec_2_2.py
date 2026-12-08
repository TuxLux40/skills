"""smart-okf 2.2.0 spec: fact-check scope, non-blocking marks, boilerplate pointers, health backlog."""

from pathlib import Path

from app.services.gating import GatingRules, is_boilerplate, needs_fact_check
from app.services.ingest import ingest_folder, local_backlog_path


class _Client:
    def __init__(self) -> None:
        self.extract_calls = 0
        self.verify_calls = 0
        self.summary_calls = 0

    def extract_structured(self, raw_text: str, context: str = "") -> str:
        self.extract_calls += 1
        return f"---\ntype: Fact\n---\n\nExtracted: {raw_text.strip()}"

    def summarize_sections(self, merged_sections: str) -> str:
        self.summary_calls += 1
        return ""

    def verify_facts(self, source_text: str, extracted_markdown: str, *, max_tokens: int | None = None) -> str:
        self.verify_calls += 1
        return "FLAGGED: made up a number"


def test_fact_check_scope_is_contracts_notices_and_invoices() -> None:
    rules = GatingRules()
    assert needs_fact_check("Wohnungen/2020--Mietvertrag_X.pdf", rules)
    assert needs_fact_check("Behoerden/2021--Steuerbescheid.pdf", rules)
    assert needs_fact_check("Finanzen/2022--Stromrechnung_EON.pdf", rules)
    assert not needs_fact_check("Gesundheit/2022--Arztbrief.pdf", rules)
    assert not needs_fact_check("Wohnungen/Nebenkostenabrechnung/2021--Betriebskostenabrechnung.pdf", rules)


def test_fact_check_runs_only_for_in_scope_documents(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "2020--Mietvertrag.txt").write_text("Mietvertrag Inhalt", encoding="utf-8")
    (folder / "2020--Notiz.txt").write_text("Eine Notiz", encoding="utf-8")
    client = _Client()

    result = ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    assert client.extract_calls == 2
    assert client.verify_calls == 1
    assert [path.name for path, _ in result.flagged] == ["2020--Mietvertrag.txt"]


def test_flagged_fact_check_marks_but_never_blocks_even_with_skip(tmp_path: Path) -> None:
    folder = tmp_path / "docs"
    folder.mkdir()
    (folder / "2021--Rechnung.txt").write_text("Rechnung Inhalt", encoding="utf-8")

    result = ingest_folder(str(tmp_path), client=_Client(), on_flagged="skip")  # type: ignore[arg-type]

    text = (folder / "docs.md").read_text(encoding="utf-8")
    assert "Extracted: Rechnung Inhalt" in text
    assert "_Verification: FLAGGED — made up a number_" in text
    assert not any("held back" in reason for _, reason in result.skipped)


def test_boilerplate_is_transcribed_and_gets_a_pointer_only(tmp_path: Path) -> None:
    rules = GatingRules()
    assert is_boilerplate("Versicherungen/AGB/agb.pdf", rules)
    assert is_boilerplate("Versicherungen/Versicherungsbedingungen/x.pdf", rules)
    assert not is_boilerplate("Finanzen/2021--Zustimmung_neue_Bedingungen_und_Preise.pdf", rules)

    folder = tmp_path / "Versicherungen" / "AGB"
    folder.mkdir(parents=True)
    (folder / "2020--AGB_Anbieter.txt").write_text("Allgemeine Geschaeftsbedingungen Text", encoding="utf-8")
    client = _Client()

    result = ingest_folder(str(tmp_path), client=client)  # type: ignore[arg-type]

    assert client.extract_calls == 0
    assert client.verify_calls == 0
    assert client.summary_calls == 0
    assert (tmp_path / ".okf-transcripts" / "Versicherungen" / "AGB" / "2020--AGB_Anbieter.txt.txt").is_file()
    text = (folder / "AGB.md").read_text(encoding="utf-8")
    assert "_Boilerplate:" in text
    assert ".okf-transcripts/Versicherungen/AGB/2020--AGB_Anbieter.txt.txt" in text
    assert "Extracted:" not in text
    assert result.flagged == []


def test_health_documents_are_only_filed_and_added_to_backlog_when_cloud_is_off(tmp_path: Path) -> None:
    health = tmp_path / "Gesundheit" / "Sportmedizin"
    health.mkdir(parents=True)
    (health / "befund.txt").write_text("Befund", encoding="utf-8")
    other = tmp_path / "Finanzen"
    other.mkdir()
    (other / "konto.txt").write_text("Konto", encoding="utf-8")
    client = _Client()

    rules = GatingRules(health_cloud=False, health_folders=["Gesundheit"])
    result = ingest_folder(str(tmp_path), client=client, rules=rules)  # type: ignore[arg-type]

    assert client.extract_calls == 1
    assert result.health_backlog == ["Gesundheit/Sportmedizin/befund.txt"]
    backlog = local_backlog_path(tmp_path).read_text(encoding="utf-8").splitlines()
    assert backlog == ["Gesundheit/Sportmedizin/befund.txt"]
    assert not (tmp_path / ".okf-transcripts" / "Gesundheit").exists()
    assert not (health / "Sportmedizin.md").exists()

    # Second run: no duplicates in the backlog.
    ingest_folder(str(tmp_path), client=_Client(), rules=rules)  # type: ignore[arg-type]
    assert local_backlog_path(tmp_path).read_text(encoding="utf-8").splitlines() == [
        "Gesundheit/Sportmedizin/befund.txt"
    ]


def test_health_documents_are_normal_when_cloud_is_on(tmp_path: Path) -> None:
    health = tmp_path / "Gesundheit"
    health.mkdir()
    (health / "befund.txt").write_text("Befund", encoding="utf-8")
    client = _Client()

    ingest_folder(str(tmp_path), client=client, rules=GatingRules(health_folders=["Gesundheit"]))  # type: ignore[arg-type]

    assert client.extract_calls == 1
    assert not local_backlog_path(tmp_path).exists()


def test_case_link_is_added_automatically_and_reported(tmp_path: Path) -> None:
    folder = tmp_path / "Finanzen"
    folder.mkdir()
    (folder / "vertrag.txt").write_text("Vertrag 123456", encoding="utf-8")
    matters = tmp_path / "matters"
    matters.mkdir()
    (matters / "matter-123456.md").write_text(
        "---\ntype: Matter\ntitle: Matter 123456\ntags:\n- '123456'\nsources: []\n---\n\n## Involved aggregates\n",
        encoding="utf-8",
    )

    class _IdClient(_Client):
        def extract_structured(self, raw_text: str, context: str = "") -> str:
            self.extract_calls += 1
            return "---\ntype: Fact\nidentifiers:\n  vertragsnummer:\n  - '123456'\n---\n\nExtracted: Vertrag 123456"

    result = ingest_folder(str(tmp_path), client=_IdClient())  # type: ignore[arg-type]

    assert result.case_links == ["Finanzen/Finanzen.md -> matters/matter-123456.md"]
    text = (folder / "Finanzen.md").read_text(encoding="utf-8")
    assert "## Related cases" in text
    assert "[matter-123456](../matters/matter-123456.md)" in text
