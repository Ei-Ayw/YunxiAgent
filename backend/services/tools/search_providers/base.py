"""
模块: search_providers.base

功能描述: 联网搜索 Provider 抽象层。
定义统一的搜索结果结构、Provider 接口与限频专用异常，
供 WebSearchTool 按顺序调用并在失败时自动切换下一源。
"""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List


@dataclass
class SearchResult:
    """单条搜索结果的标准化结构"""
    title: str
    url: str
    snippet: str
    # 标注这条结果来自哪个 provider（ddg / searx / …），便于下游溯源
    provider: str = ""

    def __post_init__(self) -> None:
        # provider 传 None 会让 f-string 显示 "None"，统一兜成空串
        if self.title is None:
            self.title = ""
        if self.url is None:
            self.url = ""
        if self.snippet is None:
            self.snippet = ""
        if self.provider is None:
            self.provider = ""


class RateLimitError(Exception):
    """搜索源触发频率限制时抛出，供编排器区分普通失败与限频失败"""


class SearchProvider(ABC):
    """联网搜索 Provider 抽象基类"""

    @property
    @abstractmethod
    def name(self) -> str:
        """Provider 唯一标识，用于日志与 SEARCH_PROVIDERS_ORDER 匹配"""

    @abstractmethod
    def is_available(self) -> bool:
        """依赖和配置是否齐全；不齐全的 provider 会被编排器跳过"""

    @abstractmethod
    async def search(self, query: str, max_results: int) -> List[SearchResult]:
        """执行搜索。失败抛异常由编排器统一捕获。"""

    async def close(self) -> None:
        """释放 provider 持有的资源（如 HTTP client）。默认空实现，子类按需覆盖。"""
        return None

