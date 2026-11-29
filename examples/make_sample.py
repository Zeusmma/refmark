"""Build examples/sample_paper.docx: a short paper whose reference list mixes real, wrong and invented entries."""
from pathlib import Path

import docx

REFS = [
    # real, APA with DOI
    "LeCun, Y., Bengio, Y., & Hinton, G. (2015). Deep learning. Nature, 521(7553), 436–444. https://doi.org/10.1038/nature14539",
    # real, IEEE style, no DOI
    '[2] A. Vaswani, N. Shazeer, N. Parmar, J. Uszkoreit, L. Jones, A. N. Gomez, L. Kaiser, and I. Polosukhin, "Attention is all you need," in Advances in Neural Information Processing Systems, 2017, pp. 5998–6008.',
    # real, conference paper, no DOI
    "He, K., Zhang, X., Ren, S., & Sun, J. (2016). Deep residual learning for image recognition. In Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition (pp. 770–778).",
    # real book
    "Goodfellow, I., Bengio, Y., & Courville, A. (2016). Deep learning. MIT Press.",
    # real but retracted
    "Wakefield, A. J., Murch, S. H., Anthony, A., Linnell, J., Casson, D. M., Malik, M., et al. (1998). Ileal-lymphoid-nodular hyperplasia, non-specific colitis, and pervasive developmental disorder in children. The Lancet, 351(9103), 637–641. https://doi.org/10.1016/S0140-6736(97)11096-0",
    # real paper, DOI belongs to another paper
    "Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization. International Conference on Learning Representations. https://doi.org/10.1038/nature14539",
    # real paper, wrong year
    "Devlin, J., Chang, M.-W., Lee, K., & Toutanova, K. (2012). BERT: Pre-training of deep bidirectional transformers for language understanding. In Proceedings of NAACL-HLT (pp. 4171–4186).",
    # invented, with an invented DOI
    "Thompson, R. J., & Okafor, L. M. (2021). Neural scaffolding of adaptive protein folding prediction under cryogenic conditions. Journal of Computational Intelligence, 14(3), 211–229. https://doi.org/10.1016/j.jti.2021.03.017",
    # invented, no DOI
    "Martinez, A., Chen, W., & Patel, S. (2022). Recursive gradient pruning for low-resource multilingual transformers. In Proceedings of the 60th Annual Meeting of the ACL (pp. 1123–1135).",
    # real preprint via arXiv id
    "OpenAI. (2023). GPT-4 technical report. arXiv:2303.08774.",
    # web page with a dead link
    "World Bank. (2020). Digital health for rural growth. https://www.worldbank.org/en/refmark-test-page-that-does-not-exist",
    # the first entry again, in another style
    'Y. LeCun, Y. Bengio, and G. Hinton, "Deep learning," Nature, vol. 521, no. 7553, pp. 436–444, 2015.',
]


def main(out: Path) -> None:
    d = docx.Document()
    d.add_heading("Deep Learning Methods for Medical Image Analysis", 0)
    d.add_paragraph("Contents: 1 Introduction · 2 Method · References")
    d.add_heading("1 Introduction", 1)
    d.add_paragraph("Deep neural networks (LeCun et al., 2015; Goodfellow et al., 2016) and attention models "
                    "(Vaswani et al., 2017) are now standard tools. Residual networks (He et al., 2016) made very "
                    "deep models trainable, and pre-trained encoders (Devlin et al., 2012) and large language "
                    "models (OpenAI, 2023) changed how text is processed.")
    d.add_paragraph("Early work linked vaccines to developmental disorders (Wakefield et al., 1998), a claim "
                    "that did not hold up.")
    d.add_heading("2 Method", 1)
    d.add_paragraph("We train with Adam (Kingma & Ba, 2015) and compare against prior folding predictors "
                    "(Thompson & Okafor, 2021; Martinez et al., 2022). Rossi and Bianchi (2019) report a "
                    "similar set-up.")
    d.add_heading("References", 1)
    for r in REFS:
        d.add_paragraph(r)
    d.add_heading("Appendix A", 1)
    d.add_paragraph("Hyper-parameters are listed in Table A1. This paragraph must not be read as a reference.")
    d.save(str(out))
    _fixed_zip_times(out)
    print(out)


def _fixed_zip_times(path: Path) -> None:
    """Give every part of the .docx the same fixed timestamp, so the file does not record when or where
    (time zone) it was made."""
    import zipfile
    data = []
    with zipfile.ZipFile(path) as z:
        data = [(i, z.read(i.filename)) for i in z.infolist()]
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for info, blob in data:
            info.date_time = (1980, 1, 1, 0, 0, 0)
            z.writestr(info, blob)


if __name__ == "__main__":
    main(Path(__file__).with_name("sample_paper.docx"))
