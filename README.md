# 卷渡 Reel Crossing

磁带取回值班演练台。用装卷、定位、读带和暂存的具体代价决定下一笔取回怎么走，并下载通过目录摘要校验的字节。

## 启动

需要 Python 3.11 或更高版本及其标准库。无需安装外部依赖。

```sh
python3 -m reelcrossing
```

浏览器打开 `http://127.0.0.1:8769/reel/`。默认数据库为 `.reelcrossing/desk.sqlite3`。可用 `--database <文件>` 指向独立数据库，用 `--port <端口>` 改变环回端口。选择「新建样例」，为 `ridge-a` 加入取回队列，查看候选并分派，再推进到完成刻。可下载 12 字节，随后释放暂存。可另试 `track-d` 的坏段失败，以及用两个驱动填满 30 字节暂存区。

## 输入清单

界面中的「导入卷库」可载入并编辑完整样例。`GET /reel/api/sample` 返回同一份 JSON。字段如下。

| 层级 | 字段 |
| --- | --- |
| 演练 | `title`、`staging_bytes`、`drives`、`reels`、`items` |
| 驱动 | `id`、`load`、`unload`（刻）、`forward`、`reverse`、`read_rate`（字节/刻） |
| 卷 | `id`、`image_hex`（连续十六进制）、可选 `capacity` 与 `faults`（半开区间对） |
| 对象 | `id`、`reel`、`start`、`size`、可选 `sha256`（64 位小写十六进制） |

容量和带位使用整数实际字节；时间使用整数逻辑刻。导入上限为 12 个卷、每卷 65536 个映像字节、6 台驱动、128 个对象。坏段至多 64 项每卷。暂存容量最大 262144 字节。

## 短窗试排

在人工分派前可对某笔待分派取回做一次只读短窗试排（`POST .../recalls/<recall>/trial`），不写库、不预留任何资源。请求字段：

| 字段 | 含义 |
| --- | --- |
| `protect` | 需要保护的待取回编号列表，试排判断它们在候选提交后是否仍有共同可行计划 |
| `observe` | 观察结束刻；所有安排必须在该刻之前完成 |
| `releases` | 已获准的暂存释放计划，每项 `{recall, tick}` 引用具体副本与时刻，可引用试排窗口内才会发布的在途副本 |
| `ejects` | 可选的已获准卸卷计划，每项 `{drive, tick}`，按真实卸卷成本模拟 |
| `drive` | 可选，指定提交所用驱动；缺省取首个无阻塞候选 |
| `budget` | 可选搜索节点预算（1 到 100000，默认 2000），花完仍看不清时返回 `undecided` |

只有 `releases` 中明确列出的副本释放会进入容量推算；未列出的可下载字节不会被自动释放。响应同时给出 `with_commit`（现在提交候选）与 `without_commit`（不提交的基线）两份结论，每份含 `feasible`/`infeasible`/`undecided`、可逐步复核的 `schedule`，或逐条 `conflicts`（含单做最早刻与具体理由）。从过时预览进入提交仍由写事务按当前修订重算并拒绝；试排本身始终按当前状态核对并回带最新 `revision`。

`GET /reel/api/sample/trial` 返回试排专用样例（同构三驱动、小暂存区、多卷急件），界面中的「新建试排样例」载入它。该样例配合 `examples/desk_walk.py trial` 覆盖：先到先做失约而换序赶上、逐个可行但合在一起抢同卷或占满暂存、释放恰在分派刻与晚一刻的结果翻转，以及预算未判定和过时预览重核。


## HTTP 操作

接口前缀为 `/reel/api`。下表中尖括号表示实际编号，写入请求使用 `application/json`，无业务字段的动作用 `{}`。一次成功写入返回 `result` 和同事务生成的 `workspace`；导入直接返回工作区。

| 方法 | 路径 | 输入或结果 |
| --- | --- | --- |
| GET | `/sample`、`/runs`、`/runs/<run>` | 示例、演练列表、当前状态 |
| POST | `/runs` | 导入清单并创建工作区 |
| POST | `/runs/<run>/queue` | `item`，可选 `priority`（1 紧急，3 低）及 `deadline` |
| GET | `/runs/<run>/recalls/<recall>/offers` | 候选、成本和当前修订 |
| POST | `/runs/<run>/recalls/<recall>/trial` | 只读短窗试排：受保护取回、观察结束刻、释放与卸卷计划 |
| POST | `/runs/<run>/recalls/<recall>/assign` | 指定 `drive` 和候选的 `revision` |
| POST | `/runs/<run>/recalls/<recall>/cancel`、`/runs/<run>/recalls/<recall>/release` | 撤回待分派或释放已发布的暂存 |
| GET | `/runs/<run>/recalls/<recall>/bytes` | 已发布的真实字节 |
| POST | `/runs/<run>/tick` | 可选 `ticks`；空表推进到下一完成点 |
| POST | `/runs/<run>/drives/<drive>/eject` | 安排空闲驱动卸卷 |
| POST | `/runs/<run>/reels/<reel>/isolate`、`/runs/<run>/reels/<reel>/return` | 隔离或归架 |

## 验证

```sh
python3 -m compileall -q reelcrossing
python3 examples/desk_walk.py all
```

演练脚本使用临时数据库和动态端口。可以把 `all` 替换为 `workspace`、`intake`、`queue`、`offer`、`assign`、`settle`、`faults`、`download`、`withdraw`、`cartridge`、`budget`、`recovery` 或 `trial`。产品规则见 `PROJECT_SPEC.md`。正式自动化测试套件暂缓。
