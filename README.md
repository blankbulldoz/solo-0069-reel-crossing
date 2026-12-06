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
| 巡检样例 | `reel`、`drive`、`finish`、`intervals`；区间项含 `start`、`end`、可选 `weight`（1–1000）与 `required` |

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
| POST | `/runs/<run>/tick` | 可选 `ticks`；空表推进到下一完成点 |
| POST | `/runs/<run>/drives/<drive>/eject` | 安排空闲驱动卸卷 |
| POST | `/runs/<run>/reels/<reel>/isolate`、`/runs/<run>/reels/<reel>/return` | 隔离或归架 |
| POST | `/runs/<run>/inspect_preview` | `reel`、`drive`、`finish`、`intervals`；返回区间解、两条扫读轨迹、成本与归属阻塞 |
| POST | `/runs/<run>/inspect` | 同上，安排一笔待执行巡检，返回 `inspection` |
| POST | `/runs/<run>/inspections/<inspection>/start`、`/cancel` | 开始或撤回待执行巡检 |
| GET | `/runs/<run>` | 工作区；`inspections` 含区间、方案与逐段证据，`inspection_owners` 与 `inspection_gates` 解释归属和归架闸门 |

## 验证

```sh
python3 -m compileall -q reelcrossing
python3 examples/desk_walk.py all
```

演练脚本使用临时数据库和动态端口。可以把 `all` 替换为 `workspace`、`intake`、`queue`、`offer`、`assign`、`settle`、`faults`、`download`、`withdraw`、`cartridge`、`budget`、`inspect` 或 `recovery`。产品规则见 `PROJECT_SPEC.md`。正式自动化测试套件暂缓。

## 卷体巡检

浏览器台的「卷体巡检」面板选卷、驱动、结束刻与区间，可先「复算方案」查看每段读到哪里、坏段在哪、哪些坐标仍未知，再安排巡检。样例 `RC-71` 自动附带两档预算：

- 结束刻 11：只能完整核验近端必查 `[24,32)`（权重 6），远端 `[62,72)` 留待后续。
- 结束刻 20：两条扫读轨迹都能完成近端与远端；升序轨迹 10 刻、倒序轨迹 23 刻，规划器选较快的升序，加权覆盖 88。

巡检读取实际写入前缀；坏段只把所在片断标成坏读，`[88,90)` 之后的坐标保持未知。巡检不占暂存配额，只留坐标、核验状态和必要证据。等待中的巡检就已经持有目标卷和驱动，工作台会标出归属；必查未完整核验前，该卷不能归架，也不能作为取回对象。
