"""
SimHash 实现 — 用于新闻文本的快速近似去重。

SimHash 原理:
1. 将文本分词，每个词哈希为64位二进制串
2. 对每一位，如果该位为1则+权重，为0则-权重
3. 最终向量中 >0 的位设为1，得到64位指纹
4. 两个指纹的汉明距离 <= 阈值 则认为相似
"""

import hashlib
from typing import Iterator


def _string_hash(s: str) -> int:
    """返回字符串的64位哈希值。"""
    h = hashlib.md5(s.encode("utf-8")).hexdigest()[:16]
    return int(h, 16)


def _hamming_distance(a: int, b: int) -> int:
    """计算两个64位整数的汉明距离（不同bit位数量）。"""
    return (a ^ b).bit_count()


def compute_simhash(tokens: list[str], weights: list[int] | None = None) -> int:
    """计算文本的 SimHash 指纹。

    Args:
        tokens: 分词后的 token 列表
        weights: 每个 token 的权重，默认全为1

    Returns:
        64位 SimHash 指纹 (非负整数)
    """
    if not tokens:
        return 0

    if weights is None:
        weights = [1] * len(tokens)
    elif len(weights) != len(tokens):
        raise ValueError("tokens 和 weights 长度不一致")

    # 64维向量，记录加权后的累加值
    vector = [0] * 64

    for token, weight in zip(tokens, weights):
        h = _string_hash(token)
        for bit in range(64):
            if (h >> bit) & 1:
                vector[bit] += weight
            else:
                vector[bit] -= weight

    # 向量转为64位指纹
    fingerprint = 0
    for bit in range(64):
        if vector[bit] > 0:
            fingerprint |= (1 << bit)

    return fingerprint


def is_similar(
    fp1: int, fp2: int, threshold: int = 3
) -> bool:
    """判断两个 SimHash 指纹是否相似。"""
    return _hamming_distance(fp1, fp2) <= threshold


