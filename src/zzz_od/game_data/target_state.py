from dataclasses import dataclass, field
from enum import Enum
from typing import List, Dict, Any


class TargetCheckWay(Enum):
    """
    定义如何解读CV流水线返回的结果
    """

    CONTOUR_COUNT_IN_RANGE = "contour_count_in_range"
    CONNECTED_AREA_WIDTH_RATIO = "connected_area_width_ratio"
    CONNECTED_AREA_LENGTH_RATIO = "connected_area_length_ratio"
    TEMPLATE_MATCH_CONFIDENCE = "template_match_confidence"
    TEMPLATE_MATCH_MULTI = "template_match_multi"  # 同一裁剪区域上逐个模板匹配 命中一个即停
    OCR_RESULT_AS_NUMBER = "ocr_result_as_number"
    OCR_TEXT_CONTAINS = "ocr_text_contains"
    OCR_TEXT_SIMILARITY = "ocr_text_similarity"  # 使用编辑距离计算相似度
    CONTOUR_LENGTH_AS_RATIO = "contour_length_as_ratio"  # 新增：轮廓长度比例
    MAP_CONTOUR_LENGTH_TO_PERCENT = "map_contour_length_to_percent"


@dataclass
class TargetStateDef:
    """
    状态解读器：定义如何从一份CV结果中提取一个具体的状态。
    """

    state_name: str
    check_way: TargetCheckWay
    check_params: Dict[str, Any] = field(default_factory=dict)
    # 当状态未命中时，是否发送False来清除状态
    clear_on_miss: bool = False


@dataclass
class DetectionTask:
    """
    检测任务组：定义一次完整的、可调度的检测活动。
    """

    task_id: str
    pipeline_name: str | None  # 为空表示不跑CV流水线 直接在 area_name 区域上做多模板匹配
    state_definitions: List[TargetStateDef]
    enabled: bool = True
    interval: float = 1.0
    is_async: bool = False
    # 用于动态频率的特殊配置
    dynamic_interval_config: dict = field(default_factory=dict)
    # 多模板匹配使用的区域名 在「战斗画面」下查找
    area_name: str | None = None


# 状态检测任务注册表
# 这是未来扩展的唯一修改点
DETECTION_TASKS: List[DetectionTask] = [
    # 任务1: 锁定检测
    DetectionTask(
        task_id="lock_on",
        pipeline_name="lock-far",
        interval=0,  # 默认不检测，由yml配置 > 0 的值来启用
        dynamic_interval_config={
            "state_to_watch": "目标-近距离锁定",
            "interval_if_state": 1.0,  # 锁定时用1秒间隔
            "interval_if_not_state": 0,
            "kwarg_if_state": "check_lock_interval_locked",
            "kwarg_if_not_state": "check_lock_interval_unlocked",
        },
        state_definitions=[
            TargetStateDef(
                "目标-近距离锁定",
                TargetCheckWay.CONTOUR_COUNT_IN_RANGE,
                {"min_count": 2},
                clear_on_miss=False,
            ),
        ],
    ),
    # 任务2: 异常状态检测 (一次OCR，多次解读)
    DetectionTask(
        task_id="abnormal_statuses",
        pipeline_name="ocr-abnormal",
        enabled = False,  # 禁用
        interval = 0,     # 默认不检测，由yml配置 > 0 的值来启用
        is_async = True,
        state_definitions=[
            TargetStateDef(
                "目标-异常-灼烧",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["灼烧"], "threshold": 0.5},
                clear_on_miss=False,
            ),
            TargetStateDef(
                "目标-异常-冻结",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["冻结"], "threshold": 0.5},
                clear_on_miss=False,
            ),
            TargetStateDef(
                "目标-异常-霜灼",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["霜灼"], "threshold": 0.5},
                clear_on_miss=False,
            ),
            TargetStateDef(
                "目标-异常-感电",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["感电"], "threshold": 0.5},
                clear_on_miss=False,
            ),
            TargetStateDef(
                "目标-异常-碎冰",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["碎冰"], "threshold": 0.5},
                clear_on_miss=False,
            ),
            TargetStateDef(
                "目标-异常-侵蚀",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["侵蚀"], "threshold": 0.5},
                clear_on_miss=False,
            ),
            TargetStateDef(
                "目标-异常-强击",
                TargetCheckWay.OCR_TEXT_SIMILARITY,
                {"expected_texts": ["强击"], "threshold": 0.5},
                clear_on_miss=False,
            ),
        ],
    ),
    # 任务3: 使用长度映射法检测强敌失衡值
    # 读数是首领失衡条已涨到的百分比，供自动战斗配置判断离失衡还有多远（例如快失衡时把爆发资源留着）。
    # 0.5 秒读一次：失衡条涨得慢，这个频率够用；读不到条时清除状态，配置里带读数的条件自然不成立。
    DetectionTask(
        task_id="boss_stun_by_length",
        pipeline_name="boss_stun_line",
        interval=0.5,
        enabled=True,
        is_async=True,
        state_definitions=[
            TargetStateDef(
                "强敌-失衡值",
                TargetCheckWay.MAP_CONTOUR_LENGTH_TO_PERCENT,
                check_params={
                    "full_value_length": 100,  # 100% 对应的像素长度
                    "empty_value_length": 0,  # 0% 对应的像素长度
                },
                clear_on_miss=True,
            ),
        ],
    ),
    # 任务4: 右上角首领头像检测 输出区域逐模板匹配 上次命中的首领下次优先试
    DetectionTask(
        task_id="boss_avatar",
        pipeline_name=None,
        area_name="首领头像",
        interval=5.0,
        is_async=True,
        state_definitions=[
            TargetStateDef(
                "首领-薇斯珀",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_vesper", "threshold": 0.85},
                clear_on_miss=True,
            ),
            TargetStateDef(
                "首领-基塔布鲁",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_kita", "threshold": 0.85},
                clear_on_miss=True,
            ),
            TargetStateDef(
                "首领-猎血清道夫",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_scavenger", "threshold": 0.85},
                clear_on_miss=True,
            ),
            TargetStateDef(
                "首领-熔狱行赭",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_ochre", "threshold": 0.85},
                clear_on_miss=True,
            ),
            TargetStateDef(
                "首领-焚昼余火·法厄同",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_phaethon", "threshold": 0.85},
                clear_on_miss=True,
            ),
            TargetStateDef(
                "首领-库萨里库",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_kusariku", "threshold": 0.85},
                clear_on_miss=True,
            ),
            TargetStateDef(
                "首领-新生之结",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/boss_xinsheng", "threshold": 0.85},
                clear_on_miss=True,
            ),
        ],
    ),
    # 任务5: 敌人异常状态图标 右上角首领血条下方、头像左侧 异常触发后出现 持续时间结束消失
    # 悬浮血条旁的圆形积蓄槽跟着首领移动、会出画面，所以认位置固定的图标。普通敌人没有这条血条，读不到。
    # 图标消失时清除状态，配置里用 [目标-异常-XX, 0, 1] 判断敌人当前是否处于该异常。
    # 同一任务内命中一个即停，可能同时存在的异常要各开一个任务。
    DetectionTask(
        task_id="abnormal_icon_wind",
        pipeline_name=None,
        area_name="首领异常状态",
        interval=0.2,
        is_async=True,
        state_definitions=[
            TargetStateDef(
                "目标-异常-风化",
                TargetCheckWay.TEMPLATE_MATCH_MULTI,
                {"template_name": "target_state/abnormal_wind", "threshold": 0.8},
                clear_on_miss=True,
            ),
        ],
    ),
]
