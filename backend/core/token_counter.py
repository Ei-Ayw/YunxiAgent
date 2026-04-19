"""
模块: token_counter

功能描述: Token 计数与截断工具。
基于 tiktoken 的 cl100k_base 编码器，为整个记忆系统提供统一的 token 计量能力。
由于智谱未公开 tokenizer，使用 OpenAI 的 cl100k_base 作为近似估算器，
中文场景下误差约 10-15%，通过预算中预留的 buffer 来吸收。
"""
import tiktoken
from typing import List, Dict, Any, Optional

from backend.core.logger import logger

# 全局编码器实例 (cl100k_base 是 GPT-4/GPT-3.5 使用的编码器，对中文支持较好)
_encoder = tiktoken.get_encoding("cl100k_base")


def count_tokens(text: str) -> int:
    """
    计算单段文本的 Token 数。

    :param text: 待计数的文本
    :return: Token 数量
    """
    if not text:
        return 0
    return len(_encoder.encode(text))


def count_messages(messages: List[Dict[str, Any]]) -> int:
    """
    计算 OpenAI/智谱 格式消息列表的总 Token 数。
    
    每条消息包含角色标记开销（约 4 tokens: <|im_start|>role\n ... <|im_end|>\n），
    参考 OpenAI 官方文档的计算方式。

    :param messages: [{"role": "user", "content": "..."}, ...]
    :return: 总 Token 数
    """
    total = 0
    for msg in messages:
        # 每条消息的固定开销: <|im_start|>{role}\n ... <|im_end|>\n
        total += 4
        for key, value in msg.items():
            if isinstance(value, str) and value:
                total += count_tokens(value)
            elif isinstance(value, list):
                # 处理 tool_calls 等嵌套结构
                total += count_tokens(str(value))
    # 每次对话有一个 <|im_start|>assistant 的引导开销
    total += 2
    return total


def truncate_to_tokens(text: str, max_tokens: int) -> str:
    """
    将文本截断到指定 Token 数。保证不会超过 max_tokens。

    :param text: 原始文本
    :param max_tokens: 最大 Token 数
    :return: 截断后的文本
    """
    if not text or max_tokens <= 0:
        return ""
    
    tokens = _encoder.encode(text)
    if len(tokens) <= max_tokens:
        return text
    
    truncated_tokens = tokens[:max_tokens]
    truncated_text = _encoder.decode(truncated_tokens)
    logger.debug(f"文本已截断: {len(tokens)} -> {max_tokens} tokens")
    return truncated_text


def chunk_text(text: str, chunk_size: int = 512, overlap: int = 50) -> List[str]:
    """
    将长文本按 Token 数进行分块，支持重叠以保证语义连贯性。

    :param text: 待分块的长文本
    :param chunk_size: 每块的最大 Token 数
    :param overlap: 相邻块之间的重叠 Token 数
    :return: 分块后的文本列表
    """
    if not text:
        return []
    
    tokens = _encoder.encode(text)
    if len(tokens) <= chunk_size:
        return [text]
    
    chunks = []
    start = 0
    while start < len(tokens):
        end = min(start + chunk_size, len(tokens))
        chunk_tokens = tokens[start:end]
        chunk_str = _encoder.decode(chunk_tokens)
        chunks.append(chunk_str)
        
        # 滑动窗口：下一块从 (当前起始 + chunk_size - overlap) 开始
        start += chunk_size - overlap
        if start >= len(tokens):
            break
    
    logger.debug(f"文本分块完成: {len(tokens)} tokens -> {len(chunks)} chunks")
    return chunks
