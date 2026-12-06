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

## HTTP 操作

接口前缀为 `/reel/api`。下表中尖括号表示实际编号，写入请求使用 `application/json`，无业务字段的动作用 `{}`。一次成功写入返回 `result` 和同事务生成的 `workspace`；导入直接返回工作区。

| 方法 | 路径 | 输入或结果 |
| --- | --- | --- |
| GET | `/sample`、`/runs`、`/runs/<run>` | 示例、演练列表、当前状态 |
| POST | `/runs` | 导入清单并创建工作区 |
| POST | `/runs/<run>/queue` | `item`，可选 `priority`（1 紧急，3 低）及 `deadline` |
| GET | `/runs/<run>/recalls/<recall>/offers` | 候选、成本和当前修订 |
| POST | `/runs/<run>/recalls/<recall>/assign` | 指定 `drive` 和候选的 `revision` |
| POST | `/runs/<run>/recalls/<recall>/cancel`、`/runs/<run>/recalls/<recall>/release` | 撤回待分派或释放已发布的暂存 |
| GET | `/runs/<run>/recalls/<recall>/bytes` | 已发布的真实字节 |
| POST | `/runs/<run>/writes` | 顺序写入单：`item`、`content_hex`、可选 `sha256`、有序 `reels` |
| GET | `/runs/<run>/writes/<write>/offers` | 下一片段的写入候选、成本和修订 |
| POST | `/runs/<run>/writes/<write>/assign` | 指定 `drive` 和候选 `revision` 分派一个片段 |
| POST | `/runs/<run>/writes/<write>/abort` | 等待期间中止，保留已落介质字节并释放预约 |
| POST | `/runs/<run>/tick` | 可选 `ticks`；空表推进到下一完成点 |
| POST | `/runs/<run>/drives/<drive>/eject` | 安排空闲驱动卸卷 |
| POST | `/runs/<run>/reels/<reel>/isolate`、`/runs/<run>/reels/<reel>/return` | 隔离或归架 |

### 顺序写入语义

- 只能从各卷已写前缀（`length(image)`）之后追加，按备选卷输入顺序切分；一卷装不下时跨到下一卷续写，片段在对象内连续。
- 写入单在全部片段落带并通过整件 SHA-256 复核后才写入目录，期间对象不会部分出现。写入单的 `disposition` 给出每片段状态、`written_bytes`、`planned_bytes`、`shortfall`、仍占用的 `held_reels` 与已落带的 `committed_reels`。
- 待写片段在提交时即预约对应卷尾（卷位图以「写入预约」标出）；片段完成后预约转入已写前缀。已落介质字节不随中止或失败回滚，卷尾容量只增不减。
- 写带与读带共用驱动和卷归属规则：驱动忙、卷隔离、卷被其他驱动持有都会阻塞候选；卸卷与位移推进到完成刻后才生效。
- 备选卷尾合计装不下完整内容时，能写多少排多少，最后一片完成后写入单以 `tail_exhausted` 失败，缺口写在处置结果里；一卷可写余量都没有时提交直接以 `no_tail` 拒绝。
- 片段状态与在途动作持久化，重启后可继续；重复归集不会重写已落带片段。跨卷对象的取回逐卷定位、读带并按原序拼接，再做整件摘要核验。

## 验证

```sh
python3 -m compileall -q reelcrossing
python3 examples/desk_walk.py all
python3 examples/write_walk.py all
```

演练脚本使用临时数据库和动态端口。可以把 `all` 替换为 `workspace`、`intake`、`queue`、`offer`、`assign`、`settle`、`faults`、`download`、`withdraw`、`cartridge`、`budget` 或 `recovery`。写入演练可替换为 `crossing`、`blocked`、`exhaustion` 或 `abort_walk`。产品规则见 `PROJECT_SPEC.md`。正式自动化测试套件暂缓。
