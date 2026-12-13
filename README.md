# 简谱自动演奏器

游戏乐器（竹笛 / 1-7 键）用的自动演奏工具。把简谱写成 txt，工具按拍子替你按键。

## 下载

- 最新绿色版（免安装）：[Releases](https://github.com/zhangkun2004/jianpu/releases/latest)
- 解压后双击 简谱自动演奏器.exe，先看包里的「开始看这里.txt」。

## 公告（工具启动时自动拉取）

工具会读仓库根目录的 notice.txt，有新内容就弹窗。

- 作者改公告：直接在 GitHub 网页上编辑 notice.txt 即可，不用重新发包。
- 工具按顺序尝试三个地址，第一个拿到内容就用：
  1. api.github.com/repos/zhangkun2004/jianpu/contents/notice.txt（永远最新）
  2. cdn.jsdelivr.net/gh/zhangkun2004/jianpu@main/notice.txt（镜像，有缓存）
  3. gcore.jsdelivr.net/gh/zhangkun2004/jianpu@main/notice.txt（镜像）
- 全部失败才退回读 exe 旁边的 公告.txt。
- 自检：简谱自动演奏器.exe --noticecheck 结果.txt

## 说明

- 快捷键：F7 记坐标（升降调各一次）｜F8 开始｜F9 停止｜F10 紧急松开所有键。
- 谱面语法、键位标定、常见问题都在包里的「开始看这里.txt」。
- 工具只在本机模拟按键，不联网上传任何东西（除了读公告）。
