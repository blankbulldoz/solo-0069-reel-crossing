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
| 校验块 | 对象内可选 `blocks`：`start`、`end`（对象内半开坐标）与 `sha256`，须按序恰好覆盖整个对象；省略时整个对象视为一个校验块，摘要沿用对象摘要 |

容量和带位使用整数实际字节；时间使用整数逻辑刻。导入上限为 12 个卷、每卷 65536 个映像字节、6 台驱动、128 个对象。坏段至多 64 项每卷。暂存容量最大 262144 字节。

## 批量范围取回

值班只需对象片头片尾时，可在一次批量请求中取回多个对象内范围。一批固定同一卷和一台驱动，并由操作者给出 `read_budget` 物理读字节上限：

- 范围用对象内半开坐标 `[start, end)` 表示，只接受起止都落在校验块边界、能由完整校验块组成的范围；范围自身跨越坏段的条目在计划中列明失败，其余可核验项继续处理。
- 计划同时给出**分窗**（各范围物理区间的并集，重叠部分共读）与**合窗**（首末范围间一次连续读取）两种读法。读窗不允许跨越已知坏段，且物理读量不得超过读预算；计划从该驱动当前带头起点（已挂卷为实际带头，冷启从 0）计算装卷、定位和读取成本，在可行读法中选预计完工最早者。
- 没有可行计划时区分原因：`read_budget` 表示分窗所需读量超过预算，`media` 表示不存在可核验项或可行读法都会跨坏段。
- 读出仍按请求逐笔下载：合窗或分窗读入的间隙字节不会进入任何下载件，重叠范围可以共读但各自保留独立下载件。完成时逐块比对 SHA-256，某块摘要不符只阻止涉及该块的条目下载。
- 整件对象取回不受影响，继续按对象级目录摘要核验。

## HTTP 操作

接口前缀为 `/reel/api`。下表中尖括号表示实际编号，写入请求使用 `application/json`，无业务字段的动作用 `{}`。一次成功写入返回 `result` 和同事务生成的 `workspace`；导入直接返回工作区。

| 方法 | 路径 | 输入或结果 |
| --- | --- | --- |
| GET | `/sample`、`/runs`、`/runs/<run>` | 示例、演练列表、当前状态 |
| POST | `/runs` | 导入清单并创建工作区 |
| POST | `/runs/<run>/queue` | `item`，可选 `priority`（1 紧急，3 低）及 `deadline` |
| POST | `/runs/<run>/ranges` | 批量范围：`reel`、`drive`、`read_budget`、`ranges`（每项 `item`、对象内 `start`、`end`） |
| GET | `/runs/<run>/range-batches/<batch>/plan` | 分窗/合窗计划、物理读量、完成刻、阻断条目与不可行原因 |
| POST | `/runs/<run>/range-batches/<batch>/assign` | 带候选 `revision` 分派选中的计划 |
| POST | `/runs/<run>/range-batches/<batch>/cancel`、`/release` | 撤回待分派批次或释放已发布暂存 |
| GET | `/runs/<run>/range-batches/<batch>/entries/<seq>/bytes` | 下载某条范围通过校验的真实字节 |
| GET | `/runs/<run>/recalls/<recall>/offers` | 候选、成本和当前修订 |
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

演练脚本使用临时数据库和动态端口。可以把 `all` 替换为 `workspace`、`intake`、`queue`、`offer`、`assign`、`settle`、`faults`、`download`、`withdraw`、`cartridge`、`budget`、`range_intake`、`range_windows`、`range_faults`、`range_checksum`、`range_budget`、`range_recovery` 或 `recovery`。产品规则见 `PROJECT_SPEC.md`。正式自动化测试套件暂缓。
