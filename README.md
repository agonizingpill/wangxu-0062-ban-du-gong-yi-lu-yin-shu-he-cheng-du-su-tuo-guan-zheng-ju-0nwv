# 伴读 · 公益录音书合成读速托管证据

渡石公益朗读组为合成示例录音册维护章节速度。原先手工录点容易拿邻句时间覆盖母带，版权证据和实际改速稿又在不同台账。伴读按相邻窗读速筛异常，登记单独的改速工件和原段保存位置，再用本次专属授权开勘误票。产品只管理证据和读速，不合成声音。

```sh
cp .env.example .env
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
curl http://127.0.0.1:18641/health
```

网关 18641，直连 API 19641，PostgreSQL 18141。接口见 `GET /openapi.json`，向 `POST /auth/login` 登录后使用 Bearer token。管理员 `admin/admin-wangxu-demo` 管版本、历史参考、换段授权和出版社票。录音整理员 `operator/operator-wangxu-demo` 录母带窗口、提交节奏稿、核对原段托管。审核员 `viewer/viewer-wangxu-demo` 查勘误依据与可下发状态。

1. 09:15 建 `BOOK-A08` 的 `CHAPTER-F1`。将 `PCM-ORIG` 母带按 5 秒作连续窗口，登记每窗实际词量。
2. 从同版 5 份标定片学相邻窗节奏。第 4 窗 15–20 秒共 30 词，实际 6.0 词/秒，明显高于约 2.5 的参考。
3. 录音整理员提交独立 `AUDIO-FIX` 片段，30 词用 12 秒，保留新工件独立摘要。常速窗或未降低异常的方案无法纳入纠正。
4. 核查 `VAULT-4`，确认原母带摘要与 15–20 秒原段位置。只给一份普通播放许可或省略旧段位置都会被拒。
5. 权利登记员录改速工件专属许可。如先前许可撤回，须提交新的权利收据，再签勘误票。
6. 发布勘误号交后续系统消费。旧段并不会被数据修改。撤回当前签单依据时，回读仍保留票，却标明当前不可下发。

算法对同版本不同预校参考片按片采集 AR(2) 滞后对，用 Huber 回归预测读速。片与片之间不拼滞后数据。MAD 和最小 0.5 词/秒阈值共同构成异常界线。前两窗用作滞后输入。系统仅使用合成数据与外部工件定位字段。

## 整章拼稿与整章勘误票

单段改速稿只修一个窗，但连播时一段的读速会作为后两窗的 AR(2) 滞后，可能把后续窗带偏。整章流程因此不再逐窗出票，而是把整章当作一次拼稿统一复判：

- 前两窗固定保留母带原声，仅作滞后输入，不参与换段；其余各窗可取原声，或取同时满足“已有原段托管（`original_retention`）+ 本稿有效授权（`synthetic_grants` 未撤回）”的改速稿。
- 用筛查时同版参考的同一份标定（`training_digest` 必须与 `chapter_rate_reviews` 一致，否则要求重新筛查），按拼稿后的读速逐窗重算 AR(2) 残差，只有每个被判定窗都落在校准带内才算过线。
- 在所有过线拼法中取换段数最少的；DP 同时保留两条最优轨迹用于识别并列。无过线拼法或最少换段存在并列时一律暂缓（`deferred`），不任意选一种。
- 撤权与签票在同一事务内裁决：签票事务对章节行 `FOR UPDATE`、对候选授权行 `FOR UPDATE`，先提交的撤权会让签票重新选拼法（选不出即暂缓）；票签出后再撤授权，票保留但 `shipping_allowed=false` 并列明撤回的授权。
- 同一 `request_ref` 的重试为幂等重放，不会二次出票；票号或请求号冲突、章节已签整章票、章节已有单窗票都会被拒绝。
- 查票接口回传拼法（每窗原声/改速、工件摘要、时长、拼稿读速）、逐窗判定（预测、残差、是否过线）以及凭证（授权号、托管单号、整章 manifest 摘要）。

接口（均需 Bearer token，签票限 admin）：

| 方法 | 路径 | 作用 |
| --- | --- | --- |
| GET | `/chapters/{code}/assembly` | 预演最优拼法，返回 feasible/deferred、换段数与逐窗判定 |
| POST | `/chapters/{code}/chapter-ticket` | 整章签票，body 含 `request_ref`、`ticket_ref`，无解或并列返回 deferred |
| GET | `/chapters/{code}/chapter-ticket` | 查票：拼法、判定、凭证与当前可下发状态 |
| GET | `/chapter-ticket-requests/{request_ref}` | 按请求号查同次签票的最终裁决（含幂等重放） |

运行依赖 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx。业务代码在 `backend/domain`，数据约束在 `backend/migrations`，幂等种子位于 `backend/scripts/seed_demo.py`。角色定义见 `001_core.sql` 和路由依赖，章节状态见 `010_book_rate_register.sql` 与 `chapter_review.py`，授权撤回标记见 `030_replacement_permissions.sql` 与 `synthetic_license.py`，整章拼稿与票见 `050_chapter_corrections.sql`、`chapter_assembly.py` 与 `chapter_ticket.py`。本地安装 `backend/requirements.txt`，配置数据库、Redis、JWT 并进入 `backend` 后运行 `uvicorn main:app` 与 `python -m core.queue_worker`。测试：`python -m pytest`（需一个可写的 PostgreSQL，连接串取 `DATABASE_URL`）。许可证见 [LICENSE](LICENSE)。
