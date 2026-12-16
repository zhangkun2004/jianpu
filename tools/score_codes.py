#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""扫描 scores/ 生成 scores/codes.txt（手机版短号表）。

短号规则（与 app/src/main/java/com/jianpu/mobile/ScoreCode.java 一致）：
  - 曲名 = 文件名去掉 .txt；
  - 取曲名 UTF-8 的 SHA-256，取最前面的 20 位，按 ALPHABET 每 5 位一个字，得到 4 位短号；
  - 如果不同曲名撞了同一个 4 位短号，冲突的曲名一起加长 1 位，直到唯一（最多 12 位）。

用法：
  python3 tools/score_codes.py                # 默认扫描仓库根的 scores/
  python3 tools/score_codes.py <scores_dir>   # 指定目录

这个文件在公开数据仓里位于 tools/score_codes.py，在手机源码仓里也放一份
scripts/score_codes.py 方便离线核对；两份应保持一致。
"""
import hashlib
import sys
from pathlib import Path

ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
BASE_LENGTH = 4
MAX_LENGTH = 12
RESERVED = {"scores.txt", "mobile_scores.txt", "codes.txt"}


def prefix_code(name, length):
    """按约定的规则取曲名的前 length 个短号字符。"""
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    bits = length * 5
    nbytes = (bits + 7) // 8
    value = int.from_bytes(digest[:nbytes], "big") >> (nbytes * 8 - bits)
    out = []
    for i in range(length):
        out.append(ALPHABET[(value >> (5 * (length - 1 - i))) & 31])
    return "".join(out)


def assign_codes(names):
    """给一组曲名分配唯一短号；撞号时冲突双方一起加长。返回 {曲名: 短号}。"""
    names = sorted(set(names))
    lengths = {name: BASE_LENGTH for name in names}
    while names:
        groups = {}
        for name in names:
            groups.setdefault(prefix_code(name, lengths[name]), []).append(name)
        collisions = [group for group in groups.values() if len(group) > 1]
        if not collisions:
            break
        for group in collisions:
            for name in group:
                if lengths[name] >= MAX_LENGTH:
                    raise ValueError("短号冲突超过最大长度: " + name)
                lengths[name] += 1
    return {name: prefix_code(name, lengths[name]) for name in names}


def _safe_name(name):
    if not name or len(name) > 120 or not name.endswith(".txt"):
        return False
    if name in RESERVED or name.startswith(".") or ".." in name:
        return False
    return not any(ch in name for ch in "/\\|\r\n")


def list_score_names(scores_dir):
    names = []
    for f in scores_dir.iterdir():
        if not f.is_file():
            continue
        if not _safe_name(f.name):
            continue
        names.append(f.name[:-4])
    return names


def render_codes(names):
    codes = assign_codes(names)
    lines = [
        "# 简谱短号表（由 tools/score_codes.py 自动生成，请勿手改）",
        "# 格式：短号|曲谱文件名。把 .txt 传到 scores/ 并 push 后，GitHub Action 会自动更新本表。",
    ]
    for name in sorted(codes):
        lines.append("%s|%s.txt" % (codes[name], name))
    return "\n".join(lines) + "\n"


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) > 1:
        print("用法: python3 tools/score_codes.py [scores_dir]", file=sys.stderr)
        return 2
    if argv:
        scores_dir = Path(argv[0])
    else:
        scores_dir = Path(__file__).resolve().parent.parent / "scores"
    if not scores_dir.is_dir():
        print("找不到 scores 目录: %s" % scores_dir, file=sys.stderr)
        return 2
    names = list_score_names(scores_dir)
    if not names:
        print("scores 目录里没有可用的 .txt 曲谱", file=sys.stderr)
        return 1
    new_text = render_codes(names)
    target = scores_dir / "codes.txt"
    old_text = target.read_text(encoding="utf-8") if target.exists() else None
    if old_text != new_text:
        target.write_text(new_text, encoding="utf-8", newline="\n")
        print("短号表已更新：%d 首，写入 %s" % (len(names), target))
    else:
        print("短号表已是最新：%d 首" % len(names))
    return 0


if __name__ == "__main__":
    sys.exit(main())
