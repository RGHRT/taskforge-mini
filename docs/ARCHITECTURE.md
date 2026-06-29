# TaskForge Mini 架构设计

[返回 README](../README.md)

## 1. 架构目标

TaskForge Mini 的架构目标是在两天 MVP 范围内完成一条可靠、可观察的异步文档处理链路：

- Web 请求快速返回，不等待文档解析；
- 任务状态在进程重启后仍可查询；
- Worker 只接收数据库主键，不传递模型或文件对象；
- 临时故障可恢复，永久文件错误不会无意义重试；
- 相同内容与参数可以复用成功结果；
- 浏览器通过简单 HTTP 轮询观察状态；
- 本地开发和 Docker Compose 都能使用同一套代码。

## 2. 系统架构

```mermaid
flowchart LR
    Browser["Browser<br/>Django Template + Fetch"]
    Web["Django Web<br/>DRF API"]
    SQLite[("SQLite<br/>DocumentTask / TaskResult / TaskLog")]
    Redis[("Redis<br/>Broker")]
    Worker["Celery Worker<br/>solo pool in demo"]
    Parser["Document Parser<br/>TXT / PyMuPDF"]
    Media[("Media Storage<br/>PDF / TXT")]

    Browser -->|"POST 文件 / GET 轮询"| Web
    Web -->|"校验、哈希、写任务"| SQLite
    Web -->|"保存未命中文件"| Media
    Web -->|"transaction.on_commit"| Redis
    Redis -->|"任务主键"| Worker
    Worker -->|"重新读取任务"| SQLite
    Worker -->|"读取实际路径"| Media
    Worker --> Parser
    Worker -->|"状态、进度、日志、结果"| SQLite
    SQLite -->|"查询响应"| Web
```

## 3. 组件职责

| 组件 | 职责 |
|---|---|
| Browser | 上传文件、筛选任务、每两秒轮询、展示详情/结果/日志 |
| Django Web | 请求校验、文件哈希、复用查询、任务创建、API 序列化 |
| SQLite | 保存权威任务状态、重试次数、日志和解析结果 |
| Redis | 作为 Celery Broker 传递任务消息，不保存权威业务状态 |
| Celery Worker | 按主键读取任务，更新进度，调用解析器并处理重试 |
| Document Parser | 解码 TXT、用 PyMuPDF 提取 PDF 文本并生成基础统计 |
| Media Storage | 保存未命中复用的上传文件，供 Web 和 Worker 共享读取 |

## 4. 一次任务的完整生命周期

1. DRF 序列化器校验 `file`、`processing_type` 和 `force_fail_once`。
2. 服务层清理文件名，校验扩展名、MIME、大小和 PDF 文件头。
3. 文件通过 `chunks()` 分块计算 SHA-256，随后恢复文件指针。
4. 服务层根据 `file_hash + processing_type + parameter_hash` 查询可复用的成功结果。
5. 命中时更新原任务 `cache_hit`、写 INFO 日志并返回 HTTP 200，不保存第二份文件、不投递 Celery。
6. 未命中时在事务中保存文件、创建 `PENDING` 任务并写创建日志。
7. `transaction.on_commit` 在数据库提交成功后更新 `QUEUED` 并调用 `delay(task.pk)`。
8. Worker 重新查询任务；已是 `SUCCESS` 时直接返回。
9. Worker 进入 `RUNNING`，依次写入 10、30、60、80、100 的阶段进度。
10. 解析器读取 media 文件并生成统计，`TaskResult.update_or_create` 保存结果。
11. 成功时任务进入 `SUCCESS`；异常按临时、永久或未知错误分别处理。

## 5. 状态变化

```mermaid
stateDiagram-v2
    [*] --> PENDING: 创建任务
    PENDING --> QUEUED: Broker 投递成功
    QUEUED --> PENDING: Broker 投递失败
    QUEUED --> RUNNING: Worker 开始执行
    RUNNING --> SUCCESS: 保存结果
    RUNNING --> RETRYING: 临时错误且未超限
    RETRYING --> RUNNING: Celery 重新执行
    RUNNING --> FAILED: 永久或未知错误
    RETRYING --> FAILED: 超过最大重试次数
    SUCCESS --> SUCCESS: 重复投递直接返回
```

`cache_hit` 是复用标记，不是独立任务状态。复用命中返回已有 `SUCCESS` 任务，也不会创建新的状态流转。

## 6. 为什么 SQLite 是权威状态来源

任务详情、进度、重试次数、错误、日志和结果都写入 SQLite。这样浏览器查询的状态不依赖 Celery 进程内存或 Redis 消息是否仍然存在，也便于 Web 与 Worker 通过同一数据模型协作。

SQLite 符合单机、两天 MVP、低部署成本的目标，但不意味着适合高写入并发。Docker 配置将连接超时设置为 20 秒，只能降低短暂锁竞争的失败概率，不能消除 SQLite 的单写者限制。

## 7. 为什么 Redis 只负责消息传递

Redis 在当前架构中是 Celery Broker：Web 向它发送包含任务主键的消息，Worker 从中消费。业务接口不会把 Redis 中的信息当作任务真相来源。

这样做避免出现“Redis 显示任务存在，但数据库没有可查询状态”或“消息消费后任务历史消失”的问题。Redis 重启仍可能造成未消费消息丢失，因此当前方案不等于可靠消息平台。

## 8. `transaction.on_commit` 的作用

任务消息必须在数据库事务提交后发送。否则 Worker 可能先消费消息，再去 SQLite 查询一个尚未提交的 `DocumentTask`。

未命中复用时，服务层注册 `transaction.on_commit` 回调：

- 事务回滚：不投递消息；
- 事务成功：更新 `QUEUED` 并投递主键；
- Broker 发送失败：保留文件和任务，将状态恢复为 `PENDING` 并写 ERROR 日志。

命中历史结果时会提前返回，因此不会注册该回调。

## 9. 临时错误与永久错误

- `TemporaryProcessingError` 表示可能恢复的故障，例如演示用临时超时；它会增加重试次数并进入 `RETRYING`。
- `PermanentProcessingError` 表示损坏 PDF、TXT 无法按支持编码解码、文件不可读等问题；它直接进入 `FAILED`，不增加重试次数。
- 未预期异常在当前 MVP 中按永久失败处理并记录 ERROR 日志，不对所有异常统一重试。

解析器的 `DocumentParseError` 属于永久错误。API 不返回 Python 堆栈；任务日志保存面向排查的简短错误信息。

## 10. 自动重试和指数退避

```mermaid
sequenceDiagram
    participant W as Celery Worker
    participant DB as SQLite
    participant C as Celery/Redis
    participant P as Parser

    W->>DB: 读取任务，写 RUNNING / 10%
    W->>W: force_fail_once 且 retry_count=0
    W->>DB: 写 WARNING、RETRYING、retry_count=1
    W->>C: self.retry(countdown=3)
    C-->>W: 3 秒后重新执行
    W->>DB: 保留 retry_count，写 RUNNING
    W->>P: 解析文档
    P-->>W: 返回文本和统计
    W->>DB: update_or_create 结果，写 SUCCESS / 100%
```

默认 `max_retries=2`，基础延迟由 `TASK_RETRY_BASE_DELAY_SECONDS` 控制，默认 3 秒。倒计时按下式计算：

```text
基础延迟 × 2 ** (重试次数 - 1)
```

因此前两次重试分别为 3 秒和 6 秒。`retry_count` 会在调用 `self.retry()` 前写入 SQLite，确保下一次执行不会再次触发 `force_fail_once`。超过上限后写 `FAILED` 和完成时间，不再投递。

## 11. 结果写入幂等性

`TaskResult` 与 `DocumentTask` 是一对一关系。Worker 使用：

```python
TaskResult.objects.update_or_create(task=task, defaults=statistics)
```

重复执行同一任务时会更新同一结果，而不是新增第二条 `TaskResult`。此外，任务已经是 `SUCCESS` 时 Worker 会直接返回。

这降低了重复消息造成重复结果的风险，但没有解决所有并发竞争：两个 Worker 同时执行同一任务时，状态和日志仍可能交错。

## 12. 成功结果复用

复用条件必须同时满足：

- `file_hash` 相同；
- `processing_type` 相同；
- `parameter_hash` 相同；
- 历史任务状态为 `SUCCESS`；
- 历史任务已存在 `TaskResult`。

多个结果匹配时，优先选择最近完成、最近创建的任务。命中发生在新文件保存之前，所以不同文件名但内容相同也能复用，并且不会在 media 中保存第二份文件。

查询使用事务和 `select_for_update` 保护已存在行的更新，但 SQLite 不提供完整的行级并发能力，也没有针对三字段的唯一约束。两个首次请求仍可能同时未命中并分别创建任务。

## 13. Docker Compose 中的数据共享

Compose 包含 `web`、`worker`、`redis` 三个服务：

- `web` 和 `worker` 使用同一项目镜像；
- `taskforge_db` 同时挂载到两者的 `/app/data`，数据库为 `/app/data/db.sqlite3`；
- `taskforge_media` 同时挂载到两者的 `/app/media`；
- `CELERY_BROKER_URL=redis://redis:6379/0` 使用 Compose 服务名连接 Redis；
- Worker 等待 Redis 健康，最好也等待 Web 完成迁移并通过健康检查。

Redis 不映射宿主机端口；Web 仅映射到 `127.0.0.1:8001`。

## 14. 当前并发限制

- SQLite 同一时间只允许有限写入，Web 与 Worker 同时写日志或状态可能出现锁等待；
- 任务没有数据库租约或分布式锁；
- `select_for_update` 在 SQLite 上不能提供和 PostgreSQL 相同的行锁语义；
- Broker 投递成功与 Worker 启动之间仍依赖 Redis 消息；
- Worker 在写入 `RETRYING` 后、成功发布重试消息前崩溃，任务可能需要人工恢复；
- HTTP 轮询会按固定周期查询数据库，适合当前演示规模。

## 15. 生产化改造方向

以下均为未来方向：

- 使用 PostgreSQL 或 MySQL，增加事务锁、唯一约束和更明确的并发控制；
- 使用对象存储并通过存储键而不是本地绝对路径访问文件；
- 增加任务租约、心跳、人工重投和取消机制；
- 为 Broker、Worker、队列积压、失败率和处理耗时增加监控；
- 使用生产 Web Server，关闭 Django Debug 并完善密钥管理；
- 评估消息持久化、死信处理和 Worker 横向扩展；
- 完成安全审查后再部署到云端容器平台。
