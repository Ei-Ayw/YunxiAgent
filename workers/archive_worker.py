"""
模块: archive_worker

功能描述: 会话归档消费者 (B-7)，独立进程运行。

职责:
1. 订阅 Kafka topic memory.archive
2. 每条消息 → chunk + Embedding + ES 入库 (调用 HistoryRetriever)
3. 失败重试 N 次，仍失败进入 DLQ (memory.archive.dlq)
4. 优雅关闭：SIGINT/SIGTERM 触发 flush + commit

典型启动:
    python -m workers.archive_worker

生产部署:
    独立容器 / systemd service / K8s Deployment，与 FastAPI App 解耦
    支持水平扩展：同 consumer group 内多实例自动分区
"""
import asyncio
import json
import signal
import sys
from pathlib import Path

from aiokafka.errors import KafkaConnectionError

# 确保项目根目录在 PYTHONPATH
root_path = str(Path(__file__).resolve().parent.parent)
if root_path not in sys.path:
    sys.path.insert(0, root_path)
    
from aiokafka import AIOKafkaConsumer, AIOKafkaProducer
from aiokafka.errors import KafkaError

from backend.core.config import settings
from backend.core.logger import logger
from backend.services.embedding_service import EmbeddingService
from backend.services.memory.history_retriever import HistoryRetriever


class ArchiveWorker:
    """
    归档消费者。

    关键设计:
    - `enable_auto_commit=False`：显式 commit 确保"成功入库"语义
    - 失败重试通过重发消息（retry_count +1），超过 MAX_RETRY 进 DLQ
    - DLQ 不再重试，交由人工排查
    """

    def __init__(self):
        self.consumer: AIOKafkaConsumer = None
        self.dlq_producer: AIOKafkaProducer = None
        self.retriever: HistoryRetriever = None
        self._stop_event = asyncio.Event()

    async def start(self):
        logger.info("=== ArchiveWorker 启动中 ===")

        # 1. 依赖：EmbeddingService + HistoryRetriever
        embedding = EmbeddingService(
            api_key=settings.ZHIPU_API_KEY,
            model=settings.EMBEDDING_MODEL,
        )
        self.retriever = HistoryRetriever(embedding_service=embedding)
        await self.retriever.initialize()

        # 2. Kafka consumer
        self.consumer = AIOKafkaConsumer(
            settings.KAFKA_ARCHIVE_TOPIC,
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            group_id=settings.KAFKA_CONSUMER_GROUP,
            value_deserializer=lambda v: json.loads(v.decode("utf-8")),
            auto_offset_reset="earliest",
            enable_auto_commit=False,
            max_poll_interval_ms=300000,  # 5 分钟：Embedding 可能较慢
        )
        max_bootstrap_retries = 6
        for attempt in range(max_bootstrap_retries):
            try:
                await self.consumer.start()
                break
            except KafkaConnectionError as e:
                if attempt == max_bootstrap_retries - 1:
                    raise
                wait_s = 2 ** attempt
                logger.warning(f"Kafka bootstrap 失败，{wait_s}s 后重试 ({attempt+1}/{max_bootstrap_retries}): {e}")
                await asyncio.sleep(wait_s)

        # 3. DLQ producer
        self.dlq_producer = AIOKafkaProducer(
            bootstrap_servers=settings.KAFKA_BOOTSTRAP_SERVERS,
            value_serializer=lambda v: json.dumps(v, ensure_ascii=False).encode("utf-8"),
            enable_idempotence=True,
        )
        await self.dlq_producer.start()

        logger.info(
            f"=== ArchiveWorker 已就绪 | topic={settings.KAFKA_ARCHIVE_TOPIC} "
            f"| group={settings.KAFKA_CONSUMER_GROUP} ==="
        )

    async def run(self):
        """主消费循环"""
        async for msg in self.consumer:
            if self._stop_event.is_set():
                break
            await self._handle(msg)

    async def _handle(self, msg):
        payload = msg.value
        session_id = payload.get("session_id", "unknown")
        retry_count = int(payload.get("retry_count", 0))
        # P0-3: 取 trace_id,后续 update trace metadata 关联 ES 索引
        trace_id = payload.get("trace_id", "") or ""

        try:
            # history_retriever 不在本次 scope,签名不变;
            # 关联性通过 trace_id 字段记到日志与 Langfuse metadata 上
            chunks = await self.retriever.index_session_memory(
                user_id=payload["user_id"],
                session_id=payload["session_id"],
                summary_text=payload["summary_text"],
                topic=payload.get("topic", ""),
            )
            logger.info(
                f"归档成功 [{session_id[:8]}] chunks={chunks} offset={msg.offset} trace_id={trace_id[:12] if trace_id else '-'}"
            )
            # P0-3: 记录 trace_id 关联,worker 进程不在 Langfuse 上下文内时仅打日志
            if trace_id:
                logger.debug(f"archive trace 关联: session={session_id[:8]} trace_id={trace_id}")
            await self.consumer.commit()

        except Exception as e:
            logger.warning(
                f"归档失败 [{session_id[:8]}] retry={retry_count} err={e}"
            )

            if retry_count + 1 >= settings.KAFKA_MAX_RETRY:
                # 超过重试上限，进 DLQ
                await self._send_dlq(payload, str(e))
                await self.consumer.commit()
                logger.error(f"归档已进 DLQ [{session_id[:8]}]")
            else:
                # 重发同 topic，retry_count + 1
                payload["retry_count"] = retry_count + 1
                try:
                    await self.dlq_producer.send_and_wait(
                        settings.KAFKA_ARCHIVE_TOPIC,
                        value=payload,
                        key=session_id.encode("utf-8"),
                    )
                    await self.consumer.commit()
                    logger.info(
                        f"归档重试入队 [{session_id[:8]}] retry={retry_count + 1}"
                    )
                except Exception as re_err:
                    # 连重发都失败，不 commit offset 让 Kafka 重投
                    logger.error(f"重试入队失败，offset 不 commit: {re_err}")

    async def _send_dlq(self, payload: dict, error_msg: str):
        payload["error"] = error_msg
        await self.dlq_producer.send_and_wait(
            settings.KAFKA_ARCHIVE_DLQ,
            value=payload,
            key=payload.get("session_id", "unknown").encode("utf-8"),
        )

    async def stop(self):
        logger.info("=== ArchiveWorker 停止中 ===")
        self._stop_event.set()
        if self.consumer:
            await self.consumer.stop()
        if self.dlq_producer:
            await self.dlq_producer.stop()
        if self.retriever:
            await self.retriever.close()
        logger.info("=== ArchiveWorker 已停止 ===")


async def main():
    worker = ArchiveWorker()

    # 信号处理：SIGINT / SIGTERM 优雅关闭
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, lambda: asyncio.create_task(worker.stop()))
        except NotImplementedError:
            # Windows 不支持 add_signal_handler；依赖 KeyboardInterrupt 兜底
            pass

    try:
        await worker.start()
        await worker.run()
    except KeyboardInterrupt:
        pass
    except Exception as e:
        logger.error(f"Worker 异常: {e}", exc_info=True)
    finally:
        await worker.stop()


if __name__ == "__main__":
    asyncio.run(main())
