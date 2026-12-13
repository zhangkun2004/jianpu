# 简谱自动演奏器

游戏乐器（竹笛 / 1-7 键）用的自动演奏工具。把简谱写成 txt，工具按拍子替你按键。

## 下载

- 最新绿色版（免安装）：[Releases](https://github.com/zhangkun2004/jianpu/releases/latest)
- 解压后双击 简谱自动演奏器.exe，先看包里的「开始看这里.txt」。
- 第一次运行会在桌面放一个快捷方式「简谱自动演奏器」，只建一次。

## 更新（v10.8 起只在公告里提示）

没有单独的更新弹窗。有新版本时，公告正文末尾会多一段：【有更新】vX.X + 一句更新说明，
公告窗口底部多一个「立即更新」按钮；点「知道了」等于这一版先跳过，等再出新版再提示。

- 流程：下载 `dist/JianpuPlayer-x.y.exe` → 校验大小 + SHA256 → 旧的改名 .old → 换上 → 重启。
- 任何一步失败自动回滚，不会留下打不开的包；下次启动会删掉 .old。
- 清单：`dist/update.txt`；配置项 `update_url`、`update_auto`、`update_skip`。

## 公告（启动时自动拉取）

工具会读仓库根目录的 notice.txt，有新内容就弹窗；作者改网页上的文件即可，不用重新发包。按顺序试三个地址，第一个成功就用：

1. api.github.com/repos/zhangkun2004/jianpu/contents/notice.txt
2. cdn.jsdelivr.net/gh/zhangkun2004/jianpu@main/notice.txt
3. gcore.jsdelivr.net/gh/zhangkun2004/jianpu@main/notice.txt

全失败才退回读本地的 公告.txt。

## 谱子在线更新（后台自动）

启动时在后台比对 scores/scores.txt 清单，只下载有变化的谱子，替换前把旧的存成 xxx.txt.bak。

- 界面上没有开关；不想自动就改 `score_auto=0`。
- 作者更新谱子：`.txt` 传到 `scores/`，并在 `scores/scores.txt` 里加一行文件名。

## 命令行自检

- `--noticecheck 结果.txt`：拉一次公告
- `--noticepeek 结果.txt`：看「公告 + 有更新段」合成后的完整文本
- `--scoresync 结果.txt`：跑一次谱子同步
- `--updatecheck 结果.txt`：看更新清单与新旧判断
- `--updateapply 结果.txt`：走一遍下载+校验+换文件（不重启）
- `--shortcut 结果.txt`：建桌面快捷方式并回报路径

## 说明

- 快捷键：F7 记坐标（升降调各一次）｜F8 开始｜F9 停止｜F10 紧急松开所有键。
- 谱面语法、键位标定、常见问题都在包里的「开始看这里.txt」。
- 工具只在本机模拟按键，不联网上传任何东西（除了读公告和谱子）。
