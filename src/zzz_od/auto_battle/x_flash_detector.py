"""
X 型黄色闪光识别。

首领发动需要[连携招架]应对的攻击时，画面上会出现两条约 ±35 度的斜向光束（交点可能偏到屏幕上沿之外，只露出「Λ」形的两条）。
闪光分类模型只有红色十字、黄色十字两类，这种闪光会被判成「无闪光」，所以用传统图像算法单独识别。

判定思路：先在缩小后的画面里找「比上下两侧都亮的像素」（细、粗两个尺度取并集，光束粗细随镜头远近变化），
再分别按「/」「\\」两个方向做连续性过滤和霍夫直线，要求两个方向都有直线、合计够长、倾角关于竖直方向对称、线上是暖色。
普通十字闪光是水平线加竖直线，落不进斜线的角度范围；成片的火焰和光晕不满足「比上下两侧都亮」。

阈值标定：两段公开对战录像（720p，两只不同的首领，电脑与手机两种界面）逐帧标定，共约一万帧、三次 X 闪光；
粗光束用同一批命中帧做膨胀模糊与数字放大模拟。
边界：没有用原生 1080p 游戏截图逐帧标定过；只露出一条光束时不会命中（放宽成单线会把招架火花、单条攻击轨迹判成 X）；
镜头贴得很近、一侧光束出画时会漏。
已知误报：敌人身上成对张开的斜向暖色条状特效（例如展开的羽翼）铺满画面时会命中，实测出现在失衡后的连携选人画面上；
识别层不区分这种情况，由配置在「刚弹过连携」的时间段里不响应 `闪避识别-X闪光` 来挡。
"""
import cv2
import numpy as np
from cv2.typing import MatLike

_SIZE: tuple[int, int] = (640, 360)  # 固定分析尺寸（宽, 高），所有像素阈值都按这个尺寸定
_ROW_START: int = 28  # 分析区域起始行，排除顶部血条
_ROW_END: int = 310  # 分析区域结束行，排除底部技能按钮
_LOW_RGB: tuple[int, int, int] = (145, 90, 0)  # 光束像素的最低 RGB；亮芯可能是偏暖的近白色，所以不限制蓝色上限
_NEAR: int = 6  # 细光束尺度：与当前像素比较亮度的上下对照点的距离
_FAR: int = 16  # 粗光束尺度：同上
_CONTRAST: int = 24  # 红色通道要比上下两个对照点都高出的亮度（任一尺度满足即可）
_DX: int = 4  # 斜向连续性检查的水平步长
_DY: int = 3  # 斜向连续性检查的垂直步长；与 _DX 一起对应约 37 度
_ANGLE_MIN: float = 32  # 光束相对水平方向的最小倾角（度）
_ANGLE_MAX: float = 41  # 光束相对水平方向的最大倾角（度）
_ANGLE_STEP: float = 0.5  # 霍夫变换的角度步长（度）
_MIN_VOTES: int = 40  # 单条光束的最低票数，允许被遮住一部分
_MIN_SUM: int = 200  # 两条光束合计的最低票数；招架火花、首领身上的发光轮廓凑不到这么长
_LONG_SUM: int = 250  # 合计票数达到这个值算「长线组合」，颜色条件放宽
_SYMMETRY: float = 4.6  # 两条光束倾角大小允许的最大差值（度）
_BAND: float = 2.0  # 统计线上颜色时的采样带半宽
_WARM: int = 24  # 暖色像素的最低「红减蓝」
_MIN_WARM: int = 60  # 需要的最少暖色像素数（短线组合要求每条都达到，长线组合要求合计达到）
_GAIN: int = 48  # 相对暖色：红、绿相对上下背景的增量要比蓝的增量高出这么多
_MIN_GAIN: int = 80  # 长线组合在暖色不够时，需要的最少相对暖色像素数

# 一条霍夫直线：(票数, 距离 rho, 法线角度 theta 弧度, 参与投票的点坐标 N x 2)
_Line = tuple[float, float, float, np.ndarray]


def _find_line(ridge: MatLike, dy: int, theta_start: float, theta_stop: float) -> _Line | None:
    """
    在亮线像素里找一条指定方向的光束。
    :param ridge: 亮线像素掩码，行数比分析区域上下各少 _NEAR 行
    :param dy: 斜向邻点的垂直偏移，取 -_DY 找「/」方向，取 _DY 找「\\」方向
    :param theta_start: 霍夫法线角度下限（度）
    :param theta_stop: 霍夫法线角度上限（度）
    :return: 票数最高的直线；找不到返回 None
    """
    h: int = ridge.shape[0]
    # 当前点和沿斜向前后各一个邻点都是亮线像素才保留，去掉零散火星和文字边缘
    valid = ridge[_DY:-_DY, _DX:-_DX] & ridge[_DY + dy:h - _DY + dy, 2 * _DX:]
    valid &= ridge[_DY - dy:h - _DY - dy, :-2 * _DX]
    if cv2.countNonZero(valid) < _MIN_VOTES:
        return None

    points = cv2.findNonZero(valid)
    limit: float = float(np.hypot(*_SIZE))
    lines = cv2.HoughLinesPointSet(
        points, 1, _MIN_VOTES - 1,
        -limit, limit, 1.0,
        float(np.deg2rad(theta_start)), float(np.deg2rad(theta_stop)), float(np.deg2rad(_ANGLE_STEP)),
    )
    if lines is None or len(lines) == 0:
        return None
    votes, rho, theta = lines[0, 0]
    return float(votes), float(rho), float(theta), points[:, 0]


def _count_color(img: MatLike, line: _Line) -> tuple[int, int]:
    """
    统计一条光束上的暖色像素数。
    :param img: 分析区域 RGB
    :param line: _find_line 的结果
    :return: (暖色像素数, 相对暖色像素数)
    """
    _, rho, theta, points = line
    x, y = points.T
    near = np.abs(x * np.cos(theta) + y * np.sin(theta) - rho) <= _BAND
    # 还原成分析区域里的坐标
    u = x[near] + _DX
    v = y[near] + _DY + _NEAR

    rgb = img[v, u].astype(np.int16)
    r, g, b = rgb.T
    warm: int = int(np.count_nonzero((r - b >= _WARM) & (g > b)))

    # 光束被蓝色特效盖住时亮芯会偏白偏紫，绝对颜色不暖，但红、绿相对上下背景的增量仍比蓝的增量大
    upper = img[np.maximum(v - _FAR, 0), u].astype(np.int16)
    lower = img[np.minimum(v + _FAR, img.shape[0] - 1), u]
    dr, dg, db = (rgb - (upper + lower) // 2).T
    gain: int = int(np.count_nonzero(np.minimum(dr, dg) - db >= _GAIN))
    return warm, gain


def detect_x_flash(screen: MatLike) -> bool:
    """
    判断画面上是否正出现 X 型黄色闪光。
    :param screen: 游戏画面 RGB
    :return: 是否出现 X 型闪光
    """
    img = cv2.resize(screen, _SIZE, interpolation=cv2.INTER_AREA)[_ROW_START:_ROW_END]
    red, green, _ = cv2.split(img)

    mask = cv2.inRange(img, _LOW_RGB, (255, 255, 255))
    mask &= cv2.compare(red, green, cv2.CMP_GE)

    # side 的第 i 行对应分析区域第 i + _NEAR 行：先放细尺度的上下对照点里较亮的那个
    side = cv2.max(red[:-2 * _NEAR], red[2 * _NEAR:])
    # 粗尺度的对照点够得着的那些行，取两个尺度里较暗的对照值，等价于两个尺度的条件取并集、只跑一遍霍夫
    pad: int = _FAR - _NEAR
    both = side[pad:-pad]
    cv2.min(both, cv2.max(red[:-2 * _FAR], red[2 * _FAR:]), both)

    ridge = cv2.compare(cv2.subtract(red[_NEAR:-_NEAR], side), _CONTRAST, cv2.CMP_GE)
    ridge &= mask[_NEAR:-_NEAR]

    # 霍夫变换用的是直线法线的角度：倾角 a 的「/」对应 90 - a，「\\」对应 90 + a
    left = _find_line(ridge, -_DY, 90 - _ANGLE_MAX, 90 - _ANGLE_MIN)
    if left is None:
        return False
    right = _find_line(ridge, _DY, 90 + _ANGLE_MIN, 90 + _ANGLE_MAX)
    if right is None:
        return False

    total: float = left[0] + right[0]
    if total < _MIN_SUM or abs(float(np.rad2deg(left[2] + right[2])) - 180) > _SYMMETRY:
        return False

    warm_left, gain_left = _count_color(img, left)
    warm_right, gain_right = _count_color(img, right)
    if total < _LONG_SUM:
        # 短线组合容易来自招架火花和首领身上的发光轮廓，两条都要是暖色
        return min(warm_left, warm_right) >= _MIN_WARM
    # 长线组合允许一条被遮挡或被蓝色特效盖住
    return warm_left + warm_right >= _MIN_WARM or gain_left + gain_right >= _MIN_GAIN
