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

运行依赖 Python 3.11/FastAPI、PostgreSQL、Redis、worker、Nginx。业务代码在 `backend/domain`，数据约束在 `backend/migrations`，幂等种子位于 `backend/scripts/seed_demo.py`。角色定义见 `001_core.sql` 和路由依赖，章节状态见 `010_book_rate_register.sql` 与 `chapter_review.py`，授权撤回标记见 `030_replacement_permissions.sql` 与 `synthetic_license.py`。本地安装 `backend/requirements.txt`，配置数据库、Redis、JWT 并进入 `backend` 后运行 `uvicorn main:app` 与 `python -m core.queue_worker`。许可证见 [LICENSE](LICENSE)。
