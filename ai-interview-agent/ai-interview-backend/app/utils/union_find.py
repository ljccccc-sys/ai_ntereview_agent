class UnionFind:
    """并查集，用于将语义相似的题目聚类成组"""

    def __init__(self, elements: list[int]):
        self.parent: dict[int, int] = {e: e for e in elements}
        self.rank: dict[int, int] = {e: 0 for e in elements}

    def find(self, x: int) -> int:
        if self.parent[x] != x:
            self.parent[x] = self.find(self.parent[x])
        return self.parent[x]

    def union(self, x: int, y: int) -> None:
        rx, ry = self.find(x), self.find(y)
        if rx == ry:
            return
        if self.rank[rx] < self.rank[ry]:
            self.parent[rx] = ry
        elif self.rank[rx] > self.rank[ry]:
            self.parent[ry] = rx
        else:
            self.parent[ry] = rx
            self.rank[rx] += 1

    def groups(self) -> dict[int, list[int]]:
        """返回 {root_id: [member_ids]} 的分组结果"""
        result: dict[int, list[int]] = {}
        for elem in self.parent:
            root = self.find(elem)
            result.setdefault(root, []).append(elem)
        return result
