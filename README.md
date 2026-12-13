# 简谱自动演奏器

游戏乐器（竹笛 / 1-7 键）用的自动演奏工具。把简谱写成 txt，工具按拍子替你按键。

## 下载

- 最新绿色版（免安装）：[Releases](https://github.com/zhangkun2004/jianpu/releases/latest)
- 解压后双击 简谱自动演奏器.exe，先看包里的「开始看这里.txt」。
- v10.7 之后不用再手动换包：工具会自己更新。

## 工具自更新（v10.7）

启动时读 `dist/update.txt`，发现 version 比当前大就弹窗：立即更新 / 稍后 / 跳过此版本。

- 流程：下载 `dist/JianpuPlayer-x.y.exe` → 校验大小 + SHA256 → 旧的改名 .old → 换上 → 重启。
- 任何一步失败自动回滚，不会留下打不开的包；下次启动会删掉 .old。
- 手动检查：工具条「公告」→「检查更新」。
- 配置：`update_url`（清单地址，可 | 多写）、`update_auto=1/0`、`update_skip`。

## 公告（启动时自动拉取）

工具会读仓库根目录的 notice.txt，有新内容就弹窗；作者改网页上的文件即可，不用重新发包。按顺序试三个地址，第一个成功就用：

1. api.github.com/repos/zhangkun2004/jianpu/contents/notice.txt
2. cdn.jsdelivr.net/gh/zhangkun2004/jianpu@main/notice.txt
3. gcore.jsdelivr.net/gh/zhangkun2004/jianpu@main/notice.txt

全失败才退回读本地的 公告.txt。

## 谱子在线更新（v10.6）

工具启动时会在后台比对 scores/scores.txt 清单，只下载有变化的谱子，替换前把旧的存成 xxx.txt.bak。

- 手动：主界面「↓ 更新谱子」按钮；不想自动就把「启动时检查」勾掉（score_auto=0）。
- 作者更新谱子：`.txt` 传到 `scores/`，并在 `scores/scores.txt` 里加一行文件名。

## 命令行自检

- `--noticecheck 结果.txt`：拉一次公告
- `--scoresync 结果.txt`：跑一次谱子同步
- `--updatecheck 结果.txt`：看更新清单与新版本判断
- `--updateapply 结果.txt`：走一遍下载+校验+换文件（不重启）

## 说明

- 快捷键：F7 记坐标（升降调各一次）｜F8 开始｜F9 停止｜F10 紧急松开所有键。
- 谱面语法、键位标定、常见问题都在包里的「开始看这里.txt」。
- 工具只在本机模拟按键，不联网上传任何东西（除了读公告和谱子）。
