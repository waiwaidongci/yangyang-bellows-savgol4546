# 手风琴维修风箱保压复测

合簧乐器修护铺的三人手风琴检修台的纯后端工作流。每台手风琴封住音路后测一段低压台架保压曲线，旧表按单点落差派复测容易被轻触噪声打断，复测人员也无法从整段截图定位起止秒。交接平滑压力、下降率和连续可疑区段，按当班复测台架名额排序安排。

## 本机启动

```bash
cp .env.example .env
python3 -c 'import pathlib,secrets; p=pathlib.Path(".env"); s=p.read_text(); p.write_text(s.replace("replace-with-a-random-string-of-32-or-more-characters",secrets.token_hex(32))); p.chmod(0o600)'
docker compose up -d --build --wait
curl --fail http://127.0.0.1:18301/healthz
curl --fail http://127.0.0.1:18301/api/workflow
```

直接访问 API 使用端口 19301，通过网关使用 18301，PostgreSQL 映射至 17801。所有对外端口绑定到回环地址。`/openapi.json` 提供请求与响应结构。Redis、PostgreSQL、API、后台作业和 Nginx 网关各自带健康检查。

首次启动会按 `SEED_DEMO=true` 准备 `bellows-quiet-bench-06.json` 的合成观测及三种角色。可在容器里执行 `docker compose exec -T backend python -m scripts.seed_demo` 重跑装载。密码 `Local-bellows-2026!` 仅供本地演示。非演示部署应设置独立的 `JWT_SECRET` 和 `POSTGRES_PASSWORD`，禁用 `SEED_DEMO`，并按部署环境配置 TLS。手工清理使用 `docker compose down`。只有明确要清除本地数据时才加 `-v`。

| 用户 | 角色权限 |
|---|---|
| analyst | 导入观测、提交计算、浏览并下载已发布产物 |
| reviewer | 审核门槛、记录最终结论、读取审计、下载已发布产物 |
| reader | 查看观测、运行摘要和已发布产物 |

## 按班次交接

1. 分析员在 08:30 从 `POST /api/auth/login` 获得令牌。
2. 值班员通过 `GET /api/bellows-pressure-samples` 定位 `bellows-quiet-bench-06.json`。自有批次通过 `POST /api/bellows-pressure-samples` 以名称和 JSON 行导入。
3. 通过 `POST /api/runs` 提交 `dataset_id` 及可选 `parameters`。重复请求复用 `Idempotency-Key`。
4. 运行从 `queued` 进入 `running`，最终保存 `succeeded` 或 `failed`。使用 `GET /api/runs/{id}` 获取结果。该结果的 `handoff.review_ids` 列出待复核项。
5. 审核员检查 Savitzky–Golay 局部多项式滤波 指标 `reference_rmse_ratio`。门槛为 ≤ 0.85，低质量输出只能拒绝。
6. 审核员向 `PUT /api/runs/{id}/review` 写入 `approve` 或 `reject` 及说明。
7. 下游从 `GET /api/runs/{id}/release` 取带输入 SHA-256 的发布清单，并从同前缀的 `release.csv` 获取观测级或特征级交付。

登录请求样例

```bash
curl --fail http://127.0.0.1:18301/api/auth/login \
  -H 'Content-Type: application/json' \
  -d '{"username":"analyst","password":"Local-bellows-2026!"}'
```

后续请求需提供 `Authorization: Bearer <access_token>`。读接口使用 `limit`、`offset` 分页。数据名称在同一工程内唯一，重复上传相同内容返回同一批次 ID。

## 容量约束交接

审批通过后，`GET /api/runs/{id}/release/bellows-retest-plan?capacity=5` 生成本班次计划。
容量接受 0–500 的整数。容量为 0 时交接项为空，同时保留本批的需求摘要。下游可用返回的输入 SHA-256 定位源批次。

每次台架测试记录同一手风琴在一段连续秒序上的主传感器压力及参考通道。对每条轨迹单独用 Savitzky–Golay 拟合二次多项式，分别求平滑压力和一阶导数。窗口宽度为 2 × half_window + 1。近边界的插值读数仍参与对照误差，边界的一侧窗口不触发复测。发布检查对照通道的平滑后均方根误差除以平滑前的误差，默认要求降低至少 15%。

当相邻至少两秒的中心窗口下降率超过或达到 4 Pa/s 时，合并成可疑区段并保留起止秒与峰值下降率。同一台乐器只保留实测总下降最大的区段。容量单位是当班可复测的一台乐器，取最严重者并返回按台架分配的数量和延期的乐器。

样本含 18 段独立序列、每段 10 秒。把任一秒重复、删除中间一秒、把两个台架写进同一轨迹，应拒绝计算。可对照纯二次曲线检验滤波器和导数，并确认单个阈值跳点不会占用一台复测名额。

## 观测与算法

每行均需提供批次内唯一的 `id`。范围、参数默认值和错误由 `/api/workflow` 与 API 共同约束。

| 字段 | 输入范围 |
|---|---|
| `bench` | 类别字符串 |
| `instrument` | 类别字符串 |
| `trace` | 类别字符串 |
| `second` | 0–120 |
| `pressure_pa` | 100–2000 |
| `reference_pa` | 100–2000 |

调优字段为 `half_window`。可查阅 `backend/src/domain/algorithm.py` 中的拟合、指标和导出字段。`fixture.py` 固定模拟数据随机种子，作业保存输入哈希及算法参数。演示数据用于验证代码和交接流程，门槛为该模拟团队的验收设置。

## 源码

- `backend/src/domain/` 定义观测、算法、复核门槛和样本。
- `backend/src/routes/`、`schemas/`、`services/`、`models/` 分别处理 HTTP、数据结构、业务和查询。
- `backend/src/worker.py` 执行后台任务。PostgreSQL 保存队列和领取租约，Redis 加速唤醒并执行请求配额。
- `backend/migrations/` 保存数据库约束。角色、作业状态及审核枚举同时见 `backend/src/enums.py`。

本地开发使用 Python 3.11.2，容器构建时验证补丁版本。安装 `backend/requirements.txt` 并设置 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET` 后，在 `backend/` 执行 `uvicorn src.app:app` 及 `python -m src.worker`。也可以直接通过 Compose 验证完整工作流。

License: MIT
