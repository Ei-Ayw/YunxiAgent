# 面试题 Q1：长短期记忆与上下文截断 — 深度复盘

## 一、你的回答评分

| 维度 | 评分 | 评语 |
|------|------|------|
| **系统设计完整度** | ⭐⭐⭐⭐ 85分 | 三层记忆架构清晰，有 Claude Code 源码背书，说服力强 |
| **工程落地感** | ⭐⭐⭐ 65分 | 偏理论描述，缺少具体数据结构和代码级细节 |
| **算法深度** | ⭐⭐⭐ 70分 | 提到了混合检索，但缺少 Reranker/Embedding 选型等关键细节 |
| **漏洞防御** | ⭐⭐ 50分 | Token Budgeting 漏洞是致命的，被追问说明缺少"工程直觉" |
| **表达结构** | ⭐⭐⭐⭐ 80分 | 分层清晰，但一口气说太多，面试官可能跟不上节奏 |

> [!WARNING]
> **整体判断**：这个回答在 25k 级别是合格的，但要冲 30k，需要补齐**三个关键短板**：Token Budgeting（已被点出）、具体的数据结构设计、以及项目实证。

---

## 二、逐层剖析你的回答

### ✅ 答得好的部分

1. **Claude Code 源码引用** — 这是加分项。面试官会认为你有主动研究前沿系统的习惯，区分度很高
2. **三层记忆分层** — 历史记忆 / 会话记忆 / 用户记忆的划分是业界共识（MemGPT、Letta 等都是类似思路），说明你理解了记忆系统的本质
3. **混合检索** — 关键词 + 向量相似度的混合检索，这是生产级 RAG 的标准做法
4. **用户记忆的约束** — "不超过 200 行，每行不超过 200 字符" 这种具体数字说明你思考过 token 预算

### ⚠️ 你没意识到的隐藏漏洞

#### 漏洞 1：Token Budgeting（已被点出）

你的原始表述：
> "若检索后依旧上下文超过限制的 80%，将会触发历史记忆落库、上下文限制触发记忆压缩"

**问题本质**：这是一个 **先组装后检查** 的被动策略。在生产环境中：
- 组装 → 发现超限 → 压缩 → 重新组装 → 再调 LLM = **多了一个完整的 LLM 往返**
- 如果用户在等 SSE 流，这额外的 2-5 秒延迟是不可接受的

**30k 级别的正确表述**：

```
┌─────────────────────────────────────────────────┐
│              Token Budget Allocation             │
│                  Total: 8192 tokens              │
├─────────────────────────────────────────────────┤
│ ① System Prompt + User Memory     │  固定 1K    │  ← 不可压缩
│ ② 近期会话 (滑动窗口 Last 5)       │  固定 2K    │  ← 硬截断
│ ③ 动态召回 (ES 检索结果)           │  弹性 3K    │  ← 按相关度排序截断
│ ④ 当前用户输入                     │  预留 0.5K  │
│ ⑤ LLM 输出空间 (max_tokens)       │  预留 1.5K  │
└─────────────────────────────────────────────────┘
```

**关键设计原则**：每一层都有独立的 token 上限，**组装时按优先级从高到低填充**，天然不可能超限。

#### 漏洞 2：你说 "不用 auto compact" — 这是错误的

你的原始表述：
> "由于我们在长短期记忆系统中采用了摘要+topic的元信息提取，所有历史会话都在存储到系统，这里不用 auto compact"

**问题**：auto compact 和你的摘要系统**不是互斥的，而是互补的**。

- **摘要/topic 提取** → 解决的是 **长期记忆的检索效率** 问题
- **auto compact** → 解决的是 **当前会话窗口内的上下文膨胀** 问题

场景：用户在当前会话中已经聊了 50 轮，即使不召回任何历史记忆，光当前会话本身就超过 8K 了。这时你必须对**当前会话**做压缩（把前 40 轮压缩成摘要，保留最近 10 轮原文）。

**正确表述**：
> "auto compact 仍然是必要的。它作用于**会话记忆层内部**，当当前会话的 token 累积超过分配给会话窗口的预算（如 2K）时，触发会话内压缩：将较早的对话轮次用 LLM 压缩成结构化摘要，仅保留最近 N 轮原文。"

#### 漏洞 3：缺少 Embedding 模型和 Reranker 的选型

面试官很可能追问：
> "你用什么 Embedding 模型？chunk 512 tokens 的依据是什么？混合检索的权重怎么调？"

**30k 级别补充**：
- Embedding 选型：`bge-large-zh-v1.5`（中文场景 SOTA）或 `text-embedding-3-small`（OpenAI，多语言泛化好）
- Chunk 512 的依据：中文语境下 512 tokens ≈ 800-1000 字 ≈ 2-3 段完整对话，兼顾语义完整性与检索粒度
- 混合检索权重：RRF (Reciprocal Rank Fusion) 融合，初始 `keyword:vector = 0.3:0.7`，可根据命中率动态调参
- Reranker：`bge-reranker-v2-m3`，在粗召回（Top 20）后进行精排到 Top 5

#### 漏洞 4：没有提到 "记忆冲突" 问题

场景：用户上周说"帮我查竞品 A 公司"，这周又说"帮我查竞品 B 公司"。如果检索同时召回了两次记忆，Agent 可能混淆。

**30k 级别补充**：
> "历史记忆的元信息中必须包含**时间戳权重**。召回时不仅按相关度排序，还要加入**时间衰减因子**（如指数衰减 `score × e^(-λ × Δt)`），确保近期记忆优先级更高。对于明确包含时间词（'上周'）的查询，还需要做**时间意图解析**，将'上周'转为具体日期范围，作为 ES 的过滤条件。"

---

## 三、你的回答的改进版（面试话术）

> [!TIP]
> 以下是经过优化的面试回答结构，建议控制在 **3-4 分钟**内说完核心设计，留出追问空间。

### 开场（10 秒）
"面试官您好，这个问题的本质是**有限上下文窗口下的记忆调度问题**。我的解决方案是一个**三层记忆 + Token 预算分配**的混合架构。"

### 第一部分：Token Budget 先行（30 秒）⬆️ 提前说！
"在展开记忆系统之前，我先明确一个工程约束——**Token Budget**。假设模型窗口 8K，我会做硬性预算分配：

- System Prompt + 用户偏好记忆：固定 1K
- 近期会话（滑动窗口）：固定 2K
- 动态检索结果：弹性 3K
- 用户输入 + 模型输出：预留 2K

每一层独立限额，**组装时按优先级填充，物理上保证永远不超限**。这样就不存在'组装完再检查超限'的问题。"

### 第二部分：三层记忆架构（90 秒）
"在这个预算框架下，记忆系统分三层：

**用户记忆层**（固定预算内）：借鉴 Claude Code 的设计，用一个 Markdown 文件记录用户偏好和规则，严格限制在 200 行以内。每次对话完整注入。

**会话记忆层**（2K 预算内）：当前对话的滑动窗口。保留最近 5 轮原文。当会话内累积超过 2K 预算时，触发**会话内压缩**——用 LLM 将较早轮次压缩为结构化摘要，同时提取 topic 标签。

**历史记忆层**（3K 弹性预算）：所有过往会话落库到 ES，进行 chunk 化（512 tokens）和向量化存储。检索时采用**关键词 + 向量的混合检索**（RRF 融合），粗召回 Top 20 后用 Reranker 精排到 Top 5，再按 token 预算硬截断。"

### 第三部分：回到题目（30 秒）
"回到这道题，用户说'上周让你查的竞品'。后端接收到问题后：
1. 先做**时间意图解析**，将'上周'转为日期范围过滤条件
2. 用 '竞品+财报' 关键词 + 向量相似度在 ES 中混合检索
3. 检索结果控制在 3K 预算内
4. 拼装 Prompt：系统指令 + 用户偏好 + 近 5 轮对话 + 检索到的竞品历史 + 当前问题
5. 发送给 LLM，总 token 始终在预算之内"

---

## 四、YunxiAgent 项目如何实证这个设计？

> [!IMPORTANT]
> 面试时如果你能说"**这个设计我已经在自己的项目中实现了**"，杀伤力是理论回答的 3 倍。以下是你的 YunxiAgent 需要补充的模块：

### 当前项目的记忆现状

```mermaid
graph LR
    A["当前 MemoryManager"] --> B["SQLite 存储全量消息"]
    A --> C["JSON 双写备份"]
    A --> D["get_messages: 返回全量历史"]

    style D fill:#ffcdd2,stroke:#c62828
```

> 关键问题：`get_messages()` 返回的是 **该会话的全部历史消息**，没有任何截断或检索机制。当会话超过上下文限制时会直接报错。

### 需要升级的架构

```mermaid
graph TD
    subgraph Current ["当前已有 ✅"]
        SQLite["SQLite\n会话消息存储"]
        JSON["JSON\n双写备份"]
    end

    subgraph NeedBuild ["需要新建 🔨"]
        TokenBudget["TokenBudgetManager\nToken 预算分配器"]
        ContextAssembler["ContextAssembler\n上下文组装器"]
        UserMemory["UserMemoryStore\n用户偏好记忆 (MD)"]
        SessionCompactor["SessionCompactor\n会话内压缩器"]
        HistoryRetriever["HistoryRetriever\nES 混合检索器"]
        EmbeddingService["EmbeddingService\n向量化服务"]
    end

    subgraph Orchestrator ["Agent Orchestrator"]
        React["ReAct 推理循环"]
    end

    React --> TokenBudget
    TokenBudget --> ContextAssembler
    ContextAssembler --> UserMemory
    ContextAssembler --> SessionCompactor
    ContextAssembler --> HistoryRetriever
    SessionCompactor --> SQLite
    HistoryRetriever --> EmbeddingService
    EmbeddingService --> ES[("Elasticsearch")]
```

### 建议的实现文件清单

| 文件 | 职责 | 优先级 |
|------|------|--------|
| `core/token_budget.py` | Token 预算分配器，定义各层配额 | P0 |
| `services/memory/context_assembler.py` | 上下文组装器，按预算拼装 prompt | P0 |
| `services/memory/session_compactor.py` | 会话内压缩（调 LLM 做摘要） | P0 |
| `services/memory/user_memory.py` | 用户偏好记忆读写 (MD 文件) | P1 |
| `services/memory/history_retriever.py` | ES 混合检索 + Reranker | P1 |
| `services/embedding_service.py` | Embedding 向量化封装 | P1 |

### 关键代码设计（Token Budget 核心）

```python
# core/token_budget.py 的核心接口设计

@dataclass
class TokenBudget:
    """Token 预算分配方案"""
    total_window: int = 8192
    max_output: int = 1500        # LLM 输出预留
    system_prompt: int = 500      # 系统提示词
    user_memory: int = 500        # 用户偏好记忆
    recent_turns: int = 2000      # 近期会话窗口
    current_input: int = 500      # 当前用户输入
    
    @property
    def retrieval_budget(self) -> int:
        """动态检索的弹性空间 = 总窗口 - 所有固定分配 - 输出预留"""
        fixed = (self.system_prompt + self.user_memory 
                 + self.recent_turns + self.current_input 
                 + self.max_output)
        return max(0, self.total_window - fixed)
    
    # retrieval_budget = 8192 - 500 - 500 - 2000 - 500 - 1500 = 3192 tokens
```

```python
# services/memory/context_assembler.py 的核心逻辑

class ContextAssembler:
    """上下文组装器 — 按 Token 预算严格组装 Prompt"""
    
    async def assemble(self, session_id: str, user_input: str, 
                       budget: TokenBudget) -> List[Dict]:
        messages = []
        
        # ① 系统提示词（不可压缩）
        system = self._build_system_prompt(budget.system_prompt)
        messages.append({"role": "system", "content": system})
        
        # ② 用户偏好记忆（不可压缩）
        user_mem = self.user_memory.load(user_id)
        messages.append({"role": "system", "content": 
                        truncate_to_tokens(user_mem, budget.user_memory)})
        
        # ③ 近期会话（滑动窗口 + 压缩）
        recent = await self.session_compactor.get_compacted(
            session_id, max_tokens=budget.recent_turns
        )
        messages.extend(recent)
        
        # ④ 动态历史检索（弹性空间）
        if budget.retrieval_budget > 0:
            retrieved = await self.history_retriever.search(
                query=user_input,
                session_id=session_id,
                max_tokens=budget.retrieval_budget
            )
            if retrieved:
                messages.append({"role": "system", "content": 
                    f"[相关历史记忆]\n{retrieved}"})
        
        # ⑤ 当前用户输入
        messages.append({"role": "user", "content": user_input})
        
        return messages  # 总 tokens 物理上不可能超限
```

---

## 五、面试追问预判 & 准备

| 追问 | 你应该怎么答 |
|------|-------------|
| "Token 怎么计数？" | "使用 tiktoken 库（OpenAI）或模型厂商提供的 tokenizer。智谱 GLM 的 tokenizer 可以通过 `zhipuai` SDK 获取。组装时实时计数，而非估算。" |
| "压缩摘要的质量怎么保证？" | "摘要 prompt 采用结构化模板：要求保留人名、公司名、数字等实体信息，以及时间和因果关系。压缩后会做 token 计数验证，确保不超过预算。" |
| "ES 挂了怎么办？" | "检索层是弹性空间，ES 不可用时降级为仅使用会话记忆 + 用户记忆。系统仍能正常工作，只是丢失了'回忆历史'的能力。这在 Token Budget 架构下天然支持——retrieval_budget 直接归零，不影响其他层。" |
| "多轮工具调用的记忆怎么处理？" | "工具调用的 observation 也计入 token 预算。在会话压缩时，工具结果只保留结论性摘要，丢弃原始 JSON。例如'搜索了竞品A一季度财报，营收 50 亿'而非完整的 API 返回。" |
| "为什么不用 RAG 框架如 LangChain？" | "LangChain 的 memory 模块是通用抽象，但在 token 预算分配上不够精细。自研的优势是每一层的配额可以根据业务特点动态调整，且与我们的 ReAct 推理循环深度集成。" |

---

## 六、总结：你和 30k 之间的差距

```mermaid
graph LR
    A["你当前的回答\n25k 水平"] --> B["+ Token Budget 机制\n+ auto compact 修正"]
    B --> C["27k 水平"]
    C --> D["+ Embedding/Reranker 选型\n+ 时间衰减因子\n+ 记忆冲突处理"]
    D --> E["29k 水平"]
    E --> F["+ YunxiAgent 项目实证\n代码级 demo"]
    F --> G["30k+ 水平"]

    style A fill:#ffcdd2
    style G fill:#c8e6c9
```

> [!IMPORTANT]
> **核心差距不在于知识面，而在于"工程直觉"** — 即能否在设计阶段就预见到运行时的资源约束（token 超限）、故障降级（ES 挂了）、性能瓶颈（多一轮 LLM 调用的延迟），并在架构中提前内置解决方案。这就是"架构师"和"开发者"的本质区别。
