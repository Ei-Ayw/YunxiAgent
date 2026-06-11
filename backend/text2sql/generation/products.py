"""
P7: 商品生成器

来源比例:清洗 60% + 变体 30% + 规则 10%(本期:60% + 40% 全部由规则生成,Amazon 数据
       在标准化后被作为"已清洗商品"来源,当 with_amazon=False 时全部用规则生成)

输出:yield 一个 dict,字段:
  - product: 主表行
  - phone_feature: 手机特征行(仅手机数码类别)
  - attribute_values: List[EAV 行]
  - family_id: 共享的商品族 ID(变体共享)
  - base_sku: 基础 SKU(用于变体)

设计要点:
  - 品牌 Zipf(a=1.25)长尾
  - 名称模板:{品牌} {系列} {型号} {核心规格} {颜色} {套装说明}
  - 6 类变体(颜色/容量/内存/尺寸/套装/区域)共享 product_family_id
  - 价格对数正态 + 关联约束(手机规格 ↑ → 价格 ↑)
  - EAV 长尾属性(包装长度/材质/产地/认证/...)
"""
from __future__ import annotations

import hashlib
import time
import uuid
from typing import Dict, List, Iterator, Optional, Tuple

import numpy as np

from .config import (
    TierSpec,
    CATEGORY_SPECS,
    PRICE_RANGES,
)
from .rng import (
    make_rng,
    zipf_weights,
    weighted_choice,
    weighted_choice_batch,
    truncate,
)


# ============= 品牌池(按分类) =============
# 真实品牌风格的中文品牌名(只用于生成,不存在对真实品牌的指向)
_BRANDS_PER_CATEGORY: Dict[int, List[str]] = {
    1: ["云极", "星耀", "极光", "钛腾", "雷迈", "云翼", "潮汐", "曜石", "探路者", "麒麟", "蜂鸟", "星火",
        "海豚", "天玑", "北辰", "逐浪", "飞鱼", "苍雷", "游隼", "极星", "天枢", "翼界", "潮汐", "星瀚"],
    2: ["云典", "钛极", "智远", "极行", "鹰图", "思变", "海图", "光矩", "星轨", "凌志",
        "天行", "智程", "北辰", "云极", "锐行", "源力", "潮汐", "极光", "飞腾", "星驰"],
    3: ["云岚", "极光", "清岚", "冰岩", "海悦", "海歌", "海润", "云雾", "岚洁", "清雅",
        "极风", "云净", "清源", "极冰", "海蓝", "岚风", "清沐", "冰泉", "海风", "清沁"],
    4: ["云栖", "原木纪", "岚居", "栖野", "原野", "木言", "林栖", "云家", "岚庭", "原色",
        "木忆", "林语", "云筑", "岚筑", "原宿", "木言", "林深", "云尚", "岚森", "原宿"],
    5: ["云裳", "原色", "栖野", "岚行", "云尚", "木言", "原宿", "栖川", "云尚", "岚裳",
        "原野", "木言", "栖野", "云裳", "原色", "栖川", "云栖", "岚行", "原宿", "木忆"],
    6: ["云肌", "原色", "岚肌", "栖颜", "云润", "原肌", "岚颜", "栖云", "云雅", "原颜",
        "栖肌", "云尚", "原栖", "岚肌", "云雅", "原颜", "栖云", "岚颜", "原肌", "云润"],
    7: ["云粮", "原野", "栖田", "岚谷", "云溪", "原乡", "栖川", "岚山", "云田", "原谷",
        "栖溪", "云野", "原溪", "岚乡", "云山", "原川", "栖野", "云谷", "原乡", "岚田"],
    8: ["云翼", "原野", "栖行", "岚动", "云行", "原动", "栖动", "岚翼", "云动", "原翼",
        "栖翼", "云行", "原动", "岚动", "云翼", "原行", "栖动", "云动", "原翼", "岚行"],
    9: ["云贝", "原贝", "栖贝", "岚贝", "云宝", "原宝", "栖宝", "岚宝", "云贝", "原贝",
        "栖宝", "云宝", "原贝", "岚贝", "云贝", "原宝", "栖宝", "岚宝", "云贝", "原贝"],
    10: ["云选", "原选", "栖选", "岚选", "云集", "原集", "栖集", "岚集", "云选", "原选"],
}


# ============= 系列 + 型号模板 =============
_SERIES_TEMPLATES = ["Pro", "Plus", "Max", "Ultra", "Air", "Lite", "Neo", "X", "S", "Z", "Note", "Edge", "Mini"]
_MODEL_TEMPLATES = ["{n1}{n2}", "{n1}-{n2}", "{alpha}{n1}", "{n1} Pro", "{alpha}-{n1}"]
_COLORS_COMMON = ["星空黑", "冰川银", "日出金", "海岛蓝", "薄荷绿", "珊瑚紫", "曜石黑", "云母白", "钛金灰", "岩灰"]
_BUNDLE_DESC = ["官方标配", "套装一", "套装二", "尊享礼盒", "基础版", "进阶版", "全配版", "限量版"]
_REGION_DESC = ["国行", "海外版", "港版", "欧版", "亚太版"]


# ============= 通用属性(EAV 长尾) =============
# 200 个属性定义,编号 1-200;通用 30 + 各分类专属 + 扩展
# 字段类型:text / number / boolean / date
_EAV_ATTRIBUTES: Dict[int, Tuple[str, str, str]] = {}  # attr_id -> (name, type, default_unit)


def _build_eav_attributes() -> None:
    """构造属性字典(单次,模块加载时)"""
    if _EAV_ATTRIBUTES:
        return
    aid = 0

    # 通用 30 个
    generics = [
        ("产地", "text", ""),
        ("包装清单", "text", ""),
        ("保修期", "number", "月"),
        ("适用人群", "text", ""),
        ("材质", "text", ""),
        ("风格", "text", ""),
        ("认证", "text", ""),
        ("生产日期", "date", ""),
        ("保质期", "number", "天"),
        ("品牌类型", "text", ""),
        ("系列归属", "text", ""),
        ("净含量", "text", ""),
        ("毛重", "number", "g"),
        ("包装长度", "number", "mm"),
        ("包装宽度", "number", "mm"),
        ("包装高度", "number", "mm"),
        ("是否进口", "boolean", ""),
        ("适用季节", "text", ""),
        ("是否新品", "boolean", ""),
        ("是否限量", "boolean", ""),
        ("适用场景", "text", ""),
        ("能效等级", "text", ""),
        ("执行标准", "text", ""),
        ("商品编码", "text", ""),
        ("条形码", "text", ""),
        ("质检报告", "boolean", ""),
        ("环保认证", "boolean", ""),
        ("防伪标识", "boolean", ""),
        ("物流方式", "text", ""),
        ("配送时效", "text", ""),
    ]
    for name, t, unit in generics:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 手机数码 45 个(类别 ID = 1)
    phones = [
        ("充电接口", "text", ""), ("生物识别", "text", ""), ("SIM卡数", "number", ""),
        ("支持运营商", "text", ""), ("导航系统", "text", ""), ("传感器", "text", ""),
        ("音频接口", "text", ""), ("3.5mm耳机", "boolean", ""), ("扬声器数", "number", ""),
        ("麦克风数", "number", ""), ("散热材料", "text", ""), ("边框材质", "text", ""),
        ("后盖材质", "text", ""), ("屏幕材质", "text", ""), ("屏幕比例", "text", ""),
        ("屏幕亮度", "number", "nits"), ("PPI", "number", ""), ("触控采样率", "number", "Hz"),
        ("屏占比", "number", "%"), ("指纹位置", "text", ""), ("解锁速度", "number", "ms"),
        ("GPU型号", "text", ""), ("NPU算力", "number", "TOPS"), ("制程工艺", "number", "nm"),
        ("核心数", "number", ""), ("RAM类型", "text", ""), ("ROM类型", "text", ""),
        ("充电协议", "text", ""), ("反向充电", "boolean", ""), ("电池类型", "text", ""),
        ("视频拍摄", "text", ""), ("拍照特性", "text", ""), ("变焦倍数", "number", ""),
        ("光圈", "text", ""), ("防抖", "text", ""), ("防水等级", "text", ""),
        ("防尘等级", "text", ""), ("NFC功能", "text", ""), ("红外遥控", "boolean", ""),
        ("卫星通信", "boolean", ""), ("5G频段", "text", ""), ("4G频段", "text", ""),
        ("蓝牙版本", "text", ""), ("WiFi标准", "text", ""), ("USB版本", "text", ""),
    ]
    for name, t, unit in phones:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 电脑办公 35 个(cat 2)
    pcs = [
        ("CPU类型", "text", ""), ("显卡型号", "text", ""), ("显存容量", "number", "GB"),
        ("硬盘类型", "text", ""), ("硬盘转速", "number", "rpm"), ("屏幕刷新率", "number", "Hz"),
        ("屏幕色域", "text", ""), ("亮度", "number", "nits"), ("键盘背光", "boolean", ""),
        ("键盘类型", "text", ""), ("触摸板", "boolean", ""), ("摄像头", "text", ""),
        ("扬声器", "text", ""), ("麦克风", "boolean", ""), ("音频接口", "text", ""),
        ("网络接口", "text", ""), ("USB接口数", "number", ""), ("Type-C接口", "number", ""),
        ("HDMI", "number", ""), ("DP", "number", ""), ("读卡器", "boolean", ""),
        ("电池容量", "number", "Wh"), ("续航时间", "number", "h"), ("充电功率", "number", "W"),
        ("重量", "number", "g"), ("厚度", "number", "mm"), ("散热方式", "text", ""),
        ("风扇数", "number", ""), ("噪音", "number", "dB"), ("机身材质", "text", ""),
        ("转轴寿命", "number", "次"), ("操作系统", "text", ""), ("预装Office", "boolean", ""),
        ("保修方式", "text", ""), ("上门服务", "boolean", ""),
    ]
    for name, t, unit in pcs:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 家电 35 个(cat 3)
    appliances = [
        ("能效标识", "text", ""), ("容量", "number", "L"), ("冷冻能力", "number", "kg/24h"),
        ("制冷方式", "text", ""), ("制冷剂", "text", ""), ("噪音值", "number", "dB"),
        ("耗电量", "number", "kWh/24h"), ("电压", "text", ""), ("功率", "number", "W"),
        ("加热方式", "text", ""), ("内胆材质", "text", ""), ("控制方式", "text", ""),
        ("显示方式", "text", ""), ("开门方式", "text", ""), ("排水方式", "text", ""),
        ("洗涤容量", "number", "kg"), ("脱水转速", "number", "rpm"), ("烘干容量", "number", "kg"),
        ("预约功能", "boolean", ""), ("童锁", "boolean", ""), ("防缠绕", "boolean", ""),
        ("自清洁", "boolean", ""), ("除菌", "boolean", ""), ("净味", "boolean", ""),
        ("过滤网", "boolean", ""), ("滤芯寿命", "number", "月"), ("安装方式", "text", ""),
        ("外形尺寸", "text", ""), ("净重", "number", "kg"), ("毛重", "number", "kg"),
        ("包装清单", "text", ""), ("适用人数", "number", "人"), ("特色功能", "text", ""),
        ("智能互联", "boolean", ""), ("语音控制", "boolean", ""),
    ]
    for name, t, unit in appliances:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 服装 25 个(cat 5)
    clothes = [
        ("尺码", "text", ""), ("尺码类型", "text", ""), ("面料", "text", ""),
        ("里料", "text", ""), ("填充物", "text", ""), ("面料成分", "text", ""),
        ("袖长", "text", ""), ("裤长", "text", ""), ("裙长", "text", ""),
        ("版型", "text", ""), ("领型", "text", ""), ("袖型", "text", ""),
        ("腰型", "text", ""), ("厚度", "text", ""), ("弹性", "text", ""),
        ("图案", "text", ""), ("工艺", "text", ""), ("风格", "text", ""),
        ("适用人群", "text", ""), ("上市季节", "text", ""), ("洗涤说明", "text", ""),
        ("干洗", "boolean", ""), ("手洗", "boolean", ""), ("机洗", "boolean", ""),
        ("晾晒方式", "text", ""),
    ]
    for name, t, unit in clothes:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 食品 20 个(cat 7)
    foods = [
        ("净含量", "text", ""), ("包装方式", "text", ""), ("包装数量", "number", ""),
        ("产地", "text", ""), ("储存方式", "text", ""), ("保质期", "number", "天"),
        ("生产日期", "date", ""), ("过期日期", "date", ""), ("口味", "text", ""),
        ("香型", "text", ""), ("配料表", "text", ""), ("过敏原", "text", ""),
        ("添加剂", "text", ""), ("营养成分", "text", ""), ("热量", "number", "kcal/100g"),
        ("蛋白质", "number", "g/100g"), ("脂肪", "number", "g/100g"), ("碳水", "number", "g/100g"),
        ("钠", "number", "mg/100g"), ("认证", "text", ""),
    ]
    for name, t, unit in foods:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 美妆 20 个(cat 6)
    cosmetics = [
        ("规格", "text", ""), ("肤质", "text", ""), ("功效", "text", ""),
        ("主打成分", "text", ""), ("适用部位", "text", ""), ("包装", "text", ""),
        ("保质期", "number", "月"), ("开封后保质期", "number", "月"),
        ("是否特殊化妆品", "boolean", ""), ("是否为儿童专用", "boolean", ""),
        ("孕产期可用", "boolean", ""), ("无酒精", "boolean", ""),
        ("无香精", "boolean", ""), ("无色素", "boolean", ""), ("无防腐剂", "boolean", ""),
        ("素食可用", "boolean", ""), ("不致痘", "boolean", ""), ("抗敏", "boolean", ""),
        ("适合年龄", "text", ""), ("适合肤质", "text", ""),
    ]
    for name, t, unit in cosmetics:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)

    # 扩展 20 个
    extras = [
        ("可持续认证", "boolean", ""), ("碳足迹", "number", "kgCO2e"),
        ("回收材料比例", "number", "%"), ("产品手册", "boolean", ""),
        ("多语言支持", "boolean", ""), ("保修期延长", "number", "月"),
        ("VIP特权", "boolean", ""), ("积分倍率", "number", "倍"),
        ("专属客服", "boolean", ""), ("定制服务", "boolean", ""),
        ("首发日期", "date", ""), ("停产日期", "date", ""),
        ("复刻版本", "boolean", ""), ("联名品牌", "text", ""),
        ("设计师", "text", ""), ("代工厂", "text", ""),
        ("原材料来源", "text", ""), ("质检员", "text", ""),
        ("物流编码", "text", ""), ("批次号", "text", ""),
    ]
    for name, t, unit in extras:
        aid += 1
        _EAV_ATTRIBUTES[aid] = (name, t, unit)


# 模块加载时建一次
_build_eav_attributes()


def get_eav_attribute(attr_id: int) -> Tuple[str, str, str]:
    return _EAV_ATTRIBUTES[attr_id]


def get_eav_attribute_count() -> int:
    return len(_EAV_ATTRIBUTES)


# ============= 颜色 / 容量 / 内存 等变体项 =============
_VARIANT_AXES = ["color", "storage", "ram", "size", "bundle", "region"]


# ============= 内部辅助 =============
def _make_sku(prefix: str, idx: int) -> str:
    return f"{prefix}-{idx:08d}"


def _make_family_id() -> str:
    return f"FAM-{uuid.uuid4().hex[:12]}"


def _make_name(brand: str, series: str, model: str, spec: str, color: str, bundle: str) -> str:
    parts = [brand, series, model, spec, color, bundle]
    parts = [p for p in parts if p]
    return " ".join(parts)


def _rand_date(rng: np.random.Generator, days_back: int = 1095) -> str:
    """近 N 天内的随机日期(ISO 格式)"""
    from datetime import date, timedelta
    base = date(2026, 6, 1)
    d = base - timedelta(days=int(rng.integers(0, days_back)))
    return d.isoformat()


def _rand_ts(rng: np.random.Generator, days_back: int = 1095) -> str:
    from datetime import datetime, timedelta
    base = datetime(2026, 6, 1, 12, 0, 0)
    delta = timedelta(
        days=int(rng.integers(0, days_back)),
        seconds=int(rng.integers(0, 86400)),
    )
    return (base - delta).isoformat(sep=" ")


# ============= EAV 文本值候选 =============
_TEXT_POOLS: Dict[str, List[str]] = {
    "产地": ["中国", "中国广东", "中国浙江", "中国江苏", "中国上海", "中国北京", "中国福建", "日本", "韩国", "德国", "美国", "越南", "泰国", "马来西亚"],
    "认证": ["3C认证", "CE认证", "FCC认证", "RoHS", "ISO9001", "有机认证", "绿色食品", "原产地保护", "生态纺织品"],
    "能效等级": ["一级", "二级", "三级", "四级", "五级"],
    "风格": ["简约", "时尚", "复古", "商务", "运动", "休闲", "潮流", "经典", "前卫", "甜美"],
    "材质": ["ABS塑料", "金属", "铝合金", "不锈钢", "玻璃", "真皮", "PU", "帆布", "棉", "涤纶", "陶瓷"],
    "适用人群": ["通用", "男士", "女士", "儿童", "老人", "青少年", "婴幼儿", "孕妇"],
    "适用季节": ["春季", "夏季", "秋季", "冬季", "四季", "春夏", "秋冬"],
    "适用场景": ["日常", "通勤", "户外", "运动", "旅行", "商务", "聚会", "办公", "学习", "游戏"],
    "物流方式": ["顺丰", "中通", "圆通", "韵达", "申通", "京东物流", "邮政", "德邦"],
    "配送时效": ["次日达", "当日达", "2-3日达", "3-5日达", "5-7日达", "7日以上"],
    "保质期单位": ["天", "月", "年"],
}


# ============= 主生成器 =============
class ProductGenerator:
    """商品生成器(可中断续跑)"""

    # 静态化类级缓存(仅生成规则,不含状态)
    _BRAND_WEIGHTS_PER_CAT: Dict[int, np.ndarray] = {}

    def __init__(self, spec: TierSpec, seed: int = 42):
        self.spec = spec
        self.rng = make_rng(seed, stream_id=1)
        # 品牌池(每个分类)按品牌数裁剪 + Zipf 权重
        self._brand_ids_per_cat: Dict[int, np.ndarray] = {}
        self._brand_zipf_per_cat: Dict[int, np.ndarray] = {}
        # 品牌名
        self._brand_name_per_id: Dict[int, str] = {}
        # 分类
        self._cat_ids: np.ndarray = np.array([c.category_id for c in CATEGORY_SPECS], dtype=np.int64)
        self._cat_weights: np.ndarray = np.array([c.weight for c in CATEGORY_SPECS], dtype=np.float64)
        self._cat_spec_map: Dict[int, "CategorySpec"] = {c.category_id: c for c in CATEGORY_SPECS}
        # 初始化各分类品牌池
        next_brand_id = 1
        for cat_id, brand_list in _BRANDS_PER_CATEGORY.items():
            # 一个分类放一定数量品牌(从池中切片+补齐)
            target_n = max(50, spec.brands // len(_BRANDS_PER_CATEGORY) + 50)
            actual_n = min(target_n, len(brand_list) * (target_n // len(brand_list) + 1))
            # 循环扩展
            pool: List[str] = []
            for i in range(actual_n):
                pool.append(brand_list[i % len(brand_list)] + (f"·{i // len(brand_list) + 1}" if i >= len(brand_list) else ""))
            ids = np.arange(next_brand_id, next_brand_id + actual_n, dtype=np.int64)
            self._brand_ids_per_cat[cat_id] = ids
            self._brand_zipf_per_cat[cat_id] = zipf_weights(actual_n, a=1.25)
            for bid, bname in zip(ids, pool):
                self._brand_name_per_id[int(bid)] = bname
            next_brand_id += actual_n

    def _pick_brand(self, cat_id: int) -> int:
        ids = self._brand_ids_per_cat[cat_id]
        w = self._brand_zipf_per_cat[cat_id]
        idx = int(self.rng.choice(len(ids), p=w / w.sum()))
        return int(ids[idx])

    def _pick_category(self) -> int:
        return int(self.rng.choice(self._cat_ids, p=self._cat_weights / self._cat_weights.sum()))

    def _make_base_model_code(self) -> str:
        n1 = int(self.rng.integers(1, 30))
        n2 = int(self.rng.integers(1, 999))
        ch = "ABCDEFGHJKMNPQRSTUVWXYZ"[int(self.rng.integers(0, 23))]
        tmpl = self.rng.choice(_MODEL_TEMPLATES)
        return tmpl.replace("{n1}", str(n1)).replace("{n2}", str(n2)).replace("{alpha}", ch)

    def _make_spec_text(self, cat_id: int) -> str:
        cat = self._cat_spec_map[cat_id]
        if cat.storage_options:
            return self.rng.choice(cat.storage_options)
        if cat.size_options:
            return self.rng.choice(cat.size_options)
        return ""

    def _make_color(self, cat_id: int) -> str:
        cat = self._cat_spec_map[cat_id]
        if cat.color_options:
            return self.rng.choice(cat.color_options)
        return self.rng.choice(_COLORS_COMMON)

    def _make_bundle(self) -> str:
        return self.rng.choice(_BUNDLE_DESC)

    def _make_region(self) -> str:
        return self.rng.choice(_REGION_DESC)

    def _lognormal_price(self, cat_id: int) -> float:
        lo, hi = PRICE_RANGES[cat_id]
        # 用对数正态,均值取 log(几何中点),sigma 控制范围
        from math import log, sqrt
        mid = sqrt(lo * hi)
        mu = log(mid)
        sigma = 0.55
        v = float(self.rng.lognormal(mu, sigma))
        return truncate(v, lo, hi)

    def _make_phone_feature(self, product_id: int, base_price: float) -> Dict:
        """
        手机特征(关联约束:价格高 → RAM/存储/电池/充电/刷新率 越高)
        """
        norm = truncate((base_price - 500) / (15000 - 500), 0.0, 1.0)
        ram_choices = [6, 8, 8, 12, 12, 16, 16, 18]   # 偏向中端
        storage_choices = [64, 128, 128, 256, 256, 512, 512, 1024]
        battery_choices = [4000, 4500, 5000, 5000, 5500, 6000]
        charge_choices = [18, 33, 67, 100, 120, 150]
        refresh_choices = [60, 90, 120, 120, 144]
        cpu_brands = ["麒麟", "骁龙", "天玑", "苹果A", "猎户座", "Google"]
        screen_sizes = [6.1, 6.3, 6.5, 6.6, 6.7, 6.8, 6.9]
        # 按价格分位
        def pick(choices):
            idx = int(min(len(choices) - 1, norm * len(choices) * self.rng.uniform(0.7, 1.3)))
            return choices[idx]
        return {
            "product_id": product_id,
            "screen_size": float(self.rng.choice(screen_sizes)),
            "screen_resolution": self.rng.choice(["2400×1080", "2712×1220", "3200×1440", "2796×1290"]),
            "screen_type": self.rng.choice(["OLED", "AMOLED", "LTPO OLED", "IPS"]),
            "refresh_rate": int(pick(refresh_choices)),
            "cpu_brand": self.rng.choice(cpu_brands),
            "cpu_model": f"{self.rng.choice(['X', 'Pro', 'Max', 'Ultra', 'Plus'])} {int(self.rng.integers(9000, 10000))}",
            "ram_gb": int(pick(ram_choices)),
            "storage_gb": int(pick(storage_choices)),
            "battery_mah": int(pick(battery_choices)),
            "charge_w": int(pick(charge_choices)),
            "wireless_charge": bool(self.rng.random() < 0.4 + 0.4 * norm),
            "main_cam_mp": int(self.rng.choice([48, 50, 64, 100, 108, 200])),
            "front_cam_mp": int(self.rng.choice([12, 16, 20, 32, 40])),
            "has_5g": True,
            "has_nfc": bool(self.rng.random() < 0.5 + 0.4 * norm),
            "bluetooth_ver": self.rng.choice(["5.0", "5.1", "5.2", "5.3", "5.4"]),
            "wifi_ver": self.rng.choice(["WiFi 5", "WiFi 6", "WiFi 6E", "WiFi 7"]),
            "os": self.rng.choice(["Android 14", "Android 15", "HarmonyOS 4", "iOS 18", "OriginOS 5"]),
            "waterproof": self.rng.choice(["IP53", "IP54", "IP65", "IP68"]),
            "weight_g": int(self.rng.integers(170, 240)),
            "thickness_mm": float(round(self.rng.uniform(7.5, 9.2), 2)),
            "color": self.rng.choice(self._cat_spec_map[1].color_options),
        }

    def _make_eav_attrs(self, product_id: int, cat_id: int, rng_local: np.random.Generator) -> List[Dict]:
        """
        随机挑 15-30 个 EAV 属性(本商品有效,其他留空)
        """
        # 按分类有概率缺失
        coverage = truncate(self.rng.uniform(0.10, 0.18), 0.0, 1.0)
        n = int(self.spec.products * 0)  # 占位
        # 每个商品挑 15-30 个
        n_attrs = int(self.rng.integers(15, 30))
        attr_ids = self.rng.choice(list(_EAV_ATTRIBUTES.keys()), size=n_attrs, replace=False)
        rows = []
        for aid in attr_ids:
            aid_i = int(aid)
            name, atype, unit = _EAV_ATTRIBUTES[aid_i]
            row = {"product_id": product_id, "attribute_id": aid_i, "value_unit": unit if unit else None}
            if atype == "text":
                pool = _TEXT_POOLS.get(name)
                if pool:
                    v = self.rng.choice(pool)
                else:
                    v = self.rng.choice(["标准", "通用", "高配", "低配", "推荐", "可选", "标准款"])
                row["value_text"] = str(v)
            elif atype == "number":
                row["value_number"] = float(self.rng.integers(1, 10000))
            elif atype == "boolean":
                row["value_boolean"] = bool(self.rng.random() < 0.5)
            elif atype == "date":
                row["value_date"] = _rand_date(self.rng, days_back=720)
            else:
                row["value_text"] = ""
            # 其他列置空
            for k in ("value_text", "value_number", "value_boolean", "value_date"):
                if k not in row:
                    row[k] = None
            rows.append(row)
        return rows

    def generate(
        self,
        start_id: int = 1,
        total: Optional[int] = None,
    ) -> Iterator[Dict]:
        """
        yield 每个商品 dict,包含:
          - product: 主表字段
          - phone_feature: dict 或 None
          - attribute_values: list[dict]
        """
        n = total if total is not None else self.spec.products
        for i in range(n):
            pid = start_id + i
            cat_id = self._pick_category()
            brand_id = self._pick_brand(cat_id)
            brand_name = self._brand_name_per_id[brand_id]
            series = self.rng.choice(_SERIES_TEMPLATES)
            model = self._make_base_model_code()
            spec_text = self._make_spec_text(cat_id)
            color = self._make_color(cat_id)
            bundle = self._make_bundle()
            region = self._make_region()

            name = _make_name(brand_name, series, model, spec_text, color, bundle)
            short_name = f"{brand_name} {series} {model}"

            # 价格(三档)
            sale_price = self._lognormal_price(cat_id)
            # 折扣率 0.6-1.0
            discount_rate = float(self.rng.uniform(0.6, 1.0))
            list_price = round(sale_price / discount_rate, 2)
            # 成本 = 售价 × (0.4-0.7)
            cost_rate = float(self.rng.uniform(0.4, 0.7))
            cost_price = round(sale_price * cost_rate, 2)
            # 保证 list ≥ sale ≥ cost
            list_price = max(list_price, sale_price * 1.05)
            sale_price = max(cost_price, sale_price)
            list_price = max(list_price, sale_price)

            rating = float(round(truncate(self.rng.normal(4.2, 0.5), 2.5, 5.0), 2))
            rating_count = int(self.rng.integers(0, 5000))
            launch_date = _rand_date(self.rng, days_back=1095)

            market_status = "ON_SALE"
            if self.rng.random() < 0.05:
                market_status = "OFFLINE"
            elif self.rng.random() < 0.05 / 0.95:
                market_status = "PRESALE"

            family_id = _make_family_id()
            sku = _make_sku("SKU", pid)

            product = {
                "product_id": pid,
                "sku_code": sku,
                "product_name": name,
                "short_name": short_name,
                "brand_id": brand_id,
                "category_id": cat_id,
                "supplier_id": int(self.rng.integers(1, self.spec.suppliers + 1)),
                "market_status": market_status,
                "sale_price": round(sale_price, 2),
                "list_price": round(list_price, 2),
                "cost_price": round(cost_price, 2),
                "rating": rating,
                "rating_count": rating_count,
                "stock_total": 0,  # 由 inventory 生成器填充
                "sales_7d": 0,
                "sales_30d": 0,
                "sales_90d": 0,
                "launch_date": launch_date,
                "created_at": launch_date,
                "updated_at": _rand_ts(self.rng, days_back=180),
            }

            phone_feature = None
            if cat_id == 1:  # 手机数码
                phone_feature = self._make_phone_feature(pid, sale_price)

            eav = self._make_eav_attrs(pid, cat_id, self.rng)

            yield {
                "product": product,
                "phone_feature": phone_feature,
                "attribute_values": eav,
                "family_id": family_id,
                "base_sku": sku,
            }


def generate_products(
    spec: TierSpec,
    rng: np.random.Generator,
    start_id: int = 1,
) -> Iterator[Dict]:
    """
    便捷包装:接受外部 rng 重新构造 ProductGenerator(传入 seed 隔离流)
    """
    gen = ProductGenerator(spec, seed=int(rng.integers(0, 2**31 - 1)))
    yield from gen.generate(start_id=start_id, total=spec.products)
