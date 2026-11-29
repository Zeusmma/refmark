"""Offline tests: a fake index client stands in for OpenAlex / Crossref / Open Library."""
import json

import docx
import pytest

from refmark import cli
from refmark.crosscheck import check_citations, find_duplicates
from refmark.check import (MISMATCH, NOT_FOUND, RETRACTED, STANDARD, UNCHECKED, VERIFIED, WEB,
                           Result, check_all, check_reference, is_standard, lead_author)
from refmark.docio import find_references_docx, find_references_text, is_heading_text
from refmark.parse import parse_reference, title_similarity
from refmark.sources import Client, LookupError_, Work

DEEP = Work("openalex", "Deep learning", 2015, ["LeCun", "Bengio", "Hinton"], "10.1038/nature14539", "Nature")
ADAM = Work("openalex", "Adam: A Method for Stochastic Optimization", 2014, ["Kingma", "Ba"], "10.48550/arxiv.1412.6980")
BERT = Work("openalex", "BERT: Pre-training of Deep Bidirectional Transformers for Language Understanding", 2018,
            ["Devlin", "Chang", "Lee", "Toutanova"])
WAKE = Work("openalex", "RETRACTED: Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive "
            "developmental disorder in children", 1998, ["Wakefield", "Murch", "Anthony"],
            "10.1016/s0140-6736(97)11096-0", retracted=True)
BOOK = Work("openlibrary", "The Oxford Clinical Handbook, 6th edition", 2015, ["Hunter", "Self", "Read"])
GPT4 = Work("openalex", "GPT-4 Technical Report", 2023, ["OpenAI", "Achiam", "Adler"], "10.48550/arxiv.2303.08774")


class FakeClient:
    def __init__(self, fail=False):
        self.fail = fail
        self.dois = {w.doi: w for w in (DEEP, ADAM, WAKE, GPT4) if w.doi}
        self.papers = [DEEP, ADAM, BERT, WAKE, GPT4]

    def _maybe_fail(self):
        if self.fail:
            raise LookupError_("offline")

    def openalex_doi(self, doi):
        self._maybe_fail()
        w = self.dois.get(doi.lower())
        return Work(**w.to_dict()) if w else None

    warnings = []

    def crossref_doi(self, doi):
        return self.openalex_doi(doi)

    def datacite_doi(self, doi):
        return None

    def openalex_search(self, q):
        self._maybe_fail()
        return [Work(**w.to_dict()) for w in self.papers if title_similarity(q, w.title) > 0.3]

    def crossref_search(self, q):
        return []

    def arxiv_search(self, title):
        return []

    def openlibrary_search(self, title):
        return [BOOK] if "clinical" in title.lower() else []

    def url_alive(self, url):
        return "dead" not in url

    def save_cache(self):
        pass


def check(raw):
    return check_reference(parse_reference(raw, 1), FakeClient())


# --- parsing ---------------------------------------------------------------
@pytest.mark.parametrize("raw,doi,year,title", [
    ("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature, 521(7553), 436–444. "
     "https://doi.org/10.1038/nature14539", "10.1038/nature14539", 2015, "Deep learning"),
    ('[2] A. Vaswani, N. Shazeer, "Attention is all you need," in NeurIPS, 2017.', None, 2017,
     "Attention is all you need"),
    ('Smith, John. "A Study of Things in Context." Journal of Stuff, vol. 3, 2019, pp. 1-9.', None, 2019,
     "A Study of Things in Context"),
    ("Wakefield, A. J. (1998). Ileal hyperplasia in children. The Lancet. doi:10.1016/S0140-6736(97)11096-0.",
     "10.1016/s0140-6736(97)11096-0", 1998, "Ileal hyperplasia in children"),
    ("Kim, H. (2020, May 3). A dated web article title here. Blog.", None, 2020, "A dated web article title here"),
])
def test_parse_styles(raw, doi, year, title):
    r = parse_reference(raw)
    assert (r.doi, r.year, r.title) == (doi, year, title)


def test_parse_arxiv_and_url():
    r = parse_reference("OpenAI. (2023). GPT-4 technical report. arXiv:2303.08774v3. https://example.org/x.")
    assert r.arxiv == "2303.08774" and r.url == "https://example.org/x"


def test_edition_does_not_break_title_match():
    assert title_similarity("The Oxford clinical handbook (6th ed.)", "The Oxford Clinical Handbook, 6th edition") == 1.0


def test_lead_author():
    assert lead_author("LeCun, Y., Bengio, Y. (2015). Deep") == "lecun"
    assert lead_author("[2] A. Vaswani, N. Shazeer, \"Attention\"") == "vaswani"
    assert lead_author("OpenAI. (2023). GPT-4") == "openai"


def test_standards_detected():
    assert is_standard("ISO 14971. Standard Specification for Risk Management of Medical Devices.")
    assert is_standard("Ministry of Transport (2011). JTG E20-2011, Standard Test Methods.")
    assert is_standard("ISO 9001:2015 Quality management systems")
    assert not is_standard("Battery ageing in cold regions. Journal of Power, 2020.")


# --- verdicts --------------------------------------------------------------
def test_verified_by_doi():
    r = check("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature. https://doi.org/10.1038/nature14539")
    assert r.verdict == VERIFIED


def test_doi_of_another_paper_is_mismatch():
    r = check("Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization. ICLR. "
              "https://doi.org/10.1038/nature14539")
    assert r.verdict == MISMATCH and "different paper" in r.reasons[0]


def test_wrong_year_is_mismatch_but_one_year_is_tolerated():
    assert check("Devlin, J., & Chang, M. (2012). BERT: Pre-training of deep bidirectional transformers for "
                 "language understanding. NAACL.").verdict == MISMATCH
    assert check("Devlin, J., & Chang, M. (2019). BERT: Pre-training of deep bidirectional transformers for "
                 "language understanding. NAACL.").verdict == VERIFIED


def test_wrong_authors_is_mismatch():
    r = check("Smith, A., & Jones, B. (2015). Deep learning. Nature. https://doi.org/10.1038/nature14539")
    assert r.verdict == MISMATCH and "authors differ" in r.reasons[0]


def test_retracted():
    r = check("Wakefield, A. J. (1998). Ileal-lymphoid-nodular hyperplasia. The Lancet. "
              "https://doi.org/10.1016/S0140-6736(97)11096-0")
    assert r.verdict == RETRACTED


def test_invented_reference_not_found():
    r = check("Thompson, R. J. (2021). Neural scaffolding of adaptive protein folding prediction under cryogenic "
              "loads. Journal of Computational Intelligence, 14(3). https://doi.org/10.1016/j.jti.2021.03.017")
    assert r.verdict == NOT_FOUND and "does not resolve" in r.reasons[0]


def test_short_index_title_does_not_verify_a_longer_fake():
    r = check("Brown, Q. (2015). Deep learning for frozen-soil crack mapping in alpine tunnels. Tunnelling 9(2).")
    assert r.verdict == NOT_FOUND


def test_group_author_and_arxiv():
    assert check("OpenAI. (2023). GPT-4 technical report. arXiv:2303.08774.").verdict == VERIFIED


def test_book_via_openlibrary():
    assert check("Hunter, R. N., Self, A., & Read, J. (2015). The Oxford clinical handbook (6th ed.). "
                 "ICE Publishing.").verdict == VERIFIED


def test_web_sources():
    def chk(raw, urls):
        return check_reference(parse_reference(raw, 1), FakeClient(), check_urls=urls)
    # links are not opened unless asked: opening them reveals the user's IP to the site
    r = chk("World Bank. (2020). Rivers report page. https://worldbank.org/dead", False)
    assert r.verdict == WEB and "not opened" in r.reasons[0]
    assert chk("World Bank. (2020). Rivers report page. https://worldbank.org/live", True).verdict == WEB
    assert chk("World Bank. (2020). Rivers report page. https://worldbank.org/dead", True).verdict == NOT_FOUND


def test_private_addresses_are_never_fetched():
    assert not Client._public_host("http://169.254.169.254/latest/meta-data/")
    assert not Client._public_host("http://localhost:8080/admin")
    assert not Client._public_host("http://10.0.0.5/x")
    assert not Client._public_host("file:///etc/passwd")
    assert Client(cache_dir=False).url_alive("http://127.0.0.1/") is None


# --- findings from the independent review -------------------------------------
def test_fake_title_extending_a_real_short_title_is_not_verified():
    # real "Deep learning" by LeCun et al.; a fabricated paper reuses the real authors and a longer title
    r = check("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning for fake crystal healing in quantum "
              "tarot readings. Nature, 521, 436.")
    assert r.verdict != VERIFIED


def test_invented_second_half_after_a_real_short_index_title_is_not_verified():
    class Short(FakeClient):  # an index record that lost its subtitle
        def crossref_search(self, q):
            return [Work("crossref", "Challenges of supply chain finance", 2013, ["More", "Basu"])]
    r = check_reference(parse_reference("More, D., Basu, P. (2013). Challenges of supply chain finance: A detailed "
                                        "study and two distinct conformations by disulfide bonds. BPMJ."), Short())
    assert r.verdict != VERIFIED


def test_crossref_subtitle_field_is_joined():
    w = Client._from_crossref({"title": ["Challenges of supply chain finance"],
                               "subtitle": ["A detailed study"], "issued": {"date-parts": [[2013]]}})
    assert w.title == "Challenges of supply chain finance: A detailed study" and w.year == 2013


def test_ieee_title_with_inner_quotes():
    r = parse_reference('[45] P. M. Ward, "From the 1960s to the "New Poverty" of Today: A Forum," LARR, 2004.')
    assert r.title == 'From the 1960s to the "New Poverty" of Today: A Forum' and r.year == 2004


def test_subtitle_still_matches():
    from refmark.parse import subtitle_match
    assert subtitle_match("Deep residual learning", "Deep residual learning: image recognition at scale")
    assert not subtitle_match("Deep residual learning", "Deep residual learning for martian telepathy")


def test_right_first_author_with_invented_coauthors_is_mismatch():
    r = check("LeCun, Y., FakeAuthor, X., & Bogus, Z. (2015). Deep learning. Nature. "
              "https://doi.org/10.1038/nature14539")
    assert r.verdict == MISMATCH


def test_index_stub_without_authors_or_year_cannot_verify():
    class Stub(FakeClient):
        def crossref_search(self, q):
            return [Work("crossref", "Attention is all you need", None, [])]
    r = check_reference(parse_reference("Smith, J., & Doe, A. (1999). Attention is all you need. Fake J."), Stub())
    assert r.verdict != VERIFIED


@pytest.mark.parametrize("raw,title,year", [
    ("[1] A. Vaswani, N. Shazeer, and I. Polosukhin. Attention is all you need. In Advances in Neural "
     "Information Processing Systems, pages 5998–6008, 2017.", "Attention is all you need", 2017),
    ("LeCun Y, Bengio Y, Hinton G. Deep learning. Nature. 2015;521:436-44.", "Deep learning", 2015),
    ("Smith, J. (2020). A study of U.S. policy on climate. Nature, 3, 1-2.", "A study of U.S. policy on climate", 2020),
    ("Smith, John. 2019. The politics of 1850–1920 industrial growth. Chicago: UCP.",
     "The politics of 1850–1920 industrial growth", 2019),
    ('[36] Y. Qiu, "Upper-Ocean Response to Cyclone Phailin (2013) over the Bay," GRL, 2019.',
     "Upper-Ocean Response to Cyclone Phailin (2013) over the Bay", 2019),
])
def test_parse_unquoted_and_tricky_styles(raw, title, year):
    r = parse_reference(raw)
    assert (r.title, r.year) == (title, year)


def test_swapped_given_and_family_names_in_crossref():
    class Swapped(FakeClient):
        def crossref_search(self, q):
            return [Work("crossref", "Research on waterproof coatings for steel ship hulls", 2025,
                         ["Biao", "Jie", "Songqiang"], given=["Huang", "Shi", "Chen"])]
    r = check_reference(parse_reference("Huang, B., Shi, J., & Chen, S. (2025). Research on waterproof coatings "
                                        "for steel ship hulls. Sci. Rep."), Swapped())
    assert r.verdict == VERIFIED


# --- findings from the second review --------------------------------------------
def test_two_letter_coauthors_are_counted():
    r = check("LeCun, Y., Li, X., & Wu, Z. (2015). Deep learning. Nature. https://doi.org/10.1038/nature14539")
    assert r.verdict == MISMATCH


def test_record_without_authors_or_year_is_not_verified():
    class NoAuthors(FakeClient):
        def crossref_search(self, q):
            return [Work("crossref", "Global report on tuberculosis", 2015, [])]
    r = check_reference(parse_reference("Fake, X. (2015). Global report on tuberculosis. WHO."), NoAuthors())
    assert r.verdict == MISMATCH and "no authors" in r.reasons[0]

    class NoYear(FakeClient):
        def crossref_search(self, q):
            return [Work("crossref", "Global report on tuberculosis", None, ["Fake"])]
    r = check_reference(parse_reference("Fake, X. (1999). Global report on tuberculosis. WHO."), NoYear())
    assert r.verdict == MISMATCH


def test_swap_fallback_needs_all_given_names():
    class Partial(FakeClient):
        def crossref_search(self, q):
            return [Work("crossref", "Global report on health in cities", 2020, ["WHO", "Smith", "Jones"],
                         given=["", "", "May"])]
    r = check_reference(parse_reference("Bogus, X., & Fraud, Y. (2020). Global report on health in cities. "
                                        "May issue."), Partial())
    assert r.verdict != VERIFIED


def test_unparsed_title_with_real_doi_and_scattered_words_is_not_verified():
    r = check("LeCun, Y., Bengio, Y., Hinton, G., Quantum tarot crystal healing for deep learning applications, "
              "Nature, 2015, https://doi.org/10.1038/nature14539")
    assert r.verdict != VERIFIED


def test_unparsed_title_must_end_where_the_real_title_ends():
    from refmark.check import _bounded_title_in
    assert _bounded_title_in("Deep learning in nature", "LeCun, Y., Hinton, G., Deep learning in nature, 2015.")
    assert not _bounded_title_in("Deep learning in nature",
                                 "LeCun, Y., Hinton, G., Deep learning in nature for quantum tarot, 2015.")


def test_initials_after_surname_end_the_author_block():
    r = parse_reference("Smith, J. A. Deep learning in medicine. Nature, 2015.")
    assert (r.title, r.year) == ("Deep learning in medicine", 2015)
    assert parse_reference("J. R. Quinlan. Induction of decision trees. Machine Learning, 1986.").title == \
        "Induction of decision trees"
    assert parse_reference("D. P. Kingma and J. Ba. Adam: A method for stochastic optimization. In ICLR, 2015."
                           ).title == "Adam: A method for stochastic optimization"


def test_text_input_stops_at_next_section():
    text = ("# Paper\n\n## References\n\n" + "\n\n".join(REFS) +
            "\n\n## Funding\n\nGrant 2021-778 from the Secret Agency, project 2022.\n")
    assert [loc.ref.raw for loc in find_references_text(text)] == REFS


def test_docx_stops_at_unstyled_section_and_skips_prose(tmp_path):
    d = docx.Document()
    d.add_heading("References", 1)
    for r in REFS:
        d.add_paragraph(r)
    d.add_paragraph("Data availability")  # unstyled heading
    d.add_paragraph("Raw data from 2023 are available on request from the author.")
    p = tmp_path / "s.docx"
    d.save(str(p))
    located, _ = find_references_docx(docx.Document(str(p)))
    assert [loc.ref.raw for loc in located] == REFS


def test_word_bibliography_content_control_is_read(tmp_path):
    from docx.oxml import parse_xml
    from docx.oxml.ns import nsdecls
    d = docx.Document()
    d.add_heading("Paper", 0)
    body = d.element.body
    from xml.sax.saxutils import escape
    paras = "".join(f"<w:p><w:r><w:t>{escape(r)}</w:t></w:r></w:p>" for r in REFS)
    sdt = parse_xml(f"<w:sdt {nsdecls('w')}><w:sdtContent>"
                    f"<w:p><w:r><w:t>References</w:t></w:r></w:p>{paras}</w:sdtContent></w:sdt>")
    body.insert(len(body) - 1, sdt)  # before sectPr
    p = tmp_path / "bib.docx"
    d.save(str(p))
    located, heading = find_references_docx(docx.Document(str(p)))
    assert [loc.ref.raw for loc in located] == REFS


def test_non_object_json_is_a_lookup_error(monkeypatch):
    import io
    c = Client(cache_dir=False, )
    c.retries = 0

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False
    import refmark.sources as _src
    monkeypatch.setattr(_src._API, "open", lambda req, timeout=None: Resp(b"[]"))
    with pytest.raises(LookupError_):
        c.get_json("https://api.crossref.org/works?x=1")


# --- findings from the third review ---------------------------------------------
def test_words_added_before_a_real_title_do_not_match():
    from refmark.check import _bounded_title_in
    assert not _bounded_title_in("Deep learning in nature",
                                 "LeCun, Y., Hinton, G., Bogus quantum tarot applications of deep learning in nature, 2015.")


def test_particles_and_middle_initials_in_author_block():
    assert parse_reference("A. van der Vaart. Asymptotic statistics. Cambridge University Press, 1998."
                           ).title == "Asymptotic statistics"
    assert parse_reference("A. B. Smith, C. D. Jones. Deep learning in medicine. Nature, 2015."
                           ).title == "Deep learning in medicine"


def test_chicago_with_long_author_list():
    r = parse_reference("Vaswani, Ashish, Noam Shazeer, Niki Parmar, Jakob Uszkoreit, Llion Jones, Aidan N. Gomez, "
                        "Lukasz Kaiser, and Illia Polosukhin. 2017. Attention is all you need. NeurIPS.")
    assert (r.year, r.title) == (2017, "Attention is all you need")


def test_uppercase_and_between_authors():
    from refmark.check import _cited_author_count
    assert _cited_author_count("LeCun, Y. AND Fakeauthor, X. AND Bogus, Z. (2015). Deep learning.") == 3


def test_messy_index_years_and_cache(tmp_path):
    from refmark.sources import year_of
    assert (year_of("2020-01-01"), year_of(2019), year_of("unknown"), year_of(None)) == (2020, 2019, None, None)
    (tmp_path / "http-cache.json").write_text("[]")
    assert Client(cache_dir=tmp_path)._cache == {}


def test_headingless_prose_file_sends_nothing():
    prose = ("We started the project in 2019 and finished it in 2021 after many delays.\n\n"
             "The budget was approved in 2020, see https://intranet.example/plan for details.\n\n"
             "Nothing here is a reference, it is a private note about the team.\n")
    assert find_references_text(prose) == []
    assert len(find_references_text("\n\n".join(REFS))) == 2  # a bare list of references still works


def test_family_names():
    from refmark.sources import family
    assert family("John Smith Jr.") == "Smith"
    assert family("Martin Luther King III") == "King"
    assert family("Smith, John") == "Smith"
    assert family("OpenAI") == "OpenAI"


def test_crossref_tags_do_not_split_words():
    assert title_similarity("NMR studies of a13C,15N-labeled lipids",
                            "NMR Studies of a<sup>13</sup>C,<sup>15</sup>N-Labeled Lipids") == 1.0


def test_references_inside_a_table_and_body_text_not_swallowed(tmp_path):
    d = docx.Document()
    d.add_heading("References", 1)
    t = d.add_table(rows=2, cols=1)
    t.cell(0, 0).text = REFS[0]
    t.cell(1, 0).text = REFS[1]
    for _ in range(3):
        d.add_paragraph("Confidential discussion paragraph that is long but has no numbers at all in it, ever.")
    d.add_paragraph("Secret plan 2027 with a year that must never be sent to any API.")
    p = tmp_path / "t.docx"
    d.save(str(p))
    located, _ = find_references_docx(docx.Document(str(p)))
    assert [loc.ref.raw for loc in located] == REFS


def test_standard_verdict():
    assert check("ASTM E8. Standard Test Methods for Tension Testing of Metallic Materials.").verdict == STANDARD


def test_duplicate_record_with_wrong_year_does_not_hide_the_clean_one():
    class Dupes(FakeClient):
        def crossref_search(self, q):  # a 2025 re-deposit of the same title comes first
            return [Work("crossref", "Deep learning", 2025, ["LeCun", "Bengio"], "10.65215/x")]
    r = check_reference(parse_reference("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature."), Dupes())
    assert r.verdict == VERIFIED and r.match.year == 2015


def test_openalex_rate_limit_falls_back(monkeypatch):
    from refmark.sources import RateLimited
    c = Client(cache_dir=False)
    monkeypatch.setattr(c, "get_json", lambda url: (_ for _ in ()).throw(RateLimited("429 for 2500 s")))
    assert c.openalex_search("anything") == [] and c.openalex_off and c.warnings


def test_network_failure_is_unchecked_not_fake():
    r = check_reference(parse_reference("Doe, J. (2020). Some title of a paper. Journal."), FakeClient(fail=True))
    assert r.verdict == UNCHECKED


# --- documents ---------------------------------------------------------------
def make_doc(path, refs, heading="References"):
    d = docx.Document()
    d.add_heading("Paper", 0)
    d.add_paragraph("Contents: Introduction, References")  # table of contents mention must be ignored
    d.add_heading("Introduction", 1)
    d.add_paragraph("Body text (LeCun et al., 2015).")
    d.add_heading(heading, 1)
    d.add_paragraph("Datasets")  # sub-heading inside the list
    for r in refs:
        d.add_paragraph(r)
    d.add_heading("Appendix A", 1)
    d.add_paragraph("Not a reference, even though it is long enough and has a year 2020 in it.")
    d.save(str(path))


REFS = [
    "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature. https://doi.org/10.1038/nature14539",
    "Thompson, R. J. (2021). Neural scaffolding of adaptive protein folding prediction. J. Comput. Intell. 14(3).",
]


@pytest.mark.parametrize("heading", ["References", "7. Bibliography", "参考文献", "Список литературы",
                                     "Kaynakça", "Literaturverzeichnis"])
def test_heading_detection(heading):
    assert is_heading_text(heading)


def test_find_references_docx(tmp_path):
    p = tmp_path / "a.docx"
    make_doc(p, REFS)
    located, heading = find_references_docx(docx.Document(str(p)))
    assert heading.text == "References"
    assert [loc.ref.raw for loc in located] == REFS


def test_find_references_text():
    text = "Intro\n\n## References\n\n" + "\n\n".join(REFS) + "\n"
    assert [loc.ref.raw for loc in find_references_text(text)] == REFS


def test_cli_writes_comments_and_json(tmp_path, monkeypatch):
    p = tmp_path / "paper.docx"
    make_doc(p, REFS)
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    rc = cli.main([str(p), "--json", str(tmp_path / "r.json")])
    assert rc == 1  # one problem found
    out = docx.Document(str(tmp_path / "paper.refmark.docx"))
    texts = [c.text for c in out.comments]
    assert len(texts) == 3  # two references + summary on the heading (the body cites only LeCun: 1 of 2)
    assert any("Verified" in t for t in texts) and any("Not found" in t for t in texts)
    assert any(t.startswith("refmark: 2 references") for t in texts)
    report = json.loads((tmp_path / "r.json").read_text())
    assert [r["verdict"] for r in report["references"]] == [VERIFIED, NOT_FOUND]
    assert report["citations"]["style"] == "author-year" and report["citations"]["uncited"] == [2]
    # original document untouched
    assert len(list(docx.Document(str(p)).comments)) == 0


def test_cli_no_reference_list(tmp_path, capsys):
    p = tmp_path / "empty.docx"
    d = docx.Document()
    d.add_paragraph("Nothing here.")
    d.save(str(p))
    assert cli.main([str(p)]) == 2


def test_check_all_keeps_order():
    refs = [parse_reference(r, i) for i, r in enumerate(REFS * 3)]
    res = check_all(refs, FakeClient(), workers=4)
    assert [r.ref.index for r in res] == list(range(6))


def test_client_cache_roundtrip(tmp_path, monkeypatch):
    c = Client(cache_dir=tmp_path)
    c._remember("u", {"a": 1})
    c.save_cache()
    assert Client(cache_dir=tmp_path).get_json("u") == {"a": 1}


def test_online_first_year_counts_but_deposit_year_does_not():
    w = Client._from_crossref({"title": ["A lower bound"], "issued": {"date-parts": [[2011]]},
                               "published-online": {"date-parts": [[2009, 5]]},
                               "created": {"date-parts": [[2015]]}, "author": [{"family": "Bianco"}]})
    assert w.year == 2011 and w.other_years == [2009]

    class Online(FakeClient):
        def crossref_search(self, q):
            return [Work(**w.to_dict())]
    ok = check_reference(parse_reference("Bianco, L. (2009). A lower bound. EJOR."), Online())
    bad = check_reference(parse_reference("Bianco, L. (2015). A lower bound. EJOR."), Online())
    assert ok.verdict == VERIFIED and bad.verdict == MISMATCH


def test_created_year_counts_only_as_earlier_online_first():
    early = Client._from_crossref({"title": ["T"], "issued": {"date-parts": [[2011]]},
                                   "created": {"date-parts": [[2009]]}})
    late = Client._from_crossref({"title": ["T"], "issued": {"date-parts": [[1950]]},
                                  "created": {"date-parts": [[2010]]}})
    assert early.other_years == [2009] and late.other_years == []


# --- whole-document checks: in-text citations, duplicates, notices ------------


def results_for(raws, verdict=VERIFIED):
    return [Result(parse_reference(r, i + 1), verdict) for i, r in enumerate(raws)]


NUMBERED = ["[1] A. Smith, \"One title here,\" J. X, 2019.", "[2] B. Jones, \"Two title here,\" J. X, 2020.",
            "[3] C. Wu, \"Three title here,\" J. X, 2021.", "[4] D. Ali, \"Four title here,\" J. X, 2022."]


def test_numeric_citations_missing_and_uncited():
    rep = check_citations(["As shown in [1], [2-3] and [7].", "Also [2, 3]."], results_for(NUMBERED))
    assert rep.style == "numeric"
    assert [c.text for c in rep.missing] == ["[7]"]
    assert rep.uncited == [3]  # [4] never cited
    assert check_citations(["Range [1-500] is not a list of citations."], results_for(NUMBERED)).style is None


AUTHOR_YEAR = ["LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature.",
               "Van der Berg, A. (2019). Some study of rivers. Journal.",
               "World Health Organization [WHO]. (2020). Global report on rivers. WHO.",
               "Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization. ICLR."]


def test_author_year_citations():
    body = ["Deep nets (see LeCun et al., 2015; Van der Berg, 2019, p. 4) help (WHO, 2020).",
            "Kingma and Ba (2015) proposed Adam. Recently (2020) things changed. Table 2 (2019) lists them.",
            "Ghost work (Rossi & Bianchi, 2018) and Kingma et al. (2016) are cited too (Table 3, 2019)."]
    rep = check_citations(body, results_for(AUTHOR_YEAR))
    assert rep.style == "author-year" and rep.uncited == []
    missing = {c.text: c.missing for c in rep.missing}
    assert set(missing) == {"(Rossi & Bianchi, 2018)", "Kingma et al. (2016)"}
    assert "only for 2015" in missing["Kingma et al. (2016)"]


def test_citation_check_stays_quiet_when_style_not_recognised():
    rep = check_citations(["Nothing cited here (Smith, 2001)."], results_for(AUTHOR_YEAR))
    assert rep.style is None and rep.cites == [] and rep.uncited == []
    assert check_citations([], results_for(AUTHOR_YEAR)).style is None


def test_duplicates():
    a = results_for([AUTHOR_YEAR[0], '[9] Y. LeCun and Y. Bengio, "Deep learning," Nature, 2015.', AUTHOR_YEAR[3]])
    a[0].ref.doi = "10.1038/nature14539"
    a[1].match = DEEP
    assert find_duplicates(a) == {1: 0}
    # a DOI copied onto another paper is a mismatch, not a repeat
    b = results_for([AUTHOR_YEAR[0], AUTHOR_YEAR[3]])
    b[0].ref.doi = b[1].ref.doi = "10.1038/nature14539"
    assert find_duplicates(b) == {}


def test_crossref_notices():
    def work(kind):
        return Client._from_crossref({"title": ["Deep learning"], "issued": {"date-parts": [[2015]]},
                                      "author": [{"family": "LeCun"}, {"family": "Bengio"}],
                                      "updated-by": [{"type": kind, "DOI": "10.1/notice"}]})
    assert work("withdrawal").retracted and work("retraction").retracted
    ref = parse_reference("LeCun, Y., & Bengio, Y. (2015). Deep learning. Nature.")

    class One(FakeClient):
        def __init__(self, w):
            super().__init__()
            self.w = w

        def crossref_search(self, q):
            return [self.w]
    eoc = check_reference(ref, One(work("expression_of_concern")))
    assert eoc.verdict == VERIFIED and "expression of concern" in eoc.issues[0]
    cor = check_reference(ref, One(work("correction")))
    assert cor.verdict == VERIFIED and not cor.issues and any("correction" in r for r in cor.reasons)
    ret = check_reference(ref, One(work("retraction")))
    assert ret.verdict == RETRACTED and any("doi.org/10.1/notice" in r for r in ret.reasons)


def test_doi_suggested_only_for_published_versions():
    r = check("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature.")
    assert any("has no DOI" in x for x in r.reasons)
    g = check("OpenAI. (2023). GPT-4 technical report. arXiv:2303.08774.")
    assert g.verdict == VERIFIED and not any("has no DOI" in x for x in g.reasons)


def test_cli_comments_on_citing_sentence_and_never_sends_body(tmp_path, monkeypatch):
    from docx.oxml import parse_xml
    sent = []

    class Spy(FakeClient):
        def crossref_search(self, q):
            sent.append(q)
            return []

        def openalex_search(self, q):
            sent.append(q)
            return super().openalex_search(q)

    d = docx.Document()
    d.add_heading("Intro", 1)
    p = d.add_paragraph("Secret body sentence. ")
    p.add_run("(LeCun et al., 2015)")
    p.add_run(" and ghosts (Rossi & Bianchi, 2018) and a fake (Thompson, 2021).")
    # a citation inside a content control, as Zotero / Word's citation tool writes it
    p2 = d.add_paragraph("Controlled ")
    p2._p.append(parse_xml('<w:sdt xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                           '<w:sdtContent><w:r><w:t>(Kingma &amp; Ba, 2015)</w:t></w:r></w:sdtContent></w:sdt>'))
    d.add_heading("References", 1)
    for r in REFS + [AUTHOR_YEAR[3]]:
        d.add_paragraph(r)
    src = tmp_path / "c.docx"
    d.save(str(src))
    monkeypatch.setattr(cli, "Client", lambda **kw: Spy())
    assert cli.main([str(src)]) == 1
    assert not any("Secret" in q or "ghosts" in q for q in sent)
    out = docx.Document(str(tmp_path / "c.refmark.docx"))
    body = [c for c in out.comments if "Rossi" in c.text]
    assert body and "no matching entry" in body[0].text
    assert any("(Thompson, 2021) points to reference [2]" in c.text for c in out.comments)
    xml = out.paragraphs[1]._p.xml
    # the comment starts at the citation run, not at the start of the paragraph
    assert xml.index("commentRangeStart") > xml.index("Secret body sentence")
    assert not any("never cited" in c.text for c in out.comments if "Kingma" in c.text)


def test_citation_formats_from_real_reports():
    refs = results_for(AUTHOR_YEAR + ["Liu, S., & Gao, Y. (2021). Some soil study. Fuel.",
                                      "Yang, K. (2015). Another soil study. Fuel.",
                                      "National Weather Service. Climate normals 1991–2020. "
                                      "Secondary source: Wikipedia (2026). Regional climate."])
    body = ["Mixed (Liu et al., 2021, Yang et al., 2015) and LeCun et al. (2015, Table 6).",
            "Data (secondary source: Wikipedia, 2026). Not a citation (Department of Geography, Annual Report, 2026).",
            "Also (data from Rossi et al., 2024), Van der Berg (2019), Kingma (2015) and (WHO, 2020)."]
    rep = check_citations(body, refs)
    assert rep.missing == [] and rep.uncited == []


def test_numeric_citation_with_locator_and_acronym_mention():
    rep = check_citations(["See [1, §3.2], [2] and [3 § 4.1]."], results_for(NUMBERED))
    assert rep.uncited == [3]
    refs = results_for(AUTHOR_YEAR[:2] + ["National Weather Service, climate normals 1991–2020 (2026)."])
    rep = check_citations(["(LeCun et al., 2015) and (Van der Berg, 2019). Rain (NWS data as compiled in a wiki)."],
                          refs)
    assert rep.uncited == []


def test_standard_cited_by_organisation_name():
    assert is_standard("[4] American Society for Testing and Materials, ASTM E 8: "
                       "Standard Test Methods for Tension Testing of Metallic Materials, 2019.")
    assert not is_standard("Smith, J. (2019). A study of ASTM design practice. Journal.")


def test_body_comment_covers_exactly_the_citation(tmp_path, monkeypatch):
    from docx.oxml.ns import qn
    d = docx.Document()
    run = d.add_paragraph().add_run("Ghosts (LeCun et al., 2015; Rossi & Bianchi, 2018) haunt here.")
    run.bold = True
    d.add_heading("References", 1)
    d.add_paragraph(REFS[0])
    src = tmp_path / "e.docx"
    d.save(str(src))
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    cli.main([str(src)])
    p = docx.Document(str(tmp_path / "e.refmark.docx")).paragraphs[0]
    assert p.text == "Ghosts (LeCun et al., 2015; Rossi & Bianchi, 2018) haunt here."  # text untouched
    inside, covered = False, ""
    for el in p._p.iter():
        if el.tag == qn("w:commentRangeStart"):
            inside = True
        elif el.tag == qn("w:commentRangeEnd"):
            inside = False
        elif el.tag == qn("w:t") and inside:
            covered += el.text
    assert covered == "Rossi & Bianchi, 2018"  # the item inside a grouped citation
    assert all(r.bold for r in p.runs if r.text)  # formatting copied to the split runs


def test_text_box_text_is_not_read_as_the_paragraph():
    from docx.oxml import parse_xml
    from refmark.docio import para_text
    d = docx.Document()
    p = d.add_paragraph("Main text (Smith, 2019).")
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    p._p.append(parse_xml(f'<w:r {w}><w:pict><w:txbxContent><w:p><w:r><w:t>Box (Ghost, 2001)</w:t></w:r></w:p>'
                          f'</w:txbxContent></w:pict></w:r>'))
    assert para_text(p) == "Main text (Smith, 2019)."


def test_review4_findings():
    # IEEE range "[1]–[3]" cites [2] too; "[1-500]" is an interval, not citations
    rep = check_citations(["Shown in [1]–[3] and [4]. Values lie in [1-500]."], results_for(NUMBERED))
    assert rep.uncited == [] and rep.missing == []
    # hyphenated surname and a particle in the second narrative author
    refs = results_for(["Al-Mansoor, K., & Lee, J. (2020). Rivers in heat. Journal.",
                        "Smith, A., & van der Berg, B. (2019). Rivers in cold. Journal.",
                        "Smith, A. (2020a). Rivers in rain. Journal.", "Smith, A. (2020b). Rivers in snow. Journal."])
    rep = check_citations(["(Al-Mansoor & Lee, 2020) and Smith and van der Berg (2019) and (Smith, 2020a)."], refs)
    assert rep.missing == [] and [c.targets for c in rep.cites if "2020a" in c.text] == [[2]]  # not 2020b
    # "Part I" and "Part II" are different papers
    t = results_for(["Smith, J. (2020). Clinical results of the long trial on hearts and lungs: Part I. J.",
                     "Smith, J. (2020). Clinical results of the long trial on hearts and lungs: Part II. J."])
    assert find_duplicates(t) == {}


def test_arxiv_rate_limit_skips_arxiv_instead_of_failing(monkeypatch):
    import urllib.error
    import refmark.sources as src
    calls = []

    def refuse(req, timeout=None):
        calls.append(req.full_url)
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {"Retry-After": "0"}, None)
    monkeypatch.setattr(src._API, "open", refuse)
    monkeypatch.setattr(src.time, "sleep", lambda s: None)
    c = Client(cache_dir=False)
    assert c.arxiv_search("Attention is all you need") == [] and c.arxiv_off and len(calls) == 2  # one retry
    assert c.arxiv_search("Another title here") == [] and len(calls) == 2  # not asked again
    assert len(c.warnings) == 1

    class NoArxiv(FakeClient):
        arxiv_off = True
    r = check_reference(parse_reference("Doe, J. (2020). A paper nobody indexed. Journal."), NoArxiv())
    assert r.verdict == NOT_FOUND and "arXiv could not be searched" in r.reasons[-1]
    assert "arXiv" not in r.reasons[0]


def test_open_library_outage_skips_it(monkeypatch):
    c = Client(cache_dir=False)
    monkeypatch.setattr(c, "get_json", lambda url: (_ for _ in ()).throw(LookupError_("timed out")))
    assert c.openlibrary_search("The Oxford Clinical Handbook") == [] and c.openlibrary_off and len(c.warnings) == 1
    assert c.openlibrary_search("Another book") == [] and len(c.warnings) == 1


# --- found on the external benchmark (Badalova & Mayr 2026) ------------------
def test_full_names_with_middle_initials_and_et_al_end_the_author_block():
    r = parse_reference("Mandar Joshi, Eunsol Choi, Daniel S. Weld, and Luke Zettlemoyer. Triviaqa: A large scale "
                        "distantly supervised challenge for reading comprehension. In Proceedings of ACL, 2017")
    assert r.title.startswith("Triviaqa: A large scale")
    r = parse_reference("S. Zhang, S. Roller, N. Goyal, et al. Opt: Open pre-trained transformer language models. "
                        "arXiv preprint, 2022")
    assert r.title == "Opt: Open pre-trained transformer language models"
    assert parse_reference("Smith, J., et al. (2019). Deep rivers. Journal.").title == "Deep rivers"
    assert parse_reference("A. Vijayakumar. Diverse beam search. arXiv, 1610.02424, 2018").arxiv == "1610.02424"


def test_access_dates_are_not_publication_years():
    r = parse_reference("A. M. Smith, D. S. Katz. Software citation principles. In: PeerJ Computer Science 2 "
                        "(Sept. 2016). url: https://peerj.com/articles/cs-86 (visited on 04/24/2025).")
    assert r.year == 2016


def test_misread_title_still_matches_when_the_full_title_is_in_the_entry():
    work = Work("crossref", "A survey of bioinformatics database and software usage", 2016,
                ["Duck", "Nenadic", "Filannino"], "10.1371/journal.pone.0157989")
    ref = parse_reference("Goran Duck et al. ?A survey of bioinformatics database and software usage?. "
                          "In: PLOS ONE 11.6 (2016). doi: 10.1371/journal.pone.0157989")
    assert check_reference(ref, One(work)).verdict == VERIFIED
    # but a real title with an invented second half after a colon is not accepted this way
    fake = parse_reference("Duck, G., et al. (2016). A survey of bioinformatics database and software usage: "
                           "lessons from quantum tarot. PLOS ONE.")
    assert check_reference(fake, One(work)).verdict != VERIFIED


def test_invented_co_authors_are_caught_but_one_odd_name_is_not():
    from refmark.check import unknown_authors
    opt = Work("datacite", "OPT", 2022, ["Zhang", "Roller", "Goyal", "Artetxe", "Chen", "Dewan", "Diab", "Li"])
    two = parse_reference("S. Zhang, S. Roller, N. Goyal, Y. Jiang, J. Kos, et al. Opt: Open models. arXiv, 2022")
    one = parse_reference("S. Zhang, S. Roller, N. Goyal, Y. Jiang, et al. Opt: Open models. arXiv, 2022")
    translit = parse_reference("Zhang, S., Roller, S., Goyal, N., Dewån, M., & Diab, M. (2022). OPT. arXiv.")
    assert unknown_authors(two, opt) == ["Jiang", "Kos"]
    assert unknown_authors(one, opt) == [] and unknown_authors(translit, opt) == []
    full_names = parse_reference("Susan Zhang, Stephen Roller, Naman Goyal. OPT: open models. arXiv, 2022.")
    assert unknown_authors(full_names, opt) == []  # given names written out are not read as surnames


class One(FakeClient):
    def __init__(self, w):
        super().__init__()
        self.w = w

    def crossref_doi(self, doi):
        return Work(**self.w.to_dict()) if self.w.doi == doi else None

    def crossref_search(self, q):
        return [Work(**self.w.to_dict())]

    def openalex_search(self, q):
        return []


def test_review5_findings():
    from refmark.check import title_score, unknown_authors
    w = Work("crossref", "A Novel Approach to Quantum Computing", 2023, ["Smith"])
    # a real title extended after a comma is not the real title
    assert title_score(parse_reference('J. Smith, "A Novel Approach to Quantum Computing, and Hallucinated '
                                       'Claims," Journal, 2023.'), w) < 0.85
    # transliterated Nordic and German names are the same people
    nord = Work("crossref", "T", 2022, ["Mueller", "Oedegaard", "Smedskjaer", "Aastroem"])
    assert unknown_authors(parse_reference("A. Müller, B. Ødegård, C. Smedskjær, D. Åström. Title of the work. "
                                           "Journal, 2022."), nord) == []
    # "Retrieved from <url>" without a date does not hide the publication year
    assert parse_reference("Smith, J. Retrieved from https://foo.bar/x, 2021. Title of report.").year == 2021
    assert parse_reference("World Bank. Digital rivers, 2020. https://x.org, accessed October 31, 2026.").year == 2020


# --- second pass on the external benchmark and real reports ------------------
def test_venue_and_first_name_checks():
    from refmark.check import first_name_differs, venue_differs
    lncs = Work("crossref", "GROBID: Combining automatic bibliographic data recognition", 2009, ["Lopez"],
                venue="Lecture Notes in Computer Science", given=["Patrice"])
    wrong = parse_reference("Lopez, P. (2009). GROBID: Combining automatic bibliographic data recognition. "
                            "International Journal on Document Analysis and Recognition, 13(1), 1-23")
    assert venue_differs(wrong, lncs)
    jmlr = Work("crossref", "Scikit-learn", 2011, ["Pedregosa"], venue="Journal of Machine Learning Research")
    assert not venue_differs(parse_reference("Pedregosa, F. (2011). Scikit-learn. J. Mach. Learn. Res., 12."), jmlr)
    ssrn = Work("crossref", "A paper", 2020, ["Smith"], venue="SSRN Electronic Journal")
    assert not venue_differs(parse_reference("Smith, J. (2020). A paper. Journal of Finance, 75."), ssrn)
    coqa = Work("crossref", "CoQA", 2019, ["Reddy", "Chen"], given=["Siva", "Danqi"])
    assert first_name_differs(parse_reference("Sunil Reddy, Danqi Chen. Coqa: a challenge. NAACL, 2019."), coqa)
    for ok in ("Siva Reddy, Danqi Chen. Coqa. 2019.", "Reddy, S., & Chen, D. (2019). CoQA."):
        assert not first_name_differs(parse_reference(ok), coqa)
    alex = Work("crossref", "T", 2019, ["Smith"], given=["Alexander"])
    assert not first_name_differs(parse_reference("Alex Smith. A title here. 2019."), alex)


def test_a_source_without_the_field_does_not_clear_the_problem():
    coqa = Work("crossref", "CoQA: A conversational question answering challenge", 2019, ["Reddy", "Chen", "Manning"],
                given=["Siva", "Danqi", "Christopher D."], venue="Transactions of the ACL")
    preprint = Work("arxiv", "CoQA: A conversational question answering challenge", 2018,
                    ["Reddy", "Chen", "Manning"], "10.48550/arxiv.1808.07042")

    class Both(FakeClient):
        def crossref_search(self, q):
            return [Work(**coqa.to_dict())]

        def openalex_search(self, q):
            return []

        def arxiv_search(self, title):
            return [Work(**preprint.to_dict())]
    r = check_reference(parse_reference("Sunil Reddy, Danqi Chen, and Christopher D. Manning. Coqa: A conversational "
                                        "question answering challenge. In NAACL, pp. 1944-1954, 2019"), Both())
    assert r.verdict == MISMATCH and "Siva Reddy" in " ".join(r.reasons)


def test_parsing_fixes_from_real_reports():
    assert parse_reference("[12] Xu W, Wei X. Experimental evaluation of epoxy resin composites. Materials, 2020, "
                           "13(8): 1876. doi:10.3390/ma13081876").year == 2020
    assert parse_reference("Richard Socher, and Andrew Y. Ng.Dynamic pooling and unfolding recursive autoencoders. "
                           "In NeurIPS, 2011").title == "Dynamic pooling and unfolding recursive autoencoders"
    assert title_similarity("Crawling the internal knowledgebase of language models",
                            "Crawling The Internal Knowledge-Base of Language Models") == 1.0
    assert title_similarity("Experts don?t cheat", "Experts don't cheat") == 1.0


def test_organisation_author_is_not_compared_with_staff_authors():
    from refmark.check import author_score
    who = Work("crossref", "Global Tuberculosis Report", 2006, ["Raviglione"])
    assert author_score(parse_reference("[4] World Health Organization. Global Tuberculosis Report. "
                                        "WHO/HTM/TB/2006.362, April 2006."), who) is None


def test_group_author_named_in_the_title_is_skipped():
    from refmark.check import author_score
    qwen = Work("crossref", "Qwen2.5 Technical Report", 2025, ["Qwen", ":", "Yang", "Yang"])
    assert author_score(parse_reference("Yang, A., Yang, B., Zhang, B., et al. (2025). Qwen2.5 Technical Report. "
                                        "arXiv."), qwen) == 1.0
    li = Work("crossref", "Linear models", 2020, ["Li", "Wang"])
    assert author_score(parse_reference("Li, X., & Wang, Y. (2020). Linear models. J."), li) == 1.0


def test_arxiv_later_version_year_is_accepted():
    w = Client._parse_arxiv('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/abs/1610.02424v2'
                            '</id><title>Diverse beam search</title><published>2016-10-07T00:00:00Z</published>'
                            '<updated>2018-10-22T00:00:00Z</updated><author><name>A. Vijayakumar</name></author>'
                            '</entry></feed>')[0]
    assert w["year"] == 2016 and w["other_years"] == [2018]


def test_review6_findings():
    from refmark.check import _author_score, first_name_differs, venue_differs
    # a person whose surname is also an organisation word is still compared
    assert _author_score(parse_reference("Paul Bank (2023). The World Bank Group and climate finance. Energy Policy."),
                         ["Smith"]) == 0.0
    assert _author_score(parse_reference("World Bank Group. (2020). Digital rivers. https://x.org"), ["Smith"]) is None
    # a fake single-author paper with a PDF link stays a mismatch, not a web source
    vas = Work("crossref", "Attention is all you need", 2017, ["Vaswani", "Shazeer", "Parmar"])

    class V(FakeClient):
        def crossref_search(self, q):
            return [Work(**vas.to_dict())]
    fake = parse_reference("J. Fakeauthor (2019). Attention is all you need. NeurIPS. "
                           "https://papers.nips.cc/paper/7181-attention-is-all-you-need.pdf")
    assert check_reference(fake, V()).verdict == MISMATCH
    # "letters" in a title is not a venue claim; JMLR / PNAS acronyms are the journals
    lrec = Work("crossref", "Recognition of handwritten letters", 2016, ["Lison"],
                venue="Proceedings of the Tenth International Conference on Language Resources and Evaluation")
    assert not venue_differs(parse_reference("Lison, P. (2016). Recognition of handwritten letters. In LREC."), lrec)
    pnas = Work("crossref", "A study", 2020, ["Smith"],
                venue="Proceedings of the National Academy of Sciences of the United States of America")
    assert not venue_differs(parse_reference("Smith, J. (2020). A study. PNAS Journal, 117."), pnas)
    # an entry that starts with the title is not a first name
    smith = Work("crossref", "Revisiting Smith's theorem", 2020, ["Smith"], given=["John"])
    assert not first_name_differs(parse_reference("Revisiting Smith's theorem. J. Smith, 2020."), smith)


# --- findings of the DeepSeek / Gemini review lanes --------------------------
VAS = Work("crossref", "Attention is all you need", 2017, ["Vaswani", "Shazeer", "Parmar"], venue="NeurIPS")


class VasClient(FakeClient):
    def crossref_search(self, q):
        return [Work(**VAS.to_dict())]

    def openalex_search(self, q):
        return []


@pytest.mark.parametrize("fake", [
    "Vaswani, A., Fakeone, B., Faketwo, C., et al. (2017). Attention is all you need. NeurIPS.",
    "Federal Reserve Institute (2017). Attention is all you need. NeurIPS.",
    "Smith, J., Brown, K., & Taylor, M. (2017). Attention is all you need. Vaswani Shazeer Parmar Review.",
    "Fake, A., & Bogus, B. (2105). Attention is all you need. NeurIPS.",
])
def test_adversarial_entries_are_not_verified(fake):
    assert check_reference(parse_reference(fake), VasClient()).verdict != VERIFIED


def test_real_entries_still_verified_after_hardening():
    for ok in ["Vaswani, A., Shazeer, N., Parmar, N., et al. (2017). Attention is all you need. NeurIPS.",
               "A. Vaswani et al., \"Attention is all you need,\" in NeurIPS, 2017.",
               "Vaswani, A., Shazeer, N., & Parmar, N. (2017). Attention is all you need. NeurIPS."]:
        assert check_reference(parse_reference(ok), VasClient()).verdict == VERIFIED, ok


def test_sources_hardening():
    from refmark.sources import family
    assert family("John Smith, Jr.") == "Smith" and family("Smith, John") == "Smith"
    assert Client._parse_arxiv('<feed xmlns="http://www.w3.org/2005/Atom"><entry><id>http://arxiv.org/api/errors#x'
                               '</id><title>Error</title></entry></feed>') == []
    c = Client(cache_dir=False)
    c.mailto = "me@example.org"
    c.get_json = lambda url: {"message": {"items": None}} if "mailto" not in url else pytest.fail("mailto in URL")
    assert c.crossref_search("x") == []
    c.get_json = lambda url: {"data": [1, 2]}
    assert c.datacite_doi("10.1234/..") is None


def test_dns_rebinding_is_refused(monkeypatch):
    import socket
    from refmark.sources import _public_socket
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                                                                 ("127.0.0.1", 80))])
    with pytest.raises(OSError):
        _public_socket("rebind.example", 80, 5)


def test_regional_headings_names_and_stop_words():
    from refmark.docio import is_heading_text, is_stop
    assert is_heading_text("LITERATURVERZEICHNIS") and is_heading_text("KAYNAKÇA")
    assert not is_stop("Ek, A., & Ria, B. (2020). Short title. J., 1, 2.") and is_stop("Appendix A")
    refs = results_for(["Öztürk, A., Kaya, B., & Demir, C. (2021). Biyoloji. Dergi.", "Şahin, M. (2020). Kimya. Dergi.",
                        "Smith, J., Lee, K., & Wu, L. (2020). Cells. J.", "UNICEF. (2021). Children. UNICEF."])
    rep = check_citations(["(Öztürk et al., 2021; Şahin, 2020) and Smith, Lee, and Wu (2020) (WHO, 2020, "
                           "UNICEF, 2021). Ghost (Ünal & Kaya, 2019)."], refs)
    assert rep.uncited == [] and [c.text for c in rep.missing] == ["(WHO, 2020)", "(Ünal & Kaya, 2019)"]


def test_reference_list_inside_a_content_control_paragraph(tmp_path):
    from xml.sax.saxutils import escape
    from docx.oxml import parse_xml
    d = docx.Document()
    d.add_heading("References", 1)
    p = d.add_paragraph()
    p._p.append(parse_xml('<w:sdt xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                          f'<w:sdtContent><w:r><w:t>{escape(REFS[0])}</w:t></w:r></w:sdtContent></w:sdt>'))
    f = tmp_path / "s.docx"
    d.save(str(f))
    located, _ = find_references_docx(docx.Document(str(f)))
    assert [loc.ref.raw for loc in located] == [REFS[0]]


def test_book_editions_and_organisation_acronyms():
    ieee = Work("openlibrary", "IEEE guide for design of grounding systems", 1986,
                  ["Institute of Electrical and Electronics Engineers"])

    class OL(FakeClient):
        def openlibrary_search(self, title):
            return [Work(**ieee.to_dict())]
    r = check_reference(parse_reference("IEEE (1993). IEEE Guide for Design of Grounding Systems. Institute of "
                                        "Electrical and Electronics Engineers."), OL())
    assert r.verdict == VERIFIED, r.reasons
    # an edition older than the first one is still wrong
    old = check_reference(parse_reference("IEEE (1960). IEEE Guide for Design of Grounding Systems. IEEE."),
                          OL())
    assert old.verdict == MISMATCH


def test_deepseek_review_findings():
    from refmark.check import first_name_differs, unknown_authors
    from refmark.docio import looks_like_reference
    # Chinese GB/T 7714, GOST, titles starting with "In" or a digit, Vancouver article numbers
    assert parse_reference("张三, 李四. 深度学习[J]. 计算机学报, 2020, 43(5): 1-10.").title == "深度学习"
    assert parse_reference("Zhang Y, Li X. Deep learning for rivers[J]. J Vision, 2020, 12(3): 45-50.").title == \
        "Deep learning for rivers"
    assert parse_reference("Иванов И.И. Петров П.П. Глубокое обучение. Нейроинформатика. 2020;5:1-10.").title == \
        "Глубокое обучение"
    assert parse_reference("Smith J. In search of lost time. Journal of Memory. 2020;5:1-10.").title == \
        "In search of lost time"
    assert parse_reference("Zhang Y. 3D face reconstruction. Pattern Recognition 2019.").title == "3D face reconstruction"
    assert parse_reference("Smith J. Deep learning. Materials 2020, 13, 1876.").year == 2020
    # invented co-authors on a short record; nicknames
    small = Work("crossref", "A new method for X", 2020, ["Smith", "Jones", "Brown"])
    assert unknown_authors(parse_reference("Smith, J., Jones, K., Brown, L., Doe, A., & Roe, B. (2020). A new method "
                                           "for X. Nature."), small) == ["Doe", "Roe"]
    assert unknown_authors(parse_reference("Smith, J., Jones, K., & Brown, L. (2020). A new method for X. Nature."),
                           small) == []
    mike = Work("crossref", "Some title", 2020, ["Smith"], given=["Michael"])
    assert not first_name_differs(parse_reference("Mike Smith. Some title. 2020."), mike)
    # captions after the list are not references (they would be sent to the APIs)
    assert not looks_like_reference("Table 1. Patients enrolled in the 2019 cohort were followed for 12 months.")
    # "[0, 1]" is an interval; a long range in a long list is a citation
    long_list = results_for([f"[{i}] A. Author{i}, \"Title number {i} here,\" J., 2019." for i in range(1, 51)])
    rep = check_citations(["The interval [0, 1] is closed. All of [1-50] agree."], long_list)
    assert rep.missing == [] and rep.uncited == []
    # a letter suffix must match in the fallback too; generic titles by different authors are not duplicates
    rep = check_citations(["(Smith, 2019a) and (Smith, 2019b)."], results_for(["Smith, J. (2019a). Alpha. J. One."]))
    assert [c.text for c in rep.missing] == ["(Smith, 2019b)"]
    assert find_duplicates(results_for(["Smith, J. (2020). Climate change and human health. Lancet.",
                                        "Doe, A. (2020). Climate change and human health. BMJ."])) == {}


def test_shading_respects_run_property_order(tmp_path):
    from docx.oxml.ns import qn
    from refmark.docio import _shade
    d = docx.Document()
    run = d.add_paragraph().add_run("x")
    run.font.superscript = True  # w:vertAlign must stay after w:shd
    _shade(run, "FFF2CC")
    tags = [c.tag for c in run._r.rPr]
    assert tags.index(qn("w:shd")) < tags.index(qn("w:vertAlign"))


def test_truncated_one_author_record_is_not_proof_of_invented_co_authors():
    from refmark.check import unknown_authors
    huang = Work("crossref", "Epoxy resin coating on the frames of long-span steel roofs", 2003, ["HUANG"],
                 given=["Wei"])
    assert unknown_authors(parse_reference("Huang, W., Qian, Z., Chen, G., & Yang, J. (2003). Epoxy resin coating "
                                           "on the frames of long-span steel roofs. Chin Sci Bull."), huang) == []


def test_preprint_only_record_for_a_cited_proceedings_paper_gets_a_note():
    w = Work("openalex", "Identifying data access statements in academic articles", 2025, ["Cancellieri", "Pride"],
             "10.48550/arxiv.2512.00001", venue="arXiv (Cornell University)")
    r = check_reference(parse_reference("Matteo Cancellieri and David Pride. Identifying data access statements in "
                                        "academic articles. In: Proceedings of JCDL 2025 (2025)"), One(w))
    assert r.verdict == VERIFIED and any("only as a preprint" in x for x in r.reasons)


# --- 0.3 features: tracked-change fixes, BibTeX, HTML report, order, age, several files ----------------
def test_fix_writes_tracked_changes(tmp_path, monkeypatch):
    from docx.oxml.ns import qn
    p = tmp_path / "f.docx"
    d = docx.Document()
    d.add_paragraph("Text (LeCun et al., 2012).")
    d.add_heading("References", 1)
    d.add_paragraph("LeCun, Y., Bengio, Y., & Hinton, G. (2012). Deep learning. Nature.")
    d.save(str(p))
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    cli.main([str(p), "--fix"])
    out = docx.Document(str(tmp_path / "f.refmark.docx"))
    body = out.element.body
    dels = ["".join(t.text for t in e.iter(qn("w:delText"))) for e in body.iter(qn("w:del"))]
    inss = ["".join(t.text for t in e.iter(qn("w:t"))) for e in body.iter(qn("w:ins"))]
    assert "2012" in dels and "2015" in inss
    assert all(e.get(qn("w:author")) == "refmark" and e.get(qn("w:id")) for e in body.iter(qn("w:ins")))
    # the original is untouched and the fix is not applied without --fix
    assert not list(docx.Document(str(p)).element.body.iter(qn("w:ins")))


def test_fix_never_touches_ambiguous_text(tmp_path):
    from refmark.fix import _replace, _Ids
    d = docx.Document()
    para = d.add_paragraph("Smith (2012). Title 2012. Journal.")  # the year appears twice: no fix
    assert not _replace(para, "2012", "2015", _Ids(d), "refmark", "2026-01-01T00:00:00Z")
    assert para.text == "Smith (2012). Title 2012. Journal."


def test_bibtex_export():
    from refmark.extras import bibtex
    res = check_all([parse_reference(REFS[0], 1), parse_reference(REFS[0], 2), parse_reference(REFS[1], 3)],
                    FakeClient())
    bib = bibtex(res)
    assert bib.count("@article{") == 1 and "doi = {10.1038/nature14539}" in bib  # duplicate and not-found left out
    assert "{Deep learning}" in bib


def test_html_report_escapes_entry_text():
    from refmark.crosscheck import CiteReport
    from refmark.extras import html_report
    evil = parse_reference('<script>alert(1)</script> Smith, J. (2020). "<img src=x onerror=alert(1)>". J.', 1)
    page = html_report("<b>x</b>.docx", [Result(evil, NOT_FOUND, ["<i>reason</i>"])], CiteReport(), "s", [])
    assert "<script>" not in page and "<img" not in page and "&lt;script&gt;" in page
    assert "default-src 'none'" in page  # no scripts or remote content can run


def test_order_and_age():
    from refmark.extras import age_stats, order_problem
    refs = results_for(NUMBERED)
    rep = check_citations(["First [1], then [3], then [2] and [4]."], refs)
    assert "[3] is cited before [2]" in order_problem(rep, refs)
    assert order_problem(check_citations(["[1] [2] [3] [4]"], refs), refs) is None
    s = age_stats(results_for(["A, B. (2000). T. J.", "C, D. (2020). T. J.", "E, F. (2021). T. J."]), today=2026)
    assert s == {"median": 2020, "newest": 2021, "oldest": 2000, "older_than_10": 1, "dated": 3}


def test_several_files_and_their_reports(tmp_path, monkeypatch):
    from pathlib import Path
    a, b = tmp_path / "a.docx", tmp_path / "b.docx"
    make_doc(a, REFS)
    make_doc(b, REFS[:1])
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    rc = cli.main([str(a), str(b), str(tmp_path / "missing.docx"), "--html", str(tmp_path / "r.html"),
                   "--json", str(tmp_path / "r.json")])
    assert rc == 2  # the missing file is the worst outcome
    assert (tmp_path / "a.r.html").exists() and (tmp_path / "b.r.html").exists()
    reports = json.loads((tmp_path / "r.json").read_text())
    assert [Path(r["file"]).name for r in reports] == ["a.docx", "b.docx"]
    assert cli.main([str(a), str(b), "-o", str(tmp_path / "x.docx")]) == 2  # -o is for one input


@pytest.mark.parametrize("flags", [
    [], ["--only-problems"], ["--no-highlight"], ["--no-citations"], ["--no-cache"], ["--workers", "1"],
    ["--fix"], ["--start", "References"], ["--check-urls"], ["--fix", "--only-problems", "--no-highlight"],
    ["--json", "J"], ["--html", "H"], ["--bib", "B"], ["--json", "J", "--html", "H", "--bib", "B", "--fix"],
])
def test_every_option_runs(tmp_path, monkeypatch, flags):
    src = tmp_path / "paper.docx"
    make_doc(src, REFS)
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    names = {"J": "r.json", "H": "r.html", "B": "r.bib"}
    args = [str(tmp_path / names[f]) if f in names else f for f in flags]
    assert cli.main([str(src), *args]) == 1  # the sample holds one unfindable reference
    out = tmp_path / "paper.refmark.docx"
    assert out.exists() and docx.Document(str(out)).comments
    for f, name in names.items():
        if f in flags:
            assert (tmp_path / name).stat().st_size > 0


def test_text_input_and_bad_inputs(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    md = tmp_path / "refs.md"
    md.write_text("Body (LeCun et al., 2015).\n\n## References\n\n" + "\n\n".join(REFS) + "\n", "utf-8")
    assert cli.main([str(md), "--html", str(tmp_path / "m.html")]) == 1
    assert not list(tmp_path.glob("*.refmark.*"))  # text input gets no annotated copy
    bad = tmp_path / "bad.docx"
    bad.write_bytes(b"not a zip")
    assert cli.main([str(bad)]) == 2
    assert cli.main([str(tmp_path / "nope.docx")]) == 2
    with pytest.raises(SystemExit) as e:
        cli.main(["--version"])
    assert e.value.code == 0 and "refmark" in capsys.readouterr().out


def test_outputs_never_overwrite_inputs_or_each_other(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    src = tmp_path / "c.docx"
    make_doc(src, REFS)
    before = src.read_bytes()
    for args in (["-o", str(src)], ["--json", str(src)], ["--bib", str(src)], ["--html", str(src)],
                 ["--html", str(tmp_path / "nodir" / "x.html")], ["-o", str(tmp_path / "nodir" / "x.docx")]):
        assert cli.main([str(src), *args]) == 2, args
    assert src.read_bytes() == before
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    make_doc(tmp_path / "a" / "paper.docx", REFS)
    make_doc(tmp_path / "b" / "paper.docx", REFS)
    assert cli.main([str(tmp_path / "a" / "paper.docx"), str(tmp_path / "b" / "paper.docx"), "--bib",
                     str(tmp_path / "r.bib")]) == 2


def test_fix_append_is_outside_links_plain_and_not_under_the_comment(tmp_path, monkeypatch):
    from docx.oxml.ns import qn
    from docx.oxml import parse_xml
    p = tmp_path / "h.docx"
    d = docx.Document()
    d.add_heading("References", 1)
    para = d.add_paragraph("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. ")
    w = 'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"'
    para._p.append(parse_xml(f'<w:hyperlink {w}><w:r><w:rPr><w:i/></w:rPr><w:t>Nature</w:t></w:r></w:hyperlink>'))
    d.save(str(p))

    class NoDoi(FakeClient):
        def openalex_search(self, q):
            return [Work("crossref", "Deep learning", 2015, ["LeCun", "Bengio", "Hinton"], "10.1038/nature14539")]
    monkeypatch.setattr(cli, "Client", lambda **kw: NoDoi())
    cli.main([str(p), "--fix"])
    para = docx.Document(str(tmp_path / "h.refmark.docx")).paragraphs[1]._p
    ins = next(para.iter(qn("w:ins")))
    assert ins.getparent() is para  # not inside the hyperlink
    assert ins.find(f'.//{qn("w:i")}') is None  # no inherited italics
    ref = next(para.iter(qn("w:commentReference")))
    assert qn("w:ins") not in [a.tag for a in ref.iterancestors()]  # Reject must not delete the comment


def test_fix_skips_runs_with_tabs_and_bibtex_survives_odd_characters():
    from refmark.extras import bibtex
    from refmark.fix import _Ids, _replace
    d = docx.Document()
    para = d.add_paragraph("Smith (")
    run = para.add_run("2012")
    run.add_tab()
    para.add_run("). Title.")
    assert not _replace(para, "2012", "2015", _Ids(d), "refmark", "2026-01-01T00:00:00Z")
    w = Work("crossref", "Odd \\ title ^ with & 50% {x}", 2019, ["Łukasz", "World Health Organization"], "10.1/x",
             venue="Venue \\")
    bib = bibtex([Result(parse_reference("Łukasz, A. (2019). Odd title. Venue.", 1), VERIFIED, [], w, 1.0)])
    assert bib.count("{") == bib.count("}") and "@article{lukasz2019title" in bib
    assert "{World Health Organization}" in bib


# --- security review findings ---------------------------------------------------------------------------
def test_prose_under_a_later_stray_heading_is_never_sent(tmp_path):
    d = docx.Document()
    d.add_heading("References", 1)
    d.add_paragraph(REFS[0])
    d.add_heading("Interviews", 1)
    d.add_paragraph("Sources")
    d.add_paragraph("Interview transcript SECRET: on 3 May 2021 the respondent said his diagnosis was private.")
    d.add_paragraph("In 1999 the clinic opened and the patient was treated there for years.")
    f = tmp_path / "leak.docx"
    d.save(str(f))
    located, _ = find_references_docx(docx.Document(str(f)))
    assert [loc.ref.raw for loc in located] == [REFS[0]]
    text = "## References\n\n" + REFS[0] + "\n\n## Sources\n\nInterview SECRET on 3 May 2021, the patient said.\n"
    assert [loc.ref.raw for loc in find_references_text(text)] == [REFS[0]]


def test_malformed_index_data_does_not_crash():
    class Broken(FakeClient):
        def crossref_search(self, q):
            return Client._from_crossref({"title": [1], "author": "bob"})  # raises inside the parser
    r = check_reference(parse_reference("Doe, J. (2020). A title here. Journal."), Broken())
    assert r.verdict == UNCHECKED and "no-cache" in r.reasons[0]


def test_nat64_and_mapped_addresses_are_judged_by_their_ipv4():
    from refmark.sources import _is_public
    assert not _is_public("64:ff9b::7f00:1") and not _is_public("::ffff:127.0.0.1")
    assert not _is_public("169.254.169.254") and _is_public("8.8.8.8")


def test_zip_bomb_and_terminal_escapes(tmp_path, monkeypatch, capsys):
    import zipfile
    bomb = tmp_path / "bomb.docx"
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("word/document.xml", b"0" * (cli.MAX_UNPACKED + 1))
    assert cli.main([str(bomb)]) == 2
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    md = tmp_path / "esc.md"
    md.write_text("## References\n\nDoe, J. (2020). \x1b]0;PWNED\x07\x1b[2JA title here. Journal.\n", "utf-8")
    cli.main([str(md)])
    out = capsys.readouterr()
    assert "\x1b]0" not in out.out + out.err and "\x07" not in out.out + out.err


@pytest.mark.skipif(__import__("sys").platform == "win32", reason="Windows has no POSIX file modes")
def test_cache_file_is_private(tmp_path):
    import stat
    c = Client(cache_dir=tmp_path / "c")
    c._remember("u", {"a": 1})
    c.save_cache()
    assert stat.S_IMODE((tmp_path / "c" / "http-cache.json").stat().st_mode) == 0o600
    assert stat.S_IMODE((tmp_path / "c").stat().st_mode) == 0o700


# --- adversarial review (Sonnet) findings -----------------------------------------------------------------
SWL = Work("crossref", "Deep networks for vision", 2019, ["Smith", "Jones", "Lee"], venue="Journal of AI")


@pytest.mark.parametrize("raw,record", [
    ("Smith, J., Jones, K., Zhao, M. (2019). Deep networks for vision. Journal of AI.", SWL),
    ("Smith, J. (2019). Vitamin D supplementation does not reduce cancer risk in adults. Journal of AI.",
     Work("crossref", "Vitamin D supplementation does reduce cancer risk in adults", 2019, ["Smith"])),
    ("Smith, J. (2019). Effects of aspirin on mortality in elderly patients with heart failure. Journal of AI.",
     Work("crossref", "Effects of aspirin on mortality in elderly patients with kidney failure", 2019, ["Smith"])),
    ("Smith, J. (2019). Rethinking deep networks for vision. Journal of AI.",
     Work("crossref", "Deep networks for vision", 2019, ["Smith"])),
    ("Smith, J. (2035). Deep networks for vision. Oxford University Press.",
     Work("openlibrary", "Deep networks for vision", 2019, ["Smith"])),
    ("Smith, J., & Jones, K. (2019). Deep networks for vision. Science, 5(3), 1-10.",
     Work("crossref", "Deep networks for vision", 2019, ["Smith", "Jones"], venue="Journal of Machine Learning Research")),
])
def test_altered_entries_are_not_verified(raw, record):
    assert check_reference(parse_reference(raw), One(record)).verdict != VERIFIED


@pytest.mark.parametrize("raw,record", [
    ('Smith, John, et al. "Deep Networks for Vision." Journal of AI, vol. 5, 2019.', SWL),
    ("Smith, J. and Jones, K. (2019) 'Deep networks for vision', Journal of AI, 5(3), pp. 1-10.", SWL),
    ("Smith, J. and Jones, K. (2019) ‘Deep networks for vision’, Journal of AI, 5(3), pp. 1-10.", SWL),
    ("Иванов И.И. Глубокие сети для зрения // Журнал ИИ. 2019. Т. 5.",
     Work("crossref", "Глубокие сети для зрения", 2019, ["Иванов"])),
    ("YILMAZ, A. ve ÖZTÜRK, B. (2019). Görüntü için derin ağlar. Dergi.",
     Work("crossref", "Görüntü için derin ağlar", 2019, ["Yılmaz", "Öztürk"])),
    ("张三, 李四. 深度网络[J]. 计算机学报, 2019, 5(3): 1-10.", Work("crossref", "深度网络", 2019, ["Zhang", "Li"])),
    ("ATLAS Collaboration. (2019). Deep networks for vision. Journal of AI.",
     Work("crossref", "Deep networks for vision", 2019, ["Aad", "Abbott", "Abeling"], venue="Journal of AI")),
    ("Navarro, F. J. (2004). Thermo-rheological behaviour of colour-changing rubber modified polymers. Fuel.",
     Work("crossref", "Thermo-rheological behaviour of color-changing rubber-modified polymers", 2004, ["Navarro"])),
])
def test_correct_entries_in_many_styles_are_verified(raw, record):
    r = check_reference(parse_reference(raw), One(record))
    assert r.verdict == VERIFIED, r.reasons


def test_no_pattern_backtracks_on_hostile_text():
    import random
    import time
    from refmark.crosscheck import check_citations
    from refmark.docio import looks_like_entry
    rng = random.Random(7)
    pieces = ["Smith", "China", ", ", " and ", " & ", "et al.", "(", ")", "2019", ", 2020", "'", '"', ". ", "A.", "van ",
              "[", "]", "1", "-", ":", "//", "Ä", "in press", " ", "J.", "pp.", "§"]
    hostile = ["Participants came from " + "China, India, Brazil, Russia, Japan, " * 30,
               "Smith (" + "2019, " * 200 + ")", "(" + "Smith, " * 100 + ")", "A. " * 300, "Smith, J. " * 120,
               '"' * 400, "((((" * 100, "Smith et al. " * 100 + "(2019"]
    hostile += ["".join(rng.choice(pieces) for _ in range(rng.randint(50, 300))) for _ in range(300)]
    refs = results_for(AUTHOR_YEAR)
    start = time.monotonic()
    for text in hostile:
        parse_reference(text[:700])
        looks_like_entry(text[:700])
        check_citations([text], refs)
    assert time.monotonic() - start < 5, "a pattern backtracks"


# --- in-text citation review (Sonnet) findings ----------------------------------------------------------
def test_possessives_folded_names_and_in_press():
    refs = results_for(["Smith, J. (2019). Alpha study. J.", "Øvrebø, H. (2019). Beta study. J.",
                        "Müller, H. (2018). Gamma study. J.", "Kim, S. (in press). Delta study. J."])
    rep = check_citations(["Smith's (2019) work, (Ovrebo, 2019), (Mueller, 2018) and (Kim, in press)."], refs)
    assert rep.missing == [] and rep.uncited == []


def test_numeric_intervals_and_indices_are_not_citations():
    rep = check_citations(["Cited [1]-[4]. The 95% CI was [2, 25], range [1, 100], age [10-20], x[12]."],
                          results_for(NUMBERED))
    assert rep.missing == []


def test_citations_after_the_list_and_in_footnotes_count(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    d = docx.Document()
    d.add_paragraph("Intro (LeCun et al., 2015).")
    d.add_heading("References", 1)
    for r in REFS + [AUTHOR_YEAR[3]]:
        d.add_paragraph(r)
    d.add_heading("Appendix A", 1)
    d.add_paragraph("See (Kingma & Ba, 2015) and (Thompson, 2021) for details.")
    f = tmp_path / "app.docx"
    d.save(str(f))
    cli.main([str(f), "--json", str(tmp_path / "r.json")])
    assert json.loads((tmp_path / "r.json").read_text())["citations"]["uncited"] == []


def test_one_list_per_chapter_skips_the_citation_check(tmp_path, monkeypatch):
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    d = docx.Document()
    d.add_paragraph("Chapter one (Alpha, 2010) (Beta, 2011).")
    d.add_heading("References", 1)
    d.add_paragraph("Alpha, A. (2010). One title here. J.")
    d.add_paragraph("Beta, B. (2011). Two title here. J.")
    d.add_paragraph("Chapter two (Gamma, 2012) (Delta, 2013).")
    d.add_heading("References", 1)
    d.add_paragraph("Gamma, G. (2012). Three title here. J.")
    d.add_paragraph("Delta, D. (2013). Four title here. J.")
    f = tmp_path / "thesis.docx"
    d.save(str(f))
    cli.main([str(f), "--json", str(tmp_path / "r.json")])
    report = json.loads((tmp_path / "r.json").read_text())
    assert report["citations"]["style"] is None and report["citations"]["missing"] == []


def test_footnote_citations_are_read(tmp_path):
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.opc.packuri import PackURI
    from docx.opc.part import Part
    from refmark.docio import note_texts
    d = docx.Document()
    xml = ('<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:footnote w:id="1">'
           '<w:p><w:r><w:t>As argued by (Kingma &amp; Ba, 2015).</w:t></w:r></w:p></w:footnote></w:footnotes>')
    part = Part(PackURI("/word/footnotes.xml"),
                "application/vnd.openxmlformats-officedocument.wordprocessingml.footnotes+xml", xml.encode(), d.part.package)
    d.part.relate_to(part, RT.FOOTNOTES)
    f = tmp_path / "fn.docx"
    d.save(str(f))
    assert note_texts(docx.Document(str(f))) == ["As argued by (Kingma & Ba, 2015)."]


# --- 0.4 inputs: PDF, LaTeX, BibTeX, superscripts, notes, Semantic Scholar ---------------------------------
def test_pdf_entries_are_rebuilt_from_lines():
    from refmark.pdfio import find_references_pdf, split_entries
    text = "\n".join([
        "Intro text (Bocci et al., 2015) and (Chen et al., 2011).", "References",
        "Bocci, E., Graziani, A., & Canestrari, F. (2015). Mechanical 3D characterization of epoxy resin",
        "composites for coating layers. Composites Science, 79, 145-152.",
        "https://doi.org/10.1016/j.compsci.2014.12.120",
        "Chen, J. S., Liao, M. C. (2011). Fundamental charac-", "terization of polymer mixtures.",
        "Journal of Materials Science, 23(12), 1719-1726. https://doi.org/10.1038/s41598-025-",
        "23512-y", "12", "Appendix A", "Hyper-parameters were tuned in 2020 by the team."])
    located, body = find_references_pdf(text)
    raws = [loc.ref.raw for loc in located]
    assert len(raws) == 2 and "characterization of polymer" in raws[1] and raws[1].endswith("s41598-025-23512-y")
    assert "Appendix" not in " ".join(raws) and "Intro text" in body[0]
    assert split_entries(["[1] A. B, \"T one,\" J, 2019.", "continued", "[2] C. D, \"T two,\" J, 2020."]) == \
        ['[1] A. B, "T one," J, 2019. continued', '[2] C. D, "T two," J, 2020.']


def test_pdf_cli_without_pypdf_explains(tmp_path, monkeypatch, capsys):
    import builtins
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4")
    real = builtins.__import__
    monkeypatch.setattr(builtins, "__import__",
                        lambda name, *a, **k: (_ for _ in ()).throw(ImportError()) if name == "pypdf" else real(name, *a, **k))
    assert cli.main([str(f)]) == 2 and 'pip install pypdf' in capsys.readouterr().err


def test_bibtex_parsing_and_latex_citations(tmp_path, monkeypatch):
    from refmark.latexio import bib_reference, parse_bib, read_tex
    bib = r"""@string{nat = "Nature"}
@article{lecun2015, author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}, title = {Deep {L}earning},
  journal = nat # " Reviews", year = 2015, doi = {https://doi.org/10.1038/NATURE14539}}
@comment{ignored}
@book{mu2020, author = {M{\"u}ller, Hans and van der Berg, Anna}, title = "A ``quoted'' title", year = {2020}}"""
    entries = parse_bib(bib)
    assert [e["key"] for e in entries] == ["lecun2015", "mu2020"] and entries[0]["journal"] == "Nature Reviews"
    r = bib_reference(entries[0], 1)
    assert r.doi == "10.1038/nature14539" and r.year == 2015 and r.title == "Deep Learning"
    assert bib_reference(entries[1], 2).raw.startswith("Müller, H., & van der Berg, A. (2020)")
    (tmp_path / "refs.bib").write_text(bib, "utf-8")
    (tmp_path / "p.tex").write_text("Text \\cite{lecun2015}, \\citep[p.~2]{mu2020,ghost}. % \\cite{hidden}\n"
                                    "\\bibliography{refs,../../etc/passwd}\n", "utf-8")
    located, rep, notes = read_tex(tmp_path / "p.tex")
    assert len(located) == 2 and [c.text for c in rep.missing] == ["\\cite{ghost}"]
    assert any("not found" in n for n in notes)  # a path outside the folder is refused
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    assert cli.main([str(tmp_path / "p.tex")]) == 1
    assert cli.main([str(tmp_path / "refs.bib")]) == 1


def test_thebibliography_items_are_checked_and_uncited_reported(tmp_path):
    from refmark.latexio import read_tex
    (tmp_path / "t.tex").write_text(r"""See \cite{a}.
\begin{thebibliography}{9}
\bibitem{a} Y. LeCun, Y. Bengio, and G. Hinton, ``Deep learning,'' \emph{Nature}, 2015.
\bibitem{b} A. Nobody, ``Never cited here,'' \emph{J}, 2019.
\end{thebibliography}""", "utf-8")
    located, rep, _ = read_tex(tmp_path / "t.tex")
    assert len(located) == 2 and rep.uncited == [1] and rep.missing == []


def test_superscript_citations_and_powers():
    from refmark.docio import citation_text
    d = docx.Document()
    p = d.add_paragraph("Deep networks")
    p.add_run("1,3").font.superscript = True
    p.add_run(" and 10")
    p.add_run("3").font.superscript = True
    p.add_run(" cycles.")
    assert citation_text(p) == "Deep networks [1,3] and 103 cycles."


def test_chicago_notes_count_as_citations():
    refs = results_for(["Smith, John. The Long Way Home: A History. New York: Penguin, 2019.",
                        "Doe, Jane. Temples of the Ancient World. London: Verso, 2015.",
                        "Ghost, Al. Never Cited Anywhere at All. Paris: Gallimard, 2010."])
    notes = ["1. John Smith, The Long Way Home: A History (New York: Penguin, 2019), 23.",
             "2. Jane Doe, Temples of the Ancient World (London: Verso, 2015), 11."]
    rep = check_citations(notes, refs)
    assert rep.uncited == [2] and rep.missing == []


def test_semantic_scholar_key_goes_in_a_header_only(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=None):
        seen["url"], seen["headers"] = req.full_url, dict(req.header_items())
        raise urllib.error.HTTPError(req.full_url, 404, "nf", {}, None)
    import urllib.error
    import refmark.sources as src
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "k-secret")
    monkeypatch.setattr(src._API, "open", fake_urlopen)
    c = Client(cache_dir=False)
    assert c.s2_search("Deep learning") == []
    assert "k-secret" not in seen["url"] and seen["headers"].get("X-api-key") == "k-secret"
    monkeypatch.delenv("SEMANTIC_SCHOLAR_API_KEY")
    assert Client(cache_dir=False).s2_off  # without a key the source is not used at all


# --- final review round (Sonnet): inputs and privacy ----------------------------------------------------
def test_text_after_the_list_without_a_heading_is_not_sent(tmp_path):
    d = docx.Document()
    d.add_heading("References", 1)
    d.add_paragraph(REFS[0])
    d.add_paragraph("SECRETAPPENDIX interview notes: the patient said the diagnosis was private in 2021.")
    f = tmp_path / "tail.docx"
    d.save(str(f))
    located, _ = find_references_docx(docx.Document(str(f)))
    assert [loc.ref.raw for loc in located] == [REFS[0]]
    text = "## References\n\n" + REFS[0] + "\n\nSECRET notes: the patient said in 2021 it was private.\n"
    assert [loc.ref.raw for loc in find_references_text(text)] == [REFS[0]]


def test_pdf_running_heads_page_numbers_and_undated_entries():
    from refmark.pdfio import _drop_running_lines, find_references_pdf
    pages = ["Secret Draft - A. Author\nIntro (LeCun et al., 2015).\nPage 1 of 3",
             "Secret Draft - A. Author\nReferences\n[1] Y. LeCun, \"Deep learning,\" Nature, 2015.\nPage 2 of 3",
             "Secret Draft - A. Author\nReferences\n[2] D. Kingma, \"Adam,\" ICLR, 2015.\n3"]
    located, _ = find_references_pdf("\n".join(_drop_running_lines(pages)))
    assert [loc.ref.raw for loc in located] == ['[1] Y. LeCun, "Deep learning," Nature, 2015.',
                                                '[2] D. Kingma, "Adam," ICLR, 2015.']
    located, _ = find_references_pdf("References\nSmith, J. (2019). One title. Journal.\n"
                                     "World Health Organization. (n.d.). Fact sheet on rivers. WHO.")
    assert len(located) == 2


def test_superscript_units_years_and_citations():
    from refmark.docio import citation_text
    d = docx.Document()
    p = d.add_paragraph("Area of 25 m")
    for text, sup in [("2", 1), (" and R", 0), ("2", 1), (" at 3 s", 0), ("-1", 1), (". Deep nets in 2015", 0),
                      ("1", 1), (". Adam is popular", 0), ("2,3", 1), (" and 10", 0), ("3", 1)]:
        p.add_run(text).font.superscript = bool(sup)
    assert citation_text(p) == "Area of 25 m2 and R2 at 3 s-1. Deep nets in 2015 [1]. Adam is popular [2,3] and 103"


def test_latex_details(tmp_path):
    from refmark.latexio import _names, bib_reference, parse_bib, read_tex, resolve_crossrefs
    (tmp_path / "sec.tex").write_text("More in \\cite{b} and \\cite{nokey}.", "utf-8")
    (tmp_path / "main.tex").write_text(r"""\setcitestyle{authoryear}
Intro \cite{a}. \input{sec}
\begin{thebibliography}{9}
\bibitem{a} Y. LeCun and G. Hinton, ``Deep learning,'' \emph{Nature}, 2015.
\bibitem{b} A. Other, ``Second paper title,'' \emph{J}, 2019.
\end{thebibliography}
Appendix: see \cite{b}.""", "utf-8")
    located, rep, notes = read_tex(tmp_path / "main.tex")
    assert [c.text for c in rep.missing] == ["\\cite{nokey}"] and rep.uncited == []
    assert _names("{Johnson and Johnson} and Smith, J.") == ["Johnson and Johnson", "Smith, J."]
    entries = resolve_crossrefs(parse_bib(r"""@inproceedings{c1, crossref = {proc1}, author = {Roe, R.},
      title = {Child paper title here}}
    @proceedings{proc1, title = {Proceedings of Things}, year = {2020}, publisher = {ACM}}
    @misc{w, author = {Lee, K.}, title = {A web page about things}, year = {2021}, url = {https://x.org/p}}
    @article{d, author = {A, B}, title = {T one two}, year = 2020, doi = {http://dx.doi.org/10.1000/A\_B}}"""))
    assert [e["key"] for e in entries] == ["c1", "w", "d"] and entries[0]["year"] == "2020"
    assert bib_reference(entries[1], 2).url == "https://x.org/p"
    assert bib_reference(entries[2], 3).doi == "10.1000/a_b"
    assert "ǎ" not in bib_reference({"key": "v", "title": r"$\varepsilon$-greedy \url{http://x.org}"}, 1).raw


def test_cli_messages_for_folders_bad_files_and_options(tmp_path, capsys):
    import pytest as _pytest

    from refmark.cli import main, shown
    assert main([str(tmp_path)]) == 2 and "is a folder" in capsys.readouterr().err
    (tmp_path / "empty.docx").write_bytes(b"")
    assert main([str(tmp_path / "empty.docx")]) == 2
    err = capsys.readouterr().err
    assert "not a readable Word" in err and "PackageNotFound" not in err
    with _pytest.raises(SystemExit):
        main(["x.docx", "--workers", "-3"])
    assert shown("[2] A. Vaswani, title", 2) == "A. Vaswani, title" and shown("[3] X", 2) == "[3] X"


def test_latex_quotes_and_escapes_become_plain_text():
    from refmark.latexio import _plain
    from refmark.parse import parse_reference
    text = _plain(r"Y. LeCun and G. Hinton, ``Deep learning,'' \emph{Nature}, 2015. R\&D, 50\%")
    assert "``" not in text and "R&D, 50%" in text
    assert parse_reference(text, 1).title == "Deep learning"


# --- final Sonnet audit (PDF, LaTeX, re-checking a --fix copy) ---------------------------------------------
def test_pdf_keeps_repeated_volume_lines_and_hyphenated_dois():
    from refmark.pdfio import _drop_running_lines, _join, find_references_pdf
    pages = ["Head\nReferences\nLee, K. (2019). One title here. Journal of Bar,\n8(2), 1-9.\nFoot",
             "Head\nKim, J. (2020). Another title here. Journal of Bar,\n8(2), 1-9.\nMore, A. (2021). Third. J.\nFoot"]
    text = "\n".join(_drop_running_lines(pages))
    assert text.count("8(2), 1-9.") == 2 and "Head" not in text
    assert _join(["https://doi.org/10.1016/j.abc-", "def.2020.01"]) == "https://doi.org/10.1016/j.abc-def.2020.01"
    assert _join(["deep learn-", "ing works"]) == "deep learning works"
    lines = ["References", "Smith, J. (2020). A first title. Journal, 1(2), 3-4.",
             "Lee, K., Park, S., & Choi, Y. (2019).",
             "Ethics of artificial intelligence in medicine. Journal of Foo, 12(3).",
             "Kim, J. (2021). A last title. Journal, 3(1), 1-2.", "Funding", "This work was funded by X in 2020."]
    located, _ = find_references_pdf("\n".join(lines))
    assert len(located) == 3 and "Funding" not in located[-1].ref.raw


def test_latex_crossref_parents_bibitem_on_begin_line_accents_and_loops(tmp_path):
    from refmark.latexio import _plain, read_tex
    (tmp_path / "refs.bib").write_text(r"""@proceedings{proc20, title = {Proceedings of Things}, year = {2020}}
@inproceedings{a, crossref = {proc20}, author = {Garc{\'\i}a, M.}, title = {A paper title here}}""", "utf-8")
    (tmp_path / "main.tex").write_text(r"""\newcommand{\mycite}[1]{\cite{#1}}
See \cite{a}, \cite{proc20} and \cites{a}{a}. \input{main}
\bibliography{refs}""", "utf-8")
    located, rep, notes = read_tex(tmp_path / "main.tex")
    assert len(located) == 1 and rep.missing == [] and "García" in located[0].ref.raw
    assert any("includes itself" in n for n in notes)
    (tmp_path / "b.tex").write_text("Text \\cite{x}.\n\\begin{thebibliography}{9}\\bibitem{x} A. B, ``Title words,'' "
                                    "J, 2020.\n\\end{thebibliography}", "utf-8")
    located, rep, _ = read_tex(tmp_path / "b.tex")
    assert len(located) == 1 and rep.missing == []
    assert _plain(r"1990\textendash 2000 $\beta$-catenin") == "1990–2000 β-catenin"


def test_a_copy_with_pending_fixes_is_read_as_if_accepted(tmp_path):
    from refmark.fix import apply_fixes
    d = docx.Document()
    d.add_heading("References", 1)
    p = d.add_paragraph("Devlin, J., & Lee, K. (2012). BERT: Pre-training of deep bidirectional transformers. NAACL.")
    d.add_paragraph(REFS[0])
    res = Result(parse_reference(p.text, 1), MISMATCH, fixes=[{"old": "2012", "new": "2019", "why": "year"}])
    from refmark.docio import Located
    assert apply_fixes(d, [Located(res.ref, p)], [res])
    d.save(str(tmp_path / "f.docx"))
    located, _ = find_references_docx(docx.Document(str(tmp_path / "f.docx")))
    assert len(located) == 2 and "(2019)" in located[0].ref.raw


# --- final security audit -------------------------------------------------------------------------------
def test_prose_after_the_list_is_never_taken_for_entries(tmp_path):
    from refmark.pdfio import find_references_pdf
    text = "\n".join(["References", "[1] Smith, J. (2020). A study of things. Journal of Stuff, 4(2), 1-10.",
                      "[2] Doe, A. (2019). Another study. Nature, 5, 2-9.",
                      "SECRET interview with client Acme in 2022 about salary.",
                      "Smith (2020). Further reading mentioned in the discussion."])
    located, _ = find_references_pdf(text)
    assert "SECRET" not in " ".join(loc.ref.raw for loc in located)
    d = docx.Document()
    d.add_heading("References", 1)
    d.add_paragraph(REFS[0])
    d.add_paragraph("SECRET interview with client Acme conducted in 2022, salary 91000 euro.")
    d.add_paragraph("SECRET second note: the client said this in 2021 at the meeting.")
    d.add_paragraph(REFS[1])
    located, _ = find_references_docx(d)
    assert "SECRET" not in " ".join(loc.ref.raw for loc in located) and len(located) == 2


def test_outputs_never_replace_the_input_by_case_or_hard_link(tmp_path, capsys):
    import os

    from refmark.cli import main
    src = tmp_path / "Paper.docx"
    docx.Document().save(str(src))
    os.link(src, tmp_path / "hl.json")
    before = src.read_bytes()
    for out in ("hl.json", "PAPER.DOCX"):
        assert main([str(src), "--json", str(tmp_path / out)]) == 2
    assert src.read_bytes() == before and "never overwrites" in capsys.readouterr().err


def test_api_redirects_drop_keys_and_bib_urls_drop_tokens():
    import urllib.request

    from refmark.latexio import bib_reference
    from refmark.sources import _ApiRedirects
    req = urllib.request.Request("https://api.openalex.org/works", headers={"Authorization": "Bearer K"})
    new = _ApiRedirects().redirect_request(req, None, 302, "Found", {}, "https://example.org/works")
    assert new is not None and not new.has_header("Authorization")
    ref = bib_reference({"key": "w", "title": "A page title here", "year": "2021",
                         "url": "https://x.org/p?token=SECRET#frag"}, 1)
    assert "SECRET" not in ref.raw and ref.url == "https://x.org/p"


def test_terminal_text_drops_escapes_and_bidi_overrides():
    from refmark.cli import clean
    assert clean("a\x1b]0;PWN\x07b‮c") == "a]0;PWNbc"


def test_setup_saves_keys_privately_and_never_prints_them(tmp_path, capsys, monkeypatch):
    import os
    import stat

    from refmark.config import config_path, load, setup
    answers = iter(["oa-KEY-12345678", "", "me@example.org"])
    assert setup(ask=lambda p: next(answers), ask_secret=lambda p: next(answers)) == 0
    out = capsys.readouterr().out
    assert "oa-KEY-12345678" not in out and "set" in out
    path = config_path()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600 or os.name == "nt"
    assert load() == {"openalex_key": "oa-KEY-12345678", "s2_key": None, "mailto": "me@example.org"}
    monkeypatch.setenv("OPENALEX_API_KEY", "env-key-87654321")
    assert load()["openalex_key"] == "env-key-87654321"  # the environment wins
    answers = iter(["-", "bad key with spaces", "", ""])
    assert setup(ask=lambda p: next(answers), ask_secret=lambda p: next(answers)) == 0
    assert load()["openalex_key"] == "env-key-87654321" and "openalex_key" not in path.read_text()
    from refmark.sources import Client
    monkeypatch.delenv("OPENALEX_API_KEY")
    c = Client(cache_dir=False)
    assert c.openalex_key is None and c.mailto == "me@example.org"


def test_mailto_and_keys_go_only_to_their_own_service(monkeypatch):
    import json as _json

    import refmark.sources as src
    seen = []

    class Resp:
        def __init__(self, url):
            self.url = url

        def read(self):
            return _json.dumps({"message": {"items": []}, "results": [], "data": []}).encode()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(req, timeout=None):
        seen.append((req.full_url, dict(req.header_items())))
        return Resp(req.full_url)
    monkeypatch.setattr(src._API, "open", fake)
    monkeypatch.setenv("REFMARK_MAILTO", "me@example.org")
    monkeypatch.setenv("OPENALEX_API_KEY", "oa-secret-123456")
    monkeypatch.setenv("SEMANTIC_SCHOLAR_API_KEY", "s2-secret-123456")
    c = src.Client(cache_dir=False)
    for url in (src.CROSSREF + "/works?x=1", src.OPENALEX + "/works?x=1", src.S2 + "/paper/search?x=1"):
        c.get_json(url)
    for url, headers in seen:
        flat = " ".join(f"{k}:{v}" for k, v in headers.items()) + url
        assert ("me@example.org" in flat) == url.startswith(src.CROSSREF)
        assert ("oa-secret" in flat) == url.startswith(src.OPENALEX)
        assert ("s2-secret" in flat) == url.startswith(src.S2)
        assert "secret" not in url and "example.org" not in url


# --- round 1 of the six-agent audit ------------------------------------------------------------------
def test_text_lists_with_bullets_wraps_and_prose_after():
    text = ("## References\n\n- **Smith, J.** (2020). Deep learning for machine things and\n"
            "  more stuff about it. Journal of AI, 12(3), 45-67.\n- Jones, A. (2019). Another title. J. B.\n"
            "+ Roe, R. (2018). A third title is here. J. C.\n\nSECRET prose after the list in 2021, not a reference.\n")
    raws = [loc.ref.raw for loc in find_references_text(text)]
    assert len(raws) == 3 and raws[0].endswith("45-67.") and "SECRET" not in " ".join(raws)


def test_latex_round_one(tmp_path):
    from refmark.latexio import _names, _plain, read_tex
    assert _names("Kaiming He and\n  Xiangyu Zhang and Jian Sun") == ["He, K.", "Zhang, X.", "Sun, J."]
    assert _names("Smith, Jr., John") == ["Smith, J."]
    assert _plain(r"Wi\k{e}cek $\mathcal{O}(n)$ Multi\-modal CO\textsubscript{2} a---b") == "Więcek O(n) Multimodal CO2 a—b"
    (tmp_path / "refs.bib").write_bytes("@article{Caf, author={M\xfcller, A.}, title={Caf\xe9 au lait}, year=2020}".encode("cp1252"))
    (tmp_path / "sec").mkdir()
    (tmp_path / "sec" / "one.tex").write_text(r"\input{sec/two}", "utf-8")
    (tmp_path / "sec" / "two.tex").write_text(r"\citep[see \textbf{bold}]{caf}", "utf-8")
    (tmp_path / "main.tex").write_text("\\begin{verbatim}\\cite{inverb}\\end{verbatim}\n\\iffalse \\cite{off} \\fi\n"
                                       "\\input{sec/one} \\citepalias{caf}\n\\bibliography{refs}", "utf-8")
    located, rep, notes = read_tex(tmp_path / "main.tex")
    assert "Café" in located[0].ref.raw and rep.missing == [] and len(rep.cites) == 2


def test_word_round_one(tmp_path):
    from docx.enum.text import WD_BREAK

    from refmark.docio import annotate_docx
    d = docx.Document()
    d.add_heading("References", 1)
    p = d.add_paragraph()
    p.add_run(REFS[0])
    p.add_run().add_break(WD_BREAK.LINE)
    p.add_run(REFS[1])
    d.add_heading("Preprints", 2)
    d.add_paragraph("Kim, J., & Lee, S. (2021). A preprint about sleep and memory. arXiv.")
    d.add_paragraph("https://doi.org/10.1000/xyz123")
    located, heading = find_references_docx(d)
    assert len(located) == 3 and located[2].ref.raw.endswith("10.1000/xyz123")
    results = [Result(loc.ref, NOT_FOUND) for loc in located]
    for _ in range(2):  # a second run replaces refmark's comments instead of stacking them
        annotate_docx(d, located, results, heading, "summary")
    assert heading.text == "References"
    assert sum(c.author == "refmark" for c in d.comments) == 3


def test_pdf_round_one():
    from refmark.pdfio import _drop_running_lines, _strip_line_numbers
    entries = [f"Name{i}, A. ({1980 + i}). Collected essays on topic {i}.\nOxford University Press." for i in range(40)]
    pages = ["Head\nReferences\n" + "\n".join(entries[:20]), "Head\n" + "\n".join(entries[20:])]
    text = "\n".join(_drop_running_lines(pages))
    assert text.count("Oxford University Press.") == 40 and "Head" not in text
    numbered = "\n".join(f"{i} line {i} of the manuscript" for i in range(1, 30))
    assert _strip_line_numbers(numbered).splitlines()[0] == "line 1 of the manuscript"


def test_accuracy_round_one():
    from refmark.check import is_standard
    from refmark.parse import parse_reference, title_altered
    t = "Prevalence of %s among pregnant women attending antenatal clinics in rural Kenya"
    assert title_altered(t % "hypotension", t % "hypertension") and not title_altered(t % "colour", t % "color")
    assert title_altered(t % "type 1 diabetes", t % "type 2 diabetes")
    assert not is_standard("Smith, J. (2019). Compliance with ISO 14040-2006 in life cycle assessment. J, 5, 1.")
    assert is_standard("Ministry of Transport (2011). JTG E20-2011, Standard Test Methods.")
    assert parse_reference("Doe J, Roe R. Effects of sleep. Nature. 2021 Jan 5;589:12-5. Epub 2018 Dec 1.", 1).year == 2021
    assert parse_reference("Said, Edward W. Orientalism. New York: Pantheon Books, 1978.", 1).title == "Orientalism"
    assert parse_reference("Smith, John. 2010. \"Effects of Sleep on Memory.\" Psychol. Bull. 136: 1.", 1).title == \
        "Effects of Sleep on Memory"


def test_author_year_cites_need_the_first_author_and_letter():
    refs = results_for(["Wang, L. (2020a). One. J.", "Wang, L. (2020b). Two. J.", "Wang, X. (2020). Three. J.",
                        "Zhang, W., & Li, Q. (2021). Four. J.", "Al-Mansoori, K. (2016). Five. J."])
    rep = check_citations(["(Wang, 2020a; Wang, 2020b; Wang, 2020; Zhang & Li, 2021; Almansoori, 2016)",
                           "(Wang, 2020c) and (Li, 2021)."], refs)
    assert sorted(c.text for c in rep.missing) == ["(Li, 2021)", "(Wang, 2020c)"] and rep.uncited == []


def test_cli_rejects_old_formats_and_wrong_output_names(tmp_path, capsys):
    from refmark.cli import main
    (tmp_path / "a.doc").write_bytes(b"\xd0\xcf\x11\xe0")
    assert main([str(tmp_path / "a.doc")]) == 2 and "save it as .docx" in capsys.readouterr().err
    src = tmp_path / "p.docx"
    docx.Document().save(str(src))
    assert main([str(src), "-o", str(tmp_path / "out.txt")]) == 2 and "must end in .docx" in capsys.readouterr().err


def test_security_round_one(monkeypatch, capsys):
    import time as _time
    import urllib.request

    from refmark.config import load
    from refmark.latexio import bib_reference
    from refmark.parse import parse_reference
    from refmark.sources import _ApiRedirects, safe_query
    assert safe_query("Smith (2020). T. https://u:pw@intra.example/p?token=SECRET#f file:///Users/x/a.pdf "
                      "www.x.org/read/TOKEN me@x.org") == "Smith (2020). T. intra.example www.x.org"
    monkeypatch.setenv("OPENALEX_API_KEY", "abcdefgh123\n")
    assert load()["openalex_key"] == "abcdefgh123"  # a trailing line break from $(cat file) is dropped
    monkeypatch.setenv("OPENALEX_API_KEY", "abcd\nefgh123")
    assert load()["openalex_key"] is None and "not valid" in capsys.readouterr().err
    req = urllib.request.Request("https://api.crossref.org/w", headers={"User-Agent": "refmark mailto:me@x.org"})
    new = _ApiRedirects().redirect_request(req, None, 302, "Found", {}, "https://other.org/w")
    assert "mailto" not in new.get_header("User-agent")
    t0 = _time.time()
    bib_reference({"key": "q", "title": '"' * 50000, "year": "2020"}, 1)
    parse_reference("Smith, J. (2020). " + '"a' * 20000, 1)
    assert _time.time() - t0 < 3
    from refmark.docio import looks_like_entry
    assert not looks_like_entry("1. SECRET Revise Chapter 3 before 2024 deadline and send to supervisor Prof. Lee.")
    assert not looks_like_entry("See http://internal.example/plan?token=SECRET for the plan in 2021.")
    assert looks_like_entry("1. World Health Organization. Global tuberculosis report 2020. Geneva: WHO; 2020.")


# --- round 2 of the six-agent audit ------------------------------------------------------------------
def test_round_two_parsing_and_matching():
    from refmark.parse import parse_reference
    r = parse_reference("LeCun, Y. et al. Deep learning. Nature 521, 436–444 (2015). doi:10.1038/nature14539", 1)
    assert r.title == "Deep learning"
    assert parse_reference("Said, E. W. (1978). Orientalism. Pantheon Books.", 1).title == "Orientalism"
    refs = results_for(["Smith-Jones, A. (2019). One. J.", "García-López, M., & Ruiz, P. (2016). Two. J."])
    rep = check_citations(["(Smith-Jones, 2019) and (García-López & Ruiz, 2016)."], refs)
    assert rep.missing == [] and rep.uncited == []


def test_round_two_text_and_latex(tmp_path):
    from refmark.latexio import read_tex
    text = ("References\n\n1. Vaswani, A., Shazeer, N., Parmar, N., Gomez,\nA. N., Kaiser, L. (2017). Attention is all\n"
            "you need. NeurIPS.\nhttps://doi.org/10.48550/arXiv.1706.03762\n2. LeCun, Y. (2015). *Deep learning*. Nature.\n"
            "[https://doi.org/10.1038/nature14539](https://doi.org/10.1038/nature14539)\n")
    located = find_references_text(text)
    assert len(located) == 2 and located[0].ref.raw.startswith("1. Vaswani") and located[1].ref.doi == "10.1038/nature14539"
    assert "*" not in located[1].ref.raw
    (tmp_path / "m.tex").write_text(r"""\begin{filecontents*}{inline.bib}
@article{in1, author={Doe, J.}, title={An inline entry title}, year={2020}}
@misc{empty, note={nothing}}
\end{filecontents*}
See \cite{in1}. \verb|\cite{fake}| \newcites{sup}{Supplementary References}
\citetext{see \citealp{in1}}
\bibliography{inline}""", "utf-8")
    located, rep, notes = read_tex(tmp_path / "m.tex")
    assert len(located) == 1 and rep.missing == []


def test_round_two_word_soft_breaks_and_numbering():
    from docx.enum.text import WD_BREAK
    d = docx.Document()
    d.add_heading("References", 1)
    p = d.add_paragraph()
    p.add_run("LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature,")
    p.add_run().add_break(WD_BREAK.LINE)
    p.add_run("521, 436-444. https://doi.org/10.1038/nature14539")
    located, _ = find_references_docx(d)
    assert len(located) == 1 and located[0].ref.doi == "10.1038/nature14539"


def test_round_two_pdf_chicago_and_after_list():
    from refmark.pdfio import find_references_pdf
    text = "\n".join(["References", "Anderson, Paul. Statistical Methods. London: Routledge,", "2015.",
                      "Patel, Sunil. \"Sleep.\" Science Daily, 2017.", "https://www.sciencedaily.com/r/170303.htm.",
                      "World Health Organization. Global Report on Infection Control. Geneva:", "WHO, 2021.",
                      "Brown, T. (2020). The social life of cities. Oxford University Press.",
                      "In 2019 we collected the SECRET samples from three regions and analysed them."])
    raws = [loc.ref.raw for loc in find_references_pdf(text)[0]]
    assert len(raws) == 4 and "SECRET" not in " ".join(raws)


def test_datasets_and_theses_get_a_note_not_a_mismatch():
    class Data(FakeClient):
        def crossref_search(self, q):
            return [Work("datacite", "ERA5 hourly data on single levels from 1940 to present", 2018, ["C3S"])]
    r = check_reference(parse_reference("Hersbach, H., Bell, B. (2023). ERA5 hourly data on single levels from 1940 to "
                                        "present [Data set]. Copernicus.", 1), Data())
    assert r.verdict == VERIFIED and r.issues


def test_security_round_two(tmp_path, capsys):
    import os
    import time as _time

    from refmark.cli import main
    from refmark.latexio import read_bib_file, read_tex
    bomb = "@string{a0 = \"xx\"}\n" + "".join(f"@string{{a{i} = a{i - 1} # a{i - 1}}}\n" for i in range(1, 33))
    (tmp_path / "b.bib").write_text(bomb + "@misc{k, title = a32, author = {A, B}, year = 2020}", "utf-8")
    (tmp_path / "v.tex").write_text("\\begin{comment}\n" * 50000 + "\\begin{verbatim}x" * 20000 + "\\iffalse" * 20000,
                                    "utf-8")
    t0 = _time.time()
    read_bib_file(tmp_path / "b.bib")
    read_tex(tmp_path / "v.tex")
    assert _time.time() - t0 < 5
    src = tmp_path / "p.docx"
    docx.Document().save(str(src))
    victim = tmp_path / "victim.txt"
    victim.write_text("keep", "utf-8")
    os.symlink(victim, tmp_path / "p.refmark.docx")
    assert main([str(src)]) == 2 and victim.read_text("utf-8") == "keep"
    assert "symbolic link" in capsys.readouterr().err


def test_hidden_text_is_not_read():
    d = docx.Document()
    d.add_heading("References", 1)
    p = d.add_paragraph(REFS[0])
    p.add_run(" SECRET hidden").font.hidden = True
    located, _ = find_references_docx(d)
    assert "SECRET" not in located[0].ref.raw


# --- round 3 of the six-agent audit ------------------------------------------------------------------
def test_round_three_accuracy():
    from refmark.check import author_score
    from refmark.parse import parse_reference
    w = Work("crossref", "Deep widgets for sorting", 2020, ["Smith", "Jones", "Lee", "Wu", "Kim"])
    assert author_score(parse_reference("Brown, J., Jones, K., Lee, M., Wu, Z., & Kim, Y. (2020). Deep widgets "
                                        "for sorting. J.", 1), w) == 0.0
    assert author_score(parse_reference("Zhong, K., Cho, J., Yu, S. (2020). X y z. J.", 1),
                        Work("crossref", "X y z", 2020, ["Zhang", "Cho", "Yu"])) == 0.0

    class Data(FakeClient):
        def crossref_search(self, q):
            return [Work("crossref", "ImageNet large scale visual recognition dataset", 2015, ["Russakovsky", "Deng"])]
    r = check_reference(parse_reference("Black, J., White, K. (2015). ImageNet large scale visual recognition "
                                        "dataset. Journal of Widgets.", 1), Data())
    assert r.verdict == MISMATCH
    assert parse_reference("Smith, J., Doe, A.: A study of things. J. Comput. 12(3), 45--67 (2020)", 1).title == \
        "A study of things"
    assert parse_reference("Jones, R. (2019). Do widgets matter? Policy Review, 4, 1-5.", 1).title == "Do widgets matter?"
    assert parse_reference("See https://example.com/paper/10.1234/abc?token=SECRET", 1).doi == "10.1234/abc"


def test_round_three_latex(tmp_path):
    from refmark.latexio import _plain, read_tex
    assert "https://doi.org/10.1/x" in _plain(r"\href{https://doi.org/10.1/x}{Link}")
    (tmp_path / "m.tex").write_text("See \\cite{a}. a \\\\% \\cite{zzz}\n%\\begin{verbatim}\n\\bibliography{refs}", "utf-8")
    (tmp_path / "m.bbl").write_text("\\begin{thebibliography}{1}\n\\bibitem[Smith(2020{\\natexlab{a}})]{a} Smith, J. "
                                    "(2020\\natexlab{a}). Alpha title words. \\emph{J}, 1, 2.\n\\end{thebibliography}",
                                    "utf-8")
    located, rep, notes = read_tex(tmp_path / "m.tex")
    assert len(located) == 1 and located[0].ref.title == "Alpha title words" and rep.missing == []


def test_round_three_privacy(tmp_path):
    from refmark.latexio import bib_reference
    d = docx.Document()
    d.add_heading("Sources", 1)
    d.add_paragraph("Smith (2020) showed that our hydrogel formulation ABC-123 degrades slowly in vitro at pH 7.")
    d.add_paragraph("Jones (2019) found that the same compound is stable when stored cold for months.")
    assert find_references_docx(d)[0] == []
    ref = bib_reference({"key": "k", "title": "A title here", "year": "2020", "doi": "UNPUBLISHED RESULT: x",
                         "eprint": "SECRET abstract", "archiveprefix": "arXiv"}, 1)
    assert ref.doi is None and ref.arxiv is None and "SECRET" not in ref.raw


def test_cache_entries_expire(tmp_path, monkeypatch):
    import time as _time

    import refmark.sources as src
    c = src.Client(cache_dir=tmp_path)
    c._remember("u", {"a": 1})
    c._remember("m", src._MISS)
    c.save_cache()
    later = _time.time() + 2 * 24 * 3600
    monkeypatch.setattr(src.time, "time", lambda: later)
    c2 = src.Client(cache_dir=tmp_path)
    assert "u" in c2._cache and "m" not in c2._cache  # a "not found" is asked again after a day


def test_round_three_word_lines():
    from docx.enum.text import WD_BREAK
    d = docx.Document()
    d.add_heading("References", 1)
    p = d.add_paragraph()
    p.add_run("LeCun, Y., Bengio, Y., & Hinton, G.")
    p.add_run().add_break(WD_BREAK.LINE)
    p.add_run("(2015). Deep learning. Nature, 521, 436-444.")
    d.add_paragraph("Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic")
    d.add_paragraph("optimization. ICLR.")
    located, _ = find_references_docx(d)
    assert [loc.ref.raw[:6] for loc in located] == ["LeCun,", "Kingma"] and located[1].ref.raw.endswith("ICLR.")


def test_round_four_cli(tmp_path, capsys):
    from refmark.check import _cited_author_count
    from refmark.cli import main
    assert _cited_author_count("Vaswani, A. et al. Attention is all you need. NeurIPS 2017.") <= 1
    src = tmp_path / "p.docx"
    docx.Document().save(str(src))
    mine = tmp_path / "refs.bib"
    mine.write_text("@article{lecun, title={Mine}}", "utf-8")
    assert main([str(src), "--bib", str(mine)]) == 2 and mine.read_text("utf-8") == "@article{lecun, title={Mine}}"
    assert "refmark did not write it" in capsys.readouterr().err
    copy = tmp_path / "a.refmark.docx"
    docx.Document().save(str(copy))
    assert main([str(copy), str(tmp_path / "b.refmark.docx")]) == 2  # only refmark's own copies: nothing to check


def test_round_four_parsing_and_verdicts():
    from refmark.check import author_score, venue_differs
    from refmark.parse import parse_reference
    assert parse_reference("Smith J, Doe B. Heat and rats. Lancet. 2019;393:1-8.", 1).title == "Heat and rats"
    assert parse_reference("LeCun Y.A., Bengio Y.B., Hinton G.E. Deep learning. Nature 2015.", 1).title == "Deep learning"
    w = Work("crossref", "Attention is all you need", 2017, ["Vaswani", "Shazeer", "Parmar", "Uszkoreit", "Jones"])
    assert author_score(parse_reference("Li, X., Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J. (2017). "
                                        "Attention is all you need.", 1), w) == 0.0
    sci = Work("crossref", "Reducing the dimensionality of data", 2006, ["Hinton", "Salakhutdinov"], venue="Science")
    assert venue_differs(parse_reference("Hinton GE, Salakhutdinov RR. Reducing the dimensionality of data. "
                                         "Circulation. 2006;313:504-7.", 1), sci)
    nat = Work("crossref", "Two-dimensional gas of electrons", 2005, ["Novoselov", "Geim"], venue="Nature")
    assert venue_differs(parse_reference("Novoselov, K., & Geim, A. (2005). Two-dimensional gas of electrons. "
                                         "Nature Nanotechnology, 438, 197-200.", 1), nat)


def test_round_four_text_and_bib(tmp_path):
    from refmark.latexio import _names, bib_reference, read_tex
    t = ("References\nhttps://doi.org/10.1038/nature14539\nhttps://arxiv.org/abs/1706.03762\n10.1000/abc123\n"
         "Smith, J. (2020). A title here. J.\n- [x] Kay, A. (2018). One title. J. #read\n")
    assert len(find_references_text(t)) == 5
    assert _names("Guy L. Steele Jr.") == ["Steele, G. L."]
    many = " and ".join(f"Author{i}, A." for i in range(150))
    ref = bib_reference({"key": "big", "author": many, "title": "A collaboration paper title", "year": "2020"}, 1)
    assert "A collaboration paper title" in ref.raw
    (tmp_path / "refs.bib").write_text("@misc{web1, howpublished={\\url{https://x.org/p}}, year=2019}", "utf-8")
    (tmp_path / "m.tex").write_text("\\cite{web1}\n\\bibliography{refs}", "utf-8")
    assert read_tex(tmp_path / "m.tex")[1].missing == []


def test_every_chapter_list_is_checked():
    d = docx.Document()
    for i, ref in enumerate(REFS):
        d.add_heading(f"Chapter {i + 1}", 1)
        d.add_paragraph("Text.")
        d.add_heading("References", 2)
        d.add_paragraph(ref)
    located, _ = find_references_docx(d)
    assert [loc.ref.index for loc in located] == [1, 2]


def test_security_round_four(tmp_path):
    import json as _json

    from refmark.latexio import bib_reference, read_tex
    from refmark.parse import parse_reference
    from refmark.sources import Client, safe_query
    assert parse_reference("Smith (2020). T. J. doi:10.1234/abc.def;jsessionid=SECRET", 1).doi == "10.1234/abc.def"
    ref = bib_reference({"key": "k", "title": "A title here", "year": "2020",
                         "note": "doi:10.1234/abc.def?casa_token=SECRET#frag"}, 1)
    assert ref.doi == "10.1234/abc.def" and "SECRET" not in ref.raw
    assert "SECRET" not in safe_query("T. overleaf.com/read/SECRETTOKEN drive.google.com/file/d/SECRET/view")
    text = "References\nWu, Y. (2017). A title. J. Foo, 5, 1-12.\nFigure 3. SECRET result measured in 2022.\n"
    assert "SECRET" not in " ".join(loc.ref.raw for loc in find_references_text(text))
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "http-cache.json").write_text(_json.dumps({"u": {"t": "x", "d": 1}, "v": {"t": None}}))
    assert Client(cache_dir=tmp_path / "cache")._cache == {}
    (tmp_path / "out").mkdir()
    (tmp_path / "out" / "x.bbl").write_text("\\begin{thebibliography}{1}\\bibitem{a} SECRET, A. (2020). T. J.\n"
                                            "\\end{thebibliography}", "utf-8")
    (tmp_path / "in").mkdir()
    (tmp_path / "in" / "m.tex").write_text("\\cite{a}\n\\bibliography{../out/x}", "utf-8")
    located, _, _ = read_tex(tmp_path / "in" / "m.tex")
    assert located == []


# --- round 5 of the six-agent audit ------------------------------------------------------------------
def test_round_five_parsing():
    from refmark.parse import clean_doi, parse_reference, title_similarity
    for raw, title, year in [
        ("Li, X., Wang, Y. (2021) Fatigue behavior of SBS modified binder, Construction and Building Materials, 300, "
         "124-135.", "Fatigue behavior of SBS modified binder", 2021),
        ("Ioffe, S. and Szegedy, C., 2015, June. Batch normalization: Accelerating training. In ICML (pp. 448-456).",
         "Batch normalization: Accelerating training", 2015),
        ("J. Devlin et al. BERT: pre-training of deep transformers. In NAACL, 2019.",
         "BERT: pre-training of deep transformers", 2019),
        ("A. Smith et al., Fast asphalt mixing, J. Roads 5 (2020) 1-10.", "Fast asphalt mixing", 2020),
        ("Y. Yorozu, M. Hirano, \"Electron spectroscopy studies on media,\" IEEE Transl. J. Magn. Japan, vol. 2, "
         "pp. 740-741, Aug. 1987 [Digests 9th Annual Conf. Magnetics Japan, p. 301, 1982].",
         "Electron spectroscopy studies on media", 1987)]:
        r = parse_reference(raw, 1)
        assert (r.title, r.year) == (title, year), raw
    assert title_similarity("Pride & Prejudice", "Pride and Prejudice") == 1.0
    assert clean_doi("10.1234/john.doe@gmail.com") is None
    assert clean_doi("10.1002/(SICI)1097-4571(199806)49:8<693::AID-ASI4>3.0.CO;2-O").endswith("3.0.co;2-o")


def test_round_five_inputs_and_privacy(tmp_path, capsys):
    from refmark.cli import main
    from refmark.sources import safe_query
    t = ("# References {#refs}\n\n\\[1\\] Smith, J. (2020). Deep learning for roads. *Journal*, 5(2), 1-10.\n\n"
         "\\[2\\] Doe, A. (2019). Another one here. *Nature*, 1, 2-3.\n\n"
         "Reviewer comments (2024): the SECRET dosage results of 2023 are confidential.\n")
    raws = [loc.ref.raw for loc in find_references_text(t)]
    assert len(raws) == 2 and "SECRET" not in " ".join(raws)
    assert "TOKEN" not in safe_query("T. 192.168.1.5/share/TOKEN example.COM/p/TOKEN host.org?token=TOKEN")
    refs = results_for(["World Health Organization. (2020). Global report. Geneva.",
                        "Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization. ICLR."])
    rep = check_citations(["As (WHO, 2020) and (Kingma & Ba, 2015) show."], refs)
    assert rep.missing == []
    src = tmp_path / "p.docx"
    docx.Document().save(str(src))
    notes = tmp_path / "notes.md"
    notes.write_text("refmark: ask supervisor\n", "utf-8")
    assert main([str(src), "--html", str(notes)]) == 2 and notes.read_text("utf-8") == "refmark: ask supervisor\n"


def test_round_five_cli(tmp_path, capsys, monkeypatch):
    from refmark.cli import _written_by_refmark, main
    monkeypatch.setattr(cli, "Client", lambda **kw: FakeClient())
    a = tmp_path / "a.docx"
    d = docx.Document()
    d.add_heading("References", 1)
    d.add_paragraph(REFS[0])
    d.save(str(a))
    (tmp_path / "b.docx").write_bytes(a.read_bytes())
    files = [str(tmp_path / "a.docx"), str(tmp_path / "b.docx")]
    main([*files, "--json", str(tmp_path / "r.json")])
    again = [*files, str(tmp_path / "a.refmark.docx"), str(tmp_path / "b.refmark.docx")]
    assert main([*again, "--json", str(tmp_path / "r.json")]) != 2  # copies skipped, own report replaced
    assert "skipping 2 file(s)" in capsys.readouterr().err
    assert _written_by_refmark(tmp_path / "a.refmark.docx")
    (tmp_path / "x.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    assert main([str(tmp_path / "x.png")]) == 2 and "unsupported file type" in capsys.readouterr().err


def test_round_six_verdicts():
    from refmark.check import check_reference
    from refmark.parse import parse_reference
    smith = Work("crossref", "A study of turbulent flow in rough pipes", 2019, ["Smith", "Jones", "Lee"],
                 None, "American Journal of Medicine")
    fc = FakeClient()
    fc.papers = [smith]
    def verdict(raw):
        return check_reference(parse_reference(raw, 1), fc).verdict
    assert verdict("Smith A, Jones B, Lee C. A study of turbulent flow in rough pipes. Am J Med. 2019;132(5):1-9.") == VERIFIED
    assert verdict("Jones, B., & Lee, C. (2019). A study of turbulent flow in rough pipes. Am J Med, 132, 1-9.") != VERIFIED
    assert verdict("Alice Smith, Bob Brown, Carol Lee. A study of turbulent flow in rough pipes. "
                   "Am J Med. 2019;132(5):1-9.") != VERIFIED


def test_security_final_audit(tmp_path):
    from refmark.docio import find_references_text
    from refmark.latexio import _filecontents, _plain
    from refmark.sources import safe_query
    q = safe_query("T. 10.1234/x?token=S1 ?token=S2 bob@localhost http://192.168.1.50:80/a http://[::1]:8000/x")
    assert not any(s in q for s in ("S1", "S2", "bob", "192.168", "::1"))
    md = ("## References\n\nSmith, J. (2020). Real title. Journal, 1, 1-2.\n\nDoe, A. (2019). Other. Nature, 1, 2-3.\n\n"
          "<!--\nSECRET (2021) internal note\n-->\n")
    assert "SECRET" not in " ".join(loc.ref.raw for loc in find_references_text(md))
    assert "SECRET" not in _plain(r"Real title\footnote{See \emph{SECRET}}. Journal.")
    import time
    t = time.time()
    _filecontents("\\begin{filecontents}{x}" * 8000)
    assert time.time() - t < 1
    doc = docx.Document()
    doc.add_heading("References", 1)
    doc.add_paragraph("[1] Smith, J. (2020). Real Paper Title, Journal of Testing")
    doc.add_paragraph("Confidential: SECRET note after the list")
    assert "SECRET" not in " ".join(loc.ref.raw for loc in find_references_docx(doc)[0])
