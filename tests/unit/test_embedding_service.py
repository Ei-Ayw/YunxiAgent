import pytest
from unittest.mock import MagicMock, patch, AsyncMock
from backend.services.embedding_service import EmbeddingService

@pytest.mark.asyncio
async def test_embed_text_cache():
    # 模拟 ZhipuAI 客户端
    with patch("backend.services.embedding_service.ZhipuAI") as mock_zhipu:
        service = EmbeddingService(api_key="fake")
        
        # 预设缓存
        service._l1_cache[service._text_hash("hello")] = [0.1, 0.2]
        
        # 第一次调用（命中缓存）
        emb = await service.embed_text_async("hello")
        assert emb == [0.1, 0.2]
        mock_zhipu.return_value.embeddings.create.assert_not_called()

@pytest.mark.asyncio
async def test_embed_batch():
    with patch("backend.services.embedding_service.ZhipuAI") as mock_zhipu:
        service = EmbeddingService(api_key="fake")
        
        # 模拟 API 返回
        mock_resp = MagicMock()
        mock_resp.data = [MagicMock(embedding=[0.3, 0.4])]
        # 由于 embed_text_async 在 to_thread 中运行同步方法，我们需要 patch 同步方法
        with patch.object(service, "embed_text_async", AsyncMock(return_value=[0.3, 0.4])):
            results = await service.embed_batch_async(["t1", "t2"])
            assert len(results) == 2
            assert results[0] == [0.3, 0.4]
