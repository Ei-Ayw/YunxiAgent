"""零售域全局配置:时间锚点 + 品牌/型号池 + 数据库表名 + 预聚合表引用。"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Dict, List, Optional


# ============== 时间锚点(所有相对时间按此算) ==============
# review #5:TIME_ANCHOR 改为 today() 让"上月/本周/最近一周"等短语随时间滚动,
# 避免 2026-06-12 之后永远返 5 月数据(原 issue:硬编码后所有相对时间错位)。
def _today_anchor() -> date:
    return date.today()


TIME_ANCHOR: date = _today_anchor()


# ============== 品牌池(50 个) ==============
_BRANDS: List[str] = [
    # 头部手机
    "苹果", "华为", "小米", "OPPO", "vivo", "三星", "荣耀", "一加", "realme", "红米",
    # 电脑
    "联想", "戴尔", "惠普", "华硕", "苹果", "宏碁", "微软", "雷神", "机械革命", "神舟",
    # 家电
    "美的", "格力", "海尔", "海信", "TCL", "小米", "苏泊尔", "九阳", "老板", "方太",
    # 服饰
    "优衣库", "ZARA", "H&M", "耐克", "阿迪达斯", "安踏", "李宁", "波司登", "太平鸟", "森马",
    # 美妆 / 食品
    "雅诗兰黛", "兰蔻", "SK-II", "欧莱雅", "百雀羚", "农夫山泉", "可口可乐", "百事", "蒙牛", "伊利",
]


# ============== 型号池(200+ 个) ==============
_MODELS: List[str] = [
    # 联想(15)
    "小新 14", "小新 16", "小新 Pro 14", "小新 Pro 16", "YOGA Pro 14s",
    "ThinkPad X1 Carbon", "ThinkPad T14", "拯救者 Y7000", "拯救者 R9000P", "Legion 5",
    "ideapad 15", "扬天 M4000q", "ThinkStation P360", "ThinkBook 14", "ThinkBook 16",
    # 苹果(10)
    "iPhone 15", "iPhone 15 Plus", "iPhone 15 Pro", "iPhone 15 Pro Max",
    "iPhone 14", "iPhone 14 Pro", "MacBook Air 13", "MacBook Air 15",
    "MacBook Pro 14", "iPad Pro 11",
    # 华为(10)
    "Mate 60", "Mate 60 Pro", "Mate 60 Pro+", "Mate X5", "Pura 70",
    "Pura 70 Pro", "nova 12", "nova 12 Pro", "MateBook X Pro", "MateBook 14s",
    # 小米(10)
    "小米 14", "小米 14 Pro", "小米 14 Ultra", "小米 13", "Redmi K70",
    "Redmi K70 Pro", "Redmi Note 13", "小米 Pad 6", "小米 Pro 14", "Redmi Book Pro 15",
    # OPPO / vivo / 三星(15)
    "Find X7", "Find X7 Ultra", "Reno 11", "Reno 11 Pro", "A2 Pro",
    "X100", "X100 Pro", "X100 Ultra", "S18", "S18 Pro",
    "Galaxy S24", "Galaxy S24 Ultra", "Galaxy Z Fold 5", "Galaxy Z Flip 5", "Galaxy Tab S9",
    # 荣耀 / 一加 / realme(10)
    "Magic 6", "Magic 6 Pro", "Magic V2", "荣耀 90", "荣耀 X50",
    "一加 12", "一加 Ace 3", "一加 Nord 3", "realme GT5 Pro", "realme 12 Pro+",
    # 戴尔 / 惠普 / 华硕 / 微软(10)
    "XPS 13", "XPS 15", "Inspiron 16", "灵越 14 Pro", "游匣 G15",
    "暗影精灵 9", "光影精灵 9", "Spectre x360", "Envy 16", "战 66",
    "灵耀 14", "无畏 15", "ProArt 创 16", "天选 4", "ROG 魔霸 7 Plus",
    "Surface Pro 9", "Surface Laptop 5", "Surface Studio 2+", "Surface Go 4", "Surface Book 3",
    # 美的 / 格力 / 海尔(10)
    "空调 KFR-35GW", "空调 KFR-50LW", "电饭煲 MB-FB40M1", "电饭煲 MB-HS4093",
    "微波炉 M1-L213B", "微波炉 EG-MX2", "冰箱 BCD-318WDPV", "冰箱 BCD-456WDPD",
    "洗衣机 EG10014B39GU1", "滚筒洗衣机 XQG100-14126JD",
    # 服饰(20)
    "羽绒服 A001", "羊毛大衣 B002", "牛仔裤 C003", "运动鞋 D004", "跑鞋 E005",
    "篮球鞋 F006", "夹克 G007", "卫衣 H008", "连衣裙 I009", "半身裙 J010",
    "POLO 衫 K011", "西装 L012", "风衣 M013", "皮衣 N014", "毛衣 O015",
    "针织衫 P016", "短裤 Q017", "泳装 R018", "睡衣 S019", "童装 T020",
    # 美妆(10)
    "小棕瓶 50ml", "小棕瓶 30ml", "雪花霜 50ml", "小黑瓶 50ml", "神仙水 230ml",
    "大红瓶面霜", "小黑瓶眼霜", "兰蔻粉水 400ml", "小黑瓶安瓶", "菁纯眼霜",
    # 食品(20)
    "矿泉水 550ml", "矿泉水 1.5L", "可乐 330ml", "可乐 2L", "雪碧 330ml",
    "橙汁 1L", "苹果汁 1L", "牛奶 250ml", "牛奶 1L", "酸奶 200g",
    "酸奶 450g", "巧克力 100g", "巧克力 200g", "饼干 200g", "薯片 100g",
    "坚果 500g", "麦片 400g", "方便面 5 连包", "火腿肠 240g", "速冻饺子 500g",
    # 补充到 200
    "小新 15", "小新 Air 14", "ThinkPad E14", "ThinkPad L15", "YOGA 16s",
    "iPhone SE 3", "iPhone 13", "iPad Air 6", "iPad mini 6", "Apple Watch S9",
    "Mate 50", "P60 Pro", "nova 11", "MateBook D 14", "MateBook D 16",
    "小米 13 Pro", "小米 12S", "Redmi K60", "小米 Pad 5", "Redmi G Pro",
    "Find X6", "Reno 10", "A1 Pro", "X90 Pro+", "S17 Pro",
    "Galaxy A54", "Galaxy Watch 6", "Galaxy Buds Pro 2", "Galaxy Book 4", "Galaxy Book 3",
    "Magic 5", "Magic Vs2", "荣耀 80", "Play 8T", "X40 GT",
    "一加 11", "一加 Ace 2", "realme GT Neo 5", "realme 11", "realme C67",
    "Latitude 7340", "Vostro 16", "Alienware m18", "G16", "Precision 7780",
    "Pavilion 15", "EliteBook 840", "ZBook Firefly", "ProBook 440", "Omen 16",
    "灵耀 Pro 14", "a 豆 14", "VivoBook 15", "ZenBook 14", "TUF Gaming A15",
    "Surface Pro 10", "Surface Laptop Go 3", "Surface Hub 2S", "Surface Duo 2", "Surface Pen",
    "空调 KFR-26GW", "空调 KFR-72LW", "电饭煲 MB-FB30M1", "微波炉 M1-L202B",
    "冰箱 BCD-251WDPV", "洗衣机 EG10012B39GU1", "油烟机 CXW-258-EC", "灶具 JZT-FD22BE",
    "热水器 F60-21WB1", "净水器 MRC1583A-75G",
    "羽绒服 B003", "羊毛大衣 C004", "牛仔裤 D005", "运动鞋 E006", "跑鞋 F007",
    "篮球鞋 G008", "夹克 H009", "卫衣 I010", "连衣裙 J011", "半身裙 K012",
    "POLO 衫 L013", "西装 M014", "风衣 N015", "皮衣 O016", "毛衣 P017",
    "针织衫 Q018", "短裤 R019", "泳装 S020", "睡衣 T021", "童装 U022",
    "小棕瓶 100ml", "雪花霜 100ml", "小黑瓶 100ml", "神仙水 330ml", "大红瓶面霜 80ml",
    "矿泉水 5L", "可乐 500ml", "橙汁 2L", "牛奶 200ml", "酸奶 100g",
    "巧克力 300g", "饼干 500g", "薯片 200g", "坚果 1kg", "麦片 800g",
    "方便面 10 连包", "火腿肠 500g", "速冻饺子 1kg", "速冻馄饨 500g", "冷冻披萨 400g",
]


@dataclass(frozen=True)
class RetailConfig:
    """零售域全局配置(只读,启动时构造一次)。"""
    time_anchor: date = TIME_ANCHOR
    brands: List[str] = field(default_factory=lambda: list(_BRANDS))
    models: List[str] = field(default_factory=lambda: list(_MODELS))
    # 业务表名(对应 generation 的实际表)
    product_table: str = "product"
    order_table: str = "orders"
    order_item_table: str = "order_item"
    inventory_table: str = "inventory"
    customer_table: str = "customer"
    daily_agg_table: str = "product_sales_daily"
    # 销量口径默认过滤
    sales_status_filter: tuple = ("PAID", "SHIPPED", "COMPLETED")


# 全局单例(模块加载时构造,所有任务读这个)
retail_config: RetailConfig = RetailConfig()
