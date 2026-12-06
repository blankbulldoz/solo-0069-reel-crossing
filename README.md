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
| POST | `/runs/<run>/tick` | 可选 `ticks`；空表推进到下一完成点 |
| POST | `/runs/<run>/drives/<drive>/eject` | 安排空闲驱动卸卷 |
| POST | `/runs/<run>/reels/<reel>/isolate`、`/runs/<run>/reels/<reel>/return` | 隔离或归架 |

## 验证

```sh
python3 -m compileall -q reelcrossing
python3 examples/desk_walk.py all
```

演练脚本使用临时数据库和动态端口。可以把 `all` 替换为 `workspace`、`intake`、`queue`、`offer`、`assign`、`settle`、`faults`、`download`、`withdraw`、`cartridge`、`budget` 或 `recovery`。产品规则见 `PROJECT_SPEC.md`。正式自动化测试套件暂缓。

### 合成介质验收（`verification`）

`verification` 是独立的合成介质用例集和验证入口。它不导入 `reelcrossing`：预期坐标、原始字节和目录摘要由导入清单按半开区间重新计算，服务只经环回 HTTP 公共接口调用。

```sh
python3 -m verification suite            # 内置合成介质，跑完整对照
python3 -m verification oracle           # 只跑对照逻辑自身，不启动服务
python3 -m verification derive --out out # 把派生清单与预期写成 JSON
python3 -m verification suite --manifest <清单.json> --items <对象编号...>
```

`suite` 会针对每个可读对象派生五类成对对照，再逐案导入、分派、推进并核对：

| 对照类 | 成对输入的可分辨点 | 说明 |
| --- | --- | --- |
| `cross_reel_equal` | 选错卷 | 两卷总长度相同、对象及之前的前缀逐字节相同；交付字节与终点带头都一致，只有驱动实际挂载的卷号能区分 |
| `same_reel_gap` | 偏移一字段 | 同卷相隔一段的相同内容，只有绝对起点与终点带头不同 |
| `fault_adjacent` | 半开边界 / 坏段坐标 | 对象终点正好是坏段起点（可读），同字节整体后移一字节后与坏段相交（失败于坏段起点） |
| `catalog_digest` | 目录摘要不符 | 卷、坐标、长度与映像字节相同，仅外部声明的摘要不同；成功与摘要闸门失败各一 |
| `coordinate_translation` | 绝对坐标平移语义 | 相同内容平移同一绝对量，一次避开坏段成功、一次落到坏段失败 |

每个用例报告证据强度：`position`（字节或坏段坐标在全部供带中唯一，可证明物理位置）、`content`（相同字节在别处重现，只能证明交付内容）、`digest`（只能证明摘要闸门）。失败会给出卷号、绝对区间、预期坏段坐标，并定位实际返回字节所在的卷与偏移。清单若配不出某类对照，会列出缺失的物理条件；`derive` 的输出按对照族分文件，避免为每个排列维护一份大快照。`oracle` 用合成的正确与错误观察来验证这套对照逻辑能分别抓到选错卷、偏移一字节和摘要不符。

