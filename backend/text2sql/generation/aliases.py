"""
P7: 商品别名生成器(200-400 万条,本期按 spec.aliases 控制规模)

类型:OFFICIAL / NORMALIZED / RULE_GENERATED / TYPO_GENERATED / MANUAL
模板:品牌+型号 / 去空格 / 中英文混写 / 数字中文化 / 口语 / 常见错别字 /
      拼音首字母 / 规格省略

错别字别名只用于检索,不进商品正式名。
"""
from __future__ import annotations

from typing import Dict, Iterator, List, Optional

import numpy as np

from .config import TierSpec, ALIAS_TYPES
from .rng import make_rng, weighted_choice


# 常用错别字(只用于别名,不能写到产品主名)
_TYPO_PAIRS = [
    ("手机", "手鸡"), ("手机", "手几"), ("电脑", "电恼"), ("电脑", "电了"),
    ("充电", "冲电"), ("充电", "充点"), ("音响", "音象"), ("耳机", "耳鸡"),
    ("笔记本", "笔记笨"), ("智能", "智彗"), ("高清", "高青"), ("屏幕", "平慕"),
    ("套餐", "套歺"), ("优惠", "优hui"), ("颜色", "颜色"), ("标准", "标淮"),
    ("蓝牙", "蓝芽"), ("智能", "智惠"), ("全新", "全薪"), ("官方", "关方"),
    ("正品", "正砰"), ("促销", "促消"), ("包装", "包庄"), ("发货", "发华"),
]

# 数字中文化
_NUM_ZH = {
    "1": "一", "2": "二", "3": "三", "4": "四", "5": "五",
    "6": "六", "7": "七", "8": "八", "9": "九", "0": "零",
}

# 常用口语前缀/后缀
_ORA_PREFIX = ["新款", "热卖", "爆款", "官方", "正品", "特价", "促销", "包邮", "顺丰", "限时"]
_ORA_SUFFIX = ["升级版", "加强版", "旗舰版", "pro版", "plus版", "max版", "ultra版",
               "pro", "plus", "max", "ultra", "标准版", "尊享版", "限量版"]

# 拼音首字母字典(简化)
_PYINIT = {
    "苹果": "pg", "华为": "hw", "小米": "xm", "三星": "sx", "OPPO": "oppo",
    "vivo": "vivo", "一加": "yj", "魅族": "mz", "联想": "lx", "戴尔": "de",
    "惠普": "hp", "华硕": "hsh", "ThinkPad": "tp", "海尔": "he", "美的": "md",
    "格力": "gl", "西门子": "xmen", "老板": "lb", "方太": "ft", "九阳": "jy",
    "苏泊尔": "sbe", "雅诗兰黛": "ysld", "兰蔻": "lk", "SKII": "skii",
    "海蓝之谜": "hlzm", "资生堂": "zst", "阿迪达斯": "adds", "耐克": "nk",
}


class AliasGenerator:
    def __init__(self, spec: TierSpec, seed: int = 42):
        self.spec = spec
        self.rng = make_rng(seed, stream_id=6)
        self._type_choices = ALIAS_TYPES
        # 概率分布:OFFICIAL 10% NORMALIZED 20% RULE_GENERATED 50% TYPO_GENERATED 15% MANUAL 5%
        self._type_weights = np.array([0.10, 0.20, 0.50, 0.15, 0.05], dtype=np.float64)

    def _strip_spaces(self, name: str) -> str:
        return name.replace(" ", "")

    def _zh_digit(self, name: str) -> str:
        out = []
        for ch in name:
            if ch in _NUM_ZH:
                out.append(_NUM_ZH[ch])
            else:
                out.append(ch)
        return "".join(out)

    def _pinyin_init(self, brand: str) -> str:
        # 简化:取已知品牌的首字母,否则取每个汉字的拼音(用 hardcode 字典,未命中就跳过)
        if brand in _PYINIT:
            return _PYINIT[brand]
        # 兜底:取每个汉字的 unicode codepoint / 1000(无意义但稳定可复现)
        return "".join(str(ord(c) % 100) for c in brand[:4])

    def _typo(self, name: str) -> str:
        # 随机替换一处
        for src, dst in _TYPO_PAIRS:
            if src in name and self.rng.random() < 0.3:
                return name.replace(src, dst, 1)
        # 随机换序
        if len(name) > 4 and self.rng.random() < 0.5:
            i = int(self.rng.integers(1, len(name) - 2))
            return name[:i] + name[i + 1] + name[i] + name[i + 2:]
        return name

    def _ora(self, name: str) -> str:
        if self.rng.random() < 0.5:
            return str(self.rng.choice(_ORA_PREFIX)) + name
        return name + str(self.rng.choice(_ORA_SUFFIX))

    def _omit_spec(self, name: str) -> str:
        # 删掉最后一个词(规格)
        parts = name.split(" ")
        if len(parts) >= 2:
            return " ".join(parts[:-1])
        return name

    def generate(
        self,
        products: List[Dict],
        n_target: Optional[int] = None,
    ) -> Iterator[Dict]:
        """
        yield alias 行
        products 元素可能是:
          - dict 含 'product' 键(P7 包装格式)
          - dict 直接是商品行
        """
        target = n_target if n_target is not None else self.spec.aliases
        produced = 0
        # unwrap
        unwrapped: List[Dict] = []
        for item in products:
            p = item["product"] if isinstance(item, dict) and "product" in item else item
            if isinstance(p, dict) and p.get("product_id"):
                unwrapped.append(p)
        n_products = len(unwrapped)
        if n_products == 0:
            return
        avg = max(1, target // n_products)
        for prod in unwrapped:
            if produced >= target:
                return
            n_alias = int(np.clip(self.rng.poisson(avg), 1, 5))
            base_name = prod.get("product_name", "")
            brand = prod.get("short_name", "").split(" ")[0] if prod.get("short_name") else ""
            seen = set()
            for _ in range(n_alias):
                if produced >= target:
                    return
                atype = weighted_choice(self.rng, self._type_choices, self._type_weights.tolist())
                if atype == "OFFICIAL":
                    alias = base_name
                elif atype == "NORMALIZED":
                    alias = self._strip_spaces(base_name)
                elif atype == "RULE_GENERATED":
                    choice = self.rng.random()
                    if choice < 0.25:
                        alias = self._zh_digit(base_name)
                    elif choice < 0.50:
                        alias = self._ora(base_name)
                    elif choice < 0.75:
                        alias = self._omit_spec(base_name)
                    else:
                        alias = f"{brand} {base_name.split(' ', 1)[-1] if ' ' in base_name else base_name}"
                elif atype == "TYPO_GENERATED":
                    alias = self._typo(base_name)
                else:  # MANUAL
                    alias = self._ora(self._zh_digit(base_name))
                if not alias or alias == base_name:
                    alias = base_name + " 官方"
                if alias in seen:
                    alias = alias + str(int(self.rng.integers(2, 9)))
                seen.add(alias)
                yield {
                    "alias_id": produced + 1,
                    "entity_type": "product",
                    "raw_text": alias,
                    "normalized_text": self._strip_spaces(alias).lower(),
                    "canonical_value": base_name,
                    "entity_id": int(prod.get("product_id")),
                    "confidence": round(float(self.rng.uniform(0.7, 1.0)), 3),
                    "source": atype,
                }
                produced += 1


def generate_aliases(
    spec: TierSpec,
    rng: np.random.Generator,
    products: List[Dict],
) -> Iterator[Dict]:
    gen = AliasGenerator(spec, seed=int(rng.integers(0, 2**31 - 1)))
    yield from gen.generate(products=products)
