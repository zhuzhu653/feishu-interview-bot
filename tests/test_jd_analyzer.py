from llm_interview_kb.jd_analyzer import build_arxiv_query, build_search_query, domain_search_fallbacks, extract_jd_keywords


def test_video_vae_keywords_and_query_filter_contact_fragments():
    jd_text = """
    Wan 视频 VAE 实习生，负责视频生成、视频编解码、图像压缩、高保真重建。
    需要熟悉 VAE、GAN、扩散模型、PyTorch、CVPR/ICCV/ECCV 论文。
    联系邮箱 lipandeng.lpd@alibaba-inc.com。
    """
    keywords = extract_jd_keywords(jd_text)
    query = build_search_query("Wan视频VAE实习生", keywords)

    assert "VAE" in keywords
    assert "GAN" in keywords
    assert "视频生成" in keywords
    assert "video VAE" in query
    assert "lipandeng" not in query
    assert "alibaba-inc" not in query


def test_video_domain_search_fallbacks_are_short_and_relevant():
    fallbacks = domain_search_fallbacks("Wan视频VAE实习生 video VAE Diffusion compression")

    assert "diffusion video generation" in fallbacks
    assert "video compression neural codec" in fallbacks
    assert all("LLM RAG" not in item for item in fallbacks)


def test_build_arxiv_query_uses_fielded_and_terms():
    query = build_arxiv_query("diffusion video generation")

    assert query == "all:diffusion+AND+all:video+AND+all:generation"