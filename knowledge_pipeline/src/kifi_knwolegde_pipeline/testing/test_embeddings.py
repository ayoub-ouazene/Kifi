"""Tests for the mean-pooling embedder (the llm_twin technique).

Needs the ``embeddings`` extra (torch + transformers); skipped without it.
The model-free tests use a tiny fake tokenizer/encoder, so nothing is
downloaded. ``TestRealModel`` runs only when ``81melody/algerianDeBERTa`` is
already in the local Hugging Face cache, and never touches the network.
"""

from __future__ import annotations

import math

import pytest

torch = pytest.importorskip("torch")
pytest.importorskip("transformers")

from kifi_knwolegde_pipeline import embeddings  # noqa: E402
from kifi_knwolegde_pipeline.embeddings import (  # noqa: E402
    MAX_LENGTH,
    Embedder,
    TransformersMeanPoolingEmbedder,
    mean_pooling,
)
from kifi_knwolegde_pipeline.settings import DEFAULT_EMBEDDING_MODEL_ID, Settings  # noqa: E402


# ---------------------------------------------------------------------------
# mean_pooling
# ---------------------------------------------------------------------------
class TestMeanPooling:
    def test_padding_tokens_are_left_out(self):
        hidden = torch.tensor([[[1.0, 2.0], [3.0, 4.0], [100.0, 100.0]]])  # last token is padding
        mask = torch.tensor([[1, 1, 0]])
        assert mean_pooling(hidden, mask).tolist() == [[2.0, 3.0]]

    def test_each_row_uses_its_own_mask(self):
        hidden = torch.tensor([[[2.0], [4.0]], [[6.0], [8.0]]])
        mask = torch.tensor([[1, 0], [1, 1]])
        assert mean_pooling(hidden, mask).tolist() == [[2.0], [7.0]]

    def test_all_padding_does_not_divide_by_zero(self):
        out = mean_pooling(torch.ones(1, 2, 3), torch.zeros(1, 2, dtype=torch.long))
        assert torch.isfinite(out).all()
        assert out.tolist() == [[0.0, 0.0, 0.0]]

    def test_matches_the_llm_twin_formula(self):
        torch.manual_seed(0)
        hidden = torch.randn(3, 5, 4)
        mask = torch.tensor([[1, 1, 1, 0, 0], [1, 1, 1, 1, 1], [1, 0, 0, 0, 0]])
        # llm_twin knowledge_pipeline/steps/feature_engineering/embed.py::_mean_pooling
        expanded = mask.unsqueeze(-1).expand(hidden.size()).float()
        reference = torch.sum(hidden * expanded, 1) / torch.clamp(expanded.sum(1), min=1e-9)
        assert torch.allclose(mean_pooling(hidden, mask), reference)


# ---------------------------------------------------------------------------
# TransformersMeanPoolingEmbedder with a fake model
# ---------------------------------------------------------------------------
class FakeTokenizer:
    """One token per word (its length), right-padded with zeros."""

    def __init__(self):
        self.calls: list[dict] = []

    def __call__(self, texts, *, padding, truncation, max_length, return_tensors):
        self.calls.append({"texts": list(texts), "padding": padding, "truncation": truncation, "max_length": max_length})
        ids = [[len(w) for w in t.split()][:max_length] for t in texts]
        width = max(len(i) for i in ids)
        input_ids = torch.tensor([i + [0] * (width - len(i)) for i in ids])
        attention_mask = torch.tensor([[1] * len(i) + [0] * (width - len(i)) for i in ids])
        return {"input_ids": input_ids, "attention_mask": attention_mask}


class FakeModel:
    """Hidden state of a token with id n is [n, 1, 0]."""

    class config:
        hidden_size = 3

    def __init__(self):
        self.eval_called = False

    def eval(self):
        self.eval_called = True
        return self

    def __call__(self, input_ids, attention_mask):
        ids = input_ids.float()
        hidden = torch.stack([ids, torch.ones_like(ids), torch.zeros_like(ids)], dim=-1)

        class Output:
            last_hidden_state = hidden

        return Output()


@pytest.fixture
def fake_hf(monkeypatch):
    import transformers

    tokenizer, model = FakeTokenizer(), FakeModel()
    seen = {}

    def tok_from_pretrained(model_id, cache_dir=None):
        seen["tokenizer"] = (model_id, cache_dir)
        return tokenizer

    def model_from_pretrained(model_id, cache_dir=None):
        seen["model"] = (model_id, cache_dir)
        return model

    monkeypatch.setattr(transformers.AutoTokenizer, "from_pretrained", tok_from_pretrained)
    monkeypatch.setattr(transformers.AutoModel, "from_pretrained", model_from_pretrained)
    return tokenizer, model, seen


def _norm(v):
    return math.sqrt(sum(x * x for x in v))


class TestEmbedder:
    def test_loads_model_in_eval_mode_and_reads_dimension(self, fake_hf):
        _, model, seen = fake_hf
        e = TransformersMeanPoolingEmbedder("some/model", cache_dir="/tmp/hf")
        assert isinstance(e, Embedder)
        assert seen == {"tokenizer": ("some/model", "/tmp/hf"), "model": ("some/model", "/tmp/hf")}
        assert model.eval_called
        assert e.dimension == 3
        assert e.model_id == "some/model"

    def test_vectors_are_mean_pooled_then_l2_normalised(self, fake_hf):
        e = TransformersMeanPoolingEmbedder("m")
        # "ab cdef" -> token ids [2, 4] -> hidden [[2,1,0],[4,1,0]] -> mean [3,1,0]
        (vec,) = e.embed_documents(["ab cdef"])
        expected = [3 / math.sqrt(10), 1 / math.sqrt(10), 0.0]
        assert vec == pytest.approx(expected)
        assert _norm(vec) == pytest.approx(1.0)

    def test_padding_does_not_change_a_vector(self, fake_hf):
        e = TransformersMeanPoolingEmbedder("m", batch_size=8)
        alone = e.embed_documents(["ab cdef"])[0]
        padded = e.embed_documents(["ab cdef", "a b c d e f g"])[0]  # longer neighbour forces padding
        assert padded == pytest.approx(alone)

    def test_query_and_document_embeddings_agree(self, fake_hf):
        e = TransformersMeanPoolingEmbedder("m")
        assert e.embed_query("ab cdef") == pytest.approx(e.embed_documents(["ab cdef"])[0])

    def test_batches_and_tokenizer_settings(self, fake_hf):
        tokenizer, _, _ = fake_hf
        e = TransformersMeanPoolingEmbedder("m", batch_size=2)
        texts = ["a", "bb", "ccc", "dddd", "eeeee"]
        assert len(e.embed_documents(texts)) == 5
        assert [c["texts"] for c in tokenizer.calls] == [["a", "bb"], ["ccc", "dddd"], ["eeeee"]]
        assert all(c["padding"] and c["truncation"] and c["max_length"] == MAX_LENGTH for c in tokenizer.calls)

    def test_empty_input_does_not_call_the_model(self, fake_hf):
        tokenizer, _, _ = fake_hf
        assert TransformersMeanPoolingEmbedder("m").embed_documents([]) == []
        assert tokenizer.calls == []

    def test_get_embedder_uses_settings_and_caches(self, fake_hf):
        _, _, seen = fake_hf
        embeddings._cached_embedder.cache_clear()
        try:
            s = Settings(embedding_model_id="x/y", embedding_batch_size=7, embedding_cache_dir="/c")
            a, b = embeddings.get_embedder(s), embeddings.get_embedder(s)
            assert a is b
            assert (a.model_id, a.batch_size) == ("x/y", 7)
            assert seen["model"] == ("x/y", "/c")
        finally:
            embeddings._cached_embedder.cache_clear()


def test_default_model_is_algerian_deberta():
    assert DEFAULT_EMBEDDING_MODEL_ID == "81melody/algerianDeBERTa"
    assert MAX_LENGTH == 512


# ---------------------------------------------------------------------------
# The real model, only if it is already cached locally
# ---------------------------------------------------------------------------
def _cached_real_model():
    try:
        from huggingface_hub import try_to_load_from_cache

        return isinstance(try_to_load_from_cache(DEFAULT_EMBEDDING_MODEL_ID, "config.json"), str)
    except Exception:  # noqa: BLE001
        return False


@pytest.fixture(scope="module")
def real():
    import os

    old = os.environ.get("HF_HUB_OFFLINE")
    os.environ["HF_HUB_OFFLINE"] = "1"  # never download in tests
    try:
        yield TransformersMeanPoolingEmbedder(DEFAULT_EMBEDDING_MODEL_ID, batch_size=4)
    finally:
        if old is None:
            os.environ.pop("HF_HUB_OFFLINE", None)
        else:
            os.environ["HF_HUB_OFFLINE"] = old


@pytest.mark.skipif(not _cached_real_model(), reason=f"{DEFAULT_EMBEDDING_MODEL_ID} is not in the local HF cache")
class TestRealModel:
    def test_512_dimensional_unit_vectors(self, real):
        vectors = real.embed_documents(["salam khouya, wach rak lyoum?", "rak jay l match ghodwa?"])
        assert real.dimension == 512
        assert all(len(v) == 512 and _norm(v) == pytest.approx(1.0, abs=1e-5) for v in vectors)

    def test_similar_darija_is_closer_than_unrelated_text(self, real):
        a, b, c = real.embed_documents(
            ["salam khouya, wach rak lyoum?", "wach rak sahbi, labas?", "did you finish the slides for the demo?"]
        )
        dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
        assert dot(a, b) > dot(a, c)
