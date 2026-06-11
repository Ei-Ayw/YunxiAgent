"""
P8-A: GraphExporter - 把 KG 从 PG 加载到 NetworkX 内存 + JSON 快照。

用法:
    from backend.text2sql.graph.exporter import graph_memory
    g = await graph_memory.load_to_memory()
    g2 = await graph_memory.load_snapshot("data/graph_snapshots/v1.json")
    g3 = await graph_memory.load_or_build("data/graph_snapshots/v1.json")
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from datetime import datetime
from typing import Any, Dict, List, Optional

import networkx as nx

from backend.services.memory.database import db
from backend.core.logger import logger


class GraphExporter:
    """把 kg_node/kg_edge 序列化为 networkx.MultiDiGraph。"""

    def __init__(self, db_conn: Any = None) -> None:
        self.db = db_conn if db_conn is not None else db
        self._graph: Optional[nx.MultiDiGraph] = None
        self._version: str = ""
        self._loaded_at: float = 0.0

    # ---------------- 加载到内存 ----------------

    async def load_to_memory(self, enabled_only: bool = True) -> nx.MultiDiGraph:
        """
        读 kg_node / kg_edge,构造 MultiDiGraph。
        - 节点属性:node_type / node_key / node_name / description / metadata / enabled
        - 边属性:edge_type / edge_weight / verified / metadata
        - enabled_only=True 时只装 enabled=TRUE 的节点(以及它入/出的边)
        """
        g = nx.MultiDiGraph()

        # 节点
        if enabled_only:
            node_rows = await self.db.fetch_all(
                "SELECT node_id, node_type, node_key, node_name, description, metadata, enabled "
                "FROM kg_node WHERE enabled = TRUE"
            )
        else:
            node_rows = await self.db.fetch_all(
                "SELECT node_id, node_type, node_key, node_name, description, metadata, enabled "
                "FROM kg_node"
            )

        node_id_set = set()
        for r in node_rows:
            nid = int(r["node_id"])
            node_id_set.add(nid)
            meta = r.get("metadata")
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            g.add_node(
                nid,
                node_type=r["node_type"],
                node_key=r["node_key"],
                node_name=r.get("node_name"),
                description=r.get("description"),
                metadata=meta or {},
                enabled=bool(r.get("enabled", True)),
            )

        # 边(只装两端都在节点集里的)
        edge_rows = await self.db.fetch_all(
            "SELECT edge_id, source_node_id, target_node_id, edge_type, edge_weight, verified, metadata "
            "FROM kg_edge"
        )
        for e in edge_rows:
            s = int(e["source_node_id"])
            t = int(e["target_node_id"])
            if s not in node_id_set or t not in node_id_set:
                continue
            meta = e.get("metadata")
            if isinstance(meta, str):
                try:
                    meta = json.loads(meta)
                except Exception:
                    meta = {}
            g.add_edge(
                s,
                t,
                key=str(e.get("edge_type") or "RELATED"),
                edge_type=e["edge_type"],
                edge_weight=float(e.get("edge_weight") or 1.0),
                verified=bool(e.get("verified", False)),
                metadata=meta or {},
            )

        # version:取最近一次 build 的标记(从 metadata 推断;这里取时间戳版本)
        self._graph = g
        self._loaded_at = time.time()
        self._version = self._infer_version()
        logger.info(
            "GraphExporter.load_to_memory: nodes=%d edges=%d enabled_only=%s",
            g.number_of_nodes(),
            g.number_of_edges(),
            enabled_only,
        )
        return g

    def _infer_version(self) -> str:
        """从 graph 节点 metadata 推断 version,否则用加载时间戳。"""
        if self._graph is None:
            return "graph_v0_unknown"
        # 优先用 DATABASE 节点 metadata.schema 建出 ts-based version
        return f"graph_v{datetime.utcnow().strftime('%Y%m%d%H%M%S')}_runtime"

    # ---------------- JSON 快照 ----------------

    def dump_json(self, path: str) -> None:
        """把当前内存中的图 dump 到 JSON 文件(含 version/nodes/edges)。"""
        if self._graph is None:
            raise RuntimeError("GraphExporter: graph 未加载,先调用 load_to_memory()")
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)

        nodes = []
        for nid, attrs in self._graph.nodes(data=True):
            nodes.append(
                {
                    "id": nid,
                    "node_type": attrs.get("node_type"),
                    "node_key": attrs.get("node_key"),
                    "node_name": attrs.get("node_name"),
                    "description": attrs.get("description"),
                    "metadata": attrs.get("metadata", {}),
                    "enabled": attrs.get("enabled", True),
                }
            )
        edges = []
        for s, t, k, attrs in self._graph.edges(keys=True, data=True):
            edges.append(
                {
                    "source": s,
                    "target": t,
                    "key": str(k),
                    "edge_type": attrs.get("edge_type"),
                    "edge_weight": attrs.get("edge_weight", 1.0),
                    "verified": attrs.get("verified", False),
                    "metadata": attrs.get("metadata", {}),
                }
            )

        payload = {
            "version": self._version,
            "loaded_at": self._loaded_at,
            "stats": {
                "nodes": len(nodes),
                "edges": len(edges),
            },
            "nodes": nodes,
            "edges": edges,
        }
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
        logger.info(
            "GraphExporter.dump_json: path=%s nodes=%d edges=%d version=%s",
            path, len(nodes), len(edges), self._version,
        )

    async def load_snapshot(self, path: str) -> nx.MultiDiGraph:
        """从 JSON 快照恢复图(优先于 PG,启动加速用)。"""
        if not os.path.exists(path):
            raise FileNotFoundError(f"GraphExporter: 快照不存在 {path}")
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)

        g = nx.MultiDiGraph()
        for n in payload.get("nodes", []):
            g.add_node(
                int(n["id"]),
                node_type=n.get("node_type"),
                node_key=n.get("node_key"),
                node_name=n.get("node_name"),
                description=n.get("description"),
                metadata=n.get("metadata") or {},
                enabled=bool(n.get("enabled", True)),
            )
        for e in payload.get("edges", []):
            g.add_edge(
                int(e["source"]),
                int(e["target"]),
                key=str(e.get("key") or e.get("edge_type") or "RELATED"),
                edge_type=e.get("edge_type"),
                edge_weight=float(e.get("edge_weight") or 1.0),
                verified=bool(e.get("verified", False)),
                metadata=e.get("metadata") or {},
            )

        self._graph = g
        self._version = payload.get("version", self._infer_version())
        self._loaded_at = float(payload.get("loaded_at") or time.time())
        logger.info(
            "GraphExporter.load_snapshot: path=%s nodes=%d edges=%d version=%s",
            path, g.number_of_nodes(), g.number_of_edges(), self._version,
        )
        return g

    # ---------------- 复合:快照优先,失败回退 PG ----------------

    async def load_or_build(
        self,
        snapshot_path: Optional[str] = None,
        enabled_only: bool = True,
    ) -> nx.MultiDiGraph:
        """优先 snapshot,失败/不存在则回退 PG。"""
        if snapshot_path and os.path.exists(snapshot_path):
            try:
                return await self.load_snapshot(snapshot_path)
            except Exception as exc:  # noqa: BLE001
                logger.warning(
                    "GraphExporter.load_or_build: 快照加载失败 (%s),回退 PG",
                    exc,
                )
        return await self.load_to_memory(enabled_only=enabled_only)

    # ---------------- 访问器 ----------------

    @property
    def graph(self) -> Optional[nx.MultiDiGraph]:
        return self._graph

    @property
    def version(self) -> str:
        return self._version


# ============= 全局单例 =============
graph_memory = GraphExporter()
