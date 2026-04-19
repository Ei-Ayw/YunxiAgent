# k8s/ 目录

YunxiAgent Kubernetes 清单（Stage C 系列）。按阶段组织：

| 文件 | 阶段 | 职责 |
|------|------|------|
| `00-namespace.yaml` | C-2 | yunxi namespace |
| `01-configmap.yaml` | C-2 | 非秘密配置（URL / 预算 / Feature flag） |
| `02-secret.yaml` | C-2 | API Key 占位（生产请换 SealedSecret / ExternalSecret） |
| `03-app-deployment.yaml` | C-2 | App Deployment（probes + preStop 等 SSE 流量）|
| `04-app-service.yaml` | C-2 | ClusterIP Service |
| `05-app-hpa.yaml` | C-2 | HPA（CPU 70% 扩 / 内存 80%，缩容保守） |
| `06-app-pdb.yaml` | C-2 | PDB minAvailable=1 |
| `07-ingress.yaml` | C-3 | Ingress + SSE 粘滞（nginx.ingress 注解） |
| `10-worker-deployment.yaml` | C-2 | ArchiveWorker 独立 Deployment |
| `20-mcp-*.yaml` | C-4 | MCP Server 独立容器化 |
| `30-elasticsearch-statefulset.yaml` | C-5 | ES 3 节点集群 |
| `40-postgres-ha.yaml` | C-6 | PG 主从 + 读写分离 Service |
| `50-affinity-patches.yaml` | C-11 | 多 AZ Pod 反亲和 |
| `60-rollout-canary.yaml` | C-12 | Argo Rollouts 金丝雀 |
| `70-chaos-*.yaml` | C-13 | Chaos Mesh 实验 |

## 快速部署

先构建本地镜像（Docker Desktop K8s 可直接用）：

```bash
docker build -t yunxi-agent:0.3.0 .
```

按顺序 apply：

```bash
kubectl apply -f k8s/00-namespace.yaml
kubectl apply -f k8s/01-configmap.yaml
kubectl apply -f k8s/02-secret.yaml   # 编辑后再 apply
kubectl apply -f k8s/
```

查看：

```bash
kubectl -n yunxi get deploy,svc,hpa,pdb,ingress
kubectl -n yunxi logs -f deploy/yunxi-app
```

## 依赖前置

当前 ConfigMap 里引用的 Service：`redis`、`kafka`、`postgres-primary`、`elasticsearch`、`jaeger`。

- `elasticsearch` 由 `30-elasticsearch-statefulset.yaml` 提供（C-5）
- `postgres-primary` 由 `40-postgres-ha.yaml` 提供（C-6）
- `redis` / `kafka` / `jaeger` 需额外 Deployment，或通过 Helm Chart 引入（建议 bitnami charts）

若集群上还没这些依赖，可先临时指向宿主机 / 外部：改 ConfigMap 中的 URL。
