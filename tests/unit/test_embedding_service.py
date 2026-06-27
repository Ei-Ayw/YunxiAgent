import pytest
import time
from unittest.mock import MagicMock, patch, AsyncMock
from backend.services.embedding_service import EmbeddingService

@pytest.mark.asyncio
async def test_embed_text_cache():
    with patch("backend.services.embedding_service.ZhipuAI") as mock_zhipu:
        service = EmbeddingService(api_key="fake")

        # 预设缓存
        service._l1_cache[service._text_hash("hello")] = [0.1, 0.2]

        # 第一次调用(命中 L1 缓存,不打 API)
        emb = await service.embed_text_async("hello")
        assert emb == [0.1, 0.2]
        mock_zhipu.return_value.embeddings.create.assert_not_called()

@pytest.mark.asyncio
async def test_embed_batch():
    # embed_batch_async 内部走 asyncio.to_thread 调 ZhipuAI.embeddings.create,
    # 必须 patch 同步的 client.embeddings.create,不能只 patch 异步方法。
    with patch("backend.services.embedding_service.ZhipuAI") as mock_zhipu:
        service = EmbeddingService(api_key="fake")

        # 模拟 API 返回两段文本的向量
        mock_resp = MagicMock()
        mock_resp.data = [
            MagicMock(embedding=[0.3, 0.4]),
            MagicMock(embedding=[0.5, 0.6]),
        ]
        mock_zhipu.return_value.embeddings.create.return_value = mock_resp

        results = await service.embed_batch_async(["t1", "t2"])
        assert len(results) == 2
        assert results[0] == [0.3, 0.4]
        assert results[1] == [0.5, 0.6]

        # 第二次调用应命中 L1 缓存,不再打 API
        mock_zhipu.return_value.embeddings.create.reset_mock()
        results2 = await service.embed_batch_async(["t1", "t2"])
        assert results2 == [[0.3, 0.4], [0.5, 0.6]]
        mock_zhipu.return_value.embeddings.create.assert_not_called()


@pytest.mark.asyncio
async def test_embed_text_skips_when_quota_circuit_open():
    with patch("backend.services.embedding_service.ZhipuAI") as mock_zhipu:
        service = EmbeddingService(api_key="fake")
        service._quota_disabled_until = time.monotonic() + 60

        emb = await service.embed_text_async("hello")

        assert emb is None
        mock_zhipu.return_value.embeddings.create.assert_not_called()


@pytest.mark.asyncio
async def test_embed_batch_skips_when_quota_circuit_open():
    with patch("backend.services.embedding_service.ZhipuAI") as mock_zhipu:
        service = EmbeddingService(api_key="fake")
        service._quota_disabled_until = time.monotonic() + 60

        results = await service.embed_batch_async(["t1", "t2"])

        assert results == [None, None]
        mock_zhipu.return_value.embeddings.create.assert_not_called()
