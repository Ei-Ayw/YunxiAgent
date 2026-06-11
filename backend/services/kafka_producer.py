"""
模块: kafka_producer

功能描述: Kafka 异步归档生产者 (B-7)。

把主对话流与慢归档（Embedding + ES 入库）解耦：
- 对话结束后只把轻量消息推 Kafka，不阻塞 SSE
- 独立的 archive_worker 进程消费消息做实际归档
- Kafka 不可用时 publish 返回 False，调用方可 fallback 到直调路径

消息格式:
{
  "user_id": str,
  "session_id": str,
  "summary_text": str,
  "topic": str,
  "retry_count": int   // DLQ 判断用，生产者默认 0
}
"""
import json
from typing import Optional

from aiokafka import AIOKafkaProducer
from aiokafka.errors import KafkaError

from backend.core.config import settings
from backend.core.logger import logger


class KafkaArchiveProducer:
    """
    归档消息生产者 (单例)。

    生命周期由 FastAPI lifespan 管理：
        await producer.start() / await producer.stop()
    """

    def __init__(self):
        self._producer: Optional[AIOKafkaProducer] = None
        self._started = False

    async def start(self):
        """启动生产者。Kafka 不可用不抛出，保持主服务可启动。"""
        if not settings.KAFKA_ENABLED:
            logger.info("Kafka 未启用 (KAFKA_ENABLED=false)，归档走 fallback 链路")
            return

        try:
            self._producer = AIOKafkaProducer(
                bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
                value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode("utf-8"),
                acks="all",              # 可靠投递
                enable_idempotence=True, # 防重复
                compression_type="gzip",
                request_timeout_ms=10000,
            )
            await self._producer.start()
            self._started = True
            logger.info(f"Kafka 归档生产者已启动 (bootstrap={settings.KAFKA_BOOTSTRAP_SERVERS})")
        except Exception as e:
            logger.warning(f"Kafka 生产者启动失败，归档回落直调: {e}")
            if self._producer is not None:
                try:
                    await self._producer.stop()
                except Exception:
                    pass
            self._producer = None
            self._started = False

    async def publish_archive(
        self,
        user_id: str,
        session_id: str,
        summary_text: str,
        topic: str = "",
        trace_id: Optional[str] = None,
    ) -> bool:
        """
        发送一条归档消息。

        P0-3: payload 加 trace_id 字段,让 worker 能把 ES 索引与 Langfuse trace 关联。

        :param trace_id: 关联的 Langfuse trace_id(可选,无则为空字符串)
        :return: True 已送入 Kafka；False 未启用或发送失败，调用方应 fallback
        """
        if not self._started or self._producer is None:
            return False

        payload = {
            "user_id": user_id,
            "session_id": session_id,
            "summary_text": summary_text,
            "topic": topic,
            "retry_count": 0,
            # P0-3: 透传 trace_id,worker 写 ES / update trace 时使用
            "trace_id": str(trace_id) if trace_id else "",
        }

        try:
            # 用 session_id 做 key 保证同会话顺序
            await self._producer.send_and_wait(
                settings.KAFKA_ARCHIVE_TOPIC,
                value=payload,
                key=session_id.encode("utf-8"),
            )
            logger.debug(f"归档消息已送 Kafka [{session_id[:8]}]")
            return True
        except KafkaError as e:
            logger.error(f"Kafka 发送失败 [{session_id[:8]}]: {e}", exc_info=True)
            return False
        except Exception as e:
            logger.error(f"Kafka 发送异常 [{session_id[:8]}]: {e}", exc_info=True)
            return False

    async def publish_json(
        self,
        topic: str,
        key: str = "",
        value: Optional[dict] = None,
    ) -> bool:
        """
        P3: 通用 publish,供 TraceAggregator 推送任意事件。
        Kafka 不可用时返回 False,调用方应 fallback。
        """
        if not self._started or self._producer is None:
            return False
        if value is None:
            return False
        try:
            await self._producer.send_and_wait(
                topic,
                value=value,
                key=key.encode("utf-8") if key else None,
            )
            return True
        except KafkaError as e:
            logger.error(f"Kafka send_and_wait 失败 [{topic}]: {e}")
            return False
        except Exception as e:
            logger.error(f"Kafka send_and_wait 异常 [{topic}]: {e}", exc_info=True)
            return False

    async def stop(self):
        """停止生产者并 flush 剩余消息。"""
        if self._producer:
            try:
                await self._producer.stop()
                logger.info("Kafka 归档生产者已停止")
            except Exception as e:
                logger.warning(f"Kafka 生产者停止异常: {e}")
            finally:
                self._producer = None
                self._started = False


# 全局单例
kafka_producer = KafkaArchiveProducer()
